#
# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
#
"""What each target board costs to onboard, measured from its chip.

Reads the kits in playbooks/board-targets.yaml, finds each chip's pack in
Microchip's pack index, pulls the chip's ATDF out of the pack (HTTP range
reads, no full download) and compares its peripherals with overlays/. A
kit's price is the board, its device and family, its CPU, and the IPs we know
in another version or id: what it takes to match the boards on the bench.
Peripherals no board has yet (CAN, PTC, Ethernet) go on a backlog, priced once
and ranked by how many kits want them. Kits group by chip generation, because
one generation's IPs serve all its kits; each IP is paid for once.
py -m tools.pp.board_gap [--out docs/research/board-targets.md]
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / "playbooks" / "board-targets.yaml"
OVERLAYS = ROOT / "overlays"
PROFILES = ROOT / "profiles"
REPORT = ROOT / "docs" / "research" / "board-targets.md"
CACHE = Path.home() / ".pp_cache" / "atdf"
PACK_INDEX = Path.home() / ".mchp_packs" / "index.idx"
PACK_URL = "https://packs.download.microchip.com/"

# Hours of an agent's time, from the project's history. A board on a chip we
# have: the JH01 Pro's took 29 min after the playbook, about an hour with its
# acceptance run. A peripheral at bring-up depth: see the backtest in
# tests/test_board_gap.py, which prices the AVR64EA48 and the PyKit as they
# stood. A new peripheral to silicon depth: AC, TSENS and FREQM took about
# 30 min each.
RATES = {
    "board": 1.0,           # phases 0, 2-5 on a chip we have
    "device": 0.25,         # a new device of a family we have
    "family": 1.0,          # first device of a family: generator gaps, startup
    "version": 0.05,        # an IP we model, in a version not yet checked
    "variant": 0.25,        # a known IP name, another IP id
    "boot": 0.25,           # a new block firmware cannot start without
    "new": 0.5,             # backlog: a peripheral no board has
    "heavy": 2.5,           # backlog: a protocol or data-mover block
}

# Debug and core blocks: QEMU has them, or firmware does not see them
IGNORED = {"NVIC", "SYSTICK", "SCB", "SCNSCB", "ETM", "DWT", "ITM", "FPB",
           "TPIU", "MPU", "FPU", "SAU", "CCP", "GPIO", "VPORT", "CPU",
           "FUSE", "FUSES", "LOCKBIT", "LOCK", "SIGROW", "USERROW", "BOOTROW",
           "SYSCFG", "GPR", "CORTEX_M0P", "IDAU", "MTB", "HMATRIX", "HMATRIXB",
           "HMATRIX2", "HMATRIX2TOP", "MATRIX", "DSU", "CMCC", "PAC", "TAL",
           "TRAM", "RAMECC", "ICB", "SYSTEMCONTROL", "COREDEBUG", "DIB", "TPI",
           "ICE", "AT", "ROT", "SMBIST", "TESTVAL", "GPBR", "CHIPID", "DGI_SPI",
           "BSDAP", "BROMC", "PFW", "PCHE", "PMU", "H2PB", "DRMTCM", "MCRAMC",
           "RAMCTRL", "ERRCTRL", "NVM", "EFUSE", "SILEX", "PRM", "ARB"}
BOOT = {"GCLK", "MCLK", "PM", "PMC", "SYSCTRL", "OSCCTRL", "OSC32KCTRL",
        "CLKCTRL", "SUPC", "RSTC", "RSTCTRL", "SLPCTRL", "BOD", "PORT", "PIO",
        "PORTMUX", "SERCOM", "UART", "USART", "NVMCTRL", "EFC", "FLEXCOM",
        "CPUINT", "WDT", "CRU", "CFG", "FCW", "FCR", "RCON", "DMT"}
HEAVY = {"USB", "USBHS", "UDP", "UHP", "CAN", "MCAN", "GMAC", "ETH", "QSPI",
         "SQI", "SDMMC", "SDHC", "HSMCI", "ISI", "LCDC", "GFX", "AES", "AESA",
         "SHA", "ICM", "PUKCC", "PKCC", "CPKCC", "HSM", "TAM", "SSC", "I2S",
         "RFCTRL", "ZIGBEE", "BLE", "BT", "MLB", "MEDIALB", "PTC", "EBI",
         "SDRAMC", "SMC", "HEMC", "HSMC", "PLC", "SLCD", "TWIHS", "PDMC",
         "CRYA", "CRYPTO", "XDMAC"}

CPU_HOURS = {"Cortex-M7": 0.5, "Cortex-M33": 1.5, "Cortex-M23": 4.0,
             "33xxxx": 6.0}
# 16Exxx: the enhanced mid-range PIC16 core (target/pic16 in pp-qemu);
# PIC18: target/pic18; 24xxxx: PIC24 and dsPIC33C/E (target/pic24)
HAVE_CORES = {"Cortex-M0+", "Cortex-M4", "Cortex-M23", "AVR8X", "ARM926EJ-S",
              "Cortex-A7", "16Exxx", "PIC18", "24xxxx"}
BLOCKED = {
    "PIC": "no QEMU target: PIC10/12 and the PIC16 cores before the enhanced "
           "mid-range PIC16F1 need a CPU written from nothing",
    "dsPIC33A": "no QEMU target: the dsPIC33A is a 32-bit core of its own "
                "(target/pic24 runs the 16-bit PIC24 and dsPIC33)",
    "MIPS": "the microAptiv MPU core (TLB; the MZ EF's FPU) and the DSP ASE "
            "r2 are in neither engine yet; QEMU lacks the microAptiv UC too "
            "(the PIC32MX's M4K runs on both, the PIC32MM's microAptiv UC with "
            "microMIPS on Renode: renode/mips)",
    "MPU": "a microprocessor the bare-metal engine (mchp-mpu-soc) does not have yet; Linux: docs/research/mpu-linux.md",
}

# Chip generations: kits of one share their IPs
GENERATIONS = [
    ("PIC32CM MC/JH", r"PIC32CM\d+(MC|JH)"),
    ("SAM D5x/E5x, PIC32CX SG", r"ATSAM[DE]5|PIC32CX\d+SG"),
    ("SAM D2x/D1x/DA1/R21/HA1", r"ATSAM(D2|D1|DA|R21|HA)"),
    ("SAM C2x", r"ATSAMC"),
    ("SAM L2x/R3x, WLR089", r"ATSAML2|ATSAMR3|WLR"),
    ("PIC32CM GV", r"PIC32CM\d+GV"),
    ("Cortex-M23: PIC32CM LE/LS/GC/SG, SAM L1x", r"PIC32CM\d+(LE|LS|GC|SG)|ATSAML1"),
    ("SAM E7x/V7x, PIC32CZ CA70", r"ATSAM[EVS]7|PIC32CZ\d+CA70"),
    ("PIC32CK, PIC32CZ CA8x/9x", r"PIC32CK|PIC32CZ"),
    ("SAM G5x", r"ATSAMG"),
    ("Wireless: WBZ, PIC32CX BZ", r"WBZ|PIC32CX\d+BZ|PIC32WM_BZ"),
    ("SAM9X7 (ARM926EJ-S, bare metal)", r"SAM9X7"),
    ("SAMA7 (Cortex-A7, bare metal)", r"SAMA7"),
    ("AVR Dx/Sx/Lx", r"AVR\d+(DA|DB|DD|SD|LA|EA|EB)"),
    ("tinyAVR, megaAVR 0", r"ATTINY|ATMEGA"),
    ("PIC16F1 (enhanced mid-range)", r"PIC16L?F1\d{3,4}"),
    ("PIC18 (qemu-system-pic18)", r"PIC18F"),
    ("PIC24, dsPIC33C/E (16-bit, target/pic24)", r"PIC24|DSPIC33[CE]"),
]
# Chips described by EDC files (.PIC), not ATDFs: no module list to compare
EDC_CHIPS = r"PIC16L?F1\d{3,4}"
BENCH, STUCK = "on the bench", "blocked"


@dataclass
class Kit:
    kit: str
    name: str
    device: str
    checked: bool = False
    status: str = "target"
    demand: str = ""
    pack: str = ""
    version: str = ""
    core: str = ""
    blocked: str = ""
    modelled: list = field(default_factory=list)
    gaps: list = field(default_factory=list)       # (kind, module, id, hours)
    hours: float = 0.0
    group: str = ""


def blocked_family(device: str) -> str:
    """The BLOCKED key of a chip, or "" when QEMU can run it."""
    u = device.upper()
    # The PIC32MX's M4K runs (pic32m-kit; Renode too); the PIC32MM's
    # microAptiv UC runs on Renode only (renode/mips); the others do not yet
    if re.match(r"PIC32M|PIC32WK", u) and not u.startswith(("PIC32MX", "PIC32MM")):
        return "MIPS"
    # SAM9X7 (ARM926EJ-S, AIC) and SAMA7 (Cortex-A7, GIC) run bare metal on
    # mchp-mpu-soc
    if u.startswith(("SAM9", "SAMA5", "SAMA7", "PIC64")) and \
            not u.startswith(("SAM9X7", "SAMA7")):
        return "MPU"
    if u.startswith("DSPIC33A"):
        return "dsPIC33A"
    if re.fullmatch(EDC_CHIPS, u):
        return ""
    if u.startswith("PIC18"):
        return ""           # target/pic18 runs them
    if u.startswith("PIC1"):
        return "PIC"
    return ""


def edc_part(device: str) -> bool:
    """The 16-bit parts, described by EDC (.PIC) files, not ATDFs."""
    return device.upper().startswith(("PIC24", "DSPIC"))


def load_index(path: Path = PACK_INDEX) -> dict[str, tuple[str, str, str]]:
    """Device name (upper case) -> (pack, version, core), from the pack
    index: each pack's newest release lists its devices."""
    text = path.read_text(encoding="utf-8", errors="replace")
    out = {}
    for block in re.split(r"(?=<pdsc )", text)[1:]:
        head = re.search(r'name="Microchip\.([^"]+)\.pdsc" version="([^"]+)"', block)
        if not head:
            continue
        release = block[:block.find("</atmel:release>")]
        for dev, core in re.findall(
                r'<atmel:device name="([^"]+)"[^>]*?core="([^"]+)"', release):
            out[dev.upper()] = (head.group(1), head.group(2), core)
    return out


class RemoteFile:
    """A file on an HTTP server that takes Range requests, for zipfile."""

    def __init__(self, url: str):
        self.url, self.pos = url, 0
        req = urllib.request.Request(url, method="HEAD")
        with urllib.request.urlopen(req, timeout=60) as r:
            self.size = int(r.headers["Content-Length"])

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = 0) -> int:
        base = {0: 0, 1: self.pos, 2: self.size}[whence]
        self.pos = base + offset
        return self.pos

    def read(self, n: int = -1) -> bytes:
        end = self.size if n < 0 else min(self.pos + n, self.size)
        if end <= self.pos:
            return b""
        req = urllib.request.Request(
            self.url, headers={"Range": f"bytes={self.pos}-{end - 1}"})
        with urllib.request.urlopen(req, timeout=120) as r:
            data = r.read()
        self.pos += len(data)
        return data


def fetch_atdf(device: str, pack: str, version: str) -> Path | None:
    """The chip's ATDF, cached; None when the pack has none."""
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f"{device.upper()}.atdf"
    if path.is_file():
        return path
    remote = RemoteFile(f"{PACK_URL}Microchip.{pack}.{version}.atpack")
    with zipfile.ZipFile(remote) as z:
        want = f"{device.upper()}.ATDF"
        names = [n for n in z.namelist() if n.upper().rsplit("/", 1)[-1] == want]
        if not names:
            return None
        path.write_bytes(z.read(names[0]))
    return path


def chip_modules(atdf: Path) -> dict[tuple[str, str, str], int]:
    """(module, id, version) -> instances, from an ATDF."""
    out: dict[tuple[str, str, str], int] = {}
    root = ET.parse(atdf).getroot()
    for mod in root.iterfind("./devices/device/peripherals/module"):
        key = (mod.get("name", ""), mod.get("id", "") or "", mod.get("version", "") or "")
        out[key] = out.get(key, 0) + len(mod.findall("instance"))
    return out


def parse_overlays(texts) -> dict[tuple[str, str], list[str]]:
    """(IP, id) -> the versions the overlays cover, from their YAML texts."""
    out = {}
    for text in texts:
        raw = yaml.safe_load(text)
        for ip_id in [raw["id"], *raw.get("also_ids", ())]:
            out.setdefault((str(raw["ip"]).upper(), str(ip_id).upper()),
                           []).extend(str(v) for v in raw["versions"])
    return out


def load_overlays(folder: Path = OVERLAYS) -> dict[tuple[str, str], list[str]]:
    return parse_overlays(p.read_text(encoding="utf-8")
                          for p in sorted(folder.glob("*.yaml")))


def classify(modules, overlays) -> tuple[list, list]:
    """(modelled names, gaps): a gap is (kind, module, id, hours)."""
    names = {ip for ip, _ in overlays}
    done, gaps = [], []
    for name, ip_id, version in sorted(modules):
        n = name.upper()
        if n in IGNORED:
            continue
        versions = overlays.get((n, ip_id.upper()))
        if versions is not None:
            if version in versions or not version or "" in versions:
                done.append(name)
            else:
                gaps.append(("version", name, ip_id, RATES["version"]))
        elif n in names:
            gaps.append(("variant", name, ip_id, RATES["variant"]))
        elif n in BOOT:
            gaps.append(("boot", name, ip_id, RATES["boot"]))
        elif n in HEAVY:
            gaps.append(("heavy", name, ip_id, RATES["heavy"]))
        else:
            gaps.append(("new", name, ip_id, RATES["new"]))
    return done, gaps


def family_of(device: str) -> str:
    """The family a chip belongs to, for "first of a family" pricing."""
    u = device.upper()
    for pat in (r"PIC32C[A-Z]\d+([A-Z]{2}\d)", r"(AT?SAM[A-Z]+\d)", r"(AVR\d+[A-Z]{2})",
                r"(PIC16L?F1)\d"):
        m = re.match(pat, u)
        if m:
            return re.sub(r"^AVR\d+", "AVR", m.group(1))
    return u


def generation(device: str) -> str:
    for name, pat in GENERATIONS:
        if re.match(pat, device, re.I):
            return name
    return device


def price(kit: Kit, known: set[str], seen: dict) -> None:
    """Fill the kit's hours. @known: chips with a profile; @seen: what the
    kits before it paid (families, cores, gaps)."""
    hours = RATES["board"]
    if kit.device.upper() not in known:
        hours += RATES["device"]
        fam = family_of(kit.device)
        if fam not in seen["families"]:
            hours += RATES["family"]
            seen["families"].add(fam)
    if kit.core not in seen["cores"]:
        hours += CPU_HOURS.get(kit.core, 4.0)
        seen["cores"].add(kit.core)
    for kind, name, ip_id, h in kit.gaps:
        if kind in ("version", "variant", "boot") and (name, ip_id) not in seen["gaps"]:
            hours += h
            seen["gaps"].add((name, ip_id))
    kit.hours = hours


def load_kits(path: Path = CATALOG) -> list[Kit]:
    import dataclasses
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    allowed = {f.name for f in dataclasses.fields(Kit)}
    return [
        Kit(**{key: val for key, val in k.items() if key in allowed})
        for k in raw["kits"]
        if k.get("device")
    ]


def survey(kits: list[Kit]) -> list[str]:
    """Fill each kit's pack, modules and gaps; returns problems."""
    index, overlays, notes = load_index(), load_overlays(), []

    def one(k: Kit) -> None:
        fam = blocked_family(k.device)
        if fam:
            k.blocked = BLOCKED[fam]
        if k.device.upper().startswith("PIC18"):
            # No ATDF: the generator reads the pack's .PIC (EDC) file, and
            # each kit's peripherals are priced when it is onboarded
            k.core = "PIC18"
            return
        hit = index.get(k.device.upper())
        if not hit:
            if not k.blocked:
                notes.append(f"{k.kit}: {k.device} is not in the pack index")
                k.blocked = "chip not in the pack index"
            return
        k.pack, k.version, k.core = hit
        if k.blocked or re.fullmatch(EDC_CHIPS, k.device.upper()):
            # An EDC chip lists SFRs, not modules: priced as board, device
            # and family; its peripherals show on the kit's backlog (sfr.*)
            return
        if edc_part(k.device):
            # No ATDF: the generator reads the EDC file (mchpgen/edc.py);
            # its SFRs are not grouped by IP, so no module survey
            return
        atdf = fetch_atdf(k.device, k.pack, k.version)
        if atdf is None:
            notes.append(f"{k.kit}: no ATDF in {k.pack} {k.version}")
            return
        k.modelled, k.gaps = classify(chip_modules(atdf), overlays)

    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        for k, fut in [(k, pool.submit(one, k)) for k in kits]:
            try:
                fut.result()
            except Exception as err:
                notes.append(f"{k.kit}: {err}")
                k.blocked = k.blocked or f"survey failed: {err}"
    return notes


def plan(kits: list[Kit], known: set[str] | None = None) -> list[Kit]:
    """Group the kits and price them, cheapest generation per kit first,
    each paying only for what those before it left."""
    if known is None:
        known = {p.stem.upper() for p in PROFILES.glob("*.yaml")}
    seen = {"families": {family_of(d) for d in known}, "cores": set(HAVE_CORES),
            "gaps": set()}
    groups: dict[str, list[Kit]] = {}
    for k in kits:
        k.group = (BENCH if k.status == "done" else
                   STUCK if k.blocked else generation(k.device))
        groups.setdefault(k.group, []).append(k)
    live = [g for g in groups if g not in (BENCH, STUCK)]

    def alone(g: str) -> float:
        trial = {key: set(val) for key, val in seen.items()}
        for k in groups[g]:
            price(k, known, trial)
        return sum(k.hours for k in groups[g]) / len(groups[g])

    order = []
    while live:
        g = min(live, key=alone)
        for k in sorted(groups[g], key=lambda k: (k.demand != "high", k.kit)):
            price(k, known, seen)
            order.append(k)
        live.remove(g)
    return groups.get(BENCH, []) + order + groups.get(STUCK, [])


def backlog(kits: list[Kit]) -> list[tuple[str, float, list[str]]]:
    """(peripheral, hours, kits that want it), cheapest per kit first."""
    wanted: dict[str, tuple[float, set]] = {}
    for k in kits:
        if k.group in (BENCH, STUCK):
            continue
        for kind, name, _id, h in k.gaps:
            if kind in ("new", "heavy"):
                cost, who = wanted.get(name, (0.0, set()))
                wanted[name] = (max(cost, h), who | {k.kit})
    rows = [(n, c, sorted(w)) for n, (c, w) in wanted.items()]
    return sorted(rows, key=lambda r: (r[1] / len(r[2]), r[0]))


def report(kits: list[Kit], notes: list[str]) -> str:
    live = [k for k in kits if k.group not in (BENCH, STUCK)]
    groups: dict[str, list[Kit]] = {}
    for k in live:
        groups.setdefault(k.group, []).append(k)
    rows = backlog(kits)
    lines = [
        "# Board targets",
        "",
        "Generated by `py -m tools.pp.board_gap` from `playbooks/board-targets.yaml`, the",
        "chips' ATDFs and `overlays/`. Regenerated, never edited.",
        "",
        "Hours are an agent's working time through Phase 5 of `playbooks/onboard-board.md`, to",
        "bring-up depth: the board on the page, Microchip's examples triaged, its peripherals",
        "checked against the data sheet. Silicon depth needs the kit on the desk. Each kit pays",
        "only for what the kits before it left. Read the hours as ceilings: priced with the",
        "overlays of their day, the AVR64EA48 and the PyKit come out 1.7 to 2.6 times what they",
        "took (`tests/test_board_gap.py`). Rates: " + ", ".join(
            f"{k} {v}" for k, v in RATES.items()) + ".",
        "",
        f"**{len(live)} kits reachable: {sum(k.hours for k in live):.0f} h to bring up, plus "
        f"{sum(r[1] for r in rows):.0f} h of shared peripherals. "
        f"{sum(k.group == STUCK for k in kits)} blocked.**",
        "",
        "## Order",
        "",
        "| # | Generation | Kits | Hours | Per kit | First kit |",
        "|---|---|---|---|---|---|",
    ]
    for i, (g, ks) in enumerate(groups.items(), 1):
        h = sum(k.hours for k in ks)
        lines.append(f"| {i} | {g} | {len(ks)} | {h:.1f} | {h / len(ks):.1f} | {ks[0].kit} |")
    for g, ks in groups.items():
        lines += ["", f"## {g}", "",
                  "| Kit | Board | Chip | Core | Hours | IPs ready | To do |",
                  "|---|---|---|---|---|---|---|"]
        for k in ks:
            todo = sorted({gap[1] for gap in k.gaps if gap[0] in ("variant", "boot")})
            chip = k.device + ("" if k.checked else "\\*")
            name = f"**{k.name}**" if k.demand == "high" else k.name
            lines.append(f"| {k.kit} | {name} | {chip} | {k.core} | {k.hours:.2f} | "
                         f"{len(k.modelled)} | {', '.join(todo) or '-'} |")
    lines += ["", "## Peripheral backlog", "",
              "No board has these yet; each is priced once. Boards come up without them.", "",
              "| Peripheral | Hours | Kits |", "|---|---|---|"]
    lines += [f"| {n} | {h} | {len(w)} |" for n, h, w in rows]
    stuck = [k for k in kits if k.group == STUCK]
    lines += ["", f"## Blocked: {len(stuck)} kits", "",
              "| Kit | Board | Why |", "|---|---|---|"]
    lines += [f"| {k.kit} | {k.name} | {k.blocked} |" for k in stuck]
    lines += ["", "\\* the expected chip; Phase 0 confirms it from the kit's user guide. "
              "**Bold**: high demand."]
    if notes:
        lines += ["", "## Survey notes", ""] + [f"- {n}" for n in notes]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", type=Path, default=REPORT)
    ap.add_argument("--json", type=Path, help="also write the kits as JSON")
    args = ap.parse_args(argv)
    kits = load_kits()
    notes = survey(kits)
    kits = plan(kits)
    args.out.write_text(report(kits, notes), encoding="utf-8")
    if args.json:
        args.json.write_text(json.dumps([k.__dict__ for k in kits], indent=1),
                             encoding="utf-8")
    for n in notes:
        print(n, file=sys.stderr)
    live = [k for k in kits if k.group not in (BENCH, STUCK)]
    print(f"{len(live)} reachable kits, {sum(k.hours for k in live):.0f} h; "
          f"{sum(k.group == STUCK for k in kits)} blocked; {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

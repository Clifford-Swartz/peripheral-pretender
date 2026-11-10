# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""A Renode platform for a board, from its device descriptor
(devices/<device>.json) (docs/design/packs.md section 5).

    py -m tools.pp_renode platform <board> --out DIR

What it holds:
- the CPU (the descriptor's architecture), the NVIC with SysTick at the
  CPU clock, the flash, data flash and SRAM, and the NVM rows: the factory
  and user words the descriptor carries (silicon's where known), read-only,
  everything else erased;
- the PORT (U2210) as PP_Port (models/, C#): the register file and the
  pads by pp-qemu's PORT rules, with Drive() and State() for the bench;
- the peripherals with a model of their behaviour (BEHAVIOUR: the EIC, its
  EXTINT and NMI inputs wired from PORT) as that model, a subclass of
  PP_RegBlock ported from pp-qemu's;
- every other peripheral as PP_RegBlock (models/, C#): pp-qemu's register
  file and generic register block, from a table per instance (regs/) with
  each register's reset value, implemented, writable, write-1-to-clear,
  read-as-zero and enable-protected bits, aliases and flags, the register
  views of a mode selector, reset overrides and fuse-loaded fields, and
  the instance's interrupt. PP_RegBlock's semantics are in its header.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from tools import store

ROOT = store.ROOT
MODELS = Path(__file__).resolve().parent / "models"

CPU_TYPES = {"CORTEX-M0PLUS": "cortex-m0+", "CORTEX-M4": "cortex-m4f"}
# Modelled by Renode's CortexM and NVIC
CORE_IPS = {"systemcontrol", "systick", "nvic", "mpu"}
DEFAULT_CPU_HZ = 48_000_000

# MCHP_F_* of pp-qemu's include/hw/misc/mchp_regfile.h
FLAGS = {"PAC": 1 << 0, "ALIAS_SET": 1 << 1, "ALIAS_CLEAR": 1 << 2,
         "ALIAS_TOGGLE": 1 << 3, "DYNAMIC": 1 << 4, "HOOK_PRE_READ": 1 << 5,
         "HOOK_POST_WRITE": 1 << 6, "BUSY_BUSERR": 1 << 7,
         "WRITE_ONLY": 1 << 8, "READ_ONLY": 1 << 9}
# Models of behaviour (models/, PP_RegBlock's subclasses) by IP; the other
# instances are PP_RegBlock
BEHAVIOUR = {"eic_u2254": "PP_Eic", "gclk_u2122": "PP_Gclk",
             "tc_u2249": "PP_Tc", "evsys_u2256": "PP_Evsys",
             "rtc_u2250": "PP_Rtc", "freqm_u2257": "PP_Freqm",
             "sercom_u2201": "PP_Sercom", "dac_u2214": "PP_Dac",
             "adc_u2247": "PP_Adc", "dmac_u2223": "PP_Dmac",
             "tsens_u2261": "PP_Tsens", "sdadc_u2260": "PP_Sdadc",
             "tcc_u2213": "PP_Tcc"}
# The system controllers (pp-qemu's mchp_sysctrl.c)
BEHAVIOUR.update({"supc_u2117": "PP_Supc", "rstc_u2239": "PP_Rstc",
                  "wdt_u2251": "PP_Wdt", "pac_u2120": "PP_Pac",
                  "divas_u2258": "PP_Divas", "pm_u2240": "PP_Pm"})
BEHAVIOUR.update({"ac_u2245": "PP_Ac", "pdec_u2263": "PP_Pdec",
                  "ccl_u2225": "PP_Ccl", "nvmctrl_03929": "PP_Nvmctrl"})
# [e5x] The SAM D5x/E5x system controllers (pp-qemu's mchp_same5x.c) and
# the IP versions of theirs that an existing model covers
BEHAVIOUR.update({"oscctrl_u2401": "PP_Oscctrl5x",
                  "osc32kctrl_u2400": "PP_Osc32kctrl5x",
                  "mclk_u2408": "PP_Mclk5x", "supc_u2407": "PP_Supc5x",
                  "trng_u2242": "PP_Trng5x", "nvmctrl_u2409": "PP_Nvmctrl5x",
                  "pm_u2406": "PP_Pm5x", "evsys_u2504": "PP_Evsys5x",
                  "dmac_u2503": "PP_Dmac5x", "adc_u2500": "PP_Adc5x",
                  "dac_u2502": "PP_Dac5x", "dsu_u2410": "PP_Dsu",
                  "qspi_u2008": "PP_Qspi", "usb_u2222": "PP_Usb",
                  "cmcc_u2015": "PP_Store", "ac_u2501": "PP_Ac"})
# [e5x] Serial flash parts on a QSPI bus: the C# model and its parameters,
# by QEMU type (pp-qemu's mchp-kit qspi-flash, the PyKit's SST26VF032B)
QSPI_FLASH = {"n25q256a13": ("PP_N25q", {"sizeMiB": 32, "nonvolatileCfg": 0xFFFF}),
              "sst26vf032b": ("PP_Sst26", {"sizeMiB": 4})}
# [e5x] Boards whose machine puts a serial flash on the QSPI bus (pp-qemu's
# hw/arm/curiosity_circuitpython.c), beyond the kits' qspi-flash
MACHINE_QSPI_FLASH = {"curiosity-circuitpython": "sst26vf032b"}
# [e5x] Crystals a machine fits that its board.json does not list (pp-qemu's
# hw/arm/curiosity_circuitpython.c: XIN32/XOUT32, no main crystal)
MACHINE_CRYSTALS = {"curiosity-circuitpython": {"XOSC32K": 32768}}
# [e5x] Pads a machine's pull-up resistors hold high while nothing drives
# them (pp-qemu's hw/arm/curiosity_circuitpython.c: SCL R3, SDA R18, USER
# R20, TFT_CS R17, LCD_BL R23, BLE_CLR R13)
MACHINE_PULLUPS = {"curiosity-circuitpython": ["PB30", "PB31", "PA27", "PA07",
                                               "PA06", "PA14"]}


def serial_flash(board: dict) -> str | None:
    """[e5x] The QEMU type of the flash on @board's QSPI bus, if any."""
    return (board.get("kit") or {}).get("qspi-flash") or         MACHINE_QSPI_FLASH.get(board.get("machine", ""))


# [e5x] Models that share a file (models/<file>.cs), by model
MODEL_FILES = {m: "PP_Same5x" for m in (
    "PP_Oscctrl5x", "PP_Osc32kctrl5x", "PP_Mclk5x", "PP_Supc5x", "PP_Trng5x",
    "PP_Nvmctrl5x", "PP_SeeWindow5x", "PP_Store", "PP_Pm5x")}
MODEL_FILES.update({"PP_QspiWindow": "PP_Qspi", "PP_N25q": "PP_SerialFlash",
                    "PP_Sst26": "PP_SerialFlash"})
# Models that take pad levels as inputs (pp-qemu's "pad-<group>-in"): the
# PORT feeds these signal groups to them
PAD_INPUTS = {"PP_Pdec": ["QDI"], "PP_Ccl": ["IN"]}
# Registers narrowed to a TCC instance's counter width (its SIZE), as
# pp-qemu's mchp_regblock_default_regs() does
COUNTERS = {"COUNT", "PER", "PERBUF", "CC", "CCBUF"}


# Clicks with a model on Renode (models/), by catalog id: the C# model, its
# constructor parameters that are socket pads ("alertPin": the INT pad), and
# the pull-ups the Click puts on its outputs (pp-qemu's mikrobus_clicks[])
CLICK_MODELS = {
    "thermo8": {"model": "PP_Mcp9808", "pins": {"alertPin": "int"},
                "params": {"pullUp": "true"}},
}


@dataclass
class Platform:
    repl: Path
    console: str            # the console UART's peripheral name in Renode
    pydev: list[Path]       # Python peripherals (the NVM rows)
    models: list[Path]      # C# models to include before the platform
    port: str = ""          # the PORT's peripheral name (PP_Port), if any
    tables: list[Path] = field(default_factory=list)    # PP_RegBlock tables
    setup: list[str] = field(default_factory=list)  # monitor commands after it
    clicks: dict[str, str] = field(default_factory=dict)    # slot -> monitor path


def _hex(v: int) -> str:
    return f"0x{v:X}"


def console_sercom(board: dict) -> str | None:
    """The SERCOM the board's virtual COM port is on ("SERCOM0 (PA06/...")."""
    m = re.match(r"(SERCOM\d+)\b", board.get("vcom", ""))
    return m.group(1) if m else None


def _view(ip: dict) -> dict:
    """The view a register block shows: the default one, else the first."""
    for v in ip["views"]:
        if v["mode"] == ip.get("default_view") or not ip.get("default_view"):
            return v
    return ip["views"][0]


def _ctz(v: int) -> int:
    return (v & -v).bit_length() - 1


def event_signal(e: dict) -> tuple[str, int]:
    """"TC0_MC_1" of TC0 -> ("MC", 1); "RTC_OVF" of RTC -> ("OVF", -1), as
    the generator splits them for pp-qemu (mchpgen/cgen.py)."""
    prefix = e["instance"] + "_"
    name = e["name"][len(prefix):] if e["name"].startswith(prefix) else e["name"]
    head, _, tail = name.rpartition("_")
    if head and tail.isdigit():
        return head, int(tail)
    return name, -1


def runstdby(ip: dict | None) -> tuple[int, int, int] | None:
    """(offset, RUNSTDBY mask, ENABLE mask) of CTRLA or CTRL, in any view,
    as the generator gives pp-qemu (mchpgen/cgen.py _runstdby)."""
    for view in (ip or {}).get("views", []):
        for r in view["registers"]:
            if r["name"] not in ("CTRLA", "CTRL"):
                continue
            masks = {f["name"]: f["mask"] for f in r["fields"]}
            if "RUNSTDBY" in masks and "ENABLE" in masks:
                return r["offset"], masks["RUNSTDBY"], masks["ENABLE"]
    return None


def standby_users(dev: dict) -> list[str]:
    """Each instance on a GCLK channel and its RUNSTDBY, for standby:
    "channel:instance:offset:size:RUNSTDBY mask:ENABLE mask" (offset -1:
    no RUNSTDBY, pp-qemu's pic32cm_standby_channels())."""
    out = []
    for i in dev["instances"]:
        ip = dev["ips"].get(i["ip"])
        if ip is None or not ip["views"] or ip.get("core"):
            continue
        rs = runstdby(ip)
        for ch in (i.get("gclk_core", -1), i.get("gclk_slow", -1)):
            if ch is None or ch < 0:
                continue
            if rs:
                both = rs[1] | rs[2]
                size = 4 if both > 0xFFFF else 2 if both > 0xFF else 1
                out.append(f"{ch}:{i['name'].lower()}:{rs[0]}:{size}:"
                           f"{rs[1]:X}:{rs[2]:X}")
            else:
                out.append(f"{ch}:{i['name'].lower()}:-1:0:0:0")
    return out


def dmac_level_triggers(dev: dict) -> list[str]:
    """The DMAC triggers it reads as a flag: "id:address:mask", as pp-qemu's
    pic32cm_dmac_triggers() sets them (SERCOM TX on DRE, RX on RXC, the
    U2247 ADC's and TSENS's RESRDY, SDADC's RESRDY, the U2214 DAC's EMPTY)."""
    insts = {i["name"]: i for i in dev["instances"]}
    out = []
    for t in dev["dmac_triggers"]:
        i = insts.get(t["instance"])
        if not i:
            continue
        mod, ip, p = i["module"], i["ip_id"], t["param"]
        if p == "DMAC_ID_RESRDY" and (mod == "ADC" and ip == "U2247" or mod == "TSENS"):
            addr, mask = i["base"] + 0x06, 0x01
        elif p == "DMAC_ID_RESRDY" and mod == "SDADC":
            addr, mask = i["base"] + 0x07, 0x01
        elif p == "DMAC_ID_EMPTY" and mod == "DAC" and ip == "U2214":
            addr, mask = i["base"] + 0x06, 0x02
        # [e5x] The SAM D5x/E5x ADC (INTFLAG.RESRDY; DSEQSTAT's low byte) and
        # DAC (INTFLAG.EMPTY0/1)
        elif mod == "ADC" and ip == "U2500" and p in ("DMAC_ID_RESRDY", "DMAC_ID_SEQ"):
            addr, mask = (i["base"] + 0x2E, 0x01) if p == "DMAC_ID_RESRDY"                 else (i["base"] + 0x3C, 0xFF)
        elif p in ("DMAC_ID_EMPTY0", "DMAC_ID_EMPTY_0", "DMAC_ID_EMPTY1",
                   "DMAC_ID_EMPTY_1") and ip in ("U2502", "U2244"):
            addr, mask = i["base"] + 0x06, 0x04 if p[-1] == "0" else 0x08
        elif mod == "SERCOM" and p in ("DMAC_ID_TX", "DMAC_ID_RX"):
            addr, mask = i["base"] + 0x18, 0x01 if p == "DMAC_ID_TX" else 0x04
        else:
            continue
        out.append(f"{t['id']}:{addr:X}:{mask:X}")
    return out


def fuse_field(f: dict, word: int) -> int:
    """The register bits a fuse gives (reset_from entry @f, NVM @word), as
    pp-qemu's mchp_regblock_apply_fuses() computes them."""
    width = f["fuse_mask"] >> _ctz(f["fuse_mask"])
    v = (word & f["fuse_mask"]) >> _ctz(f["fuse_mask"])
    if f["invert"]:
        v = ~v & width
    return (v << _ctz(f["reg_mask"])) & f["reg_mask"]


def regblock_table(inst: dict, ip: dict, nvm_word, revision: int | None = None
                   ) -> str:
    """The PP_RegBlock table of instance @inst (see PP_RegBlock.cs); its
    default view first. @nvm_word(addr): a word of the NVM rows."""
    narrow = None
    if inst["module"] == "TCC" and int(inst["params"].get("SIZE", 32)) < 32:
        narrow = (1 << int(inst["params"]["SIZE"])) - 1
    default = _view(ip)
    out = [f"# Generated by tools/pp_renode/platform.py: {inst['name']} "
           f"({inst['ip']}). Regenerated, never edited.",
           f"name {inst['name'].lower()}", f"size {ip['size']}"]
    if ip.get("selector"):
        s = ip["selector"]
        out.append(f"selector {s['offset']} {s['shift']} {s['width']}")
    for view in [default] + [v for v in ip["views"] if v is not default]:
        out.append(f"view {view.get('value') or 0} {view['mode'] or '-'}")
        irq = view.get("irq") or {}
        if irq.get("flag") and irq.get("enable"):
            out.append(f"irq {irq['flag']} {irq['enable']}")
        index = {r["name"]: i for i, r in enumerate(view["registers"])}
        for r in view["registers"]:
            reset, impl, wmask = r["reset"], r["impl"], r["wmask"]
            w1c, rdz = r["w1c"], r["rdz"]
            if narrow is not None and r["name"] in COUNTERS:
                reset, impl, wmask = reset & narrow, impl & narrow, wmask & narrow
                w1c, rdz = w1c & narrow, rdz & narrow
            if inst["name"] == "DSU" and r["name"] == "DID" and revision is not None:
                reset = (reset & ~0xF00) | (revision << 8)
            ready = 0
            if r["access"] == "R" or "READ_ONLY" in r["flags"]:
                for f in r.get("fields", []):
                    if f["name"].endswith("RDY"):
                        ready |= f["mask"]
            alias = index.get(r["alias_of"], -1) if r["alias_of"] else -1
            flags = sum(FLAGS.get(f, 0) for f in r["flags"])
            out.append(" ".join(["reg", r["name"], str(r["offset"]),
                                 str(r["size"]), str(r["count"]),
                                 str(r["stride"]), str(alias)] +
                                [_hex(v) for v in (reset, impl, wmask, w1c, rdz,
                                                   r["enprot"], r["syncbusy"],
                                                   flags, ready)]))
            for f in r.get("fields", []):
                out.append(f"field {r['name']} {f['name']} {_hex(f['mask'])}")
                for v in f.get("values") or []:
                    if re.fullmatch(r"\w+", v["name"]):
                        out.append(f"value {r['name']} {f['name']} {v['name']} "
                                   f"{_hex(v['value'])}")
        for o in view.get("reset_overrides", []):
            out.append(f"ovr {o['offset']} {o['size']} {_hex(o['value'])}")
        for f in view.get("reset_from", []):
            out.append(f"fuse {f['reg_offset']} {f['reg_size']} "
                       f"{_hex(f['reg_mask'])} "
                       f"{_hex(fuse_field(f, nvm_word(f['fuse_addr'])))}"
                       # [e5x] where the fuse lives, read again at each reset
                       # once firmware has loaded the rows (Harmony's config
                       # words), as pp-qemu's mchp_regblock_apply_fuses()
                       f" {_hex(f['fuse_addr'])} {_hex(f['fuse_mask'])} "
                       f"{int(bool(f['invert']))}")
    return "\n".join(out) + "\n"


NVM_ROWS = '''\
# Generated by tools/pp_renode/platform.py from devices/{device}.json:
# the NVM rows (user row, factory rows, serial number), read-only.
# Regenerated, never edited.
if request.IsInit:
    # [e5x] Non-volatile: a machine reset (init again) keeps what was
    # loaded or programmed
    try:
        WORDS
    except NameError:
        WORDS = {words}
    FILL = {fill}
else:
    if request.IsRead:
        off = request.Offset
        base = off & ~3
        v = WORDS.get(base, FILL) | (WORDS.get(base + 4, FILL) << 32)
        shift = 8 * (off - base)
        request.Value = (v >> shift) & ((1 << (8 * request.Length)) - 1)
    elif request.IsWrite and {writable}:
        # [e5x] Loaded with the image (Harmony's configuration words), or
        # programmed by the D5x NVMCTRL (PP_Nvmctrl5x)
        for i in range(request.Length):
            a = request.Offset + i
            base = a & ~3
            shift = 8 * (a - base)
            w = WORDS.get(base, FILL) & ~(0xFF << shift)
            WORDS[base] = w | (((request.Value >> (8 * i)) & 0xFF) << shift)
'''


def _pin(pad: str) -> int:
    """"PB02" -> 34: PORT group * 32 + pin."""
    return (ord(pad[1]) - ord("A")) * 32 + int(pad[2:])


def click_entries(board: dict, clicks: dict[str, str]) -> tuple[list[str], dict]:
    """The platform lines of the Clicks plugged in @clicks (slot -> catalog
    id) that have a Renode model, and their monitor paths by slot."""
    catalog = store.clicks()
    buses = board.get("mikrobus_buses", {})
    lines, paths = [], {}
    for slot, cid in sorted(clicks.items()):
        spec, info = CLICK_MODELS.get(cid), catalog.get(cid, {})
        header = next((h for h in board["headers"] if h.get("slot") == slot), None)
        m = re.match(r"I2C (0x[0-9A-Fa-f]+)", info.get("bus", ""))
        if not spec or not header or not m or "i2c" not in buses:
            continue                    # no model here: the Click stays QEMU's
        bus, addr, name = buses["i2c"].lower(), int(m.group(1), 16), f"{slot}_{cid}"
        lines += [f"{name}: Miscellaneous.{spec['model']} @ {bus} {_hex(addr)}",
                  f"    address: {addr}"]
        for param, pin in spec["pins"].items():
            pad = header["mikrobus"].get(pin)
            if pad:
                lines += [f"    {param}: {_pin(pad)}"]
        lines += [f"    {k}: {v}" for k, v in spec.get("params", {}).items()] + [""]
        paths[slot] = f"sysbus.{bus}.{name}"
    return lines, paths


def default_revision(device: str) -> int | None:
    """[e5x] DSU.DID.REVISION of the device profile's first (default)
    silicon revision, following its "like" chain, as pp-qemu's machines
    take it; None without one."""
    import yaml
    seen = set()
    while device and device not in seen:
        seen.add(device)
        f = store.find(f"profiles/{device.lower()}.yaml")
        if f is None:
            return None
        prof = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        revs = prof.get("silicon_revisions")
        if isinstance(revs, dict) and revs:
            return int(next(iter(revs.values())))
        device = str(prof.get("like") or "")
    return None


def generate(board_id: str, out: Path, cpu_hz: int = DEFAULT_CPU_HZ, *,
             revision: int | None = None, serial: list[int] | None = None,
             clicks: dict[str, str] | None = None,
             qspi_image: Path | None = None) -> Platform:
    """The platform for @board_id in @out. As a particular part:
    @revision (DSU.DID.REVISION) and @serial (its four serial words); with
    the Clicks @clicks (slot -> catalog id) that have a Renode model;
    [e5x] @qspi_image: the contents of the flash on the QSPI bus."""
    board = json.loads((store.board(board_id) / "board.json")
                       .read_text(encoding="utf-8"))
    dev = json.loads(store.path(f"devices/{board['device']}.json")
                     .read_text(encoding="utf-8"))
    arch = dev["device"]["architecture"]
    if arch not in CPU_TYPES:
        raise ValueError(f"{board_id}: no Renode CPU for {arch}")
    out.mkdir(parents=True, exist_ok=True)
    (out / "pydev").mkdir(exist_ok=True)
    (out / "regs").mkdir(exist_ok=True)
    console = console_sercom(board)
    if "crystals" not in board and board.get("machine") in MACHINE_CRYSTALS:
        board["crystals"] = MACHINE_CRYSTALS[board["machine"]]      # [e5x]
    if revision is None:
        revision = default_revision(board["device"])         # [e5x]
    # [e5x] A board whose console is its USB device's CDC port (the PyKit's
    # CircuitPython REPL): PP_Usb's built-in host is the serial port
    if console is None and board.get("vcom", "").startswith("USB") and             any(i["ip"] == "usb_u2222" for i in dev["instances"]):
        console = "USB"
    # SCB.CPUID: Renode's "cortex-m0+" reports a Cortex-M3's (0x410FC231),
    # and its CortexM.ModelID does not reach the SCB; the M0+'s is
    # 0x410CC600 with the core's revision (r0pN). The MPU as on an M0+
    # (ARMv6-M), where Renode's core keeps the v7-M bits: RBAR's address
    # starts at bit 8, RASR has no TEX and no bit 27 or 29-31 (PIC32CM MC00
    # silicon: firmware/hello APP=mpu). One read hook gives both (a
    # peripheral keeps only its last hook)
    setup = []
    if arch == "CORTEX-M0PLUS" and "cm0p_rev" in dev["core"]:
        cpuid = _hex(0x410CC600 | dev["core"]["cm0p_rev"])
        setup += [f'sysbus SetHookAfterPeripheralRead nvic "value = {cpuid} '
                  'if offset == 0xD00 else value & 0xFFFFFF1F if offset == 0xD9C '
                  'else value & 0x1707FF3F if offset == 0xDA0 else value" <0xD00 0xA4>']
    # [e5x] SCB.CPUID of a Cortex-M4: Renode's "cortex-m4f" reports a
    # Cortex-M7's (0x411FC272); the chip's is 0x410FC24n, r0pN its revision
    if arch == "CORTEX-M4" and "cm4_rev" in dev["core"]:
        cpuid = _hex(0x410FC240 | dev["core"]["cm4_rev"])
        setup += [f'sysbus SetHookAfterPeripheralRead nvic "value = {cpuid} '
                  'if offset == 0xD00 else value" <0xD00 0x4>']
    lines = [f"// Generated by tools/pp_renode/platform.py for {board_id} "
             f"({board['device']}). Regenerated, never edited.",
             "",
             "cpu: CPU.CortexM @ sysbus",
             f'    cpuType: "{CPU_TYPES[arch]}"',
             "    nvic: nvic", "",
             "nvic: IRQControllers.NVIC @ sysbus 0xE000E000",
             f"    systickFrequency: {cpu_hz}",
             "    -> cpu@0", ""]
    mapped: list[tuple[int, int]] = []
    for m in dev["memory"]:
        # [e5x] Views of a RAM inside another (HSRAM_ETB, HSRAM_RET1 in
        # HSRAM on the D5x/E5x) are not memories of their own
        if m["type"] in ("flash", "ram") and any(
                b <= m["base"] and m["base"] + m["size"] <= e
                for b, e in mapped):
            continue
        if m["type"] in ("flash", "ram"):
            mapped.append((m["base"], m["base"] + m["size"]))
            lines += [f"{m['name'].lower()}: Memory.MappedMemory @ sysbus "
                      f"{_hex(m['base'])}", f"    size: {_hex(m['size'])}", ""]
    # Erased flash reads as ones (pp-qemu's arrays); the image loads over it
    flash = [m for m in dev["memory"] if m["type"] == "flash"]
    setup += [f"sysbus.{m['name'].lower()} SetRange 0 {_hex(m['size'])} 0xFF"
              for m in flash]
    rows = dev["nvm_rows"]
    words = {w["addr"] - rows["base"]: w["value"] for w in rows["words"]}
    for addr, value in zip(rows["serial_addrs"],
                           serial or rows["serial_default"]):
        if serial:
            words[addr - rows["base"]] = value
        else:
            words.setdefault(addr - rows["base"], value)
    fill = int.from_bytes(bytes([rows["fill"]]) * 4, "little")
    pydev = [out / "pydev" / "nvm_rows.py"]
    pydev[0].write_text(NVM_ROWS.format(device=board["device"],
                                        words=repr(dict(sorted(words.items()))),
                                        fill=fill,
                                        # [e5x] the D5x's NVMCTRL programs them
                                        writable=any(i["ip"] == "nvmctrl_u2409"
                                                     for i in dev["instances"])),
                        encoding="utf-8")
    lines += [f"nvm_rows: Python.PythonPeripheral @ sysbus {_hex(rows['base'])}",
              f"    size: {_hex(rows['size'])}", "    initable: true",
              f'    filename: "{pydev[0].as_posix()}"', ""]

    def nvm_word(addr: int) -> int:
        return words.get(addr - rows["base"], fill)

    models, tables, port = [MODELS / "PP_RegBlock.cs"], [], ""
    # The debugger's DGI target on a SERCOM's I2C bus
    dgi = board.get("dgi", {}).get("i2c")
    # Pads to the EIC: "pin:input", input 0-15 EXTINTn, 16 NMI
    extint = ",".join(
        f"{(ord(s['pad'][1]) - ord('A')) * 32 + int(s['pad'][2:])}:"
        f"{16 if s['group'] == 'NMI' else s['index']}"
        for s in dev["signals"]
        if s["instance"] == "EIC" and s["function"] == "A" and
        re.fullmatch(r"P[A-Z]\d+", s["pad"]) and
        (s["group"] == "NMI" or s["group"] == "EXTINT" and s["index"] >= 0))
    eic = next((i["name"].lower() for i in dev["instances"]
                if i["ip"] in BEHAVIOUR and BEHAVIOUR[i["ip"]] == "PP_Eic"), "")
    for inst in dev["instances"]:
        ip = dev["ips"].get(inst["ip"])
        name = inst["name"].lower()
        if inst["ip"] in CORE_IPS or ip is None or not ip["views"] or \
                rows["base"] <= inst["base"] < rows["base"] + rows["size"]:
            # Renode's core, no registers known (the PTC), or inside the
            # NVM rows
            continue
        # [e5x] The Cortex-M4's other core blocks (ITM, DWT, FPU, ...): no
        # slot of their own here, as pp-qemu leaves them to its Arm core
        if ip.get("core"):
            continue
        irq = inst.get("irq")
        # A line several instances share (SYSTEM) needs a combiner: not yet
        wire = [f"    IRQ -> nvic@{irq['line']}"] \
            if irq and not irq.get("shared") else []
        # [e5x] An instance with consecutive lines (SAM D5x/E5x: SERCOMn_0
        # to _3): PP_RegBlock's numbered outputs, as pp-qemu's lines k + 1
        if irq and not irq.get("shared") and irq.get("lines", 1) > 1:
            n = irq["lines"]
            wire = [f"    [0-{n - 1}] -> nvic@[{irq['line']}-{irq['line'] + n - 1}]"]
        if inst["ip"].startswith("port_u2210"):
            groups = {int(m.group(1)) for r in _view(ip)["registers"]
                      if (m := re.match(r"GROUP\[(\d+)\]", r["name"]))}
            lines += [f"{name}: GPIOPort.PP_Port @ sysbus {_hex(inst['base'])}",
                      f"    groups: {len(groups) or 1}"]
            if eic and extint:
                lines += [f'    extint: "{extint}"', f"    [0-16] -> {eic}@[0-16]"]
            # Which pads carry which peripheral signal (PMUX function)
            sig = ",".join(
                f"{(ord(s['pad'][1]) - ord('A')) * 32 + int(s['pad'][2:])}:"
                f"{s['pmux']}:{s['instance'].lower()}:{s['group']}:{s['index']}"
                for s in dev["signals"]
                if s["pmux"] >= 0 and s["index"] >= 0 and
                re.fullmatch(r"P[A-Z][0-9]+", s["pad"]))
            ovr = ",".join(f"{o['offset']}:{o['size']}:{o['value']}"
                           for o in _view(ip).get("reset_overrides", []))
            lines += [f'    signals: "{sig}"'] + ([f'    resetValues: "{ovr}"'] if ovr else [])
            inputs = ",".join(f"{i['name'].lower()}:{g}" for i in dev["instances"]
                              for g in PAD_INPUTS.get(BEHAVIOUR.get(i["ip"], ""), []))
            if inputs:
                lines += [f'    inputs: "{inputs}"']
            lines += [""]
            models.append(MODELS / "PP_Port.cs")
            port = name
            continue
        table = out / "regs" / f"{name}.txt"
        table.write_text(regblock_table(inst, ip, nvm_word, revision),
                         encoding="utf-8")
        tables.append(table)
        model = BEHAVIOUR.get(inst["ip"], "PP_RegBlock")
        mfile = MODELS / f"{MODEL_FILES.get(model, model)}.cs"     # [e5x]
        if model != "PP_RegBlock" and mfile not in models:
            models.append(mfile)
        lines += [f"{name}: Miscellaneous.{model} @ sysbus {_hex(inst['base'])}",
                  f'    table: "{table.as_posix()}"',
                  f"    size: {_hex(inst['slot_size'])}"]
        channels = {c["param"]: c["id"] for c in dev["gclk_channels"]
                    if c["instance"] == inst["name"]}
        if inst.get("gclk_core", -1) >= 0:
            lines += [f"    gclkChannel: {inst['gclk_core']}"]
        if inst["name"] in ("OSCCTRL", "OSC32KCTRL"):
            # Their writes change the clocks PP_Gclk computes
            lines += ["    clockSource: true"]
        if inst.get("gclk_core", -1) < 0 and model == "PP_Freqm":
            # GCLK_FREQM_MSR is the one measured, GCLK_FREQM_REF the reference
            lines += [f"    gclkChannel: {channels.get('GCLK_ID_MSR', -1)}",
                      f"    refChannel: {channels.get('GCLK_ID_REF', -1)}"]
        if model in ("PP_Adc", "PP_Ac"):
            # Each AIN's PORT pin (-1: none), from the signal table
            pads = {s["index"]: _pin(s["pad"]) for s in dev["signals"]
                    if s["instance"] == inst["name"] and s["group"] == "AIN"
                    and re.fullmatch(r"P[A-Z][0-9]+", s["pad"])}
            lines += ['    ainPads: "' +
                      ",".join(str(pads.get(i, -1)) for i in range(12)) + '"']
        if model == "PP_Tc" and inst["params"].get("MASTER_SLAVE_MODE") == "1":
            # A COUNT32 pair's even TC: its odd partner reports SLAVE
            n = int(re.sub(r"\D", "", inst["name"]))
            lines += [f'    client: "tc{n + 1}"']
        if model == "PP_Tcc":
            # The counter width, channels, outputs and optional units of the
            # instance (ATDF parameters SIZE, CC_NUM, OW_NUM, DTI, SWAP, OTMX,
            # PG, DITHERING), as pp-qemu's MchpInstanceInfo has them (0: n/a)
            p = inst["params"]
            feats = [f for f in ("DTI", "SWAP", "OTMX", "PG", "DITHERING")
                     if p.get(f, "0") not in ("0", "")]
            lines += [f"    counterBits: {int(p.get('SIZE', 0))}",
                      f"    channels: {int(p.get('CC_NUM', 0))}",
                      f"    outputs: {int(p.get('OW_NUM', 0))}",
                      f'    features: "{",".join(feats)}"']
        if model in ("PP_Evsys", "PP_Evsys5x"):         # [e5x] U2504 too
            events = ",".join(
                f"{kind}:{e['index']}:{e['instance'].lower()}:"
                f"{event_signal(e)[0]}:{event_signal(e)[1]}"
                for kind, table in (("g", "generators"), ("u", "users"))
                for e in dev["events"][table])
            clocks = {int(m.group(1)): c["id"] for c in dev["gclk_channels"]
                      if c["instance"] == "EVSYS" and
                      (m := re.fullmatch(r"GCLK_ID_(\d+)", c["param"]))}
            n = max(clocks, default=-1) + 1
            lines += [f'    events: "{events}"',
                      f'    channelClocks: "{",".join(str(clocks.get(i, -1)) for i in range(n))}"']
        if model in ("PP_Dmac", "PP_Dmac5x"):           # [e5x] U2503 too
            lines += [f'    levelTriggers: "{",".join(dmac_level_triggers(dev))}"',
                      '    triggers: "' + ",".join(
                          f"{t['id']}:{t['instance'].lower()}:{t['param']}"
                          for t in dev["dmac_triggers"]) + '"']
        if model == "PP_Nvmctrl":
            # The arrays it programs (the main one first), BOOTPROT from the
            # user row (pp-qemu's mchp_nvmctrl_attach(), reset_exit)
            user = next((m for m in dev["memory"] if m["type"] == "user_page"), None)
            lines += ['    arrays: "' + ",".join(
                          f"{m['name'].lower()}:{_hex(m['base'])}:{_hex(m['size'])}"
                          for m in flash) + '"',
                      f"    bootprot: {nvm_word(user['base']) & 7 if user else 7}"]
        if model == "PP_Ccl":
            # What its taps read: the TCCs and their outputs, the comparators
            # (pp-qemu's pic32cm_ccl_counts())
            tccs = sorted((i for i in dev["instances"]
                           if re.fullmatch(r"TCC\d+", i["name"])),
                          key=lambda i: int(i["name"][3:]))
            ac = next((i for i in dev["instances"] if i["name"] == "AC"), None)
            lines += [f"    tccCount: {len(tccs)}",
                      f"    acCount: {int(ac['params'].get('NUM_CMP', 0)) if ac else 0}",
                      '    tccOutputs: "' + ",".join(i["params"].get("OW_NUM", "8")
                                               for i in tccs) + '"']
        if model == "PP_Gclk":
            # The board's crystals (pp-qemu's machine sets the same)
            xtal = board.get("crystals", {})
            lines += [f"    xoscHz: {xtal.get('XOSC', 0)}",
                      f"    xosc32kHz: {xtal.get('XOSC32K', 0)}",
                      f'    standby: "{",".join(standby_users(dev))}"']
            # [e5x] The SAM D5x/E5x's sources (OSCCTRL U2401)
            if any(i["ip"] == "oscctrl_u2401" for i in dev["instances"]):
                lines += ['    family: "same5x"']
        # [e5x] The SAM D5x/E5x oscillators: the board's crystals, the GCLK
        # channels of their references
        if model == "PP_Oscctrl5x":
            xtal = board.get("crystals", {})
            lines += [f"    xosc0Hz: {xtal.get('XOSC0', 0)}",
                      f"    xosc1Hz: {xtal.get('XOSC1', 0)}",
                      f"    dfllChannel: {channels.get('GCLK_ID_DFLL48', -1)}",
                      f"    dpll0Channel: {channels.get('GCLK_ID_FDPLL0', -1)}",
                      f"    dpll1Channel: {channels.get('GCLK_ID_FDPLL1', -1)}"]
        if model == "PP_Osc32kctrl5x":
            lines += [f"    xosc32kHz: {board.get('crystals', {}).get('XOSC32K', 0)}"]
        if model == "PP_Qspi":
            # The flash's chip select pad (pp-qemu's mchp-kit qspi-cs)
            cs = (board.get("kit") or {}).get("qspi-cs")
            if cs:
                lines += [f"    csPad: {_pin(cs)}"]
        if model == "PP_Nvmctrl5x":
            lines += [f'    flash: "{flash[0]["name"].lower()}"',
                      f"    flashSize: {_hex(flash[0]['size'])}"]
        lines += [*wire, ""]
    # [e5x] The QSPI's memory window, and the serial flash on its bus: the
    # kit's (board.json "kit": qspi-flash, qspi-cs) as pp-qemu's mchp-kit
    # puts it there
    qspi = next((i for i in dev["instances"] if i["ip"] == "qspi_u2008"), None)
    window = next((m for m in dev["memory"] if m["name"] == "QSPI"), None)
    if qspi and window:
        lines += [f"qspi_window: Miscellaneous.PP_QspiWindow @ sysbus {_hex(window['base'])}",
                  f"    size: {_hex(window['size'])}", ""]
        part = QSPI_FLASH.get(serial_flash(board) or "")
        if part:
            lines += [f"qspi_flash: Miscellaneous.{part[0]} @ qspi",
                      *[f"    {k}: {v}" for k, v in part[1].items()]]
            if qspi_image:          # its contents (pp-qemu: -drive if=mtd)
                lines += [f'    image: "{Path(qspi_image).resolve().as_posix()}"']
            lines += [""]
            if MODELS / "PP_SerialFlash.cs" not in models:
                models.append(MODELS / "PP_SerialFlash.cs")
    # [e5x] The kit's I2C EEPROM (board.json "kit": eeprom-sercom, -addr,
    # -size), QEMU's at24c-eeprom on pp-qemu's mchp-kit
    kit = board.get("kit") or {}
    if kit.get("eeprom-addr"):
        addr = int(str(kit["eeprom-addr"]), 0)
        lines += [f"eeprom: Miscellaneous.PP_At24 @ sercom{kit.get('eeprom-sercom', 0)} {_hex(addr)}",
                  f"    address: {addr}", f"    size: {kit.get('eeprom-size', 256)}", ""]
        models.append(MODELS / "PP_At24.cs")
    # [e5x] NVMCTRL U2409's SmartEEPROM window
    see = next((m for m in dev["memory"] if m["name"] == "SEEPROM"), None)
    if see and any(i["ip"] == "nvmctrl_u2409" for i in dev["instances"]):
        lines += [f"seeprom: Miscellaneous.PP_SeeWindow5x @ sysbus {_hex(see['base'])}",
                  "    size: 0x10000", ""]
    if dgi:
        addr = int(dgi["address"], 0)
        lines += [f"dgi_i2c: Miscellaneous.PP_DgiTarget @ {dgi['sercom'].lower()} "
                  f"{_hex(addr)}", f"    address: {addr}", ""]
        models.append(MODELS / "PP_DgiTarget.cs")
    # An LED from VCC pulls its pad high while nothing drives it (pp-qemu's
    # machines set the pad's input to 1)
    if port:
        setup += [f"sysbus.{port} Drive {_pin(led['pin'])} 1"
                  for led in board.get("leds", []) if led.get("active_low")]
        setup += [f"sysbus.{port} Drive {_pin(pad)} 1"            # [e5x]
                  for pad in MACHINE_PULLUPS.get(board.get("machine", ""), [])]
    click_lines, click_paths = click_entries(board, clicks or {})
    lines += click_lines
    for cid in sorted(set((clicks or {}).values()) & set(CLICK_MODELS)):
        model = MODELS / f"{CLICK_MODELS[cid]['model']}.cs"
        if model not in models:
            models.append(model)
    repl = out / f"{board_id}.repl"
    repl.write_text("\n".join(lines), encoding="utf-8")
    return Platform(repl, (console or "").lower(), pydev, models, port, tables,
                    setup, click_paths)

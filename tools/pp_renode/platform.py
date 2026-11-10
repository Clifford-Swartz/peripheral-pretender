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
# --- group tz: ARMv8-M (Cortex-M23, Cortex-M33) ---
CPU_TYPES.update({"CORTEX-M23": "cortex-m23", "CORTEX-M33": "cortex-m33"})
# The ARMv8-M descriptors name the System Control Space by block (pp-qemu's
# armv7m provides them all, MCHP_INST_CORE); DWT, FPB, ITM and TPIU are not
# modelled there either
CORE_IPS |= {"scb", "icb", "coredebug", "dib", "fpu", "dwt", "fpb", "itm",
             "tpiu"}
# MPU regions per security state, by series prefix (pp-qemu's
# m23_mpu_ns_regions: ATDF __MPU_[NS_]REGIONS; PIC32CK: its data sheet's 16,
# the ATDF says 8). Renode has one count for both banks
V8M_MPU_REGIONS = {"SAML1": 4, "PIC32CML": 12, "PIC32CK": 16}
# The SAM L1x and PIC32CM Lx system controllers (pp-qemu's mchp_lx.c)
TZ_BEHAVIOUR = {"oscctrl_u2119_l1x": "PP_LxOscctrl",
                "oscctrl_u2119_lx": "PP_LxOscctrl",
                "supc_u2117_l1x": "PP_LxSupc",
                "nvmctrl_u2802": "PP_NvmctrlU2802",
                # pp-qemu's TYPE_MCHP_EIC is U2254, 03706 and U2804 alike
                "eic_u2804": "PP_Eic",
                # The PIC32CK (and PIC32CZ) generation: pp-qemu's
                # mchp_pic32c.c, and the models its pic32cm_models[] shares
                "oscctrl_03718": "PP_Pic32cOscctrl",
                "osc32kctrl_03717": "PP_Pic32cOsc32kctrl",
                "mclk_04158": "PP_Pic32cMclk", "supc_03926": "PP_Pic32cSupc",
                "rstc_03926": "PP_Pic32cRstc", "cmcc_03708": "PP_Pic32cCmcc",
                "dsu_04850": "PP_Stored", "pm_03926": "PP_Stored",
                "gclk_03726": "PP_Gclk", "eic_03706": "PP_Eic",
                "rtc_03608_pic32c": "PP_Rtc", "wdt_03611": "PP_Wdt",
                "pac_03585": "PP_Pac", "sercom_03715": "PP_Sercom",
                "tcc_03610": "PP_Tcc", "port_03720": "PP_Port"}
# Models other groups port (renode/e5x: pp-qemu's mchp_evsys5x.c, the
# U2502/U2244 DAC, DSU): these chips take them once they are merged, as
# pp-qemu's pic32cm_models[] gives these IPs the same models
# (the TRNG U2242 comes with renode/e5x's BEHAVIOUR entry, PP_Trng5x)
TZ_WHEN_PRESENT = {"evsys_u2504": "PP_Evsys5x", "evsys_03601": "PP_Evsys5x",
                   "dac_u2244": "PP_Dac5x",
                   "dsu_u2810": "PP_Dsu"}
TZ_BEHAVIOUR.update({ip: m for ip, m in TZ_WHEN_PRESENT.items()
                     if (MODELS / f"{m}.cs").is_file()})
# Each model's file when it is not named after the model
TZ_MODEL_FILES = {"PP_LxOscctrl": "PP_Lx", "PP_LxSupc": "PP_Lx",
                  **{m: "PP_Pic32c" for m in (
                      "PP_Pic32cOscctrl", "PP_Pic32cOsc32kctrl", "PP_Pic32cMclk",
                      "PP_Pic32cSupc", "PP_Pic32cRstc", "PP_Pic32cCmcc",
                      "PP_Stored")}}
# GENCTRL.SRC per clock family, by OSCCTRL IP (pp-qemu's mchp_gclk_src_l1x
# (DS60001513J table 18-4) and mchp_gclk_src_lx (DS60001615L table 17-4))
TZ_GCLK_SOURCES = {
    "U2119_l1x": "xosc,gclk-in,gen1,osculp32k,xosc32k,osc16m,dfllulp,fdpll96m",
    "U2119_lx": "xosc,gclk-in,gen1,osculp32k,xosc32k,osc16m,dfllulp,dfll48m,fdpll96m",
    # PIC32CK (DS60001795 Table 20-8)
    "03718": "xosc,gclk-in,gen1,osculp32k,xosc32k,dfll48m,"
             "pll0-0,pll0-1,pll0-2,pll0-3,pll0-4,pll0-5",
}
# --- end group tz ---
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
                       f"{_hex(fuse_field(f, nvm_word(f['fuse_addr'])))}")
    return "\n".join(out) + "\n"


NVM_ROWS = '''\
# Generated by tools/pp_renode/platform.py from devices/{device}.json:
# the NVM rows (user row, factory rows, serial number), read-only.
# Regenerated, never edited.
if request.IsInit:
    WORDS = {words}
    FILL = {fill}
else:
    if request.IsRead:
        off = request.Offset
        base = off & ~3
        v = WORDS.get(base, FILL) | (WORDS.get(base + 4, FILL) << 32)
        shift = 8 * (off - base)
        request.Value = (v >> shift) & ((1 << (8 * request.Length)) - 1)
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


# --- group tz: ARMv8-M core ---
def v8m_secure(dev: dict) -> bool:
    """Whether the chip's core has the Security Extension (TrustZone-M):
    the ATDF's __SEC_ENABLED, which the descriptor keeps as core.secure on
    the Cortex-M23s; of the PIC32CKs the SG has it, the GC not."""
    if "secure" in dev["core"]:
        return bool(dev["core"]["secure"])
    return dev["device"].get("series", "").startswith("PIC32CKSG")


def v8m_cpuid(dev: dict) -> int:
    """SCB.CPUID with the chip's core revision (rNpM as 0xN0M)."""
    rev = dev["core"].get("cm23_rev", dev["core"].get("cm33_rev", 0))
    part = 0xD20 if dev["device"]["architecture"] == "CORTEX-M23" else 0xD21
    arch = 0xC if part == 0xD20 else 0xF
    return (0x41 << 24 | ((rev >> 8) & 0xF) << 20 | arch << 16 | part << 4 |
            (rev & 0xF))


def v8m_core(dev: dict, cpu_hz: int, lines: list[str]
             ) -> tuple[list[str], list[str]]:
    """The CPU and NVIC lines of a Cortex-M23 or M33 in place of @lines'
    (the M0+'s), and the monitor commands after them.

    - The MPU regions of the chip (V8M_MPU_REGIONS), the NVIC's priority
      bits (priorityMask).
    - With the Security Extension: Renode's TrustZone, reset in Secure state
      at VTOR_S (as pp-qemu: no Boot ROM, no IDAU modelled, so with the SAU
      off everything is Secure), the NVIC's non-secure alias at 0xE002E000
      (banked SysTick, SCB). No SAU: these chips attribute by IDAU
      (__SAU_PRESENT 0; PIC32CM LS00/LS60 data sheet section 14).
    - SCB.CPUID as the chip's: Renode's cortex-m33 is r1p0, the PIC32CK's
      r0p0 (its cortex-m23 is r1p0 as the SAM L1x and PIC32CM L parts)."""
    series = dev["device"].get("series", "")
    regions = next((n for p, n in V8M_MPU_REGIONS.items()
                    if series.startswith(p)), 8)
    secure = v8m_secure(dev)
    bits = dev["core"].get("nvic_prio_bits", 8)
    cpu = ["cpu: CPU.CortexM @ sysbus",
           f'    cpuType: "{CPU_TYPES[dev["device"]["architecture"]]}"',
           "    nvic: nvic", f"    numberOfMPURegions: {regions}"]
    if secure:
        cpu += ["    enableTrustZone: true", "    numberOfSAURegions: 0"]
        nvic = ["nvic: IRQControllers.NVIC @ {",
                "    sysbus new Bus.BusPointRegistration { address: 0xE000E000; cpu: cpu };",
                "    sysbus new Bus.BusMultiRegistration { address: 0xE002E000; "
                'size: 0x1000; region: "NonSecure"; cpu: cpu }', "}"]
    else:
        nvic = ["nvic: IRQControllers.NVIC @ sysbus 0xE000E000"]
    nvic += [f"    systickFrequency: {cpu_hz}",
             f"    priorityMask: {_hex((0xFF << (8 - bits)) & 0xFF)}",
             "    -> cpu@0"]
    head = lines.index("cpu: CPU.CortexM @ sysbus")
    rest = lines[head:]
    tail = rest[rest.index("    -> cpu@0") + 1:]
    setup = [f'sysbus SetHookAfterPeripheralRead nvic "value = '
             f'{_hex(v8m_cpuid(dev))} if offset == 0xD00 else value"']
    # The PIC32CK starts from the vector table in its boot flash (pp-qemu's
    # init-svtor: the Boot ROM, not modelled, leaves it there), not from 0
    bfm = next((m for m in dev["memory"] if m["name"] == "FLASH_BFM"), None)
    if bfm:
        setup += [f"cpu InitVectorTableOffset {_hex(bfm['base'])}"]
        if secure:
            setup += [f"cpu InitVectorTableOffsetNonSecure {_hex(bfm['base'])}"]
    return lines[:head] + cpu + [""] + nvic + tail, setup


def elf_nvm_words(elf: Path, rows: dict) -> dict[int, int]:
    """The NVM row words @elf programs (a Harmony image's user row and
    BOCOR fuses: its .config_* sections), by offset from the rows' base;
    pp-qemu's fuse-loaded register fields (WDT ENABLE, PER, ...) read the
    rows at reset, with the image loaded into them. Sections, not segments:
    a segment's padding between the user row and BOCOR is not programmed."""
    import struct
    data = elf.read_bytes()
    if data[:4] != b"\x7fELF" or data[4] != 1:
        return {}
    shoff = struct.unpack_from("<I", data, 32)[0]
    size, count = struct.unpack_from("<HH", data, 46)
    base, end = rows["base"], rows["base"] + rows["size"]
    out: dict[int, int] = {}
    for i in range(count):
        _, kind, _, addr, offset, length = struct.unpack_from(
            "<6I", data, shoff + i * size)
        if kind != 1 or not length or not base <= addr < end:   # PROGBITS
            continue
        for a in range(addr & ~3, min(addr + length, end), 4):
            word = out.get(a - base, 0xFFFFFFFF)
            for k in range(4):
                if addr <= a + k < addr + length:
                    b = data[offset + a + k - addr]
                    word = (word & ~(0xFF << 8 * k)) | (b << 8 * k)
            out[a - base] = word
    return out


def tz_model_file(model: str) -> str:
    """The file of C# class @model: TZ_MODEL_FILES, another group's
    MODEL_FILES once merged (renode/e5x's), else the class's name."""
    return TZ_MODEL_FILES.get(model) or         globals().get("MODEL_FILES", {}).get(model, model)


def tz_wire(inst: dict, dev: dict, wire: list[str]) -> list[str]:
    """@wire, the instance's NVIC wiring, as pp-qemu's SoC connects it:
    at most MCHP_REGBLOCK_MAX_LINES (16) lines (the PIC32CK EIC's 17th,
    EIC_NSCHK, stays unconnected); a PIC32C SERCOM's upper line first
    (PIC32CK: _56, then _0.._4; PIC32CZ: _6, _5, _0.._4), so regblock line
    k is NVIC line k + n - 5 for k < 5, n - 1 - k above."""
    irq = inst.get("irq") or {}
    n = irq.get("lines", 1)
    if irq.get("shared") or n <= 1:
        return wire
    n = min(n, 16)
    pic32c = dev["device"]["architecture"] in ("CORTEX-M33", "CORTEX-M7") and \
        dev["device"].get("family", "").startswith("PIC32C")
    if inst["module"] == "SERCOM" and pic32c and n >= 5:
        return [f"    {k} -> nvic@{irq['line'] + (k + n - 5 if k < 5 else n - 1 - k)}"
                for k in range(n)]
    return [f"    [0-{n - 1}] -> nvic@[{irq['line']}-{irq['line'] + n - 1}]"]


def in_nvm_rows(m: dict, dev: dict) -> bool:
    """Whether memory @m lies in the NVM rows, which the Python peripheral
    serves (the PIC32CK's configuration flash at 0x0A000000)."""
    rows = dev.get("nvm_rows") or {}
    return bool(rows) and rows["base"] <= m["base"] < rows["base"] + rows["size"]


def tz_model(inst: dict) -> str:
    """The model of @inst: BEHAVIOUR's by its IP; else the one of the IP its
    module and IP id name (pp-qemu picks models by module and IP id: the
    PIC32CM LE00's TC is "tc_03609" in the descriptor but TC U2249, so
    TYPE_MCHP_TC there and PP_Tc here)."""
    if inst["ip"] in TZ_BEHAVIOUR:
        return TZ_BEHAVIOUR[inst["ip"]]
    if inst["ip"] in BEHAVIOUR:
        return BEHAVIOUR[inst["ip"]]
    key = f"{inst['module']}_{inst.get('ip_id', '')}".lower()
    return TZ_BEHAVIOUR.get(key) or BEHAVIOUR.get(key, "PP_RegBlock")


def tz_params(model: str, inst: dict, dev: dict, board: dict,
              channels: dict) -> list[str]:
    """The platform lines of the models group tz added: OSCCTRL's crystals
    and reference channels; GCLK's source numbering and the CPU clock to
    SysTick; MCLK's CPUDIV changes the CPU clock."""
    xtal = board.get("crystals", {})
    v8m = dev["device"]["architecture"] in ("CORTEX-M23", "CORTEX-M33")
    if model == "PP_LxOscctrl":
        return [f"    xoscHz: {xtal.get('XOSC', 0)}",
                f"    xosc32kHz: {xtal.get('XOSC32K', 0)}",
                "    dpllRefChannel: "
                f"{channels.get('GCLK_ID_DPLL', channels.get('GCLK_ID_FDPLL', -1))}",
                f"    dfllRefChannel: {channels.get('GCLK_ID_DFLL48M', -1)}",
                f"    dfllUlpRefChannel: {channels.get('GCLK_ID_DFLLULP', -1)}"]
    if model == "PP_Pic32cOscctrl":
        return [f"    xoscHz: {xtal.get('XOSC', 0)}",
                f"    dfllRefChannel: {channels.get('GCLK_ID_DFLL48M', -1)}",
                "    pll0RefChannel: "
                f"{channels.get('GCLK_ID_PLL', channels.get('GCLK_ID_PLL_0', -1))}",
                f"    pll1RefChannel: {channels.get('GCLK_ID_PLL_1', -1)}"]
    if model == "PP_Pic32cOsc32kctrl":
        return [f"    xosc32kHz: {xtal.get('XOSC32K', 0)}"]
    if model == "PP_NvmctrlU2802":
        # The arrays it programs: main flash, then data flash
        flash = [m for m in dev["memory"] if m["type"] == "flash"]
        return ['    arrays: "' + ",".join(
            f"{m['name'].lower()}:{_hex(m['base'])}:{_hex(m['size'])}"
            for m in flash) + '"']
    if model == "PP_Gclk" and v8m:
        osc = next((i for i in dev["instances"] if i["name"] == "OSCCTRL"), None)
        src = TZ_GCLK_SOURCES.get(osc["ip_id"]) if osc else None
        return ([f'    sources: "{src}"'] if src else []) + ["    cpuClock: true"]
    if inst["name"] == "MCLK" and v8m:
        return ["    clockSource: true"]
    return []
# --- end group tz ---


def generate(board_id: str, out: Path, cpu_hz: int = DEFAULT_CPU_HZ, *,
             revision: int | None = None, serial: list[int] | None = None,
             clicks: dict[str, str] | None = None,
             elf: Path | None = None) -> Platform:          # group tz: @elf
    """The platform for @board_id in @out. As a particular part:
    @revision (DSU.DID.REVISION) and @serial (its four serial words); with
    the Clicks @clicks (slot -> catalog id) that have a Renode model."""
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
    lines = [f"// Generated by tools/pp_renode/platform.py for {board_id} "
             f"({board['device']}). Regenerated, never edited.",
             "",
             "cpu: CPU.CortexM @ sysbus",
             f'    cpuType: "{CPU_TYPES[arch]}"',
             "    nvic: nvic", "",
             "nvic: IRQControllers.NVIC @ sysbus 0xE000E000",
             f"    systickFrequency: {cpu_hz}",
             "    -> cpu@0", ""]
    if arch in ("CORTEX-M23", "CORTEX-M33"):            # group tz
        lines, v8m_setup = v8m_core(dev, cpu_hz, lines)
        setup += v8m_setup
    for m in dev["memory"]:
        if m["type"] in ("flash", "ram") and not in_nvm_rows(m, dev):  # group tz
            lines += [f"{m['name'].lower()}: Memory.MappedMemory @ sysbus "
                      f"{_hex(m['base'])}",
                      # group tz: Renode maps whole 1 KiB pages (the
                      # PIC32CK's 64-byte CMCC_VALIDRAM)
                      f"    size: {_hex(-(-m['size'] // 0x400) * 0x400)}", ""]
    # Erased flash reads as ones (pp-qemu's arrays); the image loads over it
    flash = [m for m in dev["memory"] if m["type"] == "flash"
             and not in_nvm_rows(m, dev)]                         # group tz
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
    if elf:                                                 # group tz
        words.update(elf_nvm_words(Path(elf), rows))
    fill = int.from_bytes(bytes([rows["fill"]]) * 4, "little")
    pydev = [out / "pydev" / "nvm_rows.py"]
    pydev[0].write_text(NVM_ROWS.format(device=board["device"],
                                        words=repr(dict(sorted(words.items()))),
                                        fill=fill), encoding="utf-8")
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
                if tz_model(i) == "PP_Eic"), "")                    # group tz
    for inst in dev["instances"]:
        ip = dev["ips"].get(inst["ip"])
        name = inst["name"].lower()
        if inst["ip"] in CORE_IPS or ip is None or not ip["views"] or \
                rows["base"] <= inst["base"] < rows["base"] + rows["size"]:
            # Renode's core, no registers known (the PTC), or inside the
            # NVM rows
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
        wire = tz_wire(inst, dev, wire)                             # group tz
        if inst["ip"].startswith("port_u2210") or tz_model(inst) == "PP_Port":  # group tz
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
                              for g in PAD_INPUTS.get(tz_model(i), []))   # group tz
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
        model = tz_model(inst)                                      # group tz
        cs = MODELS / f"{tz_model_file(model)}.cs"                 # group tz
        if model != "PP_RegBlock" and cs not in models:             # group tz
            models.append(cs)                                       # group tz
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
        if model == "PP_Evsys":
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
        if model == "PP_Dmac":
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
        lines += tz_params(model, inst, dev, board, channels)      # group tz
        lines += [*wire, ""]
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

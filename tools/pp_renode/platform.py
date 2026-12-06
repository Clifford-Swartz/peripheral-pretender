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
import struct
import textwrap
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from tools import store
from .native_contract import uses_armv6m

ROOT = store.ROOT
MODELS = Path(__file__).resolve().parent / "models"

CPU_TYPES = {"CORTEX-M0PLUS": "cortex-m0+", "CORTEX-M4": "cortex-m4f"}
# -- group sam7: the Cortex-M7 (SAM E70/V71, PIC32CZ CA) ----------------------
CPU_TYPES.update({"CORTEX-M7": "cortex-m7"})
# -- end group sam7 -----------------------------------------------------------
# Modelled by Renode's CortexM and NVIC
CORE_IPS = {"systemcontrol", "systick", "nvic", "mpu"}
# --- group tz: ARMv8-M (Cortex-M23, Cortex-M33) ---
CPU_TYPES.update({"CORTEX-M23": "cortex-m23", "CORTEX-M33": "cortex-m33"})
# The ARMv8-M descriptors name the System Control Space by block (pp-qemu's
# armv7m provides them all, MCHP_INST_CORE); DWT, FPB, ITM and TPIU are not
# modelled there either
CORE_IPS |= {"scb", "icb", "coredebug", "dib", "fpu", "dwt", "fpb", "itm",
             "tpiu"}
# MPU regions per security state where the descriptor has none (renode/gen:
# the Cortex-M23s' come from it): the PIC32CK's data sheet's 16, the ATDF
# says 8 (pp-qemu's pic32cm_soc.c sets the same). Renode has one count for
# both banks
V8M_MPU_REGIONS = {"PIC32CK": 16}
# The SAM L1x and PIC32CM Lx system controllers (pp-qemu's mchp_lx.c)
TZ_BEHAVIOUR = {"oscctrl_u2119_l1x": "PP_LxOscctrl",
                "oscctrl_u2119_lx": "PP_LxOscctrl",
                "supc_u2117_l1x": "PP_LxSupc",
                "nvmctrl_u2802": "PP_NvmctrlU2802",
                # pp-qemu's TYPE_MCHP_EIC is U2254, 03706 and U2804 alike
                "eic_u2804": "PP_Eic",
                # The PIC32C generation (PIC32CK, PIC32CM SG00/GC00; the
                # PIC32CZ's are PIC32CZ_BEHAVIOUR's): pp-qemu's
                # mchp_pic32c.c, and the models its pic32cm_models[] shares
                "oscctrl_03718": "PP_Pic32cOscctrl",
                "osc32kctrl_03717": "PP_Pic32cOsc32kctrl",
                "mclk_04158": "PP_Pic32cMclk", "supc_03926": "PP_Pic32cSupc",
                "rstc_03926": "PP_Pic32cRstc", "cmcc_03708": "PP_Pic32cCmcc",
                "dsu_04850": "PP_Stored", "pm_03926": "PP_Stored",
                "gclk_03726": "PP_Gclk", "eic_03706": "PP_Eic",
                # The PIC32CM SG00/GC00's IP versions of models pp-qemu
                # shares (pic32cm_models[]: GCLK 03588, DMAC dma_u2223_v2;
                # SERCOM is TYPE_MCHP_SERCOM whatever its IP)
                "gclk_03588": "PP_Gclk", "dmac_dma_u2223_v2": "PP_Dmac",
                "sercom_03715_cm": "PP_Sercom",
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
MODEL_FILES = {m: "PP_Same5x.cs" for m in (
    "PP_Oscctrl5x", "PP_Osc32kctrl5x", "PP_Mclk5x", "PP_Supc5x", "PP_Trng5x",
    "PP_Nvmctrl5x", "PP_SeeWindow5x", "PP_Store", "PP_Pm5x")}
MODEL_FILES.update({"PP_QspiWindow": "PP_Qspi.cs", "PP_N25q": "PP_SerialFlash.cs",
                    "PP_Sst26": "PP_SerialFlash.cs"})
# -- group sam7: the PIC32CZ CA8x/CA9x (pp-qemu's mchp_pic32c.c, GCLK 03726,
# SERCOM 03715 with its lines); on PIC32CZ devices only ----------------------
PIC32CZ_BEHAVIOUR = {"oscctrl_03718": "PP_Pic32cOscctrl",
                     "osc32kctrl_03717": "PP_Pic32cOsc32kctrl",
                     "gclk_03726": "PP_Gclk", "mclk_04158": "PP_Pic32cMclk",
                     "supc_03926": "PP_Pic32cSupc", "rstc_03926": "PP_Pic32cRstc",
                     "pm_03926": "PP_Stored", "dsu_03716": "PP_Stored",
                     "sercom_03715": "PP_Pic32cSercom",
                     "rtc_03608_pic32c": "PP_Pic32cRtc", "tcc_03610": "PP_Pic32cTcc"}
# The C# file of a model not in a file of its own name, and the files a
# model's file needs first
MODEL_FILES.update({m: "PP_Pic32c.cs" for m in PIC32CZ_BEHAVIOUR.values()
                    if m != "PP_Gclk"})
MODEL_FILES.update({m: f"{m}.cs" for m in ("PP_Pic32cSercom", "PP_Pic32cRtc",
                                            "PP_Pic32cTcc")})
MODEL_DEPS = {"PP_Pic32cSercom": ["PP_Sercom.cs"], "PP_Pic32cRtc": ["PP_Rtc.cs"],
              "PP_Pic32cTcc": ["PP_Tcc.cs"]}
# group tz's model files (integration: one map, MODEL_FILES)
MODEL_FILES.update({m: f"{f}.cs" for m, f in TZ_MODEL_FILES.items()})
# -- end group sam7 -----------------------------------------------------------
# samdc: the SAM D2x/D1x/DA1/R21/HA1 system controllers (pp-qemu's
# mchp_sysctrl_u2100.c)
BEHAVIOUR.update({"sysctrl_u2100": "PP_Sysctrl", "gclk_u2102": "PP_GclkU2102",
                  "pm_u2206": "PP_PmU2206", "tc_u2212": "PP_TcU2212",
                  "rtc_u2202": "PP_RtcU2202", "eic_u2217": "PP_EicU2217",
                  "evsys_u2208": "PP_EvsysU2208", "wdt_u2203": "PP_WdtU2203",
                  "adc_u2204": "PP_AdcU2204", "dac_u2214_v1": "PP_DacV1",
                  "ac_u2205": "PP_AcU2205", "nvmctrl_u2207": "PP_Nvmctrl",
                  # SERCOM 1.x (SAM D20): pp-qemu's mchp_sercom.c on that
                  # layout; the model works by register name
                  "sercom_u2201_v1": "PP_Sercom",
                  # The DSU's CRC32 (pp-qemu's TYPE_MCHP_DSU), MC00 included
                  "dsu_u2209": "PP_Dsu", "pac_u2211": "PP_PacU2211"})
# samdc: end
# -- renode/pic32cm: sibling IP versions on the same models (pp-qemu does the
# same with variant flags: mchp_sercom_v1.c is mchp_sercom.c recompiled)
BEHAVIOUR.update({"sercom_u2201_v1": "PP_Sercom"})
# The oscillator controllers (pp-qemu's mchp_clock.c and mchp_l2x.c), the
# SAM L2x SUPC (mchp_l2x.c)
BEHAVIOUR.update({"oscctrl_u2119": "PP_Oscctrl", "oscctrl_u2119_l2x": "PP_Oscctrl",
                  "supc_u2117_l2x": "PP_Supc"})
# The same models as pp-qemu's for the SAM L2x and JH01 IP versions: RTC
# 03608 is mchp_rtc.c's, NVMCTRL U2207 mchp_sysctrl.c's
BEHAVIOUR.update({"rtc_03608": "PP_Rtc", "nvmctrl_u2207": "PP_Nvmctrl"})
# The DSU's CRC32 (pp-qemu's mchp_sysctrl.c)
BEHAVIOUR.update({"dsu_u2209": "PP_Dsu"})
# MCLK (SysTick at the CPU clock) and OSC32KCTRL (pp-qemu's mchp_clock.c)
BEHAVIOUR.update({"mclk_u2234": "PP_Mclk", "osc32kctrl_u2246": "PP_Osc32kctrl"})
# GENCTRL.SRC per clock family, by OSCCTRL IP and version (pp-qemu's
# mchp_gclk_src_*[] and pic32cm_gclk_family()); others: PP_Gclk's default,
# the PIC32CM JH/MC numbering (DS60001632H Table 14-4)
GCLK_SOURCES = {
    # SAM L21, R34 (ATDF GCLK_GENCTRL__SRC)
    ("U2119_l2x", ""): "xosc,gclk-in,gen1,osculp32k,osc32k,xosc32k,osc16m,dfll48m,fdpll96m",
    # SAM L22 (OSCCTRL 3.0.0), which has no OSC32K
    ("U2119_l2x", "3.0.0"): "xosc,gclk-in,gen1,osculp32k,xosc32k,osc16m,dfll48m,fdpll96m",
    # SAM L1x (DS60001513J table 18-4), PIC32CM Lx (DS60001615L table 17-4)
    ("U2119_l1x", ""): "xosc,gclk-in,gen1,osculp32k,xosc32k,osc16m,dfllulp,fdpll96m",
    ("U2119_lx", ""): "xosc,gclk-in,gen1,osculp32k,xosc32k,osc16m,dfllulp,dfll48m,fdpll96m",
    # SAM D5x/E5x (DS60001507 14.8.3)
    ("U2401", ""): "xosc0,xosc1,gclk-in,gen1,osculp32k,xosc32k,dfll48m,dpll0,dpll1",
    # PIC32CK and PIC32CM SG00/GC00 (DS60001795 Table 20-8)
    ("03718", ""): "xosc,gclk-in,gen1,osculp32k,xosc32k,dfll48m,"
                   "pll0-0,pll0-1,pll0-2,pll0-3,pll0-4,pll0-5",
}
# PIC32CZ (its OSCCTRL is the PIC32CK's 03718; DFP GCLK_GENCTRL_SRC_*_Val)
GCLK_SOURCES_PIC32CZ = ("xosc,gclk-in,gen1,osculp32k,xosc32k,dfll48m,"
                        "pll0-0,pll0-1,pll0-2,pll0-3,pll1-0,pll1-1,pll1-2,pll1-3")


def gclk_params(dev: dict) -> list[str]:
    """PP_Gclk's lines: the GENCTRL.SRC numbering of the chip's clock family,
    the SAM D5x/E5x and SAM L2x sleeps past standby (pp-qemu's
    pic32cm_gclk_family(), pic32cm_is_same5x(), pic32cm_is_l2x())."""
    osc = next((i for i in dev["instances"] if i["name"] == "OSCCTRL"), None)
    if osc is None:
        return []
    key = (osc["ip_id"], osc.get("ip_version", ""))
    src = GCLK_SOURCES.get(key) or GCLK_SOURCES.get((key[0], ""))
    if dev["device"]["name"].upper().startswith("PIC32CZ"):
        src = GCLK_SOURCES_PIC32CZ
    lines = [f'    sources: "{src}"'] if src else []
    if key[0] == "U2401":
        lines += ['    family: "same5x"']
    if key[0] == "U2119_l2x":
        lines += ["    deepSleep: true"]
    return lines


def pic32cm_params(model: str, inst: dict, dev: dict, board: dict,
                   channels: dict) -> list[str]:
    """The platform lines of the models renode/pic32cm added: OSCCTRL's
    crystals and reference channels, OSC32KCTRL's crystal."""
    xtal = board.get("crystals", {})
    if model == "PP_Oscctrl":
        return [f"    xoscHz: {xtal.get('XOSC', 0)}",
                f"    xosc32kHz: {xtal.get('XOSC32K', 0)}",
                f"    dpllRefChannel: {channels.get('GCLK_ID_FDPLL', -1)}",
                f"    dfllRefChannel: {channels.get('GCLK_ID_DFLL48', -1)}"]
    if model == "PP_Osc32kctrl":
        return [f"    xosc32kHz: {xtal.get('XOSC32K', 0)}"]
    return []
# -- end renode/pic32cm


# Models that take pad levels as inputs (pp-qemu's "pad-<group>-in"): the
# PORT feeds these signal groups to them
PAD_INPUTS = {"PP_Pdec": ["QDI"], "PP_Ccl": ["IN"]}
# Registers narrowed to a TCC instance's counter width (its SIZE), as
# pp-qemu's mchp_regblock_default_regs() does
COUNTERS = {"COUNT", "PER", "PERBUF", "CC", "CCBUF"}

# [bz] The PIC32-style parts (WBZ45x / PIC32CX-BZ2, WBZ35x / BZ3, PIC32WM-BZ6,
# those with a CRU): SAM peripherals behind PIC32 clocks, resets and pads
# (models/PP_Bz.cs; pp-qemu's hw/misc/mchp_bz.c and pic32cx_bz_*() in
# hw/arm/pic32cm_soc.c). Their models by module, before BEHAVIOUR; every
# register of these has its hooks on (pp-qemu's bz_sfr_realize())
BZ_MODELS = {"BLE": "PP_BzRadio", "BTZBSYS": "PP_BzRadio", "CFG": "PP_BzCfg",
             "CMCC": "PP_BzSfr", "CRU": "PP_BzCru", "DMT": "PP_BzDmt",
             "GPIO": "PP_BzGpio", "PCHE": "PP_BzSfr", "PPS": "PP_BzPps",
             "RCON": "PP_BzRcon", "WDT": "PP_BzWdt",
             # pp-qemu's DSU (TYPE_MCHP_DSU) with keep-did: the platform
             # leaves the table's DID whole on these parts
             "DSU": "PP_Dsu",
             "AC": "PP_RegBlock"}      # pp-qemu: no pad wiring here yet
BZ_HOOKS = ["HOOK_PRE_READ", "HOOK_POST_WRITE"]
# The pads: a PORT (PP_Port) the GPIO blocks drive, at an address nothing
# on these chips uses (pp-qemu maps it nowhere)
BZ_PORT_BASE = 0x5F000000
BZ_NVR_BASE, BZ_NVR_SIZE = 0x40000, 0x8000      # BZ2: aliased at 0
BZ3_NVR_BASE, BZ3_IMAGE = 0x800000, 0x200
BZ_FRC_HZ = 8_000_000                           # SYS_CLK out of reset
# BZ3/BZ6 secure boot ROM: not available; FUNC_PCHE_SETUP (the pointer at
# 0xF2D0) as pp-qemu stands in for it: ldr r1, =CHECON; str r0, [r1]; bx lr
BZ3_ROM_SIZE, BZ3_ROM_VECTOR, BZ3_PCHE_SETUP = 0x10000, 0xF2D0, 0xF2E0
BZ3_CHECON = 0x44012400
# Pins with an analog function start analog (pic32cx_bz_analog_signal())
BZ_ANALOG = {"AIN", "ANN", "ANA", "ANB", "CVD"}
# No SAM NVM rows (user row, serial number) on these
BZ_NO_ROWS = {"base": -1, "size": 0, "words": [], "serial_addrs": [],
              "serial_default": [], "fill": 0xFF}


def is_bz(dev: dict) -> bool:
    return any(i["name"] == "CRU" for i in dev["instances"])


def bz_memory(dev: dict) -> tuple[list[str], list[str]]:
    """The memories of a BZ part and the monitor commands that fill them, as
    pp-qemu's pic32cx_bz_init_memory(): program flash; the NVR block (boot
    flash, configuration, OTP), aliased at 0 on BZ2, at 0x800000 on BZ3 and
    BZ6, which start in a secure boot ROM at 0 (the stand-in above); SRAM
    and the backup RAM."""
    segs = {m["name"]: m for m in dev["memory"]}
    bz3 = "ROM_SECURE_BOOT_ROM" in segs
    flash = segs.get("FLASH") or segs["FCR_PFM"]
    lines = [f"flash: Memory.MappedMemory @ sysbus {_hex(flash['base'])}",
             f"    size: {_hex(flash['size'])}", ""]
    setup = [f"sysbus.flash SetRange 0 {_hex(flash['size'])} 0xFF"]
    if bz3:
        end = max(m["base"] + m["size"] for m in dev["memory"]
                  if m["name"].startswith("FCR_") and m["name"] != "FCR_PFM")
        nvr = end - BZ3_NVR_BASE
        lines += [f"nvr: Memory.MappedMemory @ sysbus {_hex(BZ3_NVR_BASE)}",
                  f"    size: {_hex(nvr)}", "",
                  "boot_rom: Memory.MappedMemory @ sysbus 0x0",
                  f"    size: {_hex(BZ3_ROM_SIZE)}", ""]
        code = [0x4901, 0x6008, 0x4770, 0xBF00, BZ3_CHECON & 0xFFFF, BZ3_CHECON >> 16]
        setup += [f"sysbus.nvr SetRange 0 {_hex(nvr)} 0xFF",
                  f"sysbus.boot_rom SetRange 0 {_hex(BZ3_ROM_SIZE)} 0xFF",
                  f"sysbus WriteDoubleWord {_hex(BZ3_ROM_VECTOR)} "
                  f"{_hex(BZ3_PCHE_SETUP | 1)}"]
        setup += [f"sysbus WriteWord {_hex(BZ3_PCHE_SETUP + 2 * i)} {_hex(h)}"
                  for i, h in enumerate(code)]
        # The image's vectors, where the ROM would jump: now and after every
        # reset (pp-qemu's init-nsvtor; VectorTableOffset alone goes back to 0)
        vtor = _hex(flash['base'] + BZ3_IMAGE)
        setup += [f"cpu InitVectorTableOffset {vtor}", f"cpu VectorTableOffset {vtor}"]
    else:
        lines += ["nvr: Memory.MappedMemory @ { sysbus 0x0; "
                  f"sysbus {_hex(BZ_NVR_BASE)} }}",
                  f"    size: {_hex(BZ_NVR_SIZE)}", ""]
        setup += [f"sysbus.nvr SetRange 0 {_hex(BZ_NVR_SIZE)} 0xFF"]
    rams = [m for m in dev["memory"] if m["type"] == "ram"]
    for m in rams:
        if any(o is not m and o["base"] <= m["base"] and
               m["base"] + m["size"] <= o["base"] + o["size"] and
               (o["size"] > m["size"] or rams.index(o) < rams.index(m))
               for o in rams):
            continue                    # a part of another (HSRAM_ETB)
        lines += [f"{m['name'].lower()}: Memory.MappedMemory @ sysbus "
                  f"{_hex(m['base'])}", f"    size: {_hex(m['size'])}", ""]
    return lines, setup


def bz_registration(inst: dict, dev: dict) -> str:
    """Where an instance sits: RCON fills a hole of the CRU's slot (pp-qemu
    maps it over that hole), so the CRU takes the slot around it."""
    base = inst["base"]
    rcon = next((i for i in dev["instances"] if i["name"] == "RCON"), None)
    if rcon is None or inst["name"] not in ("CRU", "RCON"):
        return f"sysbus {_hex(base)}"
    hole = dev["ips"][rcon["ip"]]["views"][0]["registers"][0]["offset"]
    end = rcon["slot_size"]

    def rng(start: int, stop: int) -> str:
        return (f"sysbus new Bus.BusRangeRegistration {{ address: "
                f"{_hex(base + start)}; size: {_hex(stop - start)}; "
                f"offset: {_hex(start)} }}")
    if inst["name"] == "RCON":
        return rng(hole, end)
    return f"{{ {rng(0, hole)}; {rng(end, inst['slot_size'])} }}"


def bz_params(inst: dict, dev: dict, board: dict) -> list[str]:
    """The constructor parameters of a BZ model, as pp-qemu's
    pic32cx_bz_init() and pic32cx_bz_connect() link them."""
    module = inst["module"]
    fuses = next((i["base"] for i in dev["instances"] if i["name"] == "FUSES"), 0)
    gpios = sorted(i["name"] for i in dev["instances"] if i["module"] == "GPIO")
    if module in ("CFG", "WDT", "DMT"):
        return [f"    fuses: {_hex(fuses)}"]
    if module == "CRU":
        xtal = board.get("crystals", {})
        return [f"    xoscHz: {xtal.get('XOSC', 0)}",
                f"    xosc32kHz: {xtal.get('XOSC32K', 0)}"]
    if module == "GPIO":
        g = ord(inst["name"][-1]) - ord("A")
        analog = 0
        for s in dev["signals"]:
            if s["instance"] in ("ADCHS", "AC") and s["group"] in BZ_ANALOG and \
                    s.get("pin", -1) >= 0 and s["pin"] // 32 == g:
                analog |= 1 << (s["pin"] % 32)
        return [f"    group: {g}", f"    analog: {_hex(analog)}"]
    if module == "PPS":
        family = "bz6" if inst["ip_id"] == "pps_bz6" else \
            "bz3" if inst["ip_id"].startswith("pps_pb") else "bz2"
        eic = next((i["name"].lower() for i in dev["instances"]
                    if i["module"] == "EIC"), None)
        lines = [f'    family: "{family}"', f"    groups: {len(gpios)}"]
        if eic:
            lines += [f"    [0-3] -> {eic}@[0-3]", f"    16 -> {eic}@16"]
        return lines
    return []
# [bz] end


# Clicks with a model on Renode (models/), by catalog id, as pp-qemu's
# mikrobus_clicks[] (hw/misc/mikrobus.c) has them
# (tests/renode/test_renode_clicks.py holds the two tables together):
#   "model"   the C# class; None where the Click is resistors only
#   "bus"     "i2c": at the catalog's address on the socket's I2C host, and
#             at each of its other fixed addresses ("also": a PP_I2CAlias
#             there passes the transfer on);
#             "spi": on the socket's SPI host, with a chip select number of
#             its own;
#             "uart": a module on the socket's UART, with no address (a
#             PP_UartDevice; one to a UART);
#             "gpio": on no bus: on the system bus with no address
#   "pins"    the constructor parameters that are socket pins ("alertPin":
#             the INT pad). Pins past the mikroBUS ones ("ch0", "vout": the
#             Click's terminals) are given only where a circuit wires them
#             to pads
#   "pulls"   the resistors on the Click that pull a socket pin up (1) or
#             down (0) while nothing drives it. Not for a pin the model
#             drives: a pad has one driver from off the chip, so there the
#             model drives the resistor's level while it lets go (an open
#             drain's "pullUp", a switch's "pull" or "releasedLevel")
#   "params"  other constructor parameters
#   "pads"    True: the model derives from PP_PadDevice and is bound to its
#             pads once the platform is loaded
#   "setup"   monitor commands the Click needs once the platform is loaded
# The entries cite the Click's schematic for each resistor, as QEMU's do.
_ROTARY = {"model": "PP_ClickRotary", "bus": "spi", "pads": True,
           "pins": {"latchPin": "cs", "mrPin": "rst", "encAPin": "pwm",
                    "encBPin": "an", "swPin": "int"},
           # R18 4.7k on RST, R19 4.7k on CS; R24/R25 pull the encoder's
           # outputs down, which the model drives itself
           "pulls": {"rst": 1, "cs": 0},
           "params": {"length": "2"}}
_BUTTON = {"model": "PP_ClickButton", "bus": "gpio", "pads": True,
           "pins": {"outPin": "int"},
           # R2/R3 10k pull INT down
           "params": {"releasedLevel": "0"}}
# A MAX7219 and its 8x8 matrix, LOAD on CS, no pull resistors
_MATRIX = {"model": "PP_Max7219", "bus": "spi", "pads": True,
           "pins": {"loadPin": "cs"}, "params": {"length": "1"}}
CLICK_MODELS = {
    # -- I2C ------------------------------------------------------------------
    # MCP9808 at 0x18, ALERT (open drain) on INT
    "thermo8": {"model": "PP_Mcp9808", "bus": "i2c", "pins": {"alertPin": "int"},
                "params": {"pullUp": "true"}},
    # ADXL345 at 0x53, INT1 on INT; R6 100k on CS, R8 10k on RST
    "accel": {"model": "PP_Adxl345", "bus": "i2c", "pads": True,
              "pins": {"int1Pin": "int"}, "pulls": {"cs": 1, "rst": 1}},
    # MCP79411: the RTCC at 0x6F, its EEPROM at 0x57; MFP on INT, R2 10k
    "rtc6": {"model": "PP_Mcp7941x", "bus": "i2c", "pads": True,
             "also": [0x57], "pins": {"mfpPin": "int"},
             "params": {"pullUp": "true"}},
    # PCA9685 at 0x40 and LTC2497 at 0x14; OE# on CS, R18 4.7k. The PCA9685
    # also answers LED All Call (0x70, on at reset), its sub-addresses at
    # their reset values (0x71, 0x72, 0x74, off at reset) and the general
    # call's software reset; addresses firmware programs into ALLCALLADR or
    # SUBADR1-3 are not registered
    "servo": {"model": "PP_ClickServo", "bus": "i2c", "pads": True,
              "also": [0x14, 0x70, 0x71, 0x72, 0x74, 0x00],
              "pins": {"oePin": "cs"}, "pulls": {"cs": 1}},
    # AT24CM02 at 0x50-0x53 (A17:A16 in the address), WP tied low
    "eeprom3": {"model": "PP_At24cm02", "bus": "i2c", "pads": True,
                "also": [0x51, 0x52, 0x53], "pins": {}},
    # ISL29125 at 0x44, INT (open drain) on INT, R4 4.7k
    "color2": {"model": "PP_Isl29125", "bus": "i2c", "pads": True,
               "pins": {"intPin": "int"}, "params": {"pullUp": "true"}},
    # BME280 at 0x76; R5 10k on RST
    "weather": {"model": "PP_Bme280", "bus": "i2c", "pads": True,
                "pins": {}, "pulls": {"rst": 1}},
    # EMC2301 at 0x2F with a 4-wire fan, ALERT# on INT, R3 10k
    "fan": {"model": "PP_Emc2301", "bus": "i2c", "pads": True,
            "pins": {"alertPin": "int"}, "params": {"pullUp": "true"}},
    # MCP23017 at 0x20, INTA on INT, RESET# on RST
    "expand2": {"model": "PP_Mcp23017", "bus": "i2c", "pads": True,
                "pins": {"intaPin": "int", "resetPin": "rst"}},
    # OPT3001 at 0x44, INT (open drain) on INT, R3 4.7k
    "ambient2": {"model": "PP_Opt3001", "bus": "i2c", "pads": True,
                 "pins": {"intPin": "int"}, "params": {"pullUp": "true"}},
    # MCP9600 at 0x60, ALERT1-4 on INT, PWM, RST and AN
    "thermok": {"model": "PP_Mcp9600", "bus": "i2c", "pads": True,
                "pins": {"alert1Pin": "int", "alert2Pin": "pwm",
                         "alert3Pin": "rst", "alert4Pin": "an"}},
    # SSD1306 with the 96x39 MI9639BO on I2C at 0x3C/0x3D (SA0 on D/C), in
    # blue; RES# on RST, no pull resistors
    "oledb": {"model": "PP_Ssd1306I2c", "bus": "i2c", "pads": True,
              "also": [0x3D], "pins": {"dcPin": "pwm", "resetPin": "rst"},
              "params": {"color": "0x2CBF"}},
    # -- SPI ------------------------------------------------------------------
    # The same SSD1306 and panel on SPI, in white: D/C on PWM, RES# on RST
    "oledw": {"model": "PP_Ssd1306", "bus": "spi", "pads": True,
              "pins": {"csPin": "cs", "dcPin": "pwm", "resetPin": "rst"}},
    # SSD1351: D/C on PWM, RES# on RST, the 15 V supply's EN on INT; R7 100k
    # on CS, R8 10k on RST, R9 10k on INT
    "oledc": {"model": "PP_Ssd1351", "bus": "spi", "pads": True,
              "pins": {"csPin": "cs", "dcPin": "pwm", "resetPin": "rst",
                       "vccPin": "int"},
              "pulls": {"cs": 1, "rst": 1, "int": 0}},
    "rotaryg": _ROTARY, "rotaryr": _ROTARY, "rotaryb": _ROTARY, "rotaryy": _ROTARY,
    # Two digits on two 74HC595; R19 4.7k on RST, R22/R23 4.7k on PWM
    "7seg": {"model": "PP_Hc595", "bus": "spi", "pads": True,
             "pins": {"latchPin": "cs", "mrPin": "rst"},
             "pulls": {"rst": 1, "pwm": 1}, "params": {"length": "2"}},
    # 32 LEDs on four 74HC595, no pull resistors
    "ledringr": {"model": "PP_Hc595", "bus": "spi", "pads": True,
                 "pins": {"latchPin": "cs", "mrPin": "rst"},
                 "params": {"length": "4"}},
    "8x8g": _MATRIX, "8x8r": _MATRIX, "8x8y": _MATRIX, "8x8b": _MATRIX,
    # MCP3204 with the joystick on CH0/CH1, its switch on INT (R3 10k up,
    # the model's "pull"); R2 100k on CS
    "thumbstick": {"model": "PP_ClickThumbstick", "bus": "spi", "pads": True,
                   "pins": {"csPin": "cs", "buttonPin": "int"},
                   "pulls": {"cs": 1}, "params": {"pull": "1"}},
    # MCP3204, CH0-CH3 on its terminals; R7 100k on CS
    "adc": {"model": "PP_Mcp3204", "bus": "spi", "pads": True,
            "pins": {"csPin": "cs", "in0Pin": "ch0", "in1Pin": "ch1",
                     "in2Pin": "ch2", "in3Pin": "ch3"},
            "pulls": {"cs": 1}},
    # MCP4921, LDAC tied low, VOUT on its terminals; R4 100k on CS
    "dac": {"model": "PP_Mcp4921", "bus": "spi", "pads": True,
            "pins": {"csPin": "cs", "voutPin": "vout"},
            "pulls": {"cs": 1}},
    # MCP23S17 (CS, RESET# on RST, INTB on INT) with the LCD on its port B,
    # MCP4161 contrast (CS2 on AN), backlight on PWM; R4 10k on CS, R5 10k
    # on AN, R1 1k on PWM
    "lcdmini": {"model": "PP_ClickLcdmini", "bus": "spi", "pads": True,
                "pins": {"csPin": "cs", "cs2Pin": "an", "resetPin": "rst",
                         "backlightPin": "pwm", "intPin": "int"},
                "pulls": {"cs": 1, "an": 1, "pwm": 1}},
    # -- on no bus ------------------------------------------------------------
    "buttong": _BUTTON, "buttonr": _BUTTON, "buttony": _BUTTON,
    # The piezo's transistor on PWM, R1 10k pulling it down
    "buzz": {"model": "PP_ClickBuzzer", "bus": "gpio", "pads": True,
             "pins": {"inPin": "pwm"}, "pulls": {"pwm": 0}},
    # The wiper, buffered onto AN: an analog level on the pad, 0-2.048 V
    "pot": {"model": "PP_ClickPot", "bus": "gpio", "pads": True,
            "pins": {"anPin": "an"}},
    # DRV8833: PWM, SELECT1 on RST, SELECT2 on CS, nSLEEP on AN (R3 47k
    # up), nFAULT on INT (R4 2k2 up, the model's "pull")
    "dcmotor": {"model": "PP_ClickDcmotor", "bus": "gpio", "pads": True,
                "pins": {"pwmPin": "pwm", "sel1Pin": "rst", "sel2Pin": "cs",
                         "nsleepPin": "an", "nfaultPin": "int"},
                "pulls": {"an": 1}, "params": {"pull": "1"}},
    # No device: the relay drivers' base resistors pull PWM and CS down
    "relay": {"model": None, "bus": "gpio", "pulls": {"pwm": 0, "cs": 0}},
    # -- UART -----------------------------------------------------------------
    # Quectel L86 on the UART, RESET on RST (the module's own pull-up);
    # FORCE_ON on CS is not modelled, only its R4 10k. The date and time of
    # a fix are the machine's clock: the host's UTC, as pp-qemu's -rtc
    "gnss": {"model": "PP_QuectelL86", "bus": "uart", "pads": True,
             "pins": {"resetPin": "rst"}, "pulls": {"cs": 1, "rst": 1},
             "setup": ["machine RealTimeClockMode HostTimeUTC"]},
    # RN4871 on the UART, RST_N on RST; R1 10k on RST
    "rn4871": {"model": "PP_Rn4871", "bus": "uart", "pads": True,
               "pins": {"resetPin": "rst"}, "pulls": {"rst": 1}},
    # RN2903 on the UART, RESET on RST; R3 10k on RST, UART_CTS (INT) low
    "lr2": {"model": "PP_Rn2903", "bus": "uart", "pads": True,
            "pins": {"resetPin": "rst"}, "pulls": {"rst": 1, "int": 0}},
}
# The file a Click's model class is in, where it is not its own
CLICK_FILES = {"PP_Hc595": "PP_ClickRotary", "PP_Rn4871": "PP_Rnbd451",
               "PP_ClickThumbstick": "PP_Mcp3204",
               "PP_Ssd1306I2c": "PP_Ssd1306"}
# The files a Click's model file needs before it, beyond those its entry
# says (PP_PadDevice for "pads", PP_UartDevice on a UART, PP_I2CAlias for
# "also"): PP_Ssd1306.cs holds the I2C front end too, and the MCP23017 and
# the LCD mini's MCP23S17 are one core
CLICK_DEPS = {"PP_Ssd1306": ["PP_I2CAlias"],
              "PP_Mcp23017": ["PP_Mcp23x17"],
              "PP_ClickLcdmini": ["PP_Mcp23x17"]}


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
    # The tlib cores: monitor commands that load an image (image, folder)
    # when Renode's LoadELF cannot take it as it is (PIC16, PIC24: program
    # words at byte addresses; MIPS: virtual addresses); Platform.load()
    loader: Callable[[Path, Path], list[str]] | None = None
    # renode/pic16: the device sets the CPU's rate itself (PIC16: Fosc/4
    # from the firmware's configuration words); a session leaves it
    own_rate: bool = False
    # renode/pic16: the port has the event recorder, pad statistics and
    # probes (Record/Levels/TakeRecords, Stats, Probe; the console's
    # TakeSent): serial frames on probed pads (tools/pp_renode/probe.py)
    recorder: bool = False
    # renode/mips: the PORT records probed pads (Probe, Edges) and the
    # serial models draw their frames on them (pad_waveforms())
    probes: bool = False
    nvm_timing: dict | None = None

    def load(self, elf: Path) -> list[str]:
        """Monitor commands that put @elf on the bus, after setup."""
        from .run import _monitor_path
        if self.loader is not None:
            return self.loader(Path(elf), self.repl.parent)
        return [f"sysbus LoadELF @{_monitor_path(Path(elf))}"]


def _hex(v: int) -> str:
    return f"0x{v:X}"


def tlib_core(device: str) -> str | None:
    """The core of ours in tlib that runs @device, with its platform
    generator in this package ("avr", "pic16", "pic18", "pic24" or "mips":
    playbooks/renode-cores.md, section 10); None for any other device. The
    AVR8X, PIC18, PIC24 and MIPS parts are listed (the kits each port
    checked); a PIC16 is any enhanced mid-range part (pic16.is_pic16())."""
    from .avr import AVR_DEVICES
    from .mips import MIPS_DEVICES
    from .pic18 import PIC18_DEVICES
    from .pic24 import PIC24_DEVICES
    d = (device or "").lower()
    for core, devices in (("avr", AVR_DEVICES), ("pic18", PIC18_DEVICES),
                          ("pic24", PIC24_DEVICES), ("mips", MIPS_DEVICES)):
        if d in devices:
            return core
    return "pic16" if d and _is_pic16_device(d) else None


def _is_pic16_device(device: str) -> bool:
    """renode/pic16: an enhanced mid-range PIC16 (tlib's PIC16 core)"""
    from .pic16 import is_pic16
    path = store.path(f"devices/{device}.json")
    if not path.is_file():
        return False
    dev = json.loads(path.read_text(encoding="utf-8"))
    # the 8-bit PICs' descriptors: a PIC18's "device" is its name alone
    return isinstance(dev.get("device"), dict) and is_pic16(dev)


def has_cpu(arch: str | None, device: str) -> bool:
    """Whether Renode has a CPU (and the models) for @device of @arch: the
    Cortex-M cores Renode brings (CPU_TYPES), and the parts our tlib cores
    and their generators cover (tlib_core())."""
    return arch in CPU_TYPES or tlib_core(device) is not None


# The tlib cores whose platforms have the event recorder and probes
# (Platform.recorder); a core opts in here and in its generate()
RECORDER_CORES = {"pic16"}


def has_recorder(device: str) -> bool:
    """Whether @device's platform has the event recorder and probes
    (Platform.recorder), without generating it (renode/pic16)"""
    return bool(device) and tlib_core(device) in RECORDER_CORES


def pad_waveforms(board_id: str) -> bool:
    """renode/mips: whether @board_id's platform draws its serial lines'
    frames on probed pads (the PIC32MX UARTs through PPS: Platform.probes).
    The PIC16's recorder is the other way to it (has_recorder())."""
    from .mips import pad_waveforms as mips_waveforms
    board = json.loads((store.board(board_id) / "board.json")
                       .read_text(encoding="utf-8"))
    if tlib_core(board.get("device", "")) != "mips":
        return False
    dev = json.loads(store.path(f"devices/{board['device']}.json")
                     .read_text(encoding="utf-8"))
    return mips_waveforms(dev)


def prio_mask(dev: dict) -> int:
    """renode/gen: the NVIC priority byte's implemented bits, its top
    core.nvic_prio_bits (ATDF __NVIC_PRIO_BITS) as on pp-qemu's NVIC."""
    bits = dev["core"].get("nvic_prio_bits", 8)
    return (0xFF << (8 - bits)) & 0xFF


def console_sercom(board: dict) -> str | None:
    """The SERCOM the board's virtual COM port is on ("SERCOM0 (PA06/...")."""
    vcom = board.get("vcom", "")
    m = re.match(r"((?:SERCOM|E?USART|UART)\d+)\b", vcom)  # sam7: (US)ART; PIC18: EUSART
    if not m and vcom.startswith("EUSART"):  # renode/pic16: the kit's EUSART
        from .pic16 import console
        return console(board)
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
        elif p == "DMAC_ID_EMPTY" and mod == "DAC" and ip.startswith("U2214"):
            addr, mask = i["base"] + 0x06, 0x02     # samdc: and U2214_v1
        elif p == "DMAC_ID_RESRDY" and mod == "ADC" and ip == "U2204":
            addr, mask = i["base"] + 0x18, 0x01     # samdc: the SAM D21's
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


# Ready bits. The data sheets give every ...RDY bit its reset value (an
# oscillator is not ready until it is enabled, no data has arrived), and
# pp-qemu's generic register block shows the stored value; its models that
# compute a status (OSCCTRL, SUPC, SYSCTRL...) mark the register DYNAMIC. So
# on Renode a model computes its own ready bits, and a register file shows
# what is stored. One stopgap remains, on every device: where pp-qemu has a
# model that computes a status and Renode has none (the instance is a plain
# PP_RegBlock), a read-only DYNAMIC register's ...RDY bits read 1 (an
# oscillator or regulator ready at once). Not for a PLL's DPLLSTATUS (locked
# only once enabled with a reference), never for a stored register (USB
# EPSTATUS, the PCC's ISR/IMR), and not for data that has arrived (RXRDY,
# DRDY, DATRDY): nothing arrives without a model. (Until the 2026-11-10
# cleanup only renode/pic32cm's devices had this rule; the others read
# every read-only ...RDY bit as 1, models or not.)
NOT_READY_AT_ONCE = {"RXRDY", "DRDY", "DATRDY"}


def ready_stopgap(r: dict) -> int:
    """The bits of register @r (an instance without a Renode model) that
    read 1 in place of pp-qemu's model, which computes them."""
    if not (r["access"] == "R" or "READ_ONLY" in r["flags"]) or \
            "DYNAMIC" not in r["flags"] or "DPLLSTATUS" in r["name"]:
        return 0
    return sum(f["mask"] for f in r.get("fields", [])
               if f["name"].endswith("RDY") and f["name"] not in NOT_READY_AT_ONCE)


def source_notice(dev: dict) -> list[str]:
    """The device pack's copyright and licence notice for data generated
    from devices/<device>.json (generator/mchpgen/notice.py), as lines to
    put in a comment."""
    src = dev.get("source", {})
    if not isinstance(src, dict):
        return []
    notice = src.get("notice")
    if not isinstance(notice, dict):
        return []
    file = src.get("atdf") or src.get("edc") or src.get("file", "")
    dfp = src.get("dfp") or src.get("pack", "")
    version = src.get("dfp_version") or src.get("version", "")
    if notice["licence"] == "NOASSERTION":
        terms = (f"{notice['copyright'] + '; ' if notice['copyright'] else ''}"
                 "no licence statement found in the file or its pack")
        text = (f"Data derived from {file} ({dfp} {version}), Microchip "
                f"Technology Inc.: {terms}.")
    else:
        who = notice["copyright"] or "Microchip Technology Inc."
        text = (f"Data derived from {file} ({dfp} {version}): {who} "
                f"Licensed under {notice['licence']} ({notice['basis']}).")
    return textwrap.wrap(text, 76, break_on_hyphens=False)


def regblock_table(inst: dict, ip: dict, nvm_word, revision: int | None = None,
                   hooks: list[str] | None = None,
                   stopgap: bool = False,
                   notice: list[str] = (), dsu_access_c0: bool = False) -> str:
    """The PP_RegBlock table of instance @inst (see PP_RegBlock.cs); its
    default view first. @nvm_word(addr): a word of the NVM rows; @hooks:
    flags every register gets ([bz] BZ_HOOKS). @stopgap: the instance has
    no model of its behaviour here, so ready_stopgap() applies."""
    narrow = None
    if inst["module"] == "TCC" and int(inst["params"].get("SIZE", 32)) < 32:
        narrow = (1 << int(inst["params"]["SIZE"])) - 1
    default = _view(ip)
    out = [f"# Generated by tools/pp_renode/platform.py: {inst['name']} "
           f"({inst['ip']}). Regenerated, never edited.",
           *(f"# {line}" for line in notice),
           f"name {inst['name'].lower()}", f"size {ip['size']}"]
    masks = line_masks(inst)                                # renode/gen
    if masks:
        out.append("lines " + " ".join(_hex(m) for m in masks))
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
            if dsu_access_c0 and inst['name'] == 'DSU' and r['name'] == 'STATUSB':
                # DS60001632H13.12.3: HPE is set until SWCLK is repurposed.
                reset |= next(f['mask'] for f in r['fields'] if f['name'] == 'HPE')
            ready = ready_stopgap(r) if stopgap else 0
            alias = index.get(r["alias_of"], -1) if r["alias_of"] else -1
            flags = sum(FLAGS.get(f, 0) for f in r["flags"])
            for h in hooks or []:
                flags |= FLAGS[h]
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
{notice}if request.IsInit:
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


def socket_pads(board: dict, header: dict) -> dict[str, str]:
    """The pad each mikroBUS pin of @header's socket is on ("an": "PB08"),
    through an adapter's pin map where the socket is on one (the web
    workspace's socket_ends(): adapters.json, the board's header holes)."""
    from tools.pp_web import bench as web_bench, project as web_project
    adapters = json.loads((Path(web_bench.__file__).parent / "adapters.json")
                          .read_text(encoding="utf-8"))
    holes = web_bench.header_holes(board)
    pads = {}
    for role, end in web_project.socket_ends(board, header, adapters, holes).items():
        net = holes.get(end, {}).get("net") if (end or "").startswith("hole:") else end
        if net and net.startswith("pin:"):
            pads[role] = net[4:]
    return pads


def click_model_files(spec: dict) -> list[str]:
    """The classes a CLICK_MODELS entry needs compiled, those its model
    derives from or uses before the model (CLICK_FILES: the file each is
    in)."""
    model = spec.get("model")
    if not model:
        return []
    return (["PP_PadDevice"] if spec.get("pads") else []) + \
        (["PP_UartDevice"] if spec.get("bus") == "uart" else []) + \
        (["PP_I2CAlias"] if spec.get("also") else []) + \
        CLICK_DEPS.get(model, []) + [model]


def click_entries(board: dict, clicks: dict, port: str = "port"
                  ) -> tuple[list[str], dict, list[str]]:
    """The platform lines of the Clicks in @clicks that have a Renode model,
    their monitor paths by slot, and the monitor commands that finish them
    once the platform is loaded (the Click's pull resistors on its pads,
    then the model bound to them).

    @clicks maps a slot to a catalog id (the Click plugged into that header's
    socket), or, for a Click's circuit wired to pads with no socket (a
    product board), to {"id": catalog id, "pads": {mikroBUS pin: pad},
    "bus": the SERCOM its bus pins are on}."""
    catalog = store.clicks()
    buses = board.get("mikrobus_buses", {})
    lines, paths, setup = [], {}, []
    selects: dict[str, int] = {}
    uarts: dict[str, str] = {}
    for slot, plugged in sorted(clicks.items()):
        wired = plugged if isinstance(plugged, dict) else {}
        cid = wired.get("id", plugged)
        spec, info = CLICK_MODELS.get(cid), catalog.get(cid, {})
        if not spec:
            continue                    # no model here: the Click stays QEMU's
        kind = spec.get("bus", "i2c")
        if wired:
            pads, bus = wired.get("pads", {}), (wired.get("bus") or "").lower()
        else:
            header = next((h for h in board.get("headers", [])
                           if h.get("slot") == slot), None)
            if not header or (kind != "gpio" and kind not in buses):
                continue
            pads = socket_pads(board, header)
            bus = buses.get(kind, "").lower()
        pulls = [f"sysbus.{port} Drive {_pin(pads[role])} {level}"
                 for role, level in spec.get("pulls", {}).items() if pads.get(role)]
        if not spec.get("model"):
            setup += pulls              # resistors only: nothing to model
            continue
        if not bus and kind != "gpio":
            continue                    # the socket has no such bus
        name = re.sub(r"\W", "_", f"{slot}_{cid}")    # a wired part's id
        # A wired Click's pads can be those of several SERCOMs ("sercom1
        # sercom3"); it is on each of them, as pp-qemu taps every SERCOM
        # that fits (pic32cm_soc_wire_click), and the firmware's PMUX says
        # which one talks
        hosts = bus.split()
        bus = hosts[0] if hosts else ""

        def at(points: list[str]) -> str:
            return points[0] if len(points) == 1 else \
                "{ " + "; ".join(points) + " }"
        head, also = f"{name}: Miscellaneous.{spec['model']} @ ", []
        if kind == "gpio":
            # On no bus: on the system bus with no address (a monitor path,
            # and reset with the machine)
            lines += [head + "sysbus"]
        elif kind == "i2c":
            m = re.match(r"I2C (0x[0-9A-Fa-f]+)", info.get("bus", ""))
            if not m:
                continue
            addr = int(m.group(1), 16)
            lines += [head + at([f"{h} {_hex(addr)}" for h in hosts]),
                      f"    address: {addr}"]
            # The device's other addresses: a PP_I2CAlias at each passes
            # the transfer on to it
            for a in spec.get("also", []):
                also += [f"{name}_{a:02x}: Miscellaneous.PP_I2CAlias @ "
                         + at([f"{h} {_hex(a)}" for h in hosts]),
                         f"    device: {name}", f"    address: {a}", ""]
        elif kind == "uart":
            # One module on a UART's lines (pp-qemu's machines say the
            # same), and a module on one UART: the first that fits
            if bus in uarts:
                raise ValueError(f"{uarts[bus]} and {slot} share one UART "
                                 f"({bus.upper()}): plug one UART Click")
            uarts[bus] = slot
            lines += [head + bus]
        else:
            # A chip select number of its own on each host: the devices
            # watch their own CS pads
            for h in hosts:
                selects[h] = selects.get(h, -1) + 1
            lines += [head + at([f"{h} {selects[h]}" for h in hosts])]
        for param, role in spec.get("pins", {}).items():
            if pads.get(role):
                lines += [f"    {param}: {_pin(pads[role])}"]
        params = dict(spec.get("params", {}))
        if spec.get("pads") and port != "port":
            params["port"] = f'"{port}"'
        lines += [f"    {k}: {v}" for k, v in params.items()] + [""] + also
        path = paths[slot] = f"sysbus.{name}" if kind == "gpio" else \
            f"sysbus.{bus}.{name}"
        setup += pulls + spec.get("setup", [])
        if spec.get("pads"):
            setup.append(f"{path} Connect")
    return lines, paths, setup


# --- group tz: ARMv8-M core ---
def v8m_secure(dev: dict) -> bool:
    """Whether the chip's core has the Security Extension (TrustZone-M):
    the ATDF's __SEC_ENABLED, which the descriptor keeps as core.secure on
    the Cortex-M23s; of the PIC32CKs the SG has it, the GC not."""
    if "secure" in dev["core"]:
        return bool(dev["core"]["secure"])
    return dev["device"].get("series", "").startswith("PIC32CKSG")


def v8m_cpuid(dev: dict) -> int:
    """SCB.CPUID with the chip's core revision: the descriptor's (renode/
    gen: core.cpuid, pp-qemu's MchpDeviceInfo.cpuid)."""
    if "cpuid" in dev["core"]:
        return dev["core"]["cpuid"]
    arch = dev["device"].get("architecture", "").upper()
    return 0x411FD200 if arch == "CORTEX-M23" else 0x410FD210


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
    # renode/gen: a Cortex-M23's from the descriptor (ATDF __MPU_[NS_]REGIONS,
    # pp-qemu's m23_mpu_ns_regions); Renode has one count for both banks
    regions = dev["core"].get("mpu_ns_regions") or next(
        (n for p, n in V8M_MPU_REGIONS.items() if series.startswith(p)), 8)
    secure = v8m_secure(dev)
    cpu = ["cpu: CPU.CortexM @ sysbus",
           f'    cpuType: "{CPU_TYPES[dev["device"]["architecture"]]}"',
           "    nvic: nvic", f"    numberOfMPURegions: {regions}"]
    if secure:
        # renode/gen: SAU_TYPE.SREGION from the descriptor (0 on all of these)
        cpu += ["    enableTrustZone: true",
                f"    numberOfSAURegions: {dev['core'].get('sau_regions', 0)}"]
        nvic = ["nvic: IRQControllers.NVIC @ {",
                "    sysbus new Bus.BusPointRegistration { address: 0xE000E000; cpu: cpu };",
                "    sysbus new Bus.BusMultiRegistration { address: 0xE002E000; "
                'size: 0x1000; region: "NonSecure"; cpu: cpu }', "}"]
    else:
        nvic = ["nvic: IRQControllers.NVIC @ sysbus 0xE000E000"]
    nvic += [f"    systickFrequency: {cpu_hz}",
             f"    priorityMask: {_hex(prio_mask(dev))}",
             "    -> cpu@0"]
    head = lines.index("cpu: CPU.CortexM @ sysbus")
    rest = lines[head:]
    tail = rest[rest.index("    -> cpu@0") + 1:]
    # Only CPUID's word: a hook without a range runs on every NVIC read
    # (SysTick's VAL in a delay loop: a third slower)
    setup = [f'sysbus SetHookAfterPeripheralRead nvic "value = '
             f'{_hex(v8m_cpuid(dev))} if offset == 0xD00 else value" '
             '<0xD00 0x4>']
    # The PIC32CK and PIC32CM SG00/GC00 start from the vector table in their
    # boot flash (pp-qemu's init-svtor and init-nsvtor: the Boot ROM, not
    # modelled, leaves it there), not from 0
    bfm = next((m for m in dev["memory"] if m["name"] in ("FLASH_BFM", "FCR_BFM")), None)
    if bfm:
        setup += [f"cpu InitVectorTableOffset {_hex(bfm['base'])}"]
        if secure:
            setup += [f"cpu InitVectorTableOffsetNonSecure {_hex(bfm['base'])}"]
    return lines[:head] + cpu + [""] + nvic + tail, setup


def elf_nvm_words(elf: Path, base: int, size: int) -> dict[int, bytes]:
    """The bytes @elf (ELF32, little-endian) programs in [@base, @base +
    @size), the NVM rows (a Harmony image's user row and BOCOR fuses, its
    #pragma config: .config_* sections), as {offset from @base: bytes}.
    What a programmer writes from the image (its hex): each loadable
    section's bytes at its load address, and nothing between sections, so
    the padding a segment holds between the user row and BOCOR stays erased
    (DS: an erased row reads 1s). An image without section headers (one
    converted from a hex file) gives its loadable segments' bytes instead.
    pp-qemu's fuse-loaded register fields (WDT ENABLE, PER, ...) read the
    rows at reset with the image in them.

    (Until the 2026-11-10 cleanup the Cortex-M0+ parts read segments and
    the others sections; on the fleet's images the two differ only in that
    padding and in images that have one kind of header but not the other.)"""
    data = Path(elf).read_bytes()
    if data[:4] != b"\x7fELF" or data[4] != 1 or data[5] != 1:
        return {}
    phoff, shoff = struct.unpack_from("<II", data, 28)
    phentsize, phnum, shentsize, shnum = struct.unpack_from("<HHHH", data, 42)
    loads = []                              # (vaddr, paddr, memsz) of PT_LOAD
    chunks = []                             # (load address, file offset, length)
    for i in range(phnum if phoff else 0):
        ptype, off, vaddr, paddr, filesz, memsz = struct.unpack_from(
            "<6I", data, phoff + i * phentsize)
        if ptype == 1:
            loads.append((vaddr, paddr, memsz))
            if not shnum:
                chunks.append((paddr, off, filesz))
    for i in range(shnum if shoff else 0):
        _, kind, flags, addr, off, length = struct.unpack_from(
            "<6I", data, shoff + i * shentsize)
        if kind != 1 or not flags & 2 or not length:     # PROGBITS, ALLOC
            continue
        # Its load address: through the segment that holds it, if any
        lma = next((p + addr - v for v, p, m in loads if v <= addr < v + m), addr)
        chunks.append((lma, off, length))
    out: dict[int, bytes] = {}
    for at, off, length in chunks:
        lo, hi = max(at, base), min(at + length, base + size)
        if lo < hi:
            out[lo - base] = data[off + lo - at:off + hi - at]
    return out


# renode/gen: PP_RegBlock.MaxLines, pp-qemu's MCHP_REGBLOCK_MAX_LINES
MAX_LINES = 32


def multi_wire(irq: dict | None, wire: list[str]) -> list[str]:
    """@wire, the instance's NVIC wiring, as pp-qemu's SoC connects it
    (pic32cm_realize_periph()): an instance with several lines connects
    regblock line k to NVIC line irq + k, at most MAX_LINES of them; the
    table's "lines" (line_masks()) say which flags raise each."""
    irq = irq or {}
    n = min(irq.get("lines", 1), MAX_LINES)
    if irq.get("shared") or n <= 1:
        return wire
    return [f"    [0-{n - 1}] -> nvic@[{irq['line']}-{irq['line'] + n - 1}]"]


def alias_registration(inst: dict) -> str | None:
    """renode/gen: the second view of an instance's registers outside its
    slot (the descriptor's alias, pp-qemu's MchpInstanceInfo.alias_*: the
    PORT and the JH01 DIVAS on the IOBUS at 0x60000000), as a registration:
    its first alias.size bytes there, as pp-qemu's alias region maps them.
    None without one, or for one inside the slot (the SAM L11 and PIC32CM
    LS secure aliases: not mapped here yet)."""
    a = inst.get("alias") or {}
    base, size = a.get("base") or 0, a.get("size") or 0
    if not size or inst["base"] <= base < inst["base"] + inst["slot_size"]:
        return None
    return (f"sysbus new Bus.BusRangeRegistration {{ address: {_hex(base)}; "
            f"size: {_hex(size)}; offset: 0x0 }}")


def line_masks(inst: dict) -> list[int]:
    """renode/gen: the flags behind each NVIC line of an instance with
    several (the descriptor's irq.line_flags: the generator's irq_masks,
    from the data sheet's interrupt line mapping, generator/mchpgen/
    irqlines.py); [] for one line."""
    irq = inst.get("irq") or {}
    if irq.get("shared") or irq.get("lines", 1) <= 1:
        return []
    return list(irq.get("line_flags") or [])[:MAX_LINES]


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
    and reference channels, NVMCTRL U2802's arrays."""
    xtal = board.get("crystals", {})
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
    return []
# --- end group tz ---


def default_revision(dev: dict) -> int | None:
    """[e5x] DSU.DID.REVISION of the first (default) silicon revision, as
    pp-qemu's machines take it: the descriptor's core.revisions (renode/
    gen; the generator resolves the profile's "like" chain); None without
    one."""
    revs = dev["core"].get("revisions") or {}
    return int(next(iter(revs.values()))) if revs else None


def merge_rows(words: dict[int, int], chunks: dict[int, bytes], fill: int) -> None:
    """@chunks (elf_nvm_words()) over the row words @words (offset ->
    32-bit), byte by byte."""
    for off, blob in chunks.items():
        for k, b in enumerate(blob):
            a = off + k
            w = words.get(a & ~3, fill)
            shift = 8 * (a & 3)
            words[a & ~3] = (w & ~(0xFF << shift)) | (b << shift)


def generate_device(device_id: str, out: Path, cpu_hz: int = DEFAULT_CPU_HZ, *,
                    dev: dict | None = None,
                    revision: int | None = None, serial: list[int] | None = None,
                    elf: Path | None = None) -> Platform:
    """Generate a Renode platform directly for any ATDF-backed Microchip silicon
    device without requiring a board.json package. Uses checked-in devices/*.json
    when available, otherwise compiles on demand from ~/.mchp_packs/Microchip/."""
    dev_l = device_id.strip().lower()
    if dev is None:
        from .atdf_cache import load_or_compile_device
        dev = load_or_compile_device(dev_l)
    synth_board = {
        "id": dev_l,
        "name": dev.get("device", {}).get("name", device_id.upper()) if isinstance(dev.get("device"), dict) else device_id.upper(),
        "device": dev_l,
        "leds": [],
        "buttons": [],
        "headers": [],
    }
    return _generate_impl(dev_l, synth_board, dev, out, cpu_hz=cpu_hz,
                          revision=revision, serial=serial, elf=elf)


def generate(board_id: str, out: Path, cpu_hz: int = DEFAULT_CPU_HZ, *,
             revision: int | None = None, serial: list[int] | None = None,
             clicks: dict[str, str] | None = None,
             carrier: str | None = None,
             wings: list[str] | None = None,
             elf: Path | None = None,                       # group tz: @elf
             qspi_image: Path | None = None,
             nvm_timing_profile: str | None = None) -> Platform:   # [e5x]
    """The platform for @board_id in @out. As a particular part:
    @revision (DSU.DID.REVISION) and @serial (its four serial words); with
    the Clicks @clicks (slot -> catalog id) that have a Renode model;
    with @elf's words in the NVM rows (its fuses); [e5x] @qspi_image:
    the contents of the flash on the QSPI bus."""
    if revision is not None and (type(revision) is not int or not 0 <= revision <= 15):
        raise ValueError("Silicon revision must be an integer from 0 to 15")
    board = json.loads((store.board(board_id) / "board.json")
                       .read_text(encoding="utf-8"))
    # -- renode/riscv: built-in Renode SoC platforms (PolarFire SoC / PIC64GX1000) --
    if board.get("renode_repl"):
        out.mkdir(parents=True, exist_ok=True)
        console = (console_sercom(board) or "mmuart0").lower()
        repl = out / f"{board_id}.repl"
        repl.write_text(
            f'// Generated by tools/pp_renode/platform.py for {board_id}.\n'
            f'using "{board["renode_repl"]}"\n',
            encoding="utf-8",
        )
        return Platform(repl, console, [], [], None, [], [], {})
    from .atdf_cache import load_or_compile_device
    dev = load_or_compile_device(board["device"])
    return _generate_impl(
        board_id, board, dev, out, cpu_hz=cpu_hz, revision=revision,
        serial=serial, clicks=clicks, carrier=carrier, wings=wings,
        elf=elf, qspi_image=qspi_image, nvm_timing_profile=nvm_timing_profile,
    )


def _generate_impl(board_id: str, board: dict, dev: dict, out: Path, *,
                   cpu_hz: int = DEFAULT_CPU_HZ,
                   revision: int | None = None, serial: list[int] | None = None,
                   clicks: dict[str, str] | None = None,
                   carrier: str | None = None,
                   wings: list[str] | None = None,
                   elf: Path | None = None,
                   qspi_image: Path | None = None,
                   nvm_timing_profile: str | None = None) -> Platform:
    from .nvm_timing import profile as nvm_profile, NOMINAL_NS
    selected_nvm_timing = (nvm_profile(nvm_timing_profile, board['device'], revision)
                           if nvm_timing_profile is not None else None)
    # -- renode/pic18: a PIC18 device has its own generator, pic18.py --------
    from . import pic18
    if pic18.is_pic18(dev):
        out.mkdir(parents=True, exist_ok=True)
        lines, setup, models, tables, console, port = pic18.generate(
            board_id, board, dev, out)
        repl = out / f"{board_id}.repl"
        repl.write_text("\n".join(lines), encoding="utf-8")
        return Platform(repl, console, [], models, port, tables, setup, {})
    # -- end renode/pic18 -----------------------------------------------------
    arch = dev["device"]["architecture"]
    # -- renode/avr: AVR8X / AVR8 / AVR8L devices use avr.py -----------------
    from . import avr
    if getattr(avr, "is_avr", avr.is_avr8x)(dev):
        out.mkdir(parents=True, exist_ok=True)
        lines, setup, models, tables, console, port = avr.generate(
            board_id, board, dev, out, MODELS, regblock_table, revision)
        repl = out / f"{board_id}.repl"
        repl.write_text("\n".join(lines), encoding="utf-8")
        return Platform(repl, console, [], models, port, tables, setup, {})
    # -- end renode/avr -------------------------------------------------------
    # -- renode/pic16: an enhanced mid-range PIC16, pic16.py -------------------
    from . import pic16
    if pic16.is_pic16(dev):
        out.mkdir(parents=True, exist_ok=True)
        lines, setup, models, tables, console, port = pic16.generate(
            board_id, board, dev, out)
        repl = out / f"{board_id}.repl"
        repl.write_text("\n".join(lines), encoding="utf-8")
        from .run import _monitor_path
        return Platform(repl, console, [], models, port, tables, setup, {},
                        lambda image, folder: [pic16.LOAD.format(elf=_monitor_path(image))],
                        own_rate=True, recorder="pic16" in RECORDER_CORES)
    # -- end renode/pic16 -----------------------------------------------------
    # -- renode/dspic33a: 32-bit dsPIC33A / PIC32A (33Axxx), dspic33a.py -----
    from . import dspic33a
    if dspic33a.is_dspic33a(dev):
        out.mkdir(parents=True, exist_ok=True)
        lines, setup, models, tables, console, port = dspic33a.generate(
            board_id, board, dev, out, MODELS)
        repl = out / f"{board_id}.repl"
        repl.write_text("\n".join(lines), encoding="utf-8")
        from .run import _monitor_path
        return Platform(repl, console, [], models, port, tables, setup, {},
                        lambda image, folder: dspic33a.load_commands(
                            image, folder, _monitor_path))
    # -- end renode/dspic33a --------------------------------------------------
    # -- renode/pic24: a PIC24/dsPIC device, pic24.py -------------------------
    from . import pic24
    if pic24.is_pic24(dev):
        out.mkdir(parents=True, exist_ok=True)
        lines, setup, models, tables, console, port = pic24.generate(
            board_id, board, dev, out, MODELS)
        repl = out / f"{board_id}.repl"
        repl.write_text("\n".join(lines), encoding="utf-8")
        from .run import _monitor_path
        return Platform(repl, console, [], models, port, tables, setup, {},
                        lambda image, folder: pic24.load_commands(
                            image, folder, _monitor_path, dev))
    # -- end renode/pic24 -----------------------------------------------------
    # -- renode/mips: a PIC32 MIPS device has its own generator, mips.py ------
    from . import mips
    if mips.is_mips(dev):
        out.mkdir(parents=True, exist_ok=True)
        lines, setup, models, tables, console, port = mips.generate(
            board_id, board, dev, out, MODELS, regblock_table)
        repl = out / f"{board_id}.repl"
        repl.write_text("\n".join(lines), encoding="utf-8")
        from .run import _monitor_path
        # Renode's LoadELF takes physical addresses: mips.loadable()
        return Platform(repl, console, [], models, port, tables, setup, {},
                        lambda image, folder: [
                            f"sysbus LoadELF @{_monitor_path(mips.loadable(image, folder))}"],
                        probes=mips.pad_waveforms(dev))
    # -- end renode/mips ------------------------------------------------------
    # -- renode/mpu: Microchip Arm Cortex-A7 / A5 / ARM926EJ-S MPUs -----------
    from . import mpu
    if mpu.is_arm_mpu(dev):
        out.mkdir(parents=True, exist_ok=True)
        lines, setup, models, tables, console, port = mpu.generate(
            board_id, board, dev, out, MODELS, regblock_table)
        repl = out / f"{board_id}.repl"
        repl.write_text("\n".join(lines), encoding="utf-8")
        return Platform(repl, console, [], models, port, tables, setup, {})
    # -- end renode/mpu -------------------------------------------------------
    if arch not in CPU_TYPES:
        raise ValueError(f"{board_id}: no Renode CPU for {arch}")
    out.mkdir(parents=True, exist_ok=True)
    # -- group sam7: a classic SAM (a PMC) has its own generator, sam.py -----
    from . import sam
    if sam.is_classic_sam(dev):
        lines, setup, models, tables, console, port = sam.generate(
            board_id, board, dev, out, MODELS, regblock_table, CPU_TYPES)
        repl = out / f"{board_id}.repl"
        repl.write_text("\n".join(lines), encoding="utf-8")
        return Platform(repl, console, [], models, port, tables, setup, {})
    # -- end group sam7 -------------------------------------------------------
    (out / "pydev").mkdir(exist_ok=True)
    (out / "regs").mkdir(exist_ok=True)
    console = console_sercom(board)
    if "crystals" not in board and board.get("machine") in MACHINE_CRYSTALS:
        board["crystals"] = MACHINE_CRYSTALS[board["machine"]]      # [e5x]
    # [e5x] the profile's default silicon revision; not on the BZ parts,
    # whose DSU keeps its DID (pp-qemu's keep-did; integration)
    if revision is None and not is_bz(dev):
        revision = default_revision(dev)                     # [e5x]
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
    # DS60001632H system-reset request/RSTC.RCAUSE; paired C0 boardboot.
    # NVIC owns the reset. Record its origin only for a complete valid AIRCR
    # key + SYSRESETREQ write, without scheduling another reset. Other devices
    # and revisions retain their existing behavior until separately reviewed.
    if board["device"].lower() == "pic32cm5164jh01048" and revision == 2:
        setup += ['sysbus SetHookBeforePeripheralWrite nvic '
                  '"if offset == 0xD0C and (value & 0xFFFF0004) == 0x05FA0004: '
                  'machine[\'sysbus.rstc\'].RecordSystemResetRequest()" <0xD0C 0x4>',
                  # Renode invokes this after architectural reset. Restore the
                  # flash vector base without reloading or clearing RAM/flash.
                  'macro reset "cpu VectorTableOffset 0"']
    bz = is_bz(dev)                                         # [bz]
    if bz:
        cpu_hz = BZ_FRC_HZ      # SysTick's: the CRU follows SYS_CLK from there
        # SCB.CPUID: Renode's "cortex-m4f" reports a Cortex-M7's
        # (0x411FC272); the M4's is 0x410FC240 with the core's revision
        # (r0pN: pp-qemu's 0x410FC241). Every Cortex-M4 part needs this
        if arch == "CORTEX-M4" and "cm4_rev" in dev["core"]:
            cpuid = _hex(dev["core"]["cpuid"])          # renode/gen
            setup += [f'sysbus SetHookAfterPeripheralRead nvic "value = {cpuid} '
                      'if offset == 0xD00 else value" <0xD00 0x4>']

    # -- group sam7: SCB.CPUID of a Cortex-M7 with the ATDF's revision
    # (Renode's cortex-m7 reports r1p2; pp-qemu sets the ATDF's)
    if arch == "CORTEX-M7" and "cm7_rev" in dev["core"]:
        setup += [f'sysbus SetHookAfterPeripheralRead nvic "value = '
                  f'{_hex(dev["core"]["cpuid"])} '             # renode/gen
                  'if offset == 0xD00 else value" <0xD00 0x4>']
    pic32cz = board["device"].lower().startswith("pic32cz")
    # The reset vector table: the boot flash (pp-qemu's init-nsvtor, the
    # PIC32C's dataflash_base), whatever image is loaded
    bfm = next((m for m in dev["memory"] if m["name"] == "FCR_BFM"), None)
    if pic32cz and bfm:
        setup += [f"cpu VectorTableOffset {_hex(bfm['base'])}"]
    # -- end group sam7
    if arch == "CORTEX-M0PLUS" and "cm0p_rev" in dev["core"]:
        cpuid = _hex(dev["core"]["cpuid"])              # renode/gen
        setup += [f'sysbus SetHookAfterPeripheralRead nvic "value = {cpuid} '
                  'if offset == 0xD00 else value & 0xFFFFFF1F if offset == 0xD9C '
                  'else value & 0x1707FF3F if offset == 0xDA0 else value" <0xD00 0xA4>']
    # [e5x] SCB.CPUID of a Cortex-M4: Renode's "cortex-m4f" reports a
    # Cortex-M7's (0x411FC272); the chip's is 0x410FC24n, r0pN its revision
    # (integration: the BZ parts set the same hook above)
    if arch == "CORTEX-M4" and "cm4_rev" in dev["core"] and not bz:
        cpuid = _hex(dev["core"]["cpuid"])              # renode/gen
        setup += [f'sysbus SetHookAfterPeripheralRead nvic "value = {cpuid} '
                  'if offset == 0xD00 else value" <0xD00 0x4>']
    lines = [f"// Generated by tools/pp_renode/platform.py for {board_id} "
             f"({board['device']}). Regenerated, never edited.",
             *(f"// {line}" for line in source_notice(dev)),
             "",
             ("cpu: CPU.PP_ArmV6M @ sysbus" if uses_armv6m(board['device'],revision)
              else "cpu: CPU.CortexM @ sysbus"),
             f'    cpuType: "{CPU_TYPES[arch]}"',
             "    nvic: nvic", "",
             ("nvic: IRQControllers.PP_Jh01C0Nvic @ sysbus 0xE000E000"
              if board["device"].lower() == "pic32cm5164jh01048" and revision == 2
              else "nvic: IRQControllers.NVIC @ sysbus 0xE000E000"),
             f"    systickFrequency: {cpu_hz}",
             # renode/gen: the priority bits the chip implements (ATDF
             # __NVIC_PRIO_BITS, pp-qemu's num-prio-bits); Renode's NVIC
             # keeps all 8 by default
             f"    priorityMask: {_hex(prio_mask(dev))}",
             "    -> cpu@0", ""]
    if arch in ("CORTEX-M23", "CORTEX-M33"):            # group tz
        lines, v8m_setup = v8m_core(dev, cpu_hz, lines)
        setup += v8m_setup
    if bz:                                                  # [bz]
        mem_lines, mem_setup = bz_memory(dev)
        lines += mem_lines
        setup += mem_setup
    mapped: list[tuple[int, int]] = []
    for m in [] if bz else dev["memory"]:
        # group sam7 / tz: memory inside the NVM rows (a PIC32CZ's FCR_CFM_*
        # pages, the PIC32CK's configuration flash) is the rows' to give;
        # [e5x] views of a RAM inside another (HSRAM_ETB, HSRAM_RET1 in
        # HSRAM on the D5x/E5x) are not memories of their own
        if m["type"] in ("flash", "ram") and (in_nvm_rows(m, dev) or any(
                b <= m["base"] and m["base"] + m["size"] <= e
                for b, e in mapped)):
            continue
        if m["type"] in ("flash", "ram"):
            mapped.append((m["base"], m["base"] + m["size"]))
            lines += [f"{m['name'].lower()}: Memory.MappedMemory @ sysbus "
                      f"{_hex(m['base'])}",
                      # group tz: Renode maps whole 1 KiB pages (the
                      # PIC32CK's 64-byte CMCC_VALIDRAM)
                      f"    size: {_hex(-(-m['size'] // 0x400) * 0x400)}", ""]
    # Erased flash reads as ones (pp-qemu's arrays); the image loads over it
    flash = [m for m in dev["memory"] if m["type"] == "flash"
             and not bz and not in_nvm_rows(m, dev)]       # [bz], sam7, tz
    setup += [f"sysbus.{m['name'].lower()} SetRange 0 {_hex(m['size'])} 0xFF"
              for m in flash]
    rows = BZ_NO_ROWS if (bz or not dev.get("nvm_rows")) else dev["nvm_rows"]  # [bz] or no NVM rows
    words = {w["addr"] - rows["base"]: w["value"] for w in rows["words"]}
    for addr, value in zip(rows["serial_addrs"],
                           serial or rows["serial_default"]):
        if serial:
            words[addr - rows["base"]] = value
        else:
            words.setdefault(addr - rows["base"], value)
    fill = int.from_bytes(bytes([rows["fill"]]) * 4, "little")
    if elf:
        # The image's bytes in the NVM rows (its fuses). PP_RegBlock reads
        # its fuse fields from the rows again at the first access, so what
        # firmware or a load puts there later counts too
        merge_rows(words, elf_nvm_words(Path(elf), rows["base"], rows["size"]), fill)
    pydev = [out / "pydev" / "nvm_rows.py"]
    pydev[0].write_text(NVM_ROWS.format(device=board["device"],
                                        notice="".join(
                                            f"# {line}\n" for line in
                                            source_notice(dev)),
                                        words=repr(dict(sorted(words.items()))),
                                        fill=fill,
                                        # [e5x] the D5x's NVMCTRL programs them
                                        writable=any(i["ip"] == "nvmctrl_u2409"
                                                     for i in dev["instances"])),
                        encoding="utf-8")
    if bz or rows.get("size", 0) <= 0:                      # [bz] or no NVM rows
        pydev = []
    else:
        lines += [f"nvm_rows: Python.PythonPeripheral @ sysbus {_hex(rows['base'])}",
                  f"    size: {_hex(rows['size'])}", "    initable: true",
                  f'    filename: "{pydev[0].as_posix()}"', ""]

    def nvm_word(addr: int) -> int:
        return words.get(addr - rows["base"], fill)

    models, tables, port = [MODELS / "PP_RegBlock.cs"], [], ""
    if uses_armv6m(board['device'],revision):
        models += [MODELS/'PP_ArmV6M.cs',MODELS/'PP_Jh01C0Nvic.cs']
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

    def pick(i: dict) -> str:
        """The model of instance @i: [bz] by module; sam7: a PIC32CZ's
        own; else group tz's tz_model() (BEHAVIOUR by IP, then by module
        and IP id). The BZ and PIC32CZ parts keep BEHAVIOUR by IP only,
        as their groups validated them (integration)."""
        if (dev['device']['name'].lower() == 'pic32cm5164jh01048' and revision == 2 and
                i['ip'] == 'can_u2003'):
            return 'PP_Can'
        if bz and i["module"] in BZ_MODELS:
            return BZ_MODELS[i["module"]]
        if pic32cz and i["ip"] in PIC32CZ_BEHAVIOUR:
            return PIC32CZ_BEHAVIOUR[i["ip"]]
        if bz or pic32cz:
            return BEHAVIOUR.get(i["ip"], "PP_RegBlock")
        return tz_model(i)

    eic = next((i["name"].lower() for i in dev["instances"]
                if pick(i) in ("PP_Eic", "PP_EicU2217")), "")  # samdc: U2217
    shared_lines: dict[int, list[str]] = {}     # samdc: line -> instances
    for inst in dev["instances"]:
        ip = dev["ips"].get(inst["ip"])
        name = inst["name"].lower()
        if inst["ip"] in CORE_IPS or ip is None or not ip["views"] or \
                rows["base"] <= inst["base"] < rows["base"] + rows["size"] or \
                (bz and (not _view(ip)["registers"] or     # [bz] ZIGBEE,
                         inst["base"] >= 0xE0000000)):     # the core's ITM..
            # Renode's core, no registers known (the PTC), or inside the
            # NVM rows
            continue
        # -- group sam7: a PIC32CZ's core blocks and ADC1-3 (ADC0's block)
        if pic32cz and set(inst.get("flags", [])) & {"CORE", "FUSES", "NO_REGS"}:
            continue
        # [e5x] The Cortex-M4's other core blocks (ITM, DWT, FPU, ...): no
        # slot of their own here, as pp-qemu leaves them to its Arm core
        if ip.get("core"):
            continue
        irq = inst.get("irq")
        wire = [f"    IRQ -> nvic@{irq['line']}"] \
            if irq and not irq.get("shared") else []
        # samdc: a line several instances share (SYSTEM; the SAM C21N's
        # SERCOM0/6, TC0/5 ...) goes through a combiner, the OR of its
        # inputs, as pp-qemu ORs them (integration: not on the BZ and
        # PIC32CZ parts, as their groups left them)
        if irq and irq.get("shared") and not (bz or pic32cz):
            users = shared_lines.setdefault(irq["line"], [])
            wire = [f"    IRQ -> irq{irq['line']}@{len(users)}"]
            users.append(name)
        # samdc: end
        # [e5x] An instance with consecutive lines (SAM D5x/E5x: SERCOMn_0
        # to _3): PP_RegBlock's numbered outputs, as pp-qemu's lines k + 1.
        # renode/gen: on every part, in NVIC order, the table's "lines"
        # masks saying which flags raise each (the generator's irq_masks:
        # pp-qemu's patch 0116 put the PIC32C SERCOM order group tz's
        # tz_wire() applied into the masks); at most MaxLines (32)
        wire = multi_wire(irq, wire)
        if inst["ip"].startswith("port_u2210") or pick(inst) == "PP_Port" or                 pic32cz and inst["ip"] == "port_03720":       # sam7: PORT 03720
            groups = {int(m.group(1)) for r in _view(ip)["registers"]
                      if (m := re.match(r"GROUP\[(\d+)\]", r["name"]))}
            at = f"sysbus {_hex(inst['base'])}"
            if pic32cz and (inst.get("alias") or {}).get("base"):
                # sam7: the PORT at its IOBUS and its APB addresses
                at = f"{{ {at}; sysbus {_hex(inst['alias']['base'])} }}"
            elif alias_registration(inst):                  # renode/gen
                at = f"{{ {at}; {alias_registration(inst)} }}"
            lines += [f"{name}: GPIOPort.PP_Port @ {at}",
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
                              for g in PAD_INPUTS.get(pick(i), []))
            if inputs:
                lines += [f'    inputs: "{inputs}"']
            lines += [""]
            models.append(MODELS / "PP_Port.cs")
            port = name
            continue
        table = out / "regs" / f"{name}.txt"
        model = pick(inst)                       # [bz], sam7, group tz
        mcramc_c0 = (inst['ip'] == 'mcramc_03727' and inst.get('ip_version') == '3a0'
                     and dev['device']['name'].lower() == 'pic32cm5164jh01048' and revision == 2)
        if mcramc_c0:
            model = 'PP_Mcramc'
        icm_c0 = (inst['ip'] == 'icm_u2010' and inst.get('ip_version') == '1.2.0'
                  and dev['device']['name'].lower() == 'pic32cm5164jh01048' and revision == 2)
        if icm_c0:
            model = 'PP_Icm'
        bz_model = BZ_MODELS.get(inst["module"]) if bz else None     # [bz]
        rtc_gp_c0 = (model == 'PP_Rtc' and inst['ip'] == 'rtc_03608' and inst['name'] == 'RTC'
                     and dev['device']['name'].lower() == 'pic32cm5164jh01048' and revision == 2)
        dsu_access_c0 = (model == 'PP_Dsu' and inst['ip'] == 'dsu_u2209' and inst.get('ip_version') == '3.0.0'
                         and dev['device']['name'].lower() == 'pic32cm5164jh01048' and revision == 2)
        table.write_text(regblock_table(inst, ip, nvm_word, revision,
                                        BZ_HOOKS if bz_model not in (None, "PP_RegBlock", "PP_Dsu")
                                        or rtc_gp_c0 or dsu_access_c0
                                        else None,
                                        stopgap=model == "PP_RegBlock",
                                        notice=source_notice(dev), dsu_access_c0=dsu_access_c0),
                         encoding="utf-8")
        tables.append(table)
        if model != "PP_RegBlock":
            for dep in MODEL_DEPS.get(model, []):           # sam7
                if MODELS / dep not in models:
                    models.append(MODELS / dep)
            # [bz] the BZ models share one file
            mfile = MODELS / ("PP_Bz.cs" if model.startswith("PP_Bz")
                              else MODEL_FILES.get(model, f"{model}.cs"))
            if mfile not in models:
                models.append(mfile)
        where = bz_registration(inst, dev) if bz else f"sysbus {_hex(inst['base'])}"
        divas_c0 = model == "PP_Divas" and dev["device"]["name"].lower() == "pic32cm5164jh01048" and revision == 2
        if not bz and not pic32cz and alias_registration(inst) and not divas_c0:    # renode/gen
            where = f"{{ {where}; {alias_registration(inst)} }}"
        lines += [f"{name}: Miscellaneous.{model} @ {where}",
                  f'    table: "{table.as_posix()}"',
                  f"    size: {_hex(inst['slot_size'])}"]
        if rtc_gp_c0:
            lines += ['    observedGpSharing: true']
        if dsu_access_c0:
            lines += ['    observedC0Access: true']
        if mcramc_c0:
            ram = next(m for m in dev['memory'] if m['type'] == 'ram')
            lines += [f'    memory: "{ram["name"].lower()}"', f'    memoryBase: {_hex(ram["base"])}',
                      f'    memorySize: {_hex(ram["size"])}', f'    pacId: {inst["pac_id"]}']
        if divas_c0:
            lines += ["    observedC0: true"]
        if model == 'PP_Can':
            ram = next((m for m in dev['memory'] if m['type'] == 'ram' and m['base'] == 0x20000000 and m['size'] == 0x10000), None)
            if ram is None:
                raise ValueError('Reviewed C0 CAN message RAM requires the exact 64-KB SRAM mapping')
            lines += [f"    messageRAM: {ram['name'].lower()}"]
        if bz_model:
            lines += bz_params(inst, dev, board)
        if bz and model == "PP_Sercom":
            lines += ["    paceTx: true"]     # [bz] as pp-qemu's SoC sets it
        if (model == "PP_Sercom" and dev["device"]["name"].lower() == "pic32cm5164jh01048" and revision == 2 and
                (inst.get("ip"), inst.get("ip_version")) == ("sercom_u2201", "3.1.1")):
            lines += ['    observedCclTransmit: true']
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
        if model == "PP_Tc" and dev["device"]["name"].lower() == "pic32cm5164jh01048" and revision == 2:
            # DS60001632H34.6.2.2, independently held out on all eight C0 TCs.
            lines += ['    preserveDebugOnSoftwareReset: true']
        if (model == "PP_Ac" and dev["device"]["name"].lower() == "pic32cm5164jh01048" and revision == 2 and
                (inst.get("ip"), inst.get("ip_version")) == ("ac_u2245", "1.1.1")):
            # Independent C0 low/high OUT=SYNC/FLEN0 disable holdouts.
            lines += ['    observedSyncOutputHold: true']
        if model == "PP_Tc" and inst["params"].get("MASTER_SLAVE_MODE") == "1":
            # A COUNT32 pair's even TC: its odd partner reports SLAVE
            n = int(re.sub(r"\D", "", inst["name"]))
            lines += [f'    client: "tc{n + 1}"']
        if model in ("PP_Tcc", "PP_Pic32cTcc"):            # sam7: PIC32CZ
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
            if model == "PP_Tcc" and inst["name"] == "TCC0" and dev["device"]["name"].lower() == "pic32cm5164jh01048" and revision == 2:
                lines += ['    bufferCommandWait: true']
            if (model == "PP_Tcc" and dev["device"]["name"].lower() == "pic32cm5164jh01048" and revision == 2 and
                    (inst.get("ip"), inst.get("ip_version")) == ("tcc_u2213", "4a0")):
                # Measured native-width reads/writes to absent WEXCTRL/PATT.
                lines += [f"    observedMissingRegisterPacId: {inst['pac_id']}"]
        if model in ("PP_Evsys", "PP_Evsys5x",           # [e5x] U2504 too
                     "PP_EvsysU2208"):                  # samdc: U2208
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
            if dev["device"]["name"].lower() == "pic32cm5164jh01048":
                lines += ["    ecc: true"]
                if revision == 2:
                    # Measured on the exact C0 part: captures still update
                    # during injection, but FLTCAP flags only capture-only mode.
                    lines += ["    captureFlagOnInjection: false"]
                    lines += ["    protectedWriteBusError: false", "    protectFaultMode: false"]
                    # Independent DF and last-main-row counter/SERR/kind
                    # holdouts. Other parts/revisions retain both defaults.
                    lines += ["    dataCounterGatedSerr: true"]
                    lines += ["    mainCounterGatedSerr: true"]
                    # One observed C0 board at room temperature/USB power.
                    # Nominals for DF row 0 and the last main row, not a
                    # cell-by-cell program-pulse or PVT timing simulation.
                    times = selected_nvm_timing['commands_ns'] if selected_nvm_timing else NOMINAL_NS
                    lines += [f"    {key}: {value}" for key, value in times.items()]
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
            if dev["device"]["name"].lower() == "pic32cm5164jh01048" and revision == 2:
                lines += ['    localEnableProtection: true']
                if inst.get("ip") == "ccl_u2225" and inst.get("ip_version") == "2.0.0":
                    lines += ['    observedEventInputs: true']
                    lines += ['    observedPacAccess: true']
                    sercoms = [i for i in dev['instances'] if re.fullmatch(r'SERCOM\d+', i['name'])]
                    if len(sercoms) == 6 and all((i.get('ip'), i.get('ip_version')) == ('sercom_u2201', '3.1.1') for i in sercoms):
                        lines += ['    sercomCount: 6']
        if model == "PP_Gclk":
            # Standby's channel users, the family's GENCTRL.SRC numbering
            lines += [f'    standby: "{",".join(standby_users(dev))}"', *gclk_params(dev)]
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
        # -- group sam7: a PIC32CZ RTC's, TCC's and SERCOM's lines
        if model == "PP_Pic32cRtc" and irq and irq.get("lines", 1) == 4:
            wire = [f"    Line{k} -> nvic@{irq['line'] + k}" for k in range(4)]
        if model == "PP_Pic32cTcc" and irq and irq.get("lines", 1) > 1:
            lines += [f"    lines: {min(irq['lines'], 10)}"]
            wire = [f"    Line{k} -> nvic@{irq['line'] + k}"
                    for k in range(min(irq["lines"], 10))]
        if model == "PP_Pic32cSercom" and irq and irq.get("lines", 1) > 1:
            n = irq["lines"]
            lines += [f"    lines: {n}"]
            wire = [f"    Line{k} -> nvic@{irq['line'] + (k + n - 5 if k < 5 else n - 1 - k)}"
                    for k in range(n)]
        # -- end group sam7
        lines += tz_params(model, inst, dev, board, channels)      # group tz
        # samdc: the older clock generation's crystals, references, and the
        # WDT's and RTC's channels with the user row (pp-qemu's SoC)
        if model == "PP_Sysctrl":
            xtal = board.get("crystals", {})
            refs = {c["param"]: c["id"] for c in dev["gclk_channels"]
                    if c["instance"] == "SYSCTRL"}
            lines += [f"    xoscHz: {xtal.get('XOSC', 0)}",
                      f"    xosc32kHz: {xtal.get('XOSC32K', 0)}",
                      f"    dfllRef: {refs.get('GCLK_ID_DFLL48', -1)}",
                      f"    dpllRef: {refs.get('GCLK_ID_FDPLL', -1)}"]
        if model == "PP_GclkU2102":
            core = {i["name"]: i.get("gclk_core", -1) for i in dev["instances"]}
            user = next((m for m in dev["memory"] if m["type"] == "user_page"), None)
            lines += [f"    wdtChannel: {max(core.get('WDT', 0), 0)}",
                      f"    rtcChannel: {max(core.get('RTC', 0), 0)}",
                      f"    userWord: {_hex(nvm_word(user['base']) if user else fill)}"]
        if model in ("PP_AdcU2204", "PP_AcU2205"):
            # Each AIN's PORT pin (-1: none): the ADC's AIN0..19, the AC's 0..3
            pads = {s["index"]: _pin(s["pad"]) for s in dev["signals"]
                    if s["instance"] == inst["name"] and s["group"] == "AIN"
                    and re.fullmatch(r"P[A-Z][0-9]+", s["pad"])}
            n = 20 if model == "PP_AdcU2204" else 4
            lines += ['    ainPads: "' +
                      ",".join(str(pads.get(i, -1)) for i in range(n)) + '"']
        if model == "PP_WdtU2203":
            # Its reset configuration: the user row's first 64 bits
            user = next((m for m in dev["memory"] if m["type"] == "user_page"), None)
            base = user["base"] if user else 0x804000
            lines += [f"    userRow0: {_hex(nvm_word(base))}",
                      f"    userRow1: {_hex(nvm_word(base + 4))}"]
        if model == "PP_TcU2212" and inst["params"].get("MASTER") == "1":
            # A COUNT32 pair's even TC (MASTER): its odd partner reports SLAVE
            n = int(re.sub(r"\D", "", inst["name"]))
            lines += [f'    client: "tc{n + 1}"']
        # samdc: end
        # -- renode/pic32cm: the oscillator controllers and the GCLK sources
        # of each clock family
        lines += pic32cm_params(model, inst, dev, board, channels)
        # -- end renode/pic32cm
        lines += [*wire, ""]
        if divas_c0:
            lines += [f"{name}IO: Miscellaneous.PP_DivasIOBus @ sysbus {_hex(inst['alias']['base'])}",
                      f"    divas: {name}", ""]
    # samdc: the combiners of the shared interrupt lines
    for line, users in sorted(shared_lines.items()):
        # (renode/pic32cm's names: irq<line>)
        lines += [f"irq{line}: Miscellaneous.CombinedInput @ none",
                  f"    numberOfInputs: {len(users)}", f"    -> nvic@{line}", ""]
    if bz:                                                  # [bz] the pads
        groups = sum(1 for i in dev["instances"] if i["module"] == "GPIO")
        lines += [f"port: GPIOPort.PP_Port @ sysbus {_hex(BZ_PORT_BASE)}",
                  f"    groups: {groups}", ""]
        models.insert(1, MODELS / "PP_Port.cs")
        port = "port"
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
        # [bz] A switch with the board's own pull-up reads 1 while released
        # (pp-qemu's sw0-pullup; RenodeSession.press lets go to 1)
        setup += [f"sysbus.{port} Drive {_pin(b['pin'])} 1"
                  for b in board.get("buttons", []) if b.get("pullup") and b.get("pin")]
        setup += [f"sysbus.{port} Drive {_pin(pad)} 1"            # [e5x]
                  for pad in MACHINE_PULLUPS.get(board.get("machine", ""), [])]
        # Board-specified external bias, overridden by an active MCU output.
        # This digital approximation does not model resistor current/voltage.
        setup += [f"sysbus.{port} Drive {_pin(pull['pin'])} 1"
                  for pull in board.get("pullups", [])]
    # Wave 2: runtime carrier / Xplained Pro wing / Click composition via tools.pp.compose
    eff_clicks = dict(clicks or {})
    if carrier or wings:
        from tools.pp.compose import compose_board, PinmuxRouter
        # Normalize wings (list like ["atoled1-xpro"] or ["ext1=atoled1-xpro"] or dict)
        attachments: dict[str, str] = {}
        if isinstance(wings, dict):
            attachments = {str(k): str(v) for k, v in wings.items()}
        elif wings:
            for idx, w in enumerate(wings, start=1):
                if "=" in str(w):
                    slot, wid = str(w).split("=", 1)
                    attachments[slot.strip()] = wid.strip()
                else:
                    attachments[f"ext{idx}"] = str(w).strip()
        board_for_compose = json.loads(json.dumps(board))
        if attachments and not carrier:
            conns = board_for_compose.setdefault("connectors", {})
            for slot in attachments:
                conns.setdefault(slot, {"kind": "xpro_ext", "pin_map": {}})
        # Compose board + carrier + wings (Clicks are wired by click_entries below)
        asm = compose_board(board_for_compose, carrier=carrier, attachments=attachments or None)
        router = PinmuxRouter(dev)
        # Map resolved carrier/wing off-chip chips onto matching SERCOM/I2C/SPI Renode models
        chip_to_model = {
            "SSD1306": ("PP_Ssd1306I2c", "PP_Ssd1306", "PP_Ssd1306.cs", 0x3C, True),
            "MCP9808": ("PP_Mcp9808", None, "PP_Mcp9808.cs", 0x18, False),
            "MCP23008": ("PP_Mcp23017", None, "PP_Mcp23017.cs", 0x20, True),
            "MCP23017": ("PP_Mcp23017", None, "PP_Mcp23017.cs", 0x20, True),
            "AT24": ("PP_At24", None, "PP_At24.cs", 0x50, False),
            "ATECC608": ("PP_Atecc608", None, "PP_Atecc608.cs", 0x60, False),
            "ATECC508": ("PP_Atecc608", None, "PP_Atecc608.cs", 0x60, False),
            "BNO055": ("PP_Bno055", None, "PP_Bno055.cs", 0x28, False),
            "AT30TSE758": ("PP_At30tse758", None, "PP_At30tse758.cs", 0x4F, True),
            "AT30TS75": ("PP_At30tse758", None, "PP_At30tse758.cs", 0x48, True),
            "PAC193": ("PP_Pac193x", None, "PP_Pac193x.cs", 0x10, False),
            "PAC194": ("PP_Pac193x", None, "PP_Pac193x.cs", 0x10, False),
            "PAC195": ("PP_Pac193x", None, "PP_Pac193x.cs", 0x10, False),
            "MCP4725": ("PP_Mcp4725", None, "PP_Mcp4725.cs", 0x60, True),
            "MCP2518FD": (None, "PP_Mcp2518fd", "PP_Mcp2518fd.cs", 0, True),
            "MCP2517FD": (None, "PP_Mcp2518fd", "PP_Mcp2518fd.cs", 0, True),
            "ENC28J60": (None, "PP_Enc28j60", "PP_Enc28j60.cs", 0, True),
        }
        sercom_names = {i["name"].lower() for i in dev.get("instances", []) if i["module"] == "SERCOM"}
        used_i2c_addrs: set[tuple[str, int]] = set()
        spi_selects: dict[str, int] = {}
        if dgi:
            used_i2c_addrs.add((dgi["sercom"].lower(), int(dgi["address"], 0)))
        for part in asm.parts:
            chip_u = str(part.chip).upper()
            hit_spec = next((v for k, v in chip_to_model.items() if k in chip_u), None)
            if not hit_spec or part.bus not in ("i2c", "spi"):
                continue
            i2c_cls, spi_cls, cs_file, def_addr, needs_pad_dev = hit_spec
            cls_name = i2c_cls if part.bus == "i2c" else spi_cls
            if not cls_name:
                continue
            # Deduce SERCOM instance shared by the part's bus pads via ATDF signals
            bus_inst = None
            cand_sets = []
            for role in (("SDA", "SCL") if part.bus == "i2c" else ("MOSI", "SCK")):
                pad = part.pins.get(role)
                if pad:
                    cand_sets.append({inst.lower() for _, inst, _ in router.available_sercom_muxes(pad)})
            if cand_sets:
                shared = set.intersection(*cand_sets) & sercom_names
                if shared:
                    bus_inst = sorted(shared)[0]
            if not bus_inst and sercom_names:
                bus_inst = sorted(sercom_names)[0]
            if not bus_inst:
                continue
            pname = re.sub(r"\W", "_", f"addon_{part.id}").lower()
            addr = int(part.address) if part.address is not None else def_addr
            if part.bus == "i2c":
                if (bus_inst, addr) in used_i2c_addrs:
                    continue
                used_i2c_addrs.add((bus_inst, addr))
                lines += [f"{pname}: Miscellaneous.{cls_name} @ {bus_inst} {_hex(addr)}",
                          f"    address: {addr}", ""]
            else:
                spi_selects[bus_inst] = spi_selects.get(bus_inst, -1) + 1
                lines += [f"{pname}: Miscellaneous.{cls_name} @ {bus_inst} {spi_selects[bus_inst]}", ""]
            if needs_pad_dev and (MODELS / "PP_PadDevice.cs") not in models:
                models.append(MODELS / "PP_PadDevice.cs")
            stem = Path(cs_file).stem
            for dep in CLICK_DEPS.get(stem, []):
                dpath = MODELS / f"{dep}.cs"
                if dpath.is_file() and dpath not in models:
                    models.append(dpath)
            mpath = MODELS / cs_file
            if mpath.is_file() and mpath not in models:
                models.append(mpath)
            if port:
                for p_role, p_pad in part.pins.items():
                    if p_role in ("SDA", "SCL", "INT") and re.fullmatch(r"P[A-Z]\d+", str(p_pad)):
                        setup.append(f"sysbus.{port} Drive {_pin(p_pad)} 1")

    click_lines, click_paths, click_setup = click_entries(board, eff_clicks,
                                                          port or "port")
    lines += click_lines
    setup += click_setup
    ids = {c.get("id") if isinstance(c, dict) else c for c in eff_clicks.values()}
    for cid in sorted(ids & set(CLICK_MODELS)):
        for name in click_model_files(CLICK_MODELS[cid]):
            model = MODELS / f"{CLICK_FILES.get(name, name)}.cs"
            if model not in models:
                models.append(model)
    repl = out / f"{board_id}.repl"
    repl.write_text("\n".join(lines), encoding="utf-8")
    return Platform(repl, (console or "").lower(), pydev, models, port, tables,
                    setup, click_paths, nvm_timing=selected_nvm_timing)

#
# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
#
"""Scaffold a kit from its facts: py -m tools.pp.new_board playbooks/kits/<id>.yaml

A kit that is a chip, crystals, an LED, a switch and a VCOM differs from the
next in a page of facts. This writes what follows from those facts, so that
onboarding is reading the user guide:

  firmware/hello/boards/<fw>/    board.mk, board.h, board.c from a template
  firmware/hello/dfp/            the pack's startup and flash linker script
  firmware/avr-hello/boards/<fw>/  for an AVR kit, board.mk and board.h
  firmware/pic32m-hello/boards/<fw>/  for a PIC32 MIPS kit (arch: mips),
                                 board.mk, board.h and board.c (DEVCFGn)
  firmware/pic24-hello/boards/<fw>/  for a PIC24/dsPIC kit (arch: pic24),
                                 board.mk, kit.h and config.c
  firmware/pic18-hello/boards/<fw>/  for a PIC18 kit, board.mk, board.h and
                                 config.c (the chip's devices/<device>.json
                                 names the interrupt flags)
  firmware/pic16-hello/boards/<fw>/  for a PIC16 kit (arch: pic16), board.mk,
                                 board.h and board.c (configuration words)
  tools/pp_web/boards/<id>/      board.json, whose "kit" block makes it a
                                 machine (tools/pp/kits.py; art comes from
                                 the art tools), and whose "power" block
                                 is the bench layer's rails and limits
                                 (tools/bench; --power writes only that)
  profiles/<device>.yaml         when the chip is new
  generator/devices.txt, tools/pp/packs.py, scripts/fetch_packs.py
  pp-qemu                        when the chip is new: its SoC type and
                                 descriptor; not for a kit with "engine:
                                 renode" (Renode only: no pp-qemu model)

Re-running changes nothing that is in place: each step looks first. It does
not generate, build or test; see playbooks/onboard-board.md.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import struct
import textwrap
import zlib
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = Path(__file__).parent / "templates"
PACKS = Path(os.environ.get("PP_PACKS", Path.home() / ".mchp_packs"))
QEMU = Path(os.environ.get("PP_QEMU_SRC", "C:/pp/pp-qemu"))
ACTIVE = {"low": True, "high": False}
# Classic SAM: the peripheral ids of PIOA..PIOE (DS60001527J Table 14-1)
PIO_PIDS = {0: 10, 1: 11, 2: 12, 3: 16, 4: 17}


@dataclass
class Pin:
    group: int
    number: int
    name: str


# Families whose packs describe a chip in an EDC file (.PIC), not an ATDF
EDC_ARCHES = ("pic16", "pic18", "pic24")


def pin(name: str) -> Pin:
    m = re.fullmatch(r"P([A-E])(\d\d)", name)
    if not m:
        raise SystemExit(f"not a pin: {name}")
    return Pin(ord(m[1]) - ord("A"), int(m[2]), name)


def avr_pin(name: str) -> tuple[str, int]:
    """("F", 5) of "PF5": AVR pins have one digit."""
    m = re.fullmatch(r"P([A-G])(\d)", name)
    if not m:
        raise SystemExit(f"not an AVR pin: {name}")
    return m[1], int(m[2])


def pic_pin(name: str) -> tuple[str, int]:
    """("A", 2) of "RA2": PIC port pins."""
    m = re.fullmatch(r"R([A-F])(\d)", name)
    if not m:
        raise SystemExit(f"not a PIC pin: {name}")
    return m[1], int(m[2])


def pic18_pin(name: str) -> tuple[str, int]:
    """("F", 3) of "RF3"."""
    m = re.fullmatch(r"R([A-F])(\d)", name)
    if not m:
        raise SystemExit(f"not a PIC18 pin: {name}")
    return m[1], int(m[2])


def pic24_pin(name: str) -> tuple[str, int]:
    """("A", 8) of "PA08": PIC24 pads are named as the Arm kits' pads."""
    m = re.fullmatch(r"P([A-K])(\d\d)", name)
    if not m:
        raise SystemExit(f"not a PIC24 pad: {name}")
    return m[1], int(m[2])


def replace_keeping_eol(path: Path, old: str, new: str) -> None:
    text = path.read_bytes().decode("utf-8")
    if "\r\n" in text:
        old, new = (s.replace("\n", "\r\n") for s in (old, new))
    if old not in text:
        raise SystemExit(f"{path}: no {old!r}")
    path.write_bytes(text.replace(old, new, 1).encode("utf-8"))


def contains(path: Path, what: str) -> bool:
    return what in path.read_bytes().decode("utf-8")


def pack_dir(kit: dict) -> Path:
    return PACKS / "Microchip" / kit["dfp"]


def headers(kit: dict) -> tuple[str, str]:
    """The device header and its pin header, as text."""
    dev = kit["device"].lower().removeprefix("at")
    inc = pack_dir(kit) / "include"
    return ((inc / f"{dev}.h").read_text(encoding="utf-8"),
            (inc / "pio" / f"{dev}.h").read_text(encoding="utf-8")
            if (inc / "pio" / f"{dev}.h").is_file() else "")


def sercom_mux(pio: str, p: Pin, sercom: int) -> tuple[str, int]:
    """(MUX macro, pad) of @p on SERCOM @sercom."""
    m = re.search(rf"#define (MUX_{p.name}([A-N])_SERCOM{sercom}_PAD(\d))\b",
                  pio)
    if not m:
        raise SystemExit(f"{p.name} is not on SERCOM{sercom}")
    return m[1], int(m[3])


def vcom_values(kit: dict) -> dict[str, str]:
    """The tokens of a board template, all from the kit's facts and headers."""
    head, pio = headers(kit)
    vcom = kit["vcom"]
    n = vcom["sercom"]
    tx, rx = pin(vcom["tx"]), pin(vcom["rx"])
    tx_mux, tx_pad = sercom_mux(pio or head, tx, n)
    rx_mux, rx_pad = sercom_mux(pio or head, rx, n)
    if tx_pad not in (0, 2):
        raise SystemExit("TX must be on PAD0 or PAD2")
    txpo = tx_pad // 2
    irq = re.search(rf"SERCOM{n}(?:_0)?_IRQn\s*=\s*(\d+)", head)
    if not irq:
        raise SystemExit(f"no SERCOM{n}_IRQn in the device header")
    # One PMUX register holds an even and an odd pin; EV66Z56A's are apart
    writes: dict[tuple[int, int], list[str]] = {}
    for p, mux in ((tx, tx_mux), (rx, rx_mux)):
        field = "PMUXO" if p.number & 1 else "PMUXE"
        writes.setdefault((p.group, p.number >> 1), []).append(
            f"PORT_PMUX_{field}({mux})")
    pmux_writes = "\n".join(
        f"    PORT_REGS->GROUP[{group}].PORT_PMUX[{reg}] =\n        "
        + " |\n        ".join(sorted(values)) + ";"
        for (group, reg), values in writes.items())
    mclk_h = pack_dir(kit) / "include" / "component" / "mclk.h"
    mclk = mclk_h.read_text(encoding="utf-8") if mclk_h.is_file() else ""
    apb = re.search(rf"MCLK_(APB[A-D])MASK_SERCOM{n}_Msk", mclk)
    clocks = {}
    if kit.get("fbdiv"):
        # PLL0 runs GCLK0; GCLK1, half of it, runs the SERCOM
        clocks = {"CPU_MHZ": str(kit["cpu_hz"] // 1000000),
                  "FBDIV": str(kit["fbdiv"]), "POSTDIV": str(kit["postdiv"]),
                  "AVREG": str(kit["avreg"]),
                  "BAUD": str(65536 * (kit["cpu_hz"] // 2 - 16 * 115200)
                              // (kit["cpu_hz"] // 2))}
    return {
        **clocks,
        "APB": apb[1] if apb else "",
        "CTRLA5X": f"0x{0x40000006 | rx_pad << 20 | txpo << 16:08X}",
        "NAME": kit["name"], "ID": kit["id"], "VCOM": str(n),
        "TX_GROUP": str(tx.group), "TX_PIN": str(tx.number),
        "RX_GROUP": str(rx.group), "RX_PIN": str(rx.number),
        "PMUX_WRITES": pmux_writes,
        "LED_PIN": str(pin(kit["led"]["pin"]).number),
        "TX_PAD": str(tx_pad), "RX_PAD": str(rx_pad), "RXPO": str(rx_pad),
        "TXPO": str(txpo), "IRQ": irq[1],
        "CTRLA": f"0x{0x40000106 | rx_pad << 20 | txpo << 16:08X}",
    }


VCOM_USART_INIT = """    VCOM_USART->US_CR = US_CR_USART_RSTRX_Msk | US_CR_USART_RSTTX_Msk |
                        US_CR_USART_RSTSTA_Msk;
    VCOM_USART->US_CR = US_CR_USART_TXEN_Msk | US_CR_USART_RXEN_Msk;
    VCOM_USART->US_MR = US_MR_USART_USCLKS_MCK | US_MR_USART_CHRL_8_BIT |
                        US_MR_USART_PAR_NO | US_MR_USART_NBSTOP_1_BIT |
                        US_MR_USART_OVER(0);
    VCOM_USART->US_BRGR = US_BRGR_CD(VCOM_CD);"""
VCOM_USART_REPORT = """    put_checked("MR", VCOM_USART->US_MR,
                US_MR_USART_CHRL_8_BIT | US_MR_USART_PAR_NO, 8);
    put_checked("BRGR", VCOM_USART->US_BRGR, VCOM_CD, 8);"""
VCOM_UART_INIT = """    VCOM_USART->UART_CR = UART_CR_RSTRX_Msk | UART_CR_RSTTX_Msk |
                          UART_CR_RSTSTA_Msk;
    VCOM_USART->UART_CR = UART_CR_TXEN_Msk | UART_CR_RXEN_Msk;
    VCOM_USART->UART_MR = UART_MR_BRSRCCK_PERIPH_CLK | UART_MR_PAR_NO;
    VCOM_USART->UART_BRGR = UART_BRGR_CD(VCOM_CD);"""
VCOM_UART_REPORT = """    put_checked("MR", VCOM_USART->UART_MR, UART_MR_PAR_NO, 8);
    put_checked("BRGR", VCOM_USART->UART_BRGR, VCOM_CD, 8);"""


def sam_vcom(kit: dict) -> str:
    """The instance on the debugger's serial port: USART1, UART1"""
    v = kit["vcom"]
    if "uart" in v:
        return f"UART{v['uart']}"
    return f"USART{v['flexcom'] if 'flexcom' in v else v['usart']}"


def sam_values(kit: dict) -> dict[str, str]:
    """The tokens of tools/pp/templates/board_sam7.c."""
    vcom = kit["vcom"]
    tx, rx, led, sw = (pin(vcom["tx"]), pin(vcom["rx"]), pin(kit["led"]["pin"]),
                       pin(kit["sw"]["pin"]))
    pios = {p.group for p in (tx, rx, led, sw)}
    pio_pids = kit.get("pio_pids", PIO_PIDS)
    pids = [pio_pids[g] for g in sorted(pios)] + [vcom["pid"]]
    sysio = sum(1 << p.number for p in (tx, rx, led, sw)
                if p.group == 1 and p.number in (4, 5, 6, 7, 12))
    mck = kit["plla_hz"] // 2
    if "flexcom" in vcom:
        mck *= 2                    # no MDIV on a G55
    func = {"A": (0, 0), "B": (1, 0), "C": (0, 1), "D": (1, 1)}
    return {
        "NAME": kit["name"], "ID": kit["id"],
        "VCOM_N": str(vcom.get("flexcom", "")),
        "PLLA_MHZ": str(kit["plla_hz"] // 1000000),
        "PLLA_MULA": str(kit["plla_hz"] // 12000000 - 1),
        "VCOM_CD": str(mck // (16 * 115200)),
        "PCER0": f"0x{sum(1 << p for p in pids):X}",
        "SYSIO": f"0x{sysio:X}",
        "TX_PIO": f"PIO{'ABCDE'[tx.group]}_REGS", "TX_PIN": str(tx.number),
        "RX_PIO": f"PIO{'ABCDE'[rx.group]}_REGS", "RX_PIN": str(rx.number),
        "TX_SR0": str(func[vcom["tx_func"]][0]),
        "TX_SR1": str(func[vcom["tx_func"]][1]),
        "RX_SR0": str(func[vcom["rx_func"]][0]),
        "RX_SR1": str(func[vcom["rx_func"]][1]),
        "VCOM_INIT": VCOM_UART_INIT if "uart" in vcom else VCOM_USART_INIT,
        "VCOM_REPORT": VCOM_UART_REPORT if "uart" in vcom else VCOM_USART_REPORT,
    }


def fill(template: str, values: dict[str, str]) -> str:
    text = (TEMPLATES / template).read_text(encoding="utf-8")
    for key, value in values.items():
        text = text.replace(f"@{key}@", value)
    left = re.search(r"@[A-Z_0-9]+@", text)
    if left:
        raise SystemExit(f"{template}: no value for {left[0]}")
    return text


def sam_firmware(kit: dict) -> None:
    """board.mk, board.h, board.c of a classic SAM kit (kit "sam": true)"""
    out = ROOT / "firmware" / "hello" / "boards" / kit["firmware"]
    out.mkdir(parents=True, exist_ok=True)
    dev = kit["device"].lower().removeprefix("at")
    led, sw = pin(kit["led"]["pin"]), pin(kit["sw"]["pin"])
    vcom = sam_vcom(kit)
    if "uart" in kit["vcom"]:
        sr, srb, thr, ier, idr = ("UART_SR", "UART_SR", "UART_THR", "UART_IER",
                                  "UART_IDR")
    elif "flexcom" in kit["vcom"]:
        sr, srb, thr, ier, idr = ("US_CSR", "US_CSR", "US_THR", "US_IER",
                                  "US_IDR")
    else:
        sr, srb, thr, ier, idr = ("US_CSR", "US_CSR_USART", "US_THR",
                                  "US_IER_USART", "US_IDR_USART")
    ier_reg = ier.split("_USART")[0]
    idr_reg = idr.split("_USART")[0]
    irq = (f"FLEXCOM{kit['vcom']['flexcom']}" if "flexcom" in kit["vcom"]
           else vcom)
    mhz, kb = kit["plla_hz"] // 2, kit.get("sram_kb")
    (out / "board.mk").write_text(
        f"# {kit['name']} ({kit['kit']})\n"
        f"DEVICE       := {dev}\n"
        f"DFP_DIR      := {kit['dfp']}\n"
        f"# {kit['core']}; the hello image keeps to integer code\n"
        f"ARCH         := {kit['arch']}\n"
        f"CMSIS_CORE   := {kit['cmsis_core']}\n"
        + (f"# The DFP's script puts RAM at 0, the ITCM: this kit's data goes "
           f"in\n# the SRAM, which needs no GPNVM setting\n"
           f"BOARD_LDFLAGS := -Wl,--defsym=RAM_ORIGIN=0x{kit['sram_base']:X} "
           f"-Wl,--defsym=RAM_LENGTH=0x{kb * 1024:X}\n" if kb else "") +
        f"VCOM_IRQ     := {kit['vcom']['pid']}\n"
        f"VCOM_HANDLER := {irq}_Handler\n", newline="\n")
    pio = lambda p: f"PIO{'ABCDE'[p.group]}_REGS"
    on, off = ("SODR", "CODR") if not ACTIVE[kit["led"]["active"]] else (
        "CODR", "SODR")
    (out / "board.h").write_text(f"""/*
 * {kit['name']} ({kit['kit']}) wiring for the hello image, generated by
 * tools/pp/new_board.py from playbooks/kits/{kit['id']}.yaml.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#ifndef BOARD_H
#define BOARD_H

#include "{dev}.h"

#define BOARD_BANNER     "{kit['device']} on {kit['name']} ({kit['kit']})"
#define BOARD_DID_EXPECTED  "(expected {kit['did_note']})"
#define BOARD_CIDR          {kit['did_note']}U
#define BOARD_HAS_IDENTITY

/* {kit['guide']}: VCOM on {vcom}, LED0 on {led.name}, SW0 on {sw.name}. */
#define VCOM_USART          {vcom}_REGS
#define VCOM_IRQn           {irq}_IRQn
#define VCOM_Handler        {irq}_Handler
#define VCOM_HANDLER_NAME   "{irq}_Handler"
#define VCOM_IRQ_LABEL      "irq{kit['vcom']['pid']}"
#define VCOM_TX_READY() \\
    ((VCOM_USART->{sr} & {srb}_TXRDY_Msk) != 0U)
#define VCOM_TX_DONE() \\
    ((VCOM_USART->{sr} & {srb}_TXEMPTY_Msk) != 0U)
#define VCOM_PUT(c)         (VCOM_USART->{thr} = (uint8_t)(c))
#define VCOM_TX_IRQ_ON()    (VCOM_USART->{ier_reg} = {ier}_TXRDY_Msk)
#define VCOM_TX_IRQ_OFF()   (VCOM_USART->{idr_reg} = {idr}_TXRDY_Msk)

#define LED0_PIO            {pio(led)}
#define LED0_MASK           (1U << {led.number}U)
#define SW0_PIO             {pio(sw)}
#define SW0_MASK            (1U << {sw.number}U)
#define LED0_ON()           (LED0_PIO->PIO_{on} = LED0_MASK)
#define LED0_OFF()          (LED0_PIO->PIO_{off} = LED0_MASK)
#define LED0_TOGGLE() do {{                                       \\
        if ((LED0_PIO->PIO_ODSR & LED0_MASK) != 0U) {{            \\
            LED0_PIO->PIO_CODR = LED0_MASK;                      \\
        }} else {{                                                 \\
            LED0_PIO->PIO_SODR = LED0_MASK;                      \\
        }}                                                        \\
    }} while (0)
#define LED0_INIT() do {{                                         \\
        LED0_PIO->PIO_PER = LED0_MASK;                           \\
        LED0_PIO->PIO_OER = LED0_MASK;                           \\
    }} while (0)
#define SW0_INIT() do {{                                          \\
        SW0_PIO->PIO_PER = SW0_MASK;                             \\
        SW0_PIO->PIO_ODR = SW0_MASK;                             \\
        SW0_PIO->PIO_PUER = SW0_MASK;                            \\
    }} while (0)
#define SW0_PRESSED()       ((SW0_PIO->PIO_PDSR & SW0_MASK) == 0U)

/* PLLA drives the core; see board.c. */
#define CPU_CLOCK_HZ        {kit['plla_hz']}U

#endif /* BOARD_H */
""", newline="\n")
    (out / "board.c").write_text(fill(kit["template"], sam_values(kit)),
                                 newline="\n")
    gcc = pack_dir(kit) / "gcc" / "gcc"
    dfp = ROOT / "firmware" / "hello" / "dfp"
    for name in (f"startup_{dev}.c", f"{dev}_flash.ld"):
        if not (dfp / name).is_file():
            shutil.copy(gcc / name, dfp / name)


def bz_firmware(kit: dict) -> None:
    """WBZ45x: PIC32 clocks and pins; kit["vcom"] says what Harmony routes"""
    out = ROOT / "firmware" / "hello" / "boards" / kit["firmware"]
    out.mkdir(parents=True, exist_ok=True)
    dev = kit["device"].lower()
    vcom = kit["vcom"]
    n, led, sw = vcom["sercom"], pin(kit["led"]["pin"]), pin(kit["sw"]["pin"])
    head = headers(kit)[0]
    irq = re.search(rf"SERCOM{n}_IRQn\s*=\s*(\d+)", head)
    if not irq:
        raise SystemExit(f"no SERCOM{n}_IRQn in the device header")
    # Each SERCOM pair's nibble of CFGPCLKGEN1: enabled, REFO1
    pclkgen = 0x9 << (12 if n < 2 else 16)
    # PMD3: Harmony's 0x7FFF with the SERCOM's disable bit clear
    pmd3 = 0x7FFF & ~(1 << n)
    values = {
        "NAME": kit["name"], "ID": kit["id"], "IRQ": irq[1],
        "PCLKGEN1": f"0x{pclkgen:X}", "PMD3": f"0x{pmd3:X}",
        "PIN_IN": vcom["pin_in"], "PIN_IN_VALUE": str(vcom["pin_in_value"]),
        "RP_OUT": vcom["rp_out"], "RP_OUT_VALUE": str(vcom["rp_out_value"]),
        "TX_PAD": str(vcom["tx_pad"]), "RX_PAD": str(vcom["rx_pad"]),
        "TXPO": str(vcom["tx_pad"] // 2), "RXPO": str(vcom["rx_pad"]),
        "CTRLA": f"0x{0x40000106 | vcom['rx_pad'] << 20 | (vcom['tx_pad'] // 2) << 16:08X}",
    }
    (out / "board.mk").write_text(
        f"# {kit['name']} ({kit['kit']})\n"
        f"DEVICE       := {dev}\n"
        f"DFP_DIR      := {kit['dfp']}\n"
        "# Cortex-M4F; the hello image keeps to integer code\n"
        "ARCH         := -mcpu=cortex-m4 -mthumb -mfloat-abi=soft\n"
        "CMSIS_CORE   := core_cm4.h\n"
        f"VCOM_IRQ     := {irq[1]}\n"
        f"VCOM_HANDLER := SERCOM{n}_Handler\n" + (
            f"BOARD_LDFLAGS := {kit['ldflags']}\n"
            if "ldflags" in kit else ""), newline="\n")
    high = "" if ACTIVE[kit["led"]["active"]] else (
        "#define LED0_ACTIVE_HIGH\n")
    (out / "board.h").write_text(f"""/*
 * {kit['name']} ({kit['kit']}) wiring for the hello image, generated by
 * tools/pp/new_board.py from playbooks/kits/{kit['id']}.yaml.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#ifndef BOARD_H
#define BOARD_H

#include "{dev}.h"

#define BOARD_BANNER     "{kit['device']} on {kit['name']} ({kit['kit']})"
#define BOARD_DID_EXPECTED  "(expected {kit['did_note']})"

/* No SAM NVM rows on this family: no serial number or calibration to print */
#define BOARD_NO_NVM_ROWS

/*
 * {kit['guide']}: LED0 on {led.name}, SW0 on {sw.name}. {vcom['note']}
 */
#define VCOM_USART          (&SERCOM{n}_REGS->USART_INT)
#define VCOM_IRQn           SERCOM{n}_IRQn
#define VCOM_Handler        SERCOM{n}_Handler
#define VCOM_HANDLER_NAME   "SERCOM{n}_Handler"
#define VCOM_IRQ_LABEL      "irq{irq[1]}"
#define BOARD_PIC32_GPIO
#define LED0_GPIO           GPIO{"ABCDE"[led.group]}_REGS
#define LED0_MASK           (1U << {led.number}U)
{high}#define SW0_GPIO            GPIO{"ABCDE"[sw.group]}_REGS
#define SW0_PIN             {sw.number}U

/* SPLL_CLK1 drives SYS_CLK once sys_initialize() returns. */
#define CPU_CLOCK_HZ        {kit.get('cpu_hz', 64000000)}U

#endif /* BOARD_H */
""", newline="\n")
    (out / "board.c").write_text(fill(kit["template"], values), newline="\n")
    gcc = pack_dir(kit) / "gcc" / "gcc"
    dfp = ROOT / "firmware" / "hello" / "dfp"
    for name in (f"startup_{dev}.c", f"{dev}_flash.ld"):
        if not (dfp / name).is_file():
            shutil.copy(gcc / name, dfp / name)


def fix_linker_script(path: Path) -> None:
    """The PIC32CM-LE and -LS packs' scripts define the region "rom" twice,
    the second time for the ROM segment at 0x00830000, and that one wins:
    the code would link there, outside the flash. Keep the first."""
    text = path.read_bytes().decode("utf-8")
    fixed = re.sub(r"^ *rom +\(rw!x\) *: ORIGIN = 0x00830000.*\n", "", text,
                   flags=re.M)
    if fixed == text:
        return
    fixed = re.sub(r"^ *rom +PT_LOAD.*\n", "", fixed, flags=re.M)
    fixed = re.sub(r"^ *\.rom :\n *\{\n.*\n *\} > rom :rom\n", "", fixed,
                   flags=re.M)
    path.write_bytes(fixed.encode("utf-8"))


def firmware(kit: dict) -> None:
    if kit.get("sam"):
        sam_firmware(kit)
        return
    if kit["template"].startswith("board_bz"):
        bz_firmware(kit)
        return
    out = ROOT / "firmware" / "hello" / "boards" / kit["firmware"]
    out.mkdir(parents=True, exist_ok=True)
    dev = kit["device"].lower().removeprefix("at")
    values = vcom_values(kit)
    n, led, sw = kit["vcom"]["sercom"], pin(kit["led"]["pin"]), pin(kit["sw"]["pin"])
    same5x = kit["template"] == "board_same5x.c"
    # board_pic32cm_sg.c: the same chips behind a Cortex-M23, whose pack
    # names the USART view USART, not USART_INT
    pic32c = kit["template"].startswith("board_pic32c")
    usart = "USART" if kit["template"] == "board_pic32cm_sg.c" else "USART_INT"
    m23 = kit["core"] == "Cortex-M23"
    # The DRE line on a SAM D5x/E5x, PIC32CK, PIC32CZ and the Cortex-M23s
    line = "_0" if same5x or pic32c or m23 else ""
    # kit["cpu"] may be QEMU's cortex-m23-tz: the compiler has no such core
    cpu = "cortex-m23" if m23 else kit.get(
        "cpu", "cortex-m4" if same5x else None)
    arch = ("ARCH         := -mcpu=cortex-m23 -mthumb\n"
            "CMSIS_CORE   := core_cm23.h\n" if m23 else
            f"# {kit['core']}; the hello image keeps to integer code\n"
            f"ARCH         := -mcpu={cpu} -mthumb -mfloat-abi=soft\n"
            f"CMSIS_CORE   := core_{cpu.replace('cortex-m', 'cm')}.h\n"
            if cpu else "")
    if pic32c:
        # The pack's script takes the external bus for RAM: use the SRAM
        ram = kit.get("ram", {"origin": 0x20000000, "length": 0x80000})
        arch += (f"BOARD_LDFLAGS := -Wl,--defsym=RAM_ORIGIN={ram['origin']:#x} "
                 f"-Wl,--defsym=RAM_LENGTH={ram['length']:#x}\n")
    (out / "board.mk").write_text(
        f"# {kit['name']} ({kit['kit']})\n"
        f"DEVICE       := {dev}\n"
        f"DFP_DIR      := {kit['dfp']}\n{arch}"
        f"VCOM_IRQ     := {values['IRQ']}\n"
        f"VCOM_HANDLER := SERCOM{n}{line}_Handler\n", newline="\n")
    high = "" if ACTIVE[kit["led"]["active"]] else (
        "#define LED0_ACTIVE_HIGH\n")
    if same5x:
        tail = """/* Serial number words and the software calibration area (DS60001507) */
#define BOARD_SERIAL_ADDRS  { 0x008061FCU, 0x00806010U, 0x00806014U, \\
                              0x00806018U }
#define BOARD_CALROW_ADDR   SW0_ADDR

/* DPLL0 at 120 MHz drives GCLK0 once sys_initialize() returns. */
#define CPU_CLOCK_HZ        120000000U
"""
    elif kit["template"] == "board_u2100.c":
        # SERCOM U2201 1.x: STATUS.SYNCBUSY, and CTRLA has no SAMPR
        v1 = kit.get("sercom_v1")
        tail = ("""/* The software calibration area (DS40001882H 10.3.2) */
#define BOARD_CALROW_ADDR   0x00806020U

/* GCLK0 runs from the DFLL48M once sys_initialize() returns. */
#define CPU_CLOCK_HZ        48000000U

/* The USART's synchronization and its 16x sampling */
""" + ("""#define VCOM_SYNC_BUSY(u)   (((u)->SERCOM_STATUS & \\
                              SERCOM_USART_INT_STATUS_SYNCBUSY_Msk) != 0U)
#define VCOM_CTRLA_SAMPR    0U
""" if v1 else """#define VCOM_SYNC_BUSY(u)   ((u)->SERCOM_SYNCBUSY != 0U)
#define VCOM_CTRLA_SAMPR    SERCOM_USART_INT_CTRLA_SAMPR(0U)
"""))
    elif pic32c:
        tail = f"""/* The unique ID words and the start of CAL OTP (data sheet) */
#define BOARD_SERIAL_ADDRS  {{ 0x0A0071E0U, 0x0A0071E4U, 0x0A0071E8U, \\
                              0x0A0071ECU }}
#define BOARD_CALROW_ADDR   0x0A007000U

/* PLL0 drives GCLK0 once sys_initialize() returns. */
#define CPU_CLOCK_HZ        {kit['cpu_hz']}U
"""
        if m23:
            tail += ("\n/* MPU regions (Cortex-M23 configuration in the data "
                     "sheet) */\n"
                     f"#define BOARD_MPU_REGIONS   {kit['mpu_regions']}U\n")
        if usart == "USART":
            tail += """
/* The pack's USART names (src/console.c has the USART_INT ones) */
#define VCOM_TX_READY() \\
    ((VCOM_USART->SERCOM_INTFLAG & SERCOM_USART_INTFLAG_DRE_Msk) != 0U)
#define VCOM_TX_DONE() \\
    ((VCOM_USART->SERCOM_INTFLAG & SERCOM_USART_INTFLAG_TXC_Msk) != 0U)
#define VCOM_PUT(c)         (VCOM_USART->SERCOM_DATA = (uint8_t)(c))
#define VCOM_TX_IRQ_ON() \\
    (VCOM_USART->SERCOM_INTENSET = SERCOM_USART_INTENSET_DRE_Msk)
#define VCOM_TX_IRQ_OFF() \\
    (VCOM_USART->SERCOM_INTENCLR = SERCOM_USART_INTENCLR_DRE_Msk)

/* DSU.DID calls the die revision VER here */
#ifndef DSU_DID_REVISION_Msk
#define DSU_DID_REVISION_Msk DSU_DID_VER_Msk
#endif
"""
    else:
        test = pin(kit["test_pin"]["pin"])
        cal = ("/* The software calibration row (DS60001513J 10.2.2) */\n"
               "#define BOARD_CALROW_ADDR   0x00806020U\n\n"
               "/* MPU regions (table 11-1 of the data sheet) */\n"
               f"#define BOARD_MPU_REGIONS   {kit['mpu_regions']}U\n\n"
               if m23 else "")
        tail = f"""{cal}/* GCLK0 runs from {kit.get('cpu_source', 'OSC48M divided by 1')} once sys_initialize() returns. */
#define CPU_CLOCK_HZ        {kit.get('cpu_hz', 48000000)}U

/* Peripheral tests: a free pin whose function A is EXTINT TEST_EXTINT */
#define TEST_PIN_GROUP      (&PORT_REGS->GROUP[{test.group}])
#define TEST_PIN            {test.number}U
#define TEST_EXTINT         {kit['test_pin']['extint']}U
"""
    (out / "board.h").write_text(f"""/*
 * {kit['name']} ({kit['kit']}) wiring for the hello image, generated by
 * tools/pp/new_board.py from playbooks/kits/{kit['id']}.yaml.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#ifndef BOARD_H
#define BOARD_H

#include "{dev}.h"

#define BOARD_BANNER     "{kit['device']} on {kit['name']} ({kit['kit']})"
#define BOARD_DID_EXPECTED  "(expected {kit['did_note']})"

/* {kit['guide']}: VCOM on SERCOM{n}, LED0 on {led.name}, SW0 on {sw.name}. */
#define VCOM_USART          (&SERCOM{n}_REGS->{usart})
#define VCOM_IRQn           SERCOM{n}{line}_IRQn
#define VCOM_Handler        SERCOM{n}{line}_Handler
#define VCOM_HANDLER_NAME   "SERCOM{n}{line}_Handler"
#define VCOM_IRQ_LABEL      "irq{values['IRQ']}"
#define LED0_GROUP          (&PORT_REGS->GROUP[{led.group}])
#define LED0_MASK           PORT_{led.name}
{high}#define SW0_GROUP           (&PORT_REGS->GROUP[{sw.group}])
#define SW0_PIN             {sw.number}U

{tail}
#endif /* BOARD_H */
""", newline="\n")
    (out / "board.c").write_text(fill(kit["template"], values), newline="\n")
    gcc = pack_dir(kit) / "gcc" / "gcc"
    if not gcc.is_dir():
        gcc = pack_dir(kit).parent / "gcc" / "gcc"
    dfp = ROOT / "firmware" / "hello" / "dfp"
    for name in (f"startup_{dev}.c", f"{dev}_flash.ld"):
        if not (dfp / name).is_file():
            shutil.copy(gcc / name, dfp / name)
            if name.endswith(".ld"):
                fix_linker_script(dfp / name)


def avr_firmware(kit: dict) -> None:
    """board.mk and board.h of firmware/avr-hello: see its Makefile."""
    out = ROOT / "firmware" / "avr-hello" / "boards" / kit["firmware"]
    out.mkdir(parents=True, exist_ok=True)
    dev = kit["device"].lower()
    (out / "board.mk").write_text(
        f"# {kit['name']} ({kit['kit']})\n"
        f"DEVICE  := {dev}\n"
        f"DFP_DIR := {kit['dfp']}\n", newline="\n")
    led_g, led_n = avr_pin(kit["led"]["pin"])
    sw_g, sw_n = avr_pin(kit["sw"]["pin"])
    tx_g, tx_n = avr_pin(kit["vcom"]["tx"])
    rx_g, rx_n = avr_pin(kit["vcom"]["rx"])
    route = kit["vcom"].get("route")
    n = kit["vcom"]["usart"]
    (out / "board.h").write_text(f"""/*
 * {kit['name']} ({kit['kit']}) wiring for avr-hello, generated by
 * tools/pp/new_board.py from playbooks/kits/{kit['id']}.yaml.
 *
 * {kit['guide']}.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#ifndef AVR_HELLO_KIT_BOARD_H
#define AVR_HELLO_KIT_BOARD_H

#define F_CPU {kit['cpu_hz']}UL

#include <avr/io.h>

#define BOARD_BANNER    "{kit['device']} on {kit['name']} ({kit['kit']})"

/* LED0: P{led_g}{led_n}, active {kit['led']['active']}. SW0: P{sw_g}{sw_n} to ground. */
#define LED0_PORT       PORT{led_g}
#define LED0_bm         PIN{led_n}_bm
{'#define LED0_ACTIVE_HIGH' + chr(10) if not ACTIVE[kit['led']['active']] else ''}#define SW0_PORT        PORT{sw_g}
#define SW0_bm          PIN{sw_n}_bm
#define SW0_PINCTRL     PORT{sw_g}.PIN{sw_n}CTRL

/* Virtual COM port: USART{n}, TX on P{tx_g}{tx_n}, RX on P{rx_g}{rx_n}, 115200 8N1 */
#define VCOM_USART      USART{n}
#define VCOM_TX_PORT    PORT{tx_g}
#define VCOM_TX_bm      PIN{tx_n}_bm
{'#define VCOM_ROUTE()    (' + route + ')' + chr(10) if route else ''}
#endif /* AVR_HELLO_KIT_BOARD_H */
""", newline="\n")


def mips_pin(name: str) -> tuple[str, int]:
    """("E", 4) of "PE04" (RE4); PIC32MZ ports go on to K"""
    m = re.fullmatch(r"P([A-K])(\d\d)", name)
    if not m:
        raise SystemExit(f"not a pin: {name}")
    return m[1], int(m[2])


def mips_firmware(kit: dict) -> None:
    """board.mk, board.h and board.c of firmware/pic32m-hello"""
    out = ROOT / "firmware" / "pic32m-hello" / "boards" / kit["firmware"]
    out.mkdir(parents=True, exist_ok=True)
    (out / "board.mk").write_text(
        f"# {kit['name']} ({kit['kit']})\n"
        f"DEVICE  := {kit['device'].removeprefix('PIC')}\n"
        f"DFP_DIR := {kit['dfp']}\n", newline="\n")
    led_g, led_n = mips_pin(kit["led"]["pin"])
    sw_g, sw_n = mips_pin(kit["sw"]["pin"])
    vcom = kit["vcom"]
    n = vcom["uart"]
    on, off = ("SET", "CLR") if not ACTIVE[kit["led"]["active"]] else (
        "CLR", "SET")
    (out / "board.h").write_text(f"""/*
 * {kit['name']} ({kit['kit']}) wiring for pic32m-hello, generated by
 * tools/pp/new_board.py from playbooks/kits/{kit['id']}.yaml.
 *
 * {kit['guide']}: LED0 on R{led_g}{led_n} (active {kit['led']['active']}), SW0 on
 * R{sw_g}{sw_n}; the console is UART{n}, TX on {vcom['tx']}, RX on {vcom['rx']}.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#ifndef BOARD_H
#define BOARD_H

#include <xc.h>

#define BOARD_BANNER    "{kit['device']} on {kit['name']} ({kit['kit']})"

/* board.c's configuration words */
#define SYSCLK_HZ       {kit['sysclk_hz']}UL
#define PBCLK_HZ        {kit['pbclk_hz']}UL

#define LED0_LATINV     LAT{led_g}INV
#define LED0_TRISCLR    TRIS{led_g}CLR
#define LED0_ANSELCLR   ANSEL{led_g}CLR
#define LED0_MASK       (1U << {led_n})
#define LED0_ON()       (LAT{led_g}{on} = LED0_MASK)
#define LED0_OFF()      (LAT{led_g}{off} = LED0_MASK)
#define SW0_PORT        PORT{sw_g}
#define SW0_TRISSET     TRIS{sw_g}SET
#define SW0_ANSELCLR    ANSEL{sw_g}CLR
#define SW0_MASK        (1U << {sw_n})

/* Console: UART{n}; its pins through the peripheral pin select */
#define CONSOLE_PPS()   do {{ {vcom['pps']}; }} while (0)
#define CONSOLE_MODE    U{n}MODE
#define CONSOLE_STA     U{n}STA
#define CONSOLE_BRG     U{n}BRG
#define CONSOLE_TXREG   U{n}TXREG

#endif /* BOARD_H */
""", newline="\n")
    pragmas = "".join(f"#pragma config {c}\n" for c in kit["config"])
    (out / "board.c").write_text(f"""/*
 * {kit['name']} ({kit['kit']}): configuration words, generated by
 * tools/pp/new_board.py from playbooks/kits/{kit['id']}.yaml.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "board.h"

{pragmas}""", newline="\n")


def mips_qemu_soc(kit: dict) -> None:
    """The SoC type of a PIC32 MIPS device (hw/mips/pic32m_soc.c)."""
    dev = kit["device"].lower()
    typ = f"TYPE_{kit['device'].upper()}_SOC"
    head = QEMU / "include" / "hw" / "mips" / "pic32m_soc.h"
    if contains(head, typ):
        return
    (QEMU / "hw" / "mips" / f"{dev}.c").write_text(f"""/*
 * Microchip {kit['device']} device descriptor
 *
 * Peripheral Pretender: a personal project. AI-assisted code;
 * not for submission to upstream QEMU.
 *
 * The generated tables of one device live in their own translation unit:
 * devices with different versions of an IP define the same register
 * constants differently.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 */

#include "qemu/osdep.h"
#include "hw/mips/pic32m_soc.h"
#include "{dev}_device.h"

const MchpMipsDeviceInfo *const {dev}_info =
    &{dev}_device;
""", newline="\n")
    replace_keeping_eol(QEMU / "hw" / "mips" / "meson.build",
                        "  'pic32mx470f512h.c',\n",
                        f"  'pic32mx470f512h.c',\n  '{dev}.c',\n")
    replace_keeping_eol(head, '#define TYPE_PIC32MX470F512H_SOC',
                        f'#define {typ} "{dev}-soc"\n'
                        '#define TYPE_PIC32MX470F512H_SOC')
    replace_keeping_eol(head,
                        'extern const MchpMipsDeviceInfo *const '
                        'pic32mx470f512h_info;',
                        f'extern const MchpMipsDeviceInfo *const {dev}_info;\n'
                        'extern const MchpMipsDeviceInfo *const '
                        'pic32mx470f512h_info;')
    replace_keeping_eol(QEMU / "hw" / "mips" / "pic32m_soc.c",
                        "        .name = TYPE_PIC32MX470F512H_SOC,\n", (
                            f"        .name = {typ},\n"
                            "        .parent = TYPE_PIC32M_SOC,\n"
                            "        .class_init = "
                            "pic32m_soc_device_class_init,\n"
                            f"        .class_data = &{dev}_info,\n"
                            "    }, {\n"
                            "        .name = TYPE_PIC32MX470F512H_SOC,\n"))


def pic16_firmware(kit: dict) -> None:
    """board.mk, board.h and board.c of firmware/pic16-hello."""
    out = ROOT / "firmware" / "pic16-hello" / "boards" / kit["firmware"]
    out.mkdir(parents=True, exist_ok=True)
    (out / "board.mk").write_text(
        f"# {kit['name']} ({kit['kit']})\n"
        f"DEVICE  := {kit['device'].removeprefix('PIC')}\n"
        f"DFP_DIR := {kit['dfp']}\n", newline="\n")
    led_g, led_n = pic_pin(kit["led"]["pin"])
    sw_g, sw_n = pic_pin(kit["sw"]["pin"])
    vcom = kit["vcom"]
    tx_g, tx_n = pic_pin(vcom["tx"])
    rx_g, rx_n = pic_pin(vcom["rx"])
    n = vcom["eusart"]
    rx_code = (ord(rx_g) - ord("A")) << 3 | rx_n         # port * 8 + pin
    rx_reg = vcom.get("rx_pps_reg", f"RX{n}PPS")
    active_low = ACTIVE[kit["led"]["active"]]
    (out / "board.h").write_text(f"""/*
 * {kit['name']} ({kit['kit']}) wiring for pic16-hello, generated by
 * tools/pp/new_board.py from playbooks/kits/{kit['id']}.yaml.
 *
 * {kit['guide']}; PPS codes: {vcom['pps_source']}.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#ifndef PIC16_HELLO_BOARD_H
#define PIC16_HELLO_BOARD_H

#include <xc.h>

#define _XTAL_FREQ      {kit['cpu_hz']}UL

#define BOARD_BANNER    "{kit['device']} on {kit['name']} ({kit['kit']})"

/* LED0: R{led_g}{led_n}, active {kit['led']['active']}. SW0: R{sw_g}{sw_n} to ground. */
#define LED0_LAT        LAT{led_g}
#define LED0_TRIS       TRIS{led_g}
#define LED0_ANSEL      ANSEL{led_g}
#define LED0_MASK       (1U << {led_n})
#define LED0_OFF()      (LED0_LAT {'|=' if active_low else '&='} {'' if active_low else '(uint8_t)~'}LED0_MASK)
#define SW0_PORT        PORT{sw_g}
#define SW0_TRIS        TRIS{sw_g}
#define SW0_ANSEL       ANSEL{sw_g}
#define SW0_WPU         WPU{sw_g}
#define SW0_MASK        (1U << {sw_n})

/* Virtual COM port: EUSART{n}, TX on R{tx_g}{tx_n}, RX on R{rx_g}{rx_n}, 115200 8N1 */
#define VCOM_EUSART     {n}
#define VCOM_ROUTE()    do {{ R{tx_g}{tx_n}PPS = 0x{vcom['tx_pps']:02X}; {rx_reg} = 0x{rx_code:02X}; }} while (0)
#define VCOM_TX_TRIS    TRIS{tx_g}
#define VCOM_TX_MASK    (1U << {tx_n})
#define VCOM_RX_ANSEL   ANSEL{rx_g}
#define VCOM_RX_MASK    (1U << {rx_n})

#endif /* PIC16_HELLO_BOARD_H */
""", newline="\n")
    pragmas = "".join(f"#pragma config {line}\n" for line in kit["config"])
    (out / "board.c").write_text(f"""/*
 * {kit['name']} ({kit['kit']}): configuration words for pic16-hello,
 * generated by tools/pp/new_board.py from playbooks/kits/{kit['id']}.yaml.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include <xc.h>

{pragmas}""", newline="\n")


def pic16_qemu_soc(kit: dict) -> None:
    """hw/pic16/<device>.c: the pic16-soc type with its descriptor."""
    dev = kit["device"].lower()
    path = QEMU / "hw" / "pic16" / f"{dev}.c"
    if path.is_file():
        return
    path.write_text(f"""/*
 * {kit['device']} SoC: the generic pic16-soc with its device description
 *
 * Peripheral Pretender: a personal project. AI-assisted code;
 * not for submission to upstream QEMU.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 */

#include "qemu/osdep.h"
#include "hw/pic16/pic16_soc.h"
#include "{dev}_device.h"

static void {dev}_class_init(ObjectClass *oc, const void *data)
{{
    PIC16_SOC_CLASS(oc)->info = &{dev}_device;
}}

static const TypeInfo {dev}_types[] = {{
    {{
        .name = "{dev}-soc",
        .parent = TYPE_PIC16_SOC,
        .class_init = {dev}_class_init,
    }},
}};

DEFINE_TYPES({dev}_types)
""", newline="\n")
    replace_keeping_eol(QEMU / "hw" / "pic16" / "meson.build",
                        "  'pic16f18446.c'",
                        f"  '{dev}.c',\n  'pic16f18446.c'")


def pic18_device(kit: dict) -> dict:
    """devices/<device>.json: the generator's reading of the chip's .PIC."""
    path = ROOT / "devices" / f"{kit['device'].lower()}.json"
    if not path.is_file():
        raise SystemExit(f"{path} missing: add the .PIC to generator/"
                         "devices.txt and run the generator first")
    return json.loads(path.read_text(encoding="utf-8"))


def pic18_bit(dev: dict, field: str, prefixes: tuple[str, ...]) -> str:
    """"PIR4bits.U1TXIF": the register of @field among those named
    @prefixes, in XC8's bit-field spelling."""
    for sfr in dev["sfrs"]:
        if sfr["name"].startswith(prefixes) and \
                any(f["name"] == field for f in sfr["fields"]):
            return f"{sfr['name']}bits.{field}"
    raise SystemExit(f"{kit_name(dev)}: no SFR has {field}")


def kit_name(dev: dict) -> str:
    return dev.get("device", "?")


def pic18_firmware(kit: dict) -> None:
    """board.mk, board.h and config.c of firmware/pic18-hello."""
    out = ROOT / "firmware" / "pic18-hello" / "boards" / kit["firmware"]
    out.mkdir(parents=True, exist_ok=True)
    dev = pic18_device(kit)
    vcom = kit["vcom"]
    eusart = "eusart" in vcom
    n = vcom["eusart"] if eusart else vcom["uart"]
    vic = dev["core"] == "pic18v6"
    led_g, led_n = pic18_pin(kit["led"]["pin"])
    sw_g, sw_n = pic18_pin(kit["sw"]["pin"])
    tx_g, tx_n = pic18_pin(vcom["tx"])
    rx_g, rx_n = pic18_pin(vcom["rx"])
    rx_code = ((ord(rx_g) - ord("A")) << 3) | rx_n
    on, off = ("1", "0") if not ACTIVE[kit["led"]["active"]] else ("0", "1")
    if eusart:
        try:
            tx_ready = pic18_bit(dev, f"TX{n}IF", ("PIR",))
        except SystemExit:
            tx_ready = pic18_bit(dev, "TXIF", ("PIR",))     # EUSART1
    else:
        tx_ready = pic18_bit(dev, f"U{n}TXIF", ("PIR",))
    tmr0_if = pic18_bit(dev, "TMR0IF", ("PIR",))
    tmr0_ie = pic18_bit(dev, "TMR0IE", ("PIE",))
    if eusart:
        vcom_block = f"""/* Virtual COM port: EUSART{n}, TX on R{tx_g}{tx_n}, RX on R{rx_g}{rx_n} */
#define VCOM_EUSART
#define VCOM_PINS() do {{ \\
        ANSEL{tx_g}bits.ANSEL{tx_g}{tx_n} = 0; ANSEL{rx_g}bits.ANSEL{rx_g}{rx_n} = 0; \\
        TRIS{tx_g}bits.TRIS{tx_g}{tx_n} = 0; TRIS{rx_g}bits.TRIS{rx_g}{rx_n} = 1; \\
        R{tx_g}{tx_n}PPS = 0x{vcom['tx_pps']:02X}; RX{n}PPS = 0x{rx_code:02X}; \\
    }} while (0)
#define VCOM_TXSTA      TX{n}STA
#define VCOM_RCSTA      RC{n}STA
#define VCOM_BAUDCON    BAUD{n}CON
#define VCOM_BRGL       SP{n}BRGL
#define VCOM_BRGH       SP{n}BRGH
#define VCOM_TXB        TX{n}REG
#define VCOM_TX_READY() ({tx_ready})
#define VCOM_TX_DONE()  (TX{n}STAbits.TRMT)"""
    else:
        vcom_block = f"""/* Virtual COM port: UART{n}, TX on R{tx_g}{tx_n}, RX on R{rx_g}{rx_n} */
#define VCOM_PINS() do {{ \\
        ANSEL{tx_g}bits.ANSEL{tx_g}{tx_n} = 0; ANSEL{rx_g}bits.ANSEL{rx_g}{rx_n} = 0; \\
        TRIS{tx_g}bits.TRIS{tx_g}{tx_n} = 0; TRIS{rx_g}bits.TRIS{rx_g}{rx_n} = 1; \\
        R{tx_g}{tx_n}PPS = 0x{vcom['tx_pps']:02X}; U{n}RXPPS = 0x{rx_code:02X}; \\
    }} while (0)
#define VCOM_CON0       U{n}CON0
#define VCOM_CON1       U{n}CON1
#define VCOM_BRGL       U{n}BRGL
#define VCOM_BRGH       U{n}BRGH
#define VCOM_TXB        U{n}TXB
#define VCOM_TX_READY() ({tx_ready})
#define VCOM_TX_DONE()  (U{n}ERRIRbits.TXMTIF)"""
    if vic:
        irq_block = """/* Timer0 interrupt vector of the vectored interrupt controller */
#define IRQ_ENABLE()    (INTCON0bits.GIE = 1)
#define IRQ_DISABLE()   (INTCON0bits.GIE = 0)
#define TMR0_IRQ        TMR0"""
    else:
        irq_block = """/* High/low priority interrupts: Timer0 on the high vector, PIR0 */
#define PIC18_LEGACY_IRQ
#define IRQ_ENABLE()    (INTCONbits.GIE = 1)
#define IRQ_DISABLE()   (INTCONbits.GIE = 0)"""
    (out / "board.mk").write_text(
        f"# {kit['name']} ({kit['kit']})\n"
        f"DEVICE  := {kit['device'].removeprefix('PIC')}\n"
        f"DFP_DIR := {kit['dfp']}\n", newline="\n")
    (out / "config.c").write_text(
        "/*\n * Configuration bits of the "
        f"{kit['device']} for pic18-hello, generated by\n"
        f" * tools/pp/new_board.py from playbooks/kits/{kit['id']}.yaml.\n"
        " *\n * Copyright (c) 2026 Clifford Swartz. MIT License "
        "(see LICENSE).\n */\n\n#include <xc.h>\n\n" +
        "".join(f"#pragma config {line}\n" for line in kit["config"]),
        newline="\n")
    pps_said = textwrap.fill(f"{vcom['pps_source']}.", width=79,
                             initial_indent=" * ", subsequent_indent=" * ")
    (out / "board.h").write_text(f"""/*
 * {kit['name']} ({kit['kit']}) wiring for pic18-hello, generated by
 * tools/pp/new_board.py from playbooks/kits/{kit['id']}.yaml.
 *
 * {kit['guide']}: LED0 on R{led_g}{led_n} (active {kit['led']['active']}), SW0 on
 * R{sw_g}{sw_n} to ground, the virtual COM port on R{tx_g}{tx_n} (TX) and R{rx_g}{rx_n} (RX).
{pps_said}
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#ifndef PIC18_HELLO_BOARD_H
#define PIC18_HELLO_BOARD_H

#include <xc.h>

#define _XTAL_FREQ      {kit['cpu_hz']}UL

#define BOARD_BANNER    "{kit['device']} on {kit['name']} ({kit['kit']})"

#define LED0_ON()       (LAT{led_g}bits.LAT{led_g}{led_n} = {on})
#define LED0_OFF()      (LAT{led_g}bits.LAT{led_g}{led_n} = {off})
#define LED0_TOGGLE()   (LAT{led_g}bits.LAT{led_g}{led_n} ^= 1)
#define LED0_INIT()     do {{ LED0_OFF(); TRIS{led_g}bits.TRIS{led_g}{led_n} = 0; }} while (0)

#define SW0_INIT()      do {{ TRIS{sw_g}bits.TRIS{sw_g}{sw_n} = 1; ANSEL{sw_g}bits.ANSEL{sw_g}{sw_n} = 0; \\
                             WPU{sw_g}bits.WPU{sw_g}{sw_n} = 1; }} while (0)
#define SW0_PRESSED()   (!PORT{sw_g}bits.R{sw_g}{sw_n})

{vcom_block}

{irq_block}
#define TMR0_IE         {tmr0_ie}
#define TMR0_IF         {tmr0_if}

#endif /* PIC18_HELLO_BOARD_H */
""", newline="\n")


def pic18_registries(kit: dict) -> None:
    dev = kit["device"].lower()
    devices = ROOT / "generator" / "devices.txt"
    if not contains(devices, f"/{kit['device']}.PIC"):
        with devices.open("a", newline="\n") as f:
            f.write(f"Microchip/{kit['dfp']}/edc/{kit['device']}.PIC\n")
    packs = ROOT / "tools" / "pp" / "packs.py"
    if not contains(packs, f'"{dev}":'):
        replace_keeping_eol(
            packs, '    "pic18f57q43": "pic18-q",\n',
            f'    "pic18f57q43": "pic18-q",\n    "{dev}": "{kit["family"]}",\n')
    fetch = ROOT / "scripts" / "fetch_packs.py"
    name, version = kit["dfp"].split("/")[:2]
    if not contains(fetch, f'"{name}", "{version}"'):
        replace_keeping_eol(fetch, '    {\n        "path": ("ARM", "CMSIS"', (
            f'    {{\n        "path": ("Microchip", "{name}", "{version}"),\n'
            f'        "url": "https://packs.download.microchip.com/"\n'
            f'               "Microchip.{name}.{version}.atpack",\n'
            f'        "check": "edc/{kit["device"]}.PIC",\n    }},\n'
            '    {\n        "path": ("ARM", "CMSIS"'))


def pic18_qemu_soc(kit: dict) -> None:
    """hw/pic18/<device>.c: the SoC type with what the .PIC does not say."""
    dev = kit["device"].lower()
    path = QEMU / "hw" / "pic18" / f"{dev}.c"
    if path.is_file():
        return
    q = kit["qemu"]
    codes = ", ".join(f"0x{c:02x}" for c in q.get("uart_tx_pps", [0]))
    ecodes = ", ".join(f"0x{c:02x}" for c in q.get("eusart_tx_pps", [0]))
    said = textwrap.fill(
        f"The generated description ({dev}_device.h, from {kit['device']}.PIC)"
        f" and what the data sheet adds. Generated by tools/pp/new_board.py"
        f" from playbooks/kits/{kit['id']}.yaml: {q['source']}.",
        width=77, initial_indent=" * ", subsequent_indent=" * ")
    path.write_text(f"""/*
 * {kit['device']}
 *
 * Peripheral Pretender: a personal project. AI-assisted code;
 * not for submission to upstream QEMU.
 *
{said}
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 */

#include "qemu/osdep.h"
#include "hw/pic18/pic18_soc.h"
#include "{dev}_device.h"

static const Pic18ChipFacts {dev}_facts = {{
    .uart_tx_pps = {{ {codes} }},
    .eusart_tx_pps = {{ {ecodes} }},
    .lfintosc_hz = {q['lfintosc_hz']},
    .mfintosc_hz = {q['mfintosc_hz']},
}};

static void {dev}_class_init(ObjectClass *oc, const void *data)
{{
    Pic18SocClass *sc = PIC18_SOC_CLASS(oc);

    sc->info = &{dev}_device;
    sc->facts = &{dev}_facts;
}}

static const TypeInfo {dev}_types[] = {{
    {{
        .name = "{dev}-soc",
        .parent = TYPE_PIC18_SOC,
        .class_init = {dev}_class_init,
    }},
}};

DEFINE_TYPES({dev}_types)
""", newline="\n")
    if f"'{dev}.c'" in (QEMU / "hw" / "pic18" / "meson.build").read_text():
        return
    replace_keeping_eol(QEMU / "hw" / "pic18" / "meson.build",
                        "'pic18f57q43.c'",
                        f"'pic18f57q43.c',\n                                                   '{dev}.c'")


def pic24_firmware(kit: dict) -> None:
    """board.mk, kit.h and config.c of firmware/pic24-hello."""
    out = ROOT / "firmware" / "pic24-hello" / "boards" / kit["firmware"]
    out.mkdir(parents=True, exist_ok=True)
    # XC16's -mcpu: 24FJ256GA705, 33CK64MC105
    dev = re.sub(r"^(DS)?PIC", "", kit["device"].upper())
    (out / "board.mk").write_text(
        f"# {kit['name']} ({kit['kit']})\n"
        f"DEVICE  := {dev}\n"
        f"DFP_DIR := {kit['dfp']}\n", newline="\n")
    led_g, led_n = pic24_pin(kit["led"]["pin"])
    sw_g, sw_n = pic24_pin(kit["sw"]["pin"])
    on = 0 if ACTIVE[kit["led"]["active"]] else 1
    vcom = kit["vcom"]
    n = vcom["uart"]
    init = "".join(f"        {line};{' ' * max(1, 59 - len(line))}\\\n"
                   for line in vcom.get("init", []))
    tris = f"TRIS{sw_g}bits.TRIS{sw_g}{sw_n} = 1"
    sw_init = f"({tris})"
    sw_note = ""
    if kit["sw"].get("init"):
        # The kit says (dsPIC33C: ANSELx and CNPUx)
        lines = "".join(f" {line};" for line in kit["sw"]["init"])
        sw_init = f"do {{ {tris};{lines} }} while (0)"
        if not kit["sw"].get("pullup"):
            sw_note = ", no pull-up on the board"
    elif not kit["sw"].get("pullup"):
        # No pull-up on the board: the pin's own (IOCPUx, DS70005186A)
        sw_init = (f"do {{ {tris}; "
                   f"IOCPU{sw_g}bits.IOCPU{sw_g}{sw_n} = 1; }} while (0)")
        sw_note = ", no pull-up on the board (IOCPU)"
    # The dsPIC33C's UART (UxMODEH, UxSTAH; FRM DS70005288) or the PIC24F's
    v2 = (f"#define CONSOLE_UART_V2 1\n#define CONSOLE_STAH    U{n}STAH\n"
          if vcom.get("uart_v2") else "")
    (out / "kit.h").write_text(f"""/*
 * {kit['name']} ({kit['kit']}) wiring for pic24-hello, generated by
 * tools/pp/new_board.py from playbooks/kits/{kit['id']}.yaml.
 *
 * {kit['guide']}.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#ifndef PIC24_HELLO_KIT_H
#define PIC24_HELLO_KIT_H

#define BOARD_BANNER    "{kit['device']} on {kit['name']} ({kit['kit']})"

/* FOSC / 2 with the clock config.c selects */
#define FCY             {kit['fcy']}UL

/*
 * LED0: {kit['led']['ref']} on R{led_g}{led_n}, active {kit['led']['active']}.
 * SW0: {kit['sw']['ref']} on R{sw_g}{sw_n} to ground{sw_note}.
 */
#define LED0_ON()       (LAT{led_g}bits.LAT{led_g}{led_n} = {on})
#define LED0_OFF()      (LAT{led_g}bits.LAT{led_g}{led_n} = {1 - on})
#define LED0_TOGGLE()   (LAT{led_g}bits.LAT{led_g}{led_n} ^= 1)
#define LED0_INIT()     (TRIS{led_g}bits.TRIS{led_g}{led_n} = 0)
#define SW0_PRESSED()   (!PORT{sw_g}bits.R{sw_g}{sw_n})
#define SW0_INIT()      {sw_init}

/* Console: UART{n}, TX {vcom['tx']}, RX {vcom['rx']} */
#define CONSOLE_MODE    U{n}MODE
#define CONSOLE_STA     U{n}STA
#define CONSOLE_TXREG   U{n}TXREG
#define CONSOLE_BRG     U{n}BRG
{v2}#define BOARD_PINS_INIT() do {{{' ' * 45}\\
{init}    }} while (0)

#endif /* PIC24_HELLO_KIT_H */
""", newline="\n")
    pragmas = "".join(f"#pragma config {c}\n" for c in kit["config"])
    (out / "config.c").write_text(f"""/*
 * {kit['name']} ({kit['kit']}) configuration words for pic24-hello,
 * generated by tools/pp/new_board.py from playbooks/kits/{kit['id']}.yaml.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include <xc.h>

{pragmas}""", newline="\n")


def pic24_qemu_soc(kit: dict) -> None:
    """The SoC type of a PIC24/dsPIC device (hw/pic24/pic24_soc.c)."""
    dev = kit["device"].lower()
    soc = QEMU / "hw" / "pic24" / "pic24_soc.c"
    if contains(soc, f'"{dev}-soc"'):
        return
    (QEMU / "hw" / "pic24" / f"{dev}.c").write_text(f"""/*
 * Microchip {kit['device']} device descriptor
 *
 * Peripheral Pretender: a personal project. AI-assisted code;
 * not for submission to upstream QEMU.
 *
 * The generated tables of one device live in their own translation unit.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 */

#include "qemu/osdep.h"
#include "hw/pic24/pic24_soc.h"
#include "hw/pic24/{dev}_gen.h"

extern const Pic24DeviceInfo *const {dev}_info;
const Pic24DeviceInfo *const {dev}_info = &{dev}_device;
""", newline="\n")
    replace_keeping_eol(QEMU / "hw" / "pic24" / "meson.build",
                        "'pic24fj256ga705.c'",
                        f"'{dev}.c',\n{' ' * 53}'pic24fj256ga705.c'")
    replace_keeping_eol(
        soc, "extern const Pic24DeviceInfo *const pic24fj256ga705_info;",
        f"extern const Pic24DeviceInfo *const {dev}_info;\n"
        "extern const Pic24DeviceInfo *const pic24fj256ga705_info;")
    replace_keeping_eol(soc, '        .name = "pic24fj256ga705-soc",\n', (
        f'        .name = "{dev}-soc",\n'
        "        .parent = TYPE_PIC24_SOC,\n"
        "        .class_init = pic24_soc_device_class_init,\n"
        f"        .class_data = &{dev}_info,\n"
        "    },\n    {\n"
        '        .name = "pic24fj256ga705-soc",\n'))


def profile(kit: dict) -> None:
    path = ROOT / "profiles" / f"{kit['device'].lower()}.yaml"
    if path.is_file():
        return
    p = kit["profile"]
    text = (f"# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE)."
            f"\n#\n# {kit['device']} ({kit['name']}, {kit['kit']}), generated "
            "by tools/pp/new_board.py.\n")
    if "nvm_rows" in p:
        text += ("# Calibration words and the serial number are placeholders "
                 "until dumped from\n# silicon.\n")
    body = {"device": kit["device"], **p}
    path.write_text(text + yaml.safe_dump(body, sort_keys=False), newline="\n")


def registries(kit: dict) -> None:
    dev = kit["device"].lower()
    # PIC16, PIC18 and 16-bit packs describe a chip in an EDC file (.PIC),
    # named in capitals (DSPIC33CK64MC105.PIC), not an ATDF
    edc = kit.get("arch") in EDC_ARCHES
    ext, folder = ("PIC", "edc") if edc else ("atdf", "atdf")
    fname = kit["device"].upper() if edc else kit["device"]
    leaf = f"{fname}.{ext}"
    atdf = f"Microchip/{kit['dfp']}/{folder}/{leaf}"
    devices = ROOT / "generator" / "devices.txt"
    if not contains(devices, f"/{leaf}"):
        with devices.open("a", newline="\n") as f:
            f.write(atdf + "\n")
    packs = ROOT / "tools" / "pp" / "packs.py"
    if not contains(packs, f'"{dev}":'):
        replace_keeping_eol(
            packs, '    "avr64ea48": "avr-ea",\n',
            f'    "{dev}": "{kit["family"]}",\n    "avr64ea48": "avr-ea",\n')
    fetch = ROOT / "scripts" / "fetch_packs.py"
    name, version = kit["dfp"].split("/")[:2]
    if not contains(fetch, f'"{name}", "{version}"'):
        sub = "/".join(kit["dfp"].split("/")[2:] + [folder])
        replace_keeping_eol(fetch, '    {\n        "path": ("ARM", "CMSIS"', (
            f'    {{\n        "path": ("Microchip", "{name}", "{version}"),\n'
            f'        "url": "https://packs.download.microchip.com/"\n'
            f'               "Microchip.{name}.{version}.atpack",\n'
            f'        "check": "{sub}/{leaf}",\n    }},\n'
            '    {\n        "path": ("ARM", "CMSIS"'))


def avr_qemu_soc(kit: dict) -> None:
    dev = kit["device"].lower()
    typ = f"TYPE_{kit['device'].upper()}_SOC"
    head = QEMU / "include" / "hw" / "avr" / "avr8x_soc.h"
    if contains(head, typ):
        return
    (QEMU / "hw" / "avr" / f"{dev}.c").write_text(f"""/*
 * Microchip {kit['device']} device descriptor
 *
 * Peripheral Pretender: a personal project. AI-assisted code;
 * not for submission to upstream QEMU.
 *
 * The generated tables of one device live in their own translation unit:
 * devices with different versions of an IP define the same register
 * constants differently.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 */

#include "qemu/osdep.h"
#include "hw/avr/avr8x_soc.h"
#include "{dev}_device.h"

const MchpAvrDeviceInfo *const {dev}_info = &{dev}_device;
""", newline="\n")
    replace_keeping_eol(QEMU / "hw" / "avr" / "meson.build", "'avr64ea48.c'",
                        f"'{dev}.c',\n                                                  'avr64ea48.c'")
    replace_keeping_eol(head, '#define TYPE_AVR64EA48_SOC',
                        f'#define {typ} "{dev}-soc"\n'
                        '#define TYPE_AVR64EA48_SOC')
    replace_keeping_eol(head,
                        'extern const MchpAvrDeviceInfo *const avr64ea48_info;',
                        f'extern const MchpAvrDeviceInfo *const {dev}_info;\n'
                        'extern const MchpAvrDeviceInfo *const avr64ea48_info;')
    replace_keeping_eol(QEMU / "hw" / "avr" / "avr8x_soc.c",
                        "        .name = TYPE_AVR64EA48_SOC,\n", (
                            f"        .name = {typ},\n"
                            "        .parent = TYPE_AVR8X_SOC,\n"
                            "        .class_init = avr8x_soc_device_class_init,\n"
                            f"        .class_data = &{dev}_info,\n"
                            "    }, {\n"
                            "        .name = TYPE_AVR64EA48_SOC,\n"))


def qemu_soc(kit: dict) -> None:
    dev = kit["device"].lower()
    up = kit["device"].upper()
    typ = f"TYPE_{up}_SOC"
    head = QEMU / "include" / "hw" / "arm" / "pic32cm_soc.h"
    if contains(head, typ):
        return
    (QEMU / "hw" / "arm" / f"{dev}.c").write_text(f"""/*
 * Microchip {kit['device']} device descriptor
 *
 * Peripheral Pretender: a personal project. AI-assisted code;
 * not for submission to upstream QEMU.
 *
 * The generated tables of one device live in their own translation unit:
 * devices with different versions of an IP define the same register
 * constants differently.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 */

#include "qemu/osdep.h"
#include "hw/arm/pic32cm_soc.h"
#include "{dev}_device.h"

const MchpDeviceInfo *const {dev}_info =
    &{dev}_device;
""", newline="\n")
    replace_keeping_eol(QEMU / "hw" / "arm" / "meson.build",
                        "  'pic32cm_soc.c',\n",
                        f"  'pic32cm_soc.c',\n  '{dev}.c',\n")
    replace_keeping_eol(head, '#define TYPE_ATSAME51J20A_SOC',
                        f'#define {typ} "{dev}-soc"\n'
                        '#define TYPE_ATSAME51J20A_SOC')
    replace_keeping_eol(head, 'extern const MchpDeviceInfo *const atsame51j20a_info;',
                        f'extern const MchpDeviceInfo *const {dev}_info;\n'
                        'extern const MchpDeviceInfo *const atsame51j20a_info;')
    replace_keeping_eol(QEMU / "hw" / "arm" / "pic32cm_soc.c",
                        "        .name = TYPE_ATSAME51J20A_SOC,\n", (
                            f"        .name = {typ},\n"
                            "        .parent = TYPE_PIC32CM_SOC,\n"
                            "        .class_init = pic32cm_soc_device_class_init,\n"
                            f"        .class_data = &{dev}_info,\n"
                            "    }, {\n"
                            "        .name = TYPE_ATSAME51J20A_SOC,\n"))


def qemu_sam_soc(kit: dict) -> None:
    """The SoC type of a classic SAM device (hw/arm/mchp_sam_soc.c)."""
    dev = kit["device"].lower()
    up = kit["device"].upper()
    typ = f"TYPE_{up}_SOC"
    head = QEMU / "include" / "hw" / "arm" / "mchp_sam_soc.h"
    if contains(head, typ):
        return
    (QEMU / "hw" / "arm" / f"{dev}.c").write_text(f"""/*
 * Microchip {kit['device']} device descriptor
 *
 * Peripheral Pretender: a personal project. AI-assisted code;
 * not for submission to upstream QEMU.
 *
 * The generated tables of one device live in their own translation unit:
 * devices with different versions of an IP define the same register
 * constants differently.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 */

#include "qemu/osdep.h"
#include "hw/arm/mchp_sam_soc.h"
#include "{dev}_device.h"

const MchpDeviceInfo *const {dev}_info =
    &{dev}_device;
""", newline="\n")
    replace_keeping_eol(QEMU / "hw" / "arm" / "meson.build",
                        "  'mchp_sam_soc.c',\n",
                        f"  'mchp_sam_soc.c',\n  '{dev}.c',\n")
    replace_keeping_eol(head, '#define TYPE_ATSAMV71Q21B_SOC',
                        f'#define {typ} "{dev}-soc"\n'
                        '#define TYPE_ATSAMV71Q21B_SOC')
    replace_keeping_eol(head, 'extern const MchpDeviceInfo *const atsamv71q21b_info;',
                        f'extern const MchpDeviceInfo *const {dev}_info;\n'
                        'extern const MchpDeviceInfo *const atsamv71q21b_info;')
    replace_keeping_eol(QEMU / "hw" / "arm" / "mchp_sam_soc.c",
                        "        .name = TYPE_ATSAMV71Q21B_SOC,\n", (
                            f"        .name = {typ},\n"
                            "        .parent = TYPE_MCHP_SAM_SOC,\n"
                            "        .class_init = mchp_sam_soc_device_class_init,\n"
                            f"        .class_data = &{dev}_info,\n"
                            "    }, {\n"
                            "        .name = TYPE_ATSAMV71Q21B_SOC,\n"))


def kit_block(kit: dict) -> dict:
    """board.json's "kit": the generic machine and what board.json does not
    say elsewhere, as that machine's properties. kit["parts"] holds what is
    soldered on, in the same terms (tools/pp/kits.py)."""
    vcom = kit["vcom"]
    if kit.get("mpu"):
        block = {"qemu": "mchp-mpu-kit",
                 "vcom": "DBGU" if "dbgu" in vcom else
                         f"FLEXCOM{vcom['flexcom']}" if "flexcom" in vcom
                         else vcom["uart"]}
    elif kit.get("arch") == "avr":
        block = {"qemu": "avr8x-kit", "vcom": vcom["usart"]}
    elif kit.get("arch") == "pic16":
        block = {"qemu": "pic16-kit", "vcom": vcom["eusart"]}
    elif kit.get("arch") == "pic18":
        block = {"qemu": "pic18-kit", "vcom-tx-pad": vcom["tx"],
                 "vcom-rx-pad": vcom["rx"]}
    elif kit.get("arch") == "pic24":
        block = {"qemu": "pic24-kit", "vcom": vcom["uart"]}
    elif kit.get("arch") == "mips":
        block = {"qemu": "pic32m-kit", "vcom": vcom["uart"]}
    elif kit.get("sam"):
        block = {"qemu": "mchp-sam-kit", "vcom": sam_vcom(kit)}
    elif kit["template"].startswith("board_bz"):
        block = {"qemu": "mchp-kit", "vcom-tx": vcom["tx"],
                 "vcom-rx": vcom["rx"]}
    else:
        block = {"qemu": "mchp-kit", "vcom": vcom["sercom"]}
    if kit.get("engine") == "renode":
        # Renode only: QEMU has no model of the chip (tools/pp/qemu.py
        # lists no such machine)
        block["engine"] = "renode"
    return {**block, **kit.get("parts", {})}


def board_json(kit: dict) -> None:
    out = ROOT / "tools" / "pp_web" / "boards" / kit["id"]
    out.mkdir(parents=True, exist_ok=True)
    art = kit["art"]
    crystals = {k: v for k, v in (("XOSC", kit.get("xosc_hz")),
                                  ("XOSC1", kit.get("xosc1_hz")),
                                  ("XOSCHF", kit.get("xoschf_hz")),
                                  ("XOSC32K", kit.get("xosc32k_hz")),
                                  ("POSC", kit.get("posc_hz")),
                                  ("SOSC", kit.get("sosc_hz"))) if v}
    vcom = kit["vcom"]
    led, sw = kit["led"], kit["sw"]
    fw = "firmware/" + ARCH_FIRMWARE.get(kit.get("arch", "arm"), "hello")
    port = console_port(kit)
    board = {
        "id": kit["id"], "name": f"{kit['name']} ({kit['kit']})",
        "machine": kit["machine"], "kit": kit_block(kit),
        "device": kit["device"].lower(),
        "fidelity": {"level": "datasheet", "checked": kit["checked"]},
        "demo_elf": f"{fw}/build/{kit['firmware']}/blinky.elf",
        "crystals": crystals,
        "vcom": vcom.get("label") or (
                f"{port} ({vcom['tx']}/{vcom['rx']}), "
                f"{kit['debugger']} virtual COM port"),
        "source": kit["source"], "image": "top.png",
        "px_per_mm": art.get("px_per_mm", 20),
        "origin_mm": [0.0, art["size_mm"][1]], "size_mm": art["size_mm"],
        "leds": [{"id": "LED0", "ref": led["ref"], "at_mm": led["at_mm"],
                  "pin": led["pin"], "active_low": ACTIVE[led["active"]],
                  "color": "#ffc400"}],
        "buttons": [{"id": "SW0", "ref": sw["ref"], "at_mm": sw["at_mm"],
                     "size_mm": sw.get("size_mm", [6.2, 6.4]),
                     "action": "sw0", "pin": sw["pin"]}],
        "headers": [],
    }
    if sw.get("pullup"):
        board["buttons"][0]["pullup"] = True
    for key in ("pin_headers", "power"):
        if key in kit:
            board[key] = kit[key]
    (out / "board.json").write_text(json.dumps(board, indent=2) + "\n",
                                    newline="\n")
    if not (out / board["image"]).exists():
        placeholder_art(out / board["image"],
                        [round(v * board["px_per_mm"]) for v in art["size_mm"]])


def placeholder_art(path: Path, size_px: list[int]) -> None:
    """A plain board of @size_px for a kit whose art is not made yet (its
    kit yaml's art block has the size only): the page needs a picture to
    put the LED and the switch on. The art tools replace it
    (playbooks/onboard-board.md); board.json's fidelity says the
    positions are not measured."""
    w, h = size_px
    edge, fill = b"\x5a\x63\x6e", b"\xc8\xcd\xd3"   # outline, plain board
    border = 4
    rows = [edge * w] * border
    rows += [edge * border + fill * (w - 2 * border) + edge * border] \
        * (h - 2 * border)
    rows += [edge * w] * border
    raw = b"".join(b"\x00" + r for r in rows)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + \
            struct.pack(">I", zlib.crc32(kind + data))
    path.write_bytes(b"\x89PNG\r\n\x1a\n"
                     + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2,
                                                  0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw, 9))
                     + chunk(b"IEND", b""))


def set_power(path: Path, power: dict | None) -> bool:
    """board.json's "power" (the bench layer's rails and limits, tools/bench)
    set to @power, or removed when None. Only that key changes: it is the
    file's last, and the rest keeps its bytes. True if the file changed."""
    raw = path.read_bytes().decode("utf-8")
    board = json.loads(raw)
    if board.get("power") == power:
        return False
    eol = "\r\n" if "\r\n" in raw else "\n"
    body = raw.replace("\r\n", "\n").rstrip()
    at = body.rfind('\n  "power": ')
    if "power" in board:
        body = body[:at].rstrip(",") + "\n}" if at >= 0 else ""
    if power is not None and body.endswith("\n}"):
        block = json.dumps({"power": power}, indent=2)[2:-2]
        body = body[:-2] + ",\n" + block + "\n}"
    want = {k: v for k, v in board.items() if k != "power"}
    if power is not None:
        want["power"] = power
    try:
        ok = json.loads(body) == want
    except ValueError:
        ok = False
    if not ok:                          # not the layout this writes: all of it
        body = json.dumps(want, indent=2)
    path.write_bytes((body + "\n").replace("\n", eol).encode("utf-8"))
    return True


def power(kit: dict) -> None:
    """The kit page's "power" into its board.json (playbooks/onboard-board.md,
    Phase 2 step 6)."""
    path = ROOT / "tools" / "pp_web" / "boards" / kit["id"] / "board.json"
    if set_power(path, kit.get("power")):
        print(f"{kit['id']}: board.json power")


def mpu_checks(kit: dict) -> None:
    """A microprocessor kit (kit "mpu": true): its firmware folder (board.c
    brings the chip up from where the boot chain leaves it, ddr.ld places the
    image in the DDR) and its SoC type (hw/arm/<device>.c: the SRAM sizes and
    the DDR in the package, from the data sheets) are written by hand, the
    first time for a chip; see firmware/hello/boards/sam_9x75_cpro."""
    fw = ROOT / "firmware" / "hello" / "boards" / kit["firmware"]
    if not (fw / "board.mk").is_file():
        raise SystemExit(f"{fw}: write the board files by hand (see "
                         "firmware/hello/boards/sam_9x75_cpro)")
    head = QEMU / "include" / "hw" / "arm" / "mchp_mpu_soc.h"
    typ = f"TYPE_{kit['device'].upper()}_SOC"
    if head.is_file() and not contains(head, typ):
        raise SystemExit(f"{head}: add {typ} and hw/arm/"
                         f"{kit['device'].lower()}.c by hand")


# Each architecture's firmware folder under firmware/, and its writers of
# firmware/<folder>/boards/<fw>/ and of the pp-qemu SoC type
ARCH_FIRMWARE = {"avr": "avr-hello", "mips": "pic32m-hello",
                 "pic16": "pic16-hello", "pic18": "pic18-hello",
                 "pic24": "pic24-hello"}
ARCH_WRITERS = {"avr": (avr_firmware, avr_qemu_soc),
                "mips": (mips_firmware, mips_qemu_soc),
                "pic16": (pic16_firmware, pic16_qemu_soc),
                "pic24": (pic24_firmware, pic24_qemu_soc)}


def console_port(kit: dict) -> str:
    """The console's peripheral and instance, as the board page names it."""
    vcom = kit["vcom"]
    arch = kit.get("arch", "arm")
    if arch == "avr":
        return f"USART{vcom['usart']}"
    if arch == "mips":
        return f"UART{vcom['uart']}"
    if "eusart" in vcom:
        return f"EUSART{vcom['eusart']}"
    if "uart" in vcom:
        return f"UART{vcom['uart']}"
    return f"SERCOM{vcom.get('sercom')}"


def load(path: str | Path) -> dict:
    kit = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if Path(path).stem != kit["id"]:
        raise SystemExit(f"{path}: file name must be {kit['id']}.yaml")
    return kit


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("kit", nargs="+")
    ap.add_argument("--power", action="store_true",
                    help="only write each kit's power block into its "
                    "board.json")
    args = ap.parse_args()
    for path in args.kit:
        kit = load(path)
        if args.power:
            power(kit)
            continue
        if kit.get("mpu"):
            mpu_checks(kit)
            profile(kit)
            registries(kit)
            board_json(kit)
            print(f"{kit['id']}: {kit['machine']}, firmware/hello/boards/"
                  f"{kit['firmware']}")
            continue
        arch = kit.get("arch", "arm")
        if arch == "pic18":
            # The .PIC replaces the ATDF; there is no profile
            pic18_registries(kit)
            pic18_firmware(kit)
            pic18_qemu_soc(kit)
            board_json(kit)
            print(f"{kit['id']}: {kit['machine']}, firmware/pic18-hello/"
                  f"boards/{kit['firmware']}")
            continue
        writers = ARCH_WRITERS.get(arch)
        if writers:
            fw_writer, soc_writer = writers
        else:
            fw_writer = firmware
            soc_writer = qemu_sam_soc if kit.get("sam") else qemu_soc
        fw_writer(kit)
        profile(kit)
        registries(kit)
        if kit.get("engine") != "renode":
            soc_writer(kit)
        board_json(kit)
        fw = ARCH_FIRMWARE.get(arch, "hello")
        print(f"{kit['id']}: {kit['machine']}, firmware/{fw}/boards/"
              f"{kit['firmware']}")


if __name__ == "__main__":
    main()

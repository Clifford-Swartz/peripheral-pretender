#
# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
#
"""Scaffold a kit from its facts: py -m tools.pp.new_board playbooks/kits/<id>.yaml

A kit that is a chip, crystals, an LED, a switch and a VCOM (a row of pp-qemu's
hw/arm/mchp_kit.c) differs from the next in a page of facts. This writes
what follows from those facts, so that onboarding is reading the user guide:

  firmware/hello/boards/<fw>/    board.mk, board.h, board.c from a template
  firmware/hello/dfp/            the pack's startup and flash linker script
  tools/pp_web/boards/<id>/      board.json (art comes from the art tools)
  profiles/<device>.yaml         when the chip is new
  generator/devices.txt, tools/pp/packs.py, scripts/fetch_packs.py
  pp-qemu                        the SoC type, its descriptor and the kit row

Re-running changes nothing that is in place: each step looks first. It does
not generate, build or test; see playbooks/onboard-board.md.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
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


def pin(name: str) -> Pin:
    m = re.fullmatch(r"P([A-E])(\d\d)", name)
    if not m:
        raise SystemExit(f"not a pin: {name}")
    return Pin(ord(m[1]) - ord("A"), int(m[2]), name)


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
    if tx_pad not in (0, 2) or tx.group != rx.group or (
            tx.number >> 1 != rx.number >> 1):
        raise SystemExit("VCOM pads this template does not cover")
    txpo = tx_pad // 2
    irq = re.search(rf"SERCOM{n}(?:_0)?_IRQn\s*=\s*(\d+)", head)
    if not irq:
        raise SystemExit(f"no SERCOM{n}_IRQn in the device header")
    odd_mux = tx_mux if tx.number & 1 else rx_mux
    even_mux = rx_mux if tx.number & 1 else tx_mux
    mclk = (pack_dir(kit) / "include" / "component" / "mclk.h").read_text(
        encoding="utf-8")
    apb = re.search(rf"MCLK_(APB[A-D])MASK_SERCOM{n}_Msk", mclk)
    return {
        "APB": apb[1] if apb else "",
        "CTRLA5X": f"0x{0x40000006 | rx_pad << 20 | txpo << 16:08X}",
        "NAME": kit["name"], "ID": kit["id"], "VCOM": str(n),
        "TX_GROUP": str(tx.group), "TX_PIN": str(tx.number),
        "RX_GROUP": str(rx.group), "RX_PIN": str(rx.number),
        "TX_PMUX": str(tx.number >> 1),
        "PMUX_VALUE": f"PORT_PMUX_PMUXE({even_mux}) |\n"
                      f"        PORT_PMUX_PMUXO({odd_mux})",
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


def firmware(kit: dict) -> None:
    if kit.get("sam"):
        sam_firmware(kit)
        return
    out = ROOT / "firmware" / "hello" / "boards" / kit["firmware"]
    out.mkdir(parents=True, exist_ok=True)
    dev = kit["device"].lower().removeprefix("at")
    values = vcom_values(kit)
    n, led, sw = kit["vcom"]["sercom"], pin(kit["led"]["pin"]), pin(kit["sw"]["pin"])
    same5x = kit["template"] == "board_same5x.c"
    line = "_0" if same5x else ""       # the DRE line on a SAM D5x/E5x
    arch = ("# Cortex-M4F; the hello image keeps to integer code\n"
            "ARCH         := -mcpu=cortex-m4 -mthumb -mfloat-abi=soft\n"
            "CMSIS_CORE   := core_cm4.h\n" if same5x else "")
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
    else:
        test = pin(kit["test_pin"]["pin"])
        tail = f"""/* GCLK0 runs from OSC48M divided by 1 once sys_initialize() returns. */
#define CPU_CLOCK_HZ        48000000U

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
#define VCOM_USART          (&SERCOM{n}_REGS->USART_INT)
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
    dfp = ROOT / "firmware" / "hello" / "dfp"
    for name in (f"startup_{dev}.c", f"{dev}_flash.ld"):
        if not (dfp / name).is_file():
            shutil.copy(gcc / name, dfp / name)


def profile(kit: dict) -> None:
    path = ROOT / "profiles" / f"{kit['device'].lower()}.yaml"
    if path.is_file():
        return
    p = kit["profile"]
    text = (f"# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE)."
            f"\n#\n# {kit['device']} ({kit['name']}, {kit['kit']}), generated "
            f"by tools/pp/new_board.py.\n# Calibration words and the serial "
            f"number are placeholders until dumped from\n# silicon.\n")
    body = {"device": kit["device"], **p}
    path.write_text(text + yaml.safe_dump(body, sort_keys=False), newline="\n")


def registries(kit: dict) -> None:
    dev = kit["device"].lower()
    atdf = f"Microchip/{kit['dfp']}/atdf/{kit['device']}.atdf"
    devices = ROOT / "generator" / "devices.txt"
    if not contains(devices, f"/{kit['device']}.atdf"):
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
        sub = "/".join(kit["dfp"].split("/")[2:] + ["atdf"])
        replace_keeping_eol(fetch, '    {\n        "path": ("ARM", "CMSIS"', (
            f'    {{\n        "path": ("Microchip", "{name}", "{version}"),\n'
            f'        "url": "https://packs.download.microchip.com/"\n'
            f'               "Microchip.{name}.{version}.atpack",\n'
            f'        "check": "{sub}/{kit["device"]}.atdf",\n    }},\n'
            '    {\n        "path": ("ARM", "CMSIS"'))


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


def qemu_sam_row(kit: dict) -> None:
    src = QEMU / "hw" / "arm" / "mchp_sam_kit.c"
    if contains(src, f'MACHINE_TYPE_NAME("{kit["machine"]}")'):
        return
    led, sw = pin(kit["led"]["pin"]), pin(kit["sw"]["pin"])
    letter = lambda p: "ABCDE"[p.group]
    lines = [f'        /* {kit["guide"]} */',
             f'        .name = MACHINE_TYPE_NAME("{kit["machine"]}"),',
             f'        .desc = "Microchip {kit["name"]} "',
             f'                "({kit["kit"]}, {kit["core"]})",',
             f'        .soc = TYPE_{kit["device"].upper()}_SOC,']
    if kit.get("xosc_hz"):
        lines.append(f'        .xosc_hz = {kit["xosc_hz"]},')
    if kit.get("xosc32k_hz"):
        lines.append(f'        .xosc32k_hz = {kit["xosc32k_hz"]},')
    lines.append(f"        .led0 = SAM_PIN('{letter(led)}', {led.number}),")
    if not ACTIVE[kit["led"]["active"]]:
        lines.append("        .led0_high = true,")
    lines += [f"        .sw0 = SAM_PIN('{letter(sw)}', {sw.number}),",
              f'        .vcom = "{sam_vcom(kit)}",']
    replace_keeping_eol(src, "    },\n};\n\n#define TYPE_MCHP_SAM_KIT_MACHINE", (
        "    }, {\n" + "\n".join(lines) +
        "\n    },\n};\n\n#define TYPE_MCHP_SAM_KIT_MACHINE"))
    text = src.read_bytes().decode("utf-8")
    last = max(int(n) for n in re.findall(r"MCHP_SAM_KIT_TYPE\((\d+)\),", text))
    replace_keeping_eol(src, f"    MCHP_SAM_KIT_TYPE({last}),\n",
                        f"    MCHP_SAM_KIT_TYPE({last}),\n"
                        f"    MCHP_SAM_KIT_TYPE({last + 1}),\n")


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


def qemu_row(kit: dict) -> None:
    src = QEMU / "hw" / "arm" / "mchp_kit.c"
    if contains(src, f'MACHINE_TYPE_NAME("{kit["machine"]}")'):
        return
    led, sw = pin(kit["led"]["pin"]), pin(kit["sw"]["pin"])
    letter = lambda p: "ABCD"[p.group]
    lines = [f'        /* {kit["guide"]} */',
             f'        .name = MACHINE_TYPE_NAME("{kit["machine"]}"),',
             f'        .desc = "Microchip {kit["name"]} "',
             f'                "({kit["kit"]}, {kit["core"]})",',
             f'        .soc = TYPE_{kit["device"].upper()}_SOC,']
    if kit.get("cortex_m4"):
        lines.append('        .cpu = ARM_CPU_TYPE_NAME("cortex-m4"),')
    if kit.get("xosc_hz"):
        lines.append(f'        .xosc_hz = {kit["xosc_hz"]},')
    if kit.get("xosc1_hz"):
        lines.append(f'        .xosc1_hz = {kit["xosc1_hz"]},')
    if kit.get("xosc32k_hz"):
        lines.append(f'        .xosc32k_hz = {kit["xosc32k_hz"]},')
    lines.append(f"        .led0 = MCHP_PORT_PIN('{letter(led)}', {led.number}),")
    if not ACTIVE[kit["led"]["active"]]:
        lines.append("        .led0_high = true,")
    lines += [f"        .sw0 = MCHP_PORT_PIN('{letter(sw)}', {sw.number}),",
              f'        .vcom = {kit["vcom"]["sercom"]},']
    replace_keeping_eol(src, "    },\n};\n\n#define TYPE_MCHP_KIT_MACHINE", (
        "    }, {\n" + "\n".join(lines) +
        "\n    },\n};\n\n#define TYPE_MCHP_KIT_MACHINE"))
    text = src.read_bytes().decode("utf-8")
    last = max(int(n) for n in re.findall(r"MCHP_KIT_TYPE\((\d+)\),", text))
    replace_keeping_eol(src, f"    MCHP_KIT_TYPE({last}),\n",
                        f"    MCHP_KIT_TYPE({last}),\n"
                        f"    MCHP_KIT_TYPE({last + 1}),\n")


def board_json(kit: dict) -> None:
    out = ROOT / "tools" / "pp_web" / "boards" / kit["id"]
    out.mkdir(parents=True, exist_ok=True)
    art = kit["art"]
    crystals = {k: v for k, v in (("XOSC", kit.get("xosc_hz")),
                                  ("XOSC1", kit.get("xosc1_hz")),
                                  ("XOSC32K", kit.get("xosc32k_hz"))) if v}
    vcom = kit["vcom"]
    led, sw = kit["led"], kit["sw"]
    uart = sam_vcom(kit) if kit.get("sam") else f"SERCOM{vcom.get('sercom')}"
    board = {
        "id": kit["id"], "name": f"{kit['name']} ({kit['kit']})",
        "machine": kit["machine"], "device": kit["device"].lower(),
        "fidelity": {"level": "datasheet", "checked": kit["checked"]},
        "demo_elf": f"firmware/hello/build/{kit['firmware']}/blinky.elf",
        "crystals": crystals,
        "vcom": f"{uart} ({vcom['tx']}/{vcom['rx']}), "
                f"{kit['debugger']} virtual COM port",
        "source": kit["source"], "image": "top.png", "px_per_mm": 20,
        "origin_mm": [0.0, art["size_mm"][1]], "size_mm": art["size_mm"],
        "leds": [{"id": "LED0", "ref": led["ref"], "at_mm": led["at_mm"],
                  "pin": led["pin"], "active_low": ACTIVE[led["active"]],
                  "color": "#ffc400"}],
        "buttons": [{"id": "SW0", "ref": sw["ref"], "at_mm": sw["at_mm"],
                     "size_mm": sw.get("size_mm", [6.2, 6.4]),
                     "action": "sw0", "pin": sw["pin"]}],
        "headers": [],
    }
    for key in ("pin_headers",):
        if key in kit:
            board[key] = kit[key]
    (out / "board.json").write_text(json.dumps(board, indent=2) + "\n",
                                    newline="\n")


def load(path: str | Path) -> dict:
    kit = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if Path(path).stem != kit["id"]:
        raise SystemExit(f"{path}: file name must be {kit['id']}.yaml")
    return kit


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("kit", nargs="+")
    args = ap.parse_args()
    for path in args.kit:
        kit = load(path)
        firmware(kit)
        profile(kit)
        registries(kit)
        if kit.get("sam"):
            qemu_sam_soc(kit)
            qemu_sam_row(kit)
        else:
            qemu_soc(kit)
            qemu_row(kit)
        board_json(kit)
        print(f"{kit['id']}: {kit['machine']}, firmware/hello/boards/"
              f"{kit['firmware']}")


if __name__ == "__main__":
    main()

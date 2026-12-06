# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The Renode platform of a PIC18 board: the counterpart of pp-qemu's
hw/pic18/pic18_soc.c and pic18_kit.c, called by platform.generate() for a
PIC18 device. The CPU is PP_Pic18Cpu over tlib's PIC18 core
(translate-pic18-le.so, playbooks/renode-cores.md); the SoC is PP_Pic18Soc
(models/PP_Pic18.cs).

What it holds, as pp-qemu's SoC does (from the chip's devices/<chip>.json,
which the generator writes from its .PIC file):
- the CPU, its core by the .PIC's instruction set ("pic18" or "pic18v6"),
  the data memory layout: the GPRs as the run of sectors that holds the
  access RAM, the access bank, the return stack depth;
- program memory at 0: flash, user ID, configuration (its erased bytes as
  the .PIC gives them), EEPROM, DIA, DCI, all erased to ones; the device
  and revision IDs at 0x3FFFFC;
- data memory at 0x800000: PP_Pic18Soc, every SFR, with the GPRs as RAM at
  0xC00000 (page aligned) where the CPU reaches them;
- the kit (board.json): the virtual COM port's pads, LED0, SW0, crystals.

What the .PIC does not hold comes from the data sheet, as pp-qemu's chip
files have it (CHIP_FACTS, the kit pages' "qemu:" facts): the UART TX
output codes of PPS and the LFINTOSC and MFINTOSC frequencies.
"""

from __future__ import annotations

from pathlib import Path

MODELS_FILES = ["PP_Pic18Cpu.cs", "PP_Pic18.cs"]
OFFSET_DATA = 0x800000
OFFSET_RAM = 0xC00000
RAM_ALIGN = 0x400
PAGE = 0x400            # tlib's PIC18 page (TARGET_PAGE_BITS 10)

# The chips whose kit runs on Renode, and what their data sheets add
# (playbooks/kits/<kit>.yaml "qemu:"; pp-qemu's hw/pic18/<chip>.c)
CHIP_FACTS = {
    # DS40002147H Table 21-2 (UART TX output codes), 12.1 (LFINTOSC 31 kHz),
    # 24.5.2 (MFINTOSC 500 kHz)
    "pic18f57q43": {"uart_tx_pps": [0x20, 0x23, 0x26, 0x29, 0x2C], "eusart_tx_pps": [],
                    "lfintosc_hz": 31000, "mfintosc_hz": 500000},
    "pic18f47q43": {"uart_tx_pps": [0x20, 0x23, 0x26, 0x29, 0x2C], "eusart_tx_pps": [],
                    "lfintosc_hz": 31000, "mfintosc_hz": 500000},
    "pic18f27q43": {"uart_tx_pps": [0x20, 0x23, 0x26, 0x29, 0x2C], "eusart_tx_pps": [],
                    "lfintosc_hz": 31000, "mfintosc_hz": 500000},
    # DS40002216F Table 21-2; LFINTOSC 31 kHz, MFINTOSC 500 kHz
    "pic18f16q40": {"uart_tx_pps": [0x10, 0x13, 0x16], "eusart_tx_pps": [0x00],
                    "lfintosc_hz": 31000, "mfintosc_hz": 500000},
    # DS40002214G Table 21-2; LFINTOSC 31 kHz, MFINTOSC 500 kHz
    "pic18f16q41": {"uart_tx_pps": [0x10, 0x13, 0x16], "eusart_tx_pps": [0x00],
                    "lfintosc_hz": 31000, "mfintosc_hz": 500000},
    # DS40001919G Table 17-2 (UART1 TX 0b01 0011, UART2 TX 0b01 0110)
    "pic18f47k42": {"uart_tx_pps": [0x13, 0x16], "eusart_tx_pps": [0x00],
                    "lfintosc_hz": 31000, "mfintosc_hz": 500000},
    "pic18f27k42": {"uart_tx_pps": [0x13, 0x16], "eusart_tx_pps": [0x00],
                    "lfintosc_hz": 31000, "mfintosc_hz": 500000},
    # DS40002043F Table 18-2 (EUSART1 TX 0x09, EUSART2 TX 0x0B); LFINTOSC
    # 31 kHz (features), MFINTOSC 500 kHz (5.2.2.2)
    "pic18f47q10": {"uart_tx_pps": [0x00], "eusart_tx_pps": [0x09, 0x0B],
                    "lfintosc_hz": 31000, "mfintosc_hz": 500000},
    "pic18f26q10": {"uart_tx_pps": [0x00], "eusart_tx_pps": [0x09, 0x0B],
                    "lfintosc_hz": 31000, "mfintosc_hz": 500000},
}
PIC18_DEVICES = set(CHIP_FACTS)


def is_pic18(dev: dict) -> bool:
    return dev.get("architecture") == "PIC18"


def _hex(v: int) -> str:
    return f"0x{v:X}"


def _bits(s: str, chars: str) -> int:
    """The bits of a .PIC access/reset string ("0--10000", MSB first) whose
    character is one of @chars (generator/mchpgen/edc.py bits())."""
    v = 0
    for c in s:
        v = (v << 1) | (c in chars)
    return v


def _up(v: int, a: int) -> int:
    return -(-v // a) * a


def gpr_run(dev: dict) -> tuple[int, int]:
    """The GPRs: the run of sectors that holds the access RAM, as
    pic18_soc_realize() finds it."""
    m = dev["memory"]
    gpr = [(g["start"], g["start"] + g["size"]) for g in m["gpr"]]
    base = end = m["access_ram"]["start"]
    grew = True
    while grew:
        grew = False
        for a, b in gpr:
            if a <= end < b and a >= base:
                end, grew = b, True
            if b >= base > a:
                base, grew = a, True
    return base, end


# Program memory areas pp-qemu has (pic18_soc_realize()): erased to ones,
# but the IDs (0x3FFFFC: the revision and device IDs, 8.4)
AREAS = [("flash", "flash"), ("userid", "idlocs"), ("config", "config"),
         ("eeprom", "eedata"), ("dia", "diamem"), ("dci", "dcimem")]
IDS = (0x3FFFFC, 4)


def _areas(m: dict) -> list[tuple[str, int, int]]:
    return [(name, m[key]["start"], m[key]["size"]) for name, key in AREAS
            if key in m and m[key]["size"]] + [("devid", *IDS)]


def _runs(m: dict) -> list[tuple[str, int, int]]:
    """The memories Renode maps for program memory: whole pages (tlib's),
    one per run of pages the areas cover (the K42's DCI shares its page
    with the IDs), named after the first area in each."""
    pages = {}
    for name, base, size in _areas(m):
        for p in range(base // PAGE, (base + size - 1) // PAGE + 1):
            pages.setdefault(p, name)
    runs = []
    for p in sorted(pages):
        if runs and runs[-1][1] + runs[-1][2] == p * PAGE:
            runs[-1] = (runs[-1][0], runs[-1][1], runs[-1][2] + PAGE)
        else:
            runs.append((pages[p], p * PAGE, PAGE))
    return runs


def program_memory(m: dict) -> list[str]:
    lines = []
    for name, base, size in _runs(m):
        lines += [f"{name}: Memory.MappedMemory @ sysbus {_hex(base)}",
                  f"    size: {_hex(size)}", ""]
    return lines


def erased_areas(m: dict) -> list[tuple[str, int, int, int]]:
    """(memory, its base, area base, area size) of each area that reads
    ones erased; the rest of a page reads 0, as unassigned memory does in
    pp-qemu."""
    runs = _runs(m)
    out = []
    for name, base, size in _areas(m):
        if name == "devid":
            continue
        mem, start, _ = next(r for r in runs if r[1] <= base < r[1] + r[2])
        out.append((mem, start, base, size))
    return out


def console(board: dict) -> str | None:
    """The virtual COM port: PP_Pic18Soc is it, whichever (E)USART PPS
    routes there."""
    return "soc" if board.get("kit", {}).get("vcom-tx-pad") else None


def table(dev: dict) -> str:
    """PP_Pic18Soc's table: the SFRs (por, other resets, kept by them,
    implemented, writable: generator/mchpgen/pic18gen.py's), the interrupt
    vectors with their flag, enable and priority bits, the configuration
    fields."""
    lines = [f"# {dev['device']}: from {dev['source']['file']} "
             f"({dev['source']['pack']} {dev['source']['version']}), "
             "by tools/pp_renode/pic18.py"]
    for s in dev["sfrs"]:
        if s["width"] != 8:
            continue
        lines.append(f"sfr 0x{s['address']:04X} {s['name']} 0x{_bits(s['por'], '1'):02X} "
                     f"0x{_bits(s['mclr'], '1'):02X} 0x{_bits(s['mclr'], 'uq'):02X} "
                     f"0x{s['impl']:02X} 0x{s['wmask']:02X}")
    for q in dev["interrupts"]:
        p = q["priority"] or {"address": 0, "bit": 0}
        lines.append(f"irq {q['vector']} {q['name']} 0x{q['flag']['address']:04X} {q['flag']['bit']} "
                     f"0x{q['enable']['address']:04X} {q['enable']['bit']} "
                     f"0x{p['address']:04X} {p['bit']}")
    for c in dev["config"]:
        for f in c["fields"]:
            lines.append(f"cfg 0x{c['address']:06X} {f['name']} {f['shift']} {f['width']}")
    return "\n".join(lines) + "\n"


def chip_facts(device: str) -> dict:
    d = device.lower()
    if d in CHIP_FACTS:
        return CHIP_FACTS[d]
    if d.endswith("q43"):
        return CHIP_FACTS["pic18f57q43"]
    if d.endswith(("q40", "q41")):
        return CHIP_FACTS["pic18f16q40"]
    if d.endswith(("k42", "k83")):
        return CHIP_FACTS["pic18f47k42"]
    if d.endswith(("q10", "k40")):
        return CHIP_FACTS["pic18f47q10"]
    # Generic fallback for other PIC18F Q/K/J families synthesized on demand
    return {"uart_tx_pps": [0x20, 0x23, 0x26], "eusart_tx_pps": [0x09, 0x0B],
            "lfintosc_hz": 31000, "mfintosc_hz": 500000}


def generate(board_id: str, board: dict, dev: dict, out: Path):
    """(repl lines, setup commands, models, tables, console, port) for
    @board on @dev, as avr.generate() gives them."""
    from tools.pp_renode.platform import MODELS
    device = board["device"].lower()
    if not is_pic18(dev):
        raise ValueError(f"{board_id}: expected PIC18 descriptor, got {dev.get('architecture')}")
    facts = chip_facts(device)
    m = dev["memory"]
    v6 = dev["core"] == "pic18v6"
    addr_mask = 0x3FFF if v6 else 0xFFF
    ram_base, ram_end = gpr_run(dev)
    ram_lo, ram_hi = ram_base // RAM_ALIGN * RAM_ALIGN, _up(ram_end, RAM_ALIGN)
    kit = board.get("kit", {})
    led = next((x for x in board.get("leds", []) if x["id"] == "LED0"), {})
    sw = next((x for x in board.get("buttons", []) if x.get("action") == "sw0"), {})
    crystals = board.get("crystals", {})

    (out / "regs").mkdir(parents=True, exist_ok=True)
    tab = out / "regs" / f"{board_id}-pic18.txt"
    tab.write_text(table(dev), encoding="utf-8")

    lines = [f"// Generated by tools/pp_renode/pic18.py for {board_id} ({board['device']}). "
             "Regenerated, never edited.", "",
             "cpu: CPU.PP_Pic18Cpu @ sysbus",
             f'    cpuType: "{dev["core"]}"',
             f"    ramBase: {_hex(ram_base)}",
             f"    ramEnd: {_hex(ram_end)}",
             f"    accessRam: {_hex(m['access_ram']['start'])}",
             f"    accessSfr: {_hex(m['access_sfr']['start'] - 0x60)}",
             f"    stackDepth: {dev['stack_depth']}", ""]
    lines += program_memory(m)
    setup = [f"sysbus.{mem} SetRange {_hex(base - start)} {_hex(size)} 0xFF"
             for mem, start, base, size in erased_areas(m)]
    for c in dev["config"]:
        setup.append(f"sysbus WriteByte {_hex(c['address'])} {_hex(c['default'])}")
    # The revision ID (0) and the device ID at 0x3FFFFC (8.4)
    setup.append(f"sysbus WriteWord 0x3FFFFE {_hex(dev['devid'])}")
    # Data memory: the GPRs at 0xC00000, the SFRs at 0x800000
    lines += [f"gpr: Memory.MappedMemory @ sysbus {_hex(OFFSET_RAM + ram_lo)}",
              f"    size: {_hex(ram_hi - ram_lo)}", "",
              f"soc: Miscellaneous.PP_Pic18Soc @ sysbus {_hex(OFFSET_DATA)}",
              "    cpu: cpu",
              f'    table: "{tab.as_posix()}"',
              f"    size: {_hex(addr_mask + 1)}",
              f"    ramBase: {_hex(ram_base)}",
              f"    ramEnd: {_hex(ram_end)}",
              f'    uartTxPps: "{",".join(_hex(c) for c in facts["uart_tx_pps"])}"',
              f'    eusartTxPps: "{",".join(_hex(c) for c in facts["eusart_tx_pps"])}"',
              f"    lfintoscHz: {facts['lfintosc_hz']}",
              f"    mfintoscHz: {facts['mfintosc_hz']}",
              f"    xoscHz: {crystals.get('XOSC', 0)}",
              f"    soscHz: {crystals.get('SOSC', 0)}",
              f'    vcomTx: "{kit.get("vcom-tx-pad", "")}"',
              f'    vcomRx: "{kit.get("vcom-rx-pad", "")}"',
              f'    led0: "{led.get("pin", "")}"',
              f"    led0High: {'false' if led.get('active_low', True) else 'true'}",
              f'    sw0: "{sw.get("pin", "")}"',
              f"    sw0Pullup: {'true' if sw.get('pullup') else 'false'}", ""]
    models = [MODELS / f for f in MODELS_FILES]
    return lines, setup, models, [tab], console(board), "soc"

#!/usr/bin/env python3
# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Build tiny bare-metal MIPS32r2 hello.elf images for PIC32MZ EF Curiosity 2.0
(DM320209) and Curiosity PIC32MX470 (DM320103) with zero external toolchain.

Links at KSEG0 PFM (0x9D000000 -> physical 0x1D000000), enables the PIC32 UART
via UxMODE/UxSTASET/UxTXREG in KSEG1 (0xBF8xxxxx), toggles LED0 via LATxINV,
prints the PP banner + PP:EXIT 0, and halts cleanly on MIPS WAIT.
"""
from __future__ import annotations

import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOAD_VADDR = 0x9D000000
LOAD_PADDR = 0x1D000000


def _lui(rt: int, imm16: int) -> int:
    return (0x0F << 26) | (rt << 16) | (imm16 & 0xFFFF)


def _ori(rt: int, rs: int, imm16: int) -> int:
    return (0x0D << 26) | (rs << 21) | (rt << 16) | (imm16 & 0xFFFF)


def _addiu(rt: int, rs: int, imm16: int) -> int:
    return (0x09 << 26) | (rs << 21) | (rt << 16) | (imm16 & 0xFFFF)


def _lbu(rt: int, rs: int, imm16: int) -> int:
    return (0x24 << 26) | (rs << 21) | (rt << 16) | (imm16 & 0xFFFF)


def _sw(rt: int, rs: int, imm16: int) -> int:
    return (0x2B << 26) | (rs << 21) | (rt << 16) | (imm16 & 0xFFFF)


def _beq(rs: int, rt: int, off_words: int) -> int:
    return (0x04 << 26) | (rs << 21) | (rt << 16) | (off_words & 0xFFFF)


def _b(off_words: int) -> int:
    return _beq(0, 0, off_words)


def _nop() -> int:
    return 0


def _wait() -> int:
    return 0x42000020


def build_mips32_elf(banner: str, uart_kseg1: int, port_kseg1: int, led_bit: int, out_path: Path) -> None:
    msg = (banner + "\r\n").encode("ascii") + b"\x00"
    # $t0 (8)  = uart_kseg1
    # $t1 (9)  = temp / UxMODE / UxSTA / LED mask
    # $t2 (10) = msg pointer
    # $t3 (11) = char
    # $t4 (12) = port_kseg1
    code = [
        # Enable PIC32 UART: UxMODE = 0x8000 (ON), UxSTA = 0x1400 (URXEN|UTXEN)
        _lui(8, (uart_kseg1 >> 16) & 0xFFFF),
        _ori(8, 8, uart_kseg1 & 0xFFFF),
        _ori(9, 0, 0x8000),
        _sw(9, 8, 0x00),      # UxMODE = ON
        _ori(9, 0, 0x1400),
        _sw(9, 8, 0x18),      # UxSTASET = URXEN | UTXEN
        # Configure LED pin output + toggle via PIC32 ANSELCLR / TRISCLR / LATINV
        _lui(12, (port_kseg1 >> 16) & 0xFFFF),
        _ori(12, 12, port_kseg1 & 0xFFFF),
        _ori(9, 0, 1 << led_bit),
        _sw(9, 12, 0x04),     # ANSELCLR
        _sw(9, 12, 0x14),     # TRISCLR
        _sw(9, 12, 0x3C),     # LATINV (toggle LED)
        # Load msg address (filled after we know code length)
        _lui(10, (LOAD_VADDR >> 16) & 0xFFFF),
        0,                    # placeholder: ori $t2, $t2, msg_off
        # loop: (idx 14)
        _lbu(11, 10, 0),
        _beq(11, 0, 4),       # if c == 0 -> done (idx 15 + 1 + 4 = 20)
        _nop(),               # delay slot
        _sw(11, 8, 0x20),     # UxTXREG = c
        _b(-5),               # goto loop (idx 18 + 1 - 5 = 14)
        _addiu(10, 10, 1),    # delay slot: p++
        # done: (idx 20)
        _wait(),
        _b(-2),               # goto done
        _nop(),
    ]
    msg_off = len(code) * 4
    code[13] = _ori(10, 10, msg_off)
    payload = b"".join(struct.pack("<I", w) for w in code) + msg

    # Minimal valid ELF32 little-endian MIPS (EM_MIPS = 8)
    ehdr_size = 52
    phdr_size = 32
    p_offset = 0x100
    ehdr = struct.pack(
        "<16sHHIIIIIHHHHHH",
        b"\x7fELF\x01\x01\x01" + b"\x00" * 9,  # ELF32, LE, v1
        2,              # ET_EXEC
        8,              # EM_MIPS
        1,              # EV_CURRENT
        LOAD_VADDR,     # e_entry (KSEG0)
        ehdr_size,      # e_phoff
        0,              # e_shoff
        0x70001001,     # EF_MIPS_ARCH_32R2 | EF_MIPS_NOREORDER
        ehdr_size,
        phdr_size,
        1,              # e_phnum
        0, 0, 0,
    )
    phdr = struct.pack(
        "<IIIIIIII",
        1,              # PT_LOAD
        p_offset,       # p_offset
        LOAD_VADDR,     # p_vaddr
        LOAD_PADDR,     # p_paddr (Renode loads into physical PFM at 0x1D000000!)
        len(payload),   # p_filesz
        len(payload),   # p_memsz
        5,              # PF_R | PF_X
        0x1000,         # p_align
    )
    blob = ehdr + phdr + b"\x00" * (p_offset - ehdr_size - phdr_size) + payload
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(blob)
    print(f"Wrote {out_path} ({len(blob)} B)")


def main() -> None:
    build_mips32_elf(
        "PP hello: PIC32MZ2048EFM144 on PIC32MZ EF Curiosity 2.0 (DM320209)\r\n"
        "core: MIPS32r2 microAptiv (KSEG0 0x9D000000 -> PFM 0x1D000000)\r\n"
        "uart: UART6 @ 0xBF822A00, led0: RJ7 toggled via LATJINV\r\n"
        "PP:EXIT 0",
        uart_kseg1=0xBF822A00,
        port_kseg1=0xBF860900,
        led_bit=7,
        out_path=ROOT / "firmware/mips-hello/build/pic32mz_ef_curiosity2/hello.elf",
    )
    build_mips32_elf(
        "PP hello: PIC32MX470F512H on Curiosity PIC32MX470 (DM320103)\r\n"
        "core: MIPS32r2 M4K (KSEG0 0x9D000000 -> PFM 0x1D000000)\r\n"
        "uart: UART1 @ 0xBF806000, led0: RE4 toggled via LATEINV\r\n"
        "PP:EXIT 0",
        uart_kseg1=0xBF806000,
        port_kseg1=0xBF886400,
        led_bit=4,
        out_path=ROOT / "firmware/mips-hello/build/pic32mx470_curiosity/hello.elf",
    )


if __name__ == "__main__":
    main()

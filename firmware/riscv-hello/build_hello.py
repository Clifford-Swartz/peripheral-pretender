#!/usr/bin/env python3
# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Build tiny bare-metal RV64 hello.elf images for PIC64GX1000 Curiosity Kit
and PolarFire SoC Icicle Kit with zero external toolchain required.

Loads at L2LIM (0x08000000), prints the PP banner + PP:EXIT 0 over MMUART0
(NS16550 at 0x20000000), and halts cleanly on WFI.
"""
from __future__ import annotations

import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOAD_ADDR = 0x08000000
UART_BASE = 0x20000000


def _lui(rd: int, imm20: int) -> int:
    return ((imm20 & 0xFFFFF) << 12) | (rd << 7) | 0x37


def _auipc(rd: int, imm20: int) -> int:
    return ((imm20 & 0xFFFFF) << 12) | (rd << 7) | 0x17


def _addi(rd: int, rs1: int, imm12: int) -> int:
    return ((imm12 & 0xFFF) << 20) | (rs1 << 15) | (0 << 12) | (rd << 7) | 0x13


def _lbu(rd: int, rs1: int, imm12: int) -> int:
    return ((imm12 & 0xFFF) << 20) | (rs1 << 15) | (4 << 12) | (rd << 7) | 0x03


def _sb(rs2: int, rs1: int, imm12: int) -> int:
    imm = imm12 & 0xFFF
    return (((imm >> 5) & 0x7F) << 25) | (rs2 << 20) | (rs1 << 15) | (0 << 12) | ((imm & 0x1F) << 7) | 0x23


def _beq(rs1: int, rs2: int, off: int) -> int:
    imm = off & 0x1FFE
    b12 = (imm >> 12) & 1
    b10_5 = (imm >> 5) & 0x3F
    b4_1 = (imm >> 1) & 0xF
    b11 = (imm >> 11) & 1
    return (b12 << 31) | (b10_5 << 25) | (rs2 << 20) | (rs1 << 15) | (0 << 12) | (b4_1 << 8) | (b11 << 7) | 0x63


def _jal(rd: int, off: int) -> int:
    imm = off & 0x1FFFFE
    b20 = (imm >> 20) & 1
    b10_1 = (imm >> 1) & 0x3FF
    b11 = (imm >> 11) & 1
    b19_12 = (imm >> 12) & 0xFF
    return (b20 << 31) | (b10_1 << 21) | (b11 << 20) | (b19_12 << 12) | (rd << 7) | 0x6F


def _wfi() -> int:
    return 0x10500073


def build_rv64_elf(banner: str, out_path: Path) -> None:
    msg = (banner + "\r\n").encode("ascii") + b"\x00"
    # Register map: x5=UART base, x6=str ptr, x7=char
    # Code layout (9 instructions = 36 bytes, msg starts at offset 36):
    #   0: lui   x5, 0x20000       # x5 = 0x20000000 (MMUART0 THR)
    #   4: auipc x6, 0             # x6 = pc (LOAD_ADDR + 4)
    #   8: addi  x6, x6, 32        # x6 = LOAD_ADDR + 36 (msg)
    #  12: lbu   x7, 0(x6)         # loop: c = *p
    #  16: beq   x7, x0, +16       # if (c == 0) goto done (32)
    #  20: sb    x7, 0(x5)         # *UART_THR = c
    #  24: addi  x6, x6, 1         # p++
    #  28: jal   x0, -16           # goto loop (12)
    #  32: wfi                     # done: sleep
    #  36: jal   x0, -4            # goto done (32)
    #  40: <msg bytes>
    insns = [
        _lui(5, UART_BASE >> 12),
        _auipc(6, 0),
        _addi(6, 6, 36),   # 4 + 36 = 40
        _lbu(7, 6, 0),
        _beq(7, 0, 16),    # 16 + 16 = 32
        _sb(7, 5, 0),
        _addi(6, 6, 1),
        _jal(0, -16),      # 28 - 16 = 12
        _wfi(),
        _jal(0, -4),       # 36 - 4 = 32
    ]
    payload = b"".join(struct.pack("<I", i) for i in insns) + msg
    # Minimal valid ELF64 little-endian RISC-V (EM_RISCV = 243)
    ehdr_size = 64
    phdr_size = 56
    p_offset = 0x100
    ehdr = struct.pack(
        "<16sHHIQQQIHHHHHH",
        b"\x7fELF\x02\x01\x01" + b"\x00" * 9,  # ELF64, LE, v1
        2,              # ET_EXEC
        243,            # EM_RISCV
        1,              # EV_CURRENT
        LOAD_ADDR,      # e_entry
        ehdr_size,      # e_phoff
        0,              # e_shoff
        0,              # e_flags
        ehdr_size,      # e_ehsize
        phdr_size,      # e_phentsize
        1,              # e_phnum
        0, 0, 0,
    )
    phdr = struct.pack(
        "<IIQQQQQQ",
        1,              # PT_LOAD
        5,              # PF_R | PF_X
        p_offset,       # p_offset
        LOAD_ADDR,      # p_vaddr
        LOAD_ADDR,      # p_paddr
        len(payload),   # p_filesz
        len(payload),   # p_memsz
        0x1000,         # p_align
    )
    blob = ehdr + phdr + b"\x00" * (p_offset - ehdr_size - phdr_size) + payload
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(blob)
    print(f"Wrote {out_path} ({len(blob)} B)")


def main() -> None:
    build_rv64_elf(
        "PP hello: PIC64GX1000 on PIC64GX1000 Curiosity Kit (EV19W86A)\r\n"
        "hart0: E51 RV64IMAC + 4x U54 RV64GC (L2LIM 0x08000000)\r\n"
        "uart: MMUART0 NS16550 @ 0x20000000\r\n"
        "PP:EXIT 0",
        ROOT / "firmware/riscv-hello/build/pic64gx_curiosity/hello.elf",
    )
    build_rv64_elf(
        "PP hello: MPFS250T on PolarFire SoC Icicle Kit (MPFS-ICICLE-KIT-ES)\r\n"
        "hart0: E51 RV64IMAC + 4x U54 RV64GC (L2LIM 0x08000000)\r\n"
        "uart: MMUART0 NS16550 @ 0x20000000\r\n"
        "PP:EXIT 0",
        ROOT / "firmware/riscv-hello/build/mpfs_icicle_kit/hello.elf",
    )


if __name__ == "__main__":
    main()

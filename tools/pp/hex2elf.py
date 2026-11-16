#
# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
#
"""An Intel HEX image as an ELF QEMU can load: py -m tools.pp.hex2elf a.hex a.elf

Microchip publishes prebuilt images of its kit demos as HEX. QEMU's -kernel
takes an ELF or a flat binary, and a flat binary of a HEX that also programs
the user row (0x804000) is 8 MiB of padding. One PT_LOAD per contiguous run
keeps the addresses, the vector table and the fuses where they belong.

PIC32 MIPS images (--mips) keep their physical addresses (program flash at
0x1D000000, boot flash and DEVCFGn at 0x1FC00000); the core starts at the
reset vector, 0xBFC00000.
"""
from __future__ import annotations

import argparse
import struct
from pathlib import Path

EM_ARM = 40
EF_ARM_EABI5 = 0x05000000
EM_MIPS = 8
MIPS_RESET = 0xBFC00000
PF_RWX = 7
EHDR, PHDR = 52, 32


def parse_hex(text: str) -> list[tuple[int, bytes]]:
    """The image as sorted (address, bytes) runs, contiguous ones merged."""
    data: dict[int, int] = {}
    base = 0
    for n, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        if not line.startswith(":"):
            raise ValueError(f"line {n}: not a HEX record")
        rec = bytes.fromhex(line[1:])
        if sum(rec) & 0xFF:
            raise ValueError(f"line {n}: bad checksum")
        count, addr, kind = rec[0], rec[1] << 8 | rec[2], rec[3]
        body = rec[4:4 + count]
        if kind == 0:
            for i, b in enumerate(body):
                data[base + addr + i] = b
        elif kind == 1:
            break
        elif kind == 2:
            base = int.from_bytes(body, "big") << 4
        elif kind == 4:
            base = int.from_bytes(body, "big") << 16
        elif kind in (3, 5):
            continue                    # start address: the vector table rules
        else:
            raise ValueError(f"line {n}: record type {kind}")
    runs: list[tuple[int, bytearray]] = []
    for a in sorted(data):
        if runs and runs[-1][0] + len(runs[-1][1]) == a:
            runs[-1][1].append(data[a])
        else:
            runs.append((a, bytearray([data[a]])))
    return [(a, bytes(b)) for a, b in runs]


def make_elf(runs: list[tuple[int, bytes]], entry: int | None = None,
             machine: int = EM_ARM, flags: int = EF_ARM_EABI5) -> bytes:
    """A little-endian ELF32, for Arm unless told, with one PT_LOAD per run."""
    if entry is None:
        vectors = next((b for a, b in runs if a == 0 and len(b) >= 8), None)
        entry = struct.unpack_from("<I", vectors, 4)[0] if vectors else 0
    phoff = EHDR
    offset = phoff + PHDR * len(runs)
    phdrs, blobs = b"", b""
    for addr, blob in runs:
        phdrs += struct.pack("<8I", 1, offset, addr, addr, len(blob),
                             len(blob), PF_RWX, 1)
        blobs += blob
        offset += len(blob)
    ident = b"\x7fELF\x01\x01\x01" + bytes(9)
    ehdr = ident + struct.pack("<2H5I6H", 2, machine, 1, entry, phoff, 0,
                               flags, EHDR, PHDR, len(runs), 0, 0, 0)
    return ehdr + phdrs + blobs


def convert(src: Path, dst: Path, mips: bool = False
            ) -> list[tuple[int, bytes]]:
    runs = parse_hex(src.read_text(encoding="ascii"))
    dst.write_bytes(make_elf(runs, MIPS_RESET, EM_MIPS, 0) if mips
                    else make_elf(runs))
    return runs


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("hex")
    ap.add_argument("elf")
    ap.add_argument("--mips", action="store_true",
                    help="a PIC32 MIPS image (qemu-system-mipsel)")
    args = ap.parse_args()
    for addr, blob in convert(Path(args.hex), Path(args.elf), args.mips):
        print(f"0x{addr:08X} {len(blob)} bytes")


if __name__ == "__main__":
    main()

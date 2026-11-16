# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Run a pic24-hello instruction test (firmware/pic24-hello/tests) in the
MPLAB X simulator (MDB, Hwtool SIM) and write its results the way the
twin's console prints them: the reference the CPU model is checked
against (tests/test_pic24_isa.py).

The image stops at isa_done(); the results are the isa_count words at
isa_results, read with MDB's "x /r<n>xh <addr>". The simulator is
Microchip's model of the core, not silicon.

  py -m harness.mdb_pic24 build/dm240016/isa_alu.elf --device PIC24FJ256GA705 --out tests/golden/isa_alu.txt
"""
from __future__ import annotations

import argparse
import re
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

MPLABX = Path("C:/Program Files/Microchip/MPLABX/v6.20")
XC16 = Path("C:/Program Files/Microchip/xc16/v2.10")

_HEX = re.compile(r"^[0-9a-fA-F]{4}$")


class MdbError(Exception):
    pass


def symbols(elf: Path) -> dict[str, int]:
    out = subprocess.run([str(XC16 / "bin" / "xc16-nm.exe"), str(elf)],
                         capture_output=True, text=True, check=True).stdout
    syms = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def count(elf: Path, addr: int) -> int:
    """The isa_count word at program address @addr, from the ELF's
    program sections (4 bytes per program word, 2 per address)."""
    data = elf.read_bytes()
    shoff, = struct.unpack_from("<I", data, 0x20)
    shentsize, shnum = struct.unpack_from("<HH", data, 0x2e)
    for i in range(shnum):
        (_, stype, _, saddr, soff, ssize) = struct.unpack_from(
            "<IIIIII", data, shoff + i * shentsize)
        if stype == 1 and saddr <= addr < saddr + ssize // 2:
            off = soff + (addr - saddr) * 2
            return struct.unpack_from("<H", data, off)[0]
    raise MdbError(f"no isa_count word at 0x{addr:x}")


def run(elf: Path, device: str, mplabx: Path = MPLABX) -> list[int]:
    syms = symbols(elf)
    n = count(elf, syms["_isa_count"])
    mdb = mplabx / "mplab_platform" / "bin" / "mdb.bat"
    cmds = [f"device {device}", "hwtool SIM", f"program {elf.as_posix()}",
            f"break *0x{syms['_isa_done']:x}", "run", "wait 60000",
            f"x /r{n}xh 0x{syms['_isa_results']:x}", "quit"]
    with tempfile.TemporaryDirectory(prefix="pp-mdb-") as tmp:
        cmd = Path(tmp) / "cmd.txt"
        cmd.write_text("\n".join(cmds) + "\n")
        proc = subprocess.run(["cmd.exe", "/c", str(mdb), str(cmd)],
                              capture_output=True, text=True,
                              errors="replace", timeout=900)
    log = proc.stdout + proc.stderr
    words: list[int] = []
    grab = False
    for line in log.splitlines():
        if line.startswith("x /r"):
            grab = True
            continue
        if grab:
            toks = line.split()
            if toks and all(_HEX.match(t) for t in toks):
                words += [int(t, 16) for t in toks]
            elif words:
                break
    if len(words) != n:
        raise MdbError(f"read {len(words)} of {n} words; log:\n{log[-3000:]}")
    return words


def format_words(words: list[int]) -> str:
    lines = []
    for i in range(0, len(words), 8):
        lines.append(" ".join(f"{w:04X}" for w in words[i:i + 8]))
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="py -m harness.mdb_pic24",
                                 description=__doc__.splitlines()[0])
    ap.add_argument("elf", nargs="+")
    ap.add_argument("--device", required=True, help="e.g. PIC24FJ256GA705")
    ap.add_argument("--out", help="output file, or a folder for several")
    args = ap.parse_args(argv)
    for e in args.elf:
        elf = Path(e)
        try:
            words = run(elf, args.device)
        except (MdbError, subprocess.SubprocessError, OSError, KeyError) as exc:
            print(f"mdb_pic24: {elf}: {exc}", file=sys.stderr)
            return 2
        text = format_words(words)
        if args.out:
            out = Path(args.out)
            if out.is_dir():
                out = out / (elf.stem + ".txt")
            out.write_text(text, newline="\n")
            print(f"{elf.name}: {len(words)} words -> {out}")
        else:
            sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())

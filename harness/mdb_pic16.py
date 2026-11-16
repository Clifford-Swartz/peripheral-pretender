# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Run a PIC16 image in the MPLAB X simulator and dump linear data memory.

The instruction test images (firmware/pic16-insn) log into linear data
memory (FSR 0x2000 up) and write 0xA5 to 0x7F when done. This runs one in
MDB (Hwtool SIM, no hardware), halts it, and saves the banked GPRs as the
linear block they form (DS40001985B 5.6.2: 80 bytes of each bank from
x20h), plus the done byte:

  py -m harness.mdb_pic16 firmware/pic16-insn/build/core.elf --out core.bin

The simulator is Microchip's model, not silicon: it is the CPU reference
for these images (playbooks/oracles.md). Its warnings (W0xxx) are printed.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tempfile
from pathlib import Path

MPLABX = Path("C:/Program Files/Microchip/MPLABX/v6.20")
MDB = MPLABX / "mplab_platform" / "bin" / "mdb.bat"
GPR_BANK = 80
DONE_ADDR = 0x7F


def banked(linear: int) -> int:
    """Traditional address of linear data memory byte @linear."""
    return (linear // GPR_BANK) * 0x80 + 0x20 + linear % GPR_BANK


def command_file(elf: Path, device: str, nbytes: int, wait_ms: int) -> str:
    lines = [f"device {device}", "hwtool SIM", f"program {elf.as_posix()}",
             "run", f"wait {wait_ms}", "halt", f"x /r1xb 0x{DONE_ADDR:x}"]
    for start in range(0, nbytes, GPR_BANK):
        count = min(GPR_BANK, nbytes - start)
        lines.append(f"x /r{count}xb 0x{banked(start):x}")
    lines.append("quit")
    return "\n".join(lines) + "\n"


_HEX_LINE = re.compile(r"^(?:[0-9a-f]{2}\s+)+$")


def parse(log: str) -> tuple[int, bytes]:
    """(done byte, the logged bytes) from MDB's output."""
    blocks: list[list[int]] = []
    current: list[int] | None = None
    for line in log.splitlines():
        if line.startswith("x /r"):
            current = []
            blocks.append(current)
            continue
        if current is not None and _HEX_LINE.match(line.strip() + " "):
            current += [int(b, 16) for b in line.split()]
    if not blocks:
        raise RuntimeError("no memory dump in the MDB output")
    done = blocks[0][0] if blocks[0] else -1
    return done, bytes(b for block in blocks[1:] for b in block)


def run(elf: Path, device: str = "PIC16F18446", nbytes: int = 2032,
        wait_ms: int = 3000) -> tuple[int, bytes, list[str]]:
    with tempfile.TemporaryDirectory() as tmp:
        cmd = Path(tmp) / "cmd.txt"
        cmd.write_text(command_file(elf, device, nbytes, wait_ms))
        proc = subprocess.run([str(MDB), str(cmd)], capture_output=True,
                              text=True, errors="replace", timeout=600)
    log = proc.stdout + proc.stderr
    warnings = sorted(set(re.findall(r"^(W\d{4}-\w+: .*)$", log, re.M)))
    done, data = parse(log)
    return done, data, warnings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("elf", type=Path)
    ap.add_argument("--device", default="PIC16F18446")
    ap.add_argument("--bytes", type=int, default=2032,
                    help="linear bytes to dump (default: all 2032 GPRs)")
    ap.add_argument("--wait", type=int, default=3000,
                    help="milliseconds to run before halting")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    done, data, warnings = run(args.elf, args.device, args.bytes, args.wait)
    for w in warnings:
        print(w, file=sys.stderr)
    if done != 0xA5:
        print(f"the image did not finish (0x7F = 0x{done:02x})",
              file=sys.stderr)
        return 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(data)
    print(f"{args.out}: {len(data)} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())

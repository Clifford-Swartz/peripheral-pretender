# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""How fast Renode runs an image to its PP:EXIT, for comparing engines
(docs/research/renode-vs-qemu.md).

    py -m tools.pp_renode.speed <elf> [--board ev15n46a] [--mips 32]

Renode runs as fast as it can: the CPU at @mips (32, near QEMU's -icount
shift=5, 31.25 MIPS, which `py -m tools.pp run --icount 5` uses) and
virtual time skipping ahead when the CPU sleeps (Renode's
SetGlobalAdvanceImmediately, as QEMU's sleep=off). Printed: the wall time
from Renode's launch to the CPU starting (the models compile), from the
CPU starting to PP:EXIT, and the virtual time at PP:EXIT.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

from tools import store

from .session import RenodeSession


async def measure(elf: Path, board_id: str, mips: int,
                  limit_s: float = 600.0) -> dict:
    board = json.loads((store.board(board_id) / "board.json")
                       .read_text(encoding="utf-8"))
    uart: list[str] = []
    s = RenodeSession(board, elf, lambda m: m["type"] == "uart"
                      and uart.append(m["data"]), pace=False,
                      before_start=(f"cpu PerformanceInMips {mips}",
                                    "emulation SetGlobalAdvanceImmediately "
                                    "true"))
    t0 = time.monotonic()
    await s.start()
    t1 = time.monotonic()
    try:
        while "PP:EXIT" not in "".join(uart):
            if time.monotonic() - t1 > limit_s:
                raise TimeoutError(f"no PP:EXIT in {limit_s:g} s")
            await asyncio.sleep(0.01)
        t2 = time.monotonic()
        virtual = await s.virtual_s()
    finally:
        await s.stop()
    text = "".join(uart)
    return {"elf": str(elf), "board": board_id, "mips": mips,
            "start_s": round(t1 - t0, 2), "run_s": round(t2 - t1, 2),
            "virtual_s": virtual, "chars": len(text),
            "exit": text[text.index("PP:EXIT"):].split("\n")[0].strip()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="py -m tools.pp_renode.speed",
                                 description=__doc__.split("\n")[0])
    ap.add_argument("elf", type=Path)
    ap.add_argument("--board", default="ev15n46a")
    ap.add_argument("--mips", type=int, default=32)
    a = ap.parse_args(argv)
    print(json.dumps(asyncio.run(measure(a.elf, a.board, a.mips))))
    return 0


if __name__ == "__main__":
    sys.exit(main())

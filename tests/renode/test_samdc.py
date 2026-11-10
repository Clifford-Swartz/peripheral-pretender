# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Renode (docs/design/packs.md section 5) on the SAM D/DA/R/HA/W25 and C21
kits: the boards of the U22xx generation whose older system controllers
(SYSCTRL U2100, GCLK U2102, PM U2206) and peripheral versions the MC00's
models did not cover. hello.elf to PP:EXIT 0 and blinky on the bench per
board, and the models ported for them, each against pp-qemu's behaviour."""

import asyncio
import json
from pathlib import Path

import pytest

from tools.pp_renode.platform import generate
from tools.pp_renode.run import RenodeNotFound, find_renode, run

ROOT = Path(__file__).resolve().parents[2]
BOARDS = ROOT / "tools" / "pp_web" / "boards"
BUILD = ROOT / "firmware" / "hello" / "build"

# Board id -> firmware/hello build folder
KITS = {"atsamd21-xpro": "sam_d21_xpro"}


def _renode():
    try:
        find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))


def _elf(build: str, app: str) -> Path:
    elf = BUILD / build / f"{app}.elf"
    if not elf.is_file():
        pytest.skip(f"{app}.elf not built (make -C firmware/hello "
                    f"BOARD={build} APP={app})")
    return elf


@pytest.mark.parametrize("board_id", sorted(KITS))
def test_hello(board_id):
    """hello.elf passes every check on the generated platform."""
    _renode()
    elf = _elf(KITS[board_id], "hello")
    res = run(elf, board_id, seconds=3)
    assert res.firmware_exit == 0, res.uart + res.log[-2000:]


@pytest.mark.parametrize("board_id", sorted(KITS))
def test_blinky(board_id):
    """blinky on a RenodeSession blinks LED0 and SW0 (driven low) counts a
    press."""
    from tools.pp_renode.session import RenodeSession, available
    _renode()
    elf = _elf(KITS[board_id], "blinky")
    board = json.loads((BOARDS / board_id / "board.json")
                       .read_text(encoding="utf-8"))
    assert available(board)
    led = board["leds"][0]["pin"]
    group, bit = led[1].lower(), int(led[2:])

    async def scenario():
        seen, uart = [], []

        def emit(m):
            if m["type"] == "levels":
                seen.append(m["levels"][group] >> bit & 1)
            elif m["type"] == "uart":
                uart.append(m["data"])
        s = RenodeSession(board, elf, emit)
        await s.start()
        try:
            await asyncio.sleep(3)
            await s.press("sw0", True)
            await asyncio.sleep(1)
            await s.press("sw0", False)
            await asyncio.sleep(0.5)
        finally:
            await s.stop()
        return seen, "".join(uart)

    seen, uart = asyncio.run(scenario())
    assert "PP blinky: " in uart, uart
    assert {0, 1} <= set(seen), seen
    assert "SW0 pressed" in uart, uart

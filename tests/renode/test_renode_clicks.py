# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Click boards on Renode: the same firmware shows the same thing as on
pp-qemu, on the dev board with the Clicks in its sockets and on the bare
chip with the Clicks' circuits wired to its pads (a product board).

The example is examples/mplab/rotary_oledc_angle: an OLED C Click (SSD1351,
PP_Ssd1351) on EXT1 and a Rotary R Click (two 74HC595 and an EC12D encoder,
PP_ClickRotary) on EXT2 of the PIC32CM MC00 Curiosity Pro, both on SERCOM1's
SPI."""
import asyncio
import base64
import json
from pathlib import Path

import pytest

from tools import store

ROOT = Path(__file__).resolve().parents[2]
ELF = ROOT / ("examples/mplab/rotary_oledc_angle/firmware/"
              "pic32cm_mc00_curiosity_pro.X/dist/pic32cm_mc00_curiosity_pro/"
              "production/pic32cm_mc00_curiosity_pro.X.production.elf")
CLICKS = {"ext1": "oledc", "ext2": "rotaryr"}


def _renode():
    from tools.pp_renode.run import RenodeNotFound, find_renode
    try:
        return find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))


def _board(board_id):
    return json.loads((store.board(board_id) / "board.json")
                      .read_text(encoding="utf-8"))


def lit(frame: bytes) -> int:
    return sum(1 for i in range(0, len(frame), 2) if frame[i] | frame[i + 1])


async def on_renode(board, clicks):
    """What the two Clicks show at rest, three detents clockwise, and after
    a push of the knob: (the OLED's picture, the LED ring), and the UART."""
    from tools.pp_renode.session import RenodeSession
    uart, seen = [], {}
    s = RenodeSession(board, ELF,
                      lambda m: uart.append(m["data"]) if m["type"] == "uart" else None,
                      clicks=clicks)
    await s.start()
    try:
        oled, rotary = s._click_paths["ext1"], s._click_paths["ext2"]

        async def said(command):
            return (await s.monitor.execute(command)).strip().split()[-1].strip('"')

        async def settle():
            last, same = None, 0
            for _ in range(100):
                await asyncio.sleep(0.2)
                now = await said(f"{oled} FrameGen")
                same = same + 1 if now == last else 0
                last = now
                if same >= 5:
                    break
            return (base64.b64decode(await said(f"{oled} Frame")),
                    int(await said(f"{rotary} Outputs"), 16))

        for step in ("rest", "turned", "pushed"):
            if step == "turned":
                await s.set_click("ext2", "position", 3)
            elif step == "pushed":
                await s.set_click("ext2", "pressed", True)
                await asyncio.sleep(0.6)
                await s.set_click("ext2", "pressed", False)
            await asyncio.sleep(0.6)
            seen[step] = await settle()
    finally:
        await s.stop()
    seen["uart"] = "".join(uart)
    return seen


@pytest.fixture(scope="module")
def renode_proto():
    _renode()
    if not ELF.is_file():
        pytest.skip("the rotary_oledc_angle example is not built")
    return asyncio.run(on_renode(_board("ev15n46a"), CLICKS))


def test_spi_clicks_are_wired_from_the_socket():
    """The platform puts both Clicks on the socket's SPI host with a chip
    select number each, their pins on the socket's pads (AN through the
    adapter's pin map), the Clicks' pull resistors on the pads, and binds
    the models once it is loaded."""
    from tools.pp_renode.platform import click_entries, socket_pads
    board = _board("ev15n46a")
    ext1 = next(h for h in board["headers"] if h.get("slot") == "ext1")
    ext2 = next(h for h in board["headers"] if h.get("slot") == "ext2")
    assert socket_pads(board, ext1)["an"] == "PB08"
    assert {r: socket_pads(board, ext2)[r] for r in ("an", "rst", "cs", "pwm", "int")} == \
        {"an": "PA08", "rst": "PA10", "cs": "PA15", "pwm": "PB22", "int": "PA28"}
    lines, paths, setup = click_entries(board, CLICKS)
    text = "\n".join(lines)
    assert "ext1_oledc: Miscellaneous.PP_Ssd1351 @ sercom1 0" in text
    assert "ext2_rotaryr: Miscellaneous.PP_ClickRotary @ sercom1 1" in text
    assert "csPin: 17" in text and "dcPin: 42" in text       # PA17, PB10
    assert "encBPin: 8" in text and "latchPin: 15" in text   # PA08, PA15
    assert paths == {"ext1": "sysbus.sercom1.ext1_oledc",
                     "ext2": "sysbus.sercom1.ext2_rotaryr"}
    # R7 on CS and R8 on RST up, R9 on INT down; the Rotary's R18, R19
    assert "sysbus.port Drive 17 1" in setup and "sysbus.port Drive 34 0" in setup
    assert "sysbus.port Drive 10 1" in setup and "sysbus.port Drive 15 0" in setup
    assert setup[-1] == "sysbus.sercom1.ext2_rotaryr Connect"


def test_every_models_file_is_there(tmp_path):
    """The Clicks' model file map does not hide the SoC models' (PP_Mclk5x
    is in PP_Same5x.cs): one map had replaced the other, and no SAM E5x
    board loaded."""
    from tools.pp_renode.platform import generate
    for board_id in ("atsame54-xpro", "ev15n46a"):
        missing = [m.name for m in generate(board_id, tmp_path).models
                   if not m.is_file()]
        assert not missing, (board_id, missing)


def test_the_example_runs_on_renode(renode_proto):
    """The OLED shows the angle, turning the knob changes the picture and
    moves the lit LED, and a push takes it back to rest."""
    p = renode_proto
    assert "Rotary angle on an OLED C" in p["uart"]
    assert "angle 0\r\n" in p["uart"] and "angle 36\r\n" in p["uart"]
    assert p["uart"].rstrip().endswith("angle 0")
    assert lit(p["rest"][0]) > 100
    assert p["rest"][0] != p["turned"][0]
    assert p["rest"][1] != p["turned"][1]
    assert bin(p["rest"][1]).count("1") == 1 and bin(p["turned"][1]).count("1") == 1
    assert p["pushed"] == p["rest"]


def test_the_chip_with_the_clicks_wired_to_its_pads(renode_proto):
    """A product board: the bare chip, no sockets, each Click's circuit on
    the pads its socket pins had. Same pictures, same LEDs."""
    from tools.pp_renode.platform import socket_pads
    dev = _board("ev15n46a")
    wired = {}
    for slot, cid in CLICKS.items():
        header = next(h for h in dev["headers"] if h.get("slot") == slot)
        wired[slot] = {"id": cid, "pads": socket_pads(dev, header),
                       "bus": dev["mikrobus_buses"]["spi"]}
    chip = _board("chip-pic32cm1216mc00048-tqfp48")
    made = asyncio.run(on_renode(chip, wired))
    for step in ("rest", "turned", "pushed"):
        assert made[step] == renode_proto[step], step


@pytest.mark.qemu
def test_renode_shows_what_pp_qemu_shows(renode_proto, qemu_path, qemu_machines,
                                         tmp_path):
    """Frame for frame and LED for LED, the two engines agree."""
    if "pic32cm-mc00-cpro" not in qemu_machines:
        pytest.skip("QEMU build lacks the MC00 board machine")
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "pp_test_make_board", ROOT / "tests" / "web" / "test_make_board.py")
    web = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(web)
    q = asyncio.run(web.observe("mc00-rotary-oled", tmp_path))
    for step in ("rest", "turned", "pushed"):
        frame, outputs = q[step]
        assert base64.b64decode(frame) == renode_proto[step][0], step
        assert outputs == renode_proto[step][1], step

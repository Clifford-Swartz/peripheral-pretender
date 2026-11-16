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
import os
import re
from pathlib import Path

import pytest

from tools import store

ROOT = Path(__file__).resolve().parents[2]
ELF = ROOT / ("examples/mplab/rotary_oledc_angle/firmware/"
              "pic32cm_mc00_curiosity_pro.X/dist/pic32cm_mc00_curiosity_pro/"
              "production/pic32cm_mc00_curiosity_pro.X.production.elf")
CLICKS = {"ext1": "oledc", "ext2": "rotaryr"}
CHIP = "chip-pic32cm1216mc00048-tqfp48"
# One board of each family whose models share files (MODEL_FILES): the SAM
# E54 Xplained Pro, the PIC32CK GC01 and PIC32CZ CA70 Curiosity Ultras, the
# WBZ451 Curiosity
OWN_RENODE = ("atsame54-xpro", "ev44p93a", "ev56t44a", "ev96b94a")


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
    is in PP_Same5x.cs, by MODEL_FILES): one map had replaced the other,
    and no SAM E5x board loaded."""
    from tools.pp_renode import platform
    assert platform.MODEL_FILES["PP_Oscctrl5x"] == "PP_Same5x.cs"
    for board_id in ("ev15n46a",) + OWN_RENODE:
        missing = [m.name for m in platform.generate(board_id, tmp_path).models
                   if not m.is_file()]
        assert not missing, (board_id, missing)


@pytest.mark.parametrize("board_id", OWN_RENODE)
def test_a_board_loads_in_a_renode_of_its_own(board_id):
    """One board of each family the file map had broken, in a Renode
    started for it: the tests' shared Renode has every model in its
    assembly and loaded these boards all the same."""
    _renode()
    from tools.pp_renode.session import MONITOR_ERROR, _monitor
    said = asyncio.run(_monitor(board_id, ["peripherals", "sysbus.cpu PC"]))
    assert "sysbus" in said[0] and "cpu" in said[0], said
    assert not any(MONITOR_ERROR in s for s in said), said
    assert re.fullmatch(r"0x[0-9A-Fa-f]+", said[1].strip()), said


# -- the whole table ----------------------------------------------------------

def qemu_clicks() -> dict:
    """pp-qemu's mikrobus_clicks[] (hw/misc/mikrobus.c): each Click id's
    device type (None: resistors only) and bus kind."""
    source = Path(os.environ.get("PP_QEMU_SRC", ROOT.parent / "pp-qemu")) / \
        "hw" / "misc" / "mikrobus.c"
    if not source.is_file():
        pytest.skip(f"no pp-qemu tree at {source.parents[2]} (PP_QEMU_SRC)")
    text = source.read_text(encoding="utf-8")
    table = text[text.index("mikrobus_clicks[] = {"):]
    table = table[:table.index("\n};")]
    # { "id", "description" ["more of it"], TYPE_X or NULL, CLICK_BUS, ...
    found = re.findall(r'\{\s*"([^"]+)",\s*(?:"(?:[^"\\]|\\.)*"\s*)+,'
                       r'\s*(\w+),\s*CLICK_(\w+)\s*,', table)
    assert len(found) == len(re.findall(r'(?m)^    \{ "', table)), \
        "an entry of mikrobus_clicks[] this does not read"
    return {cid: (None if dev == "NULL" else dev, kind.lower())
            for cid, dev, kind in found}


def test_every_click_of_pp_qemu_is_on_renode():
    """CLICK_MODELS is pp-qemu's mikrobus_clicks[] again: every Click id
    there has an entry here, on the same kind of bus, with a model where
    QEMU has a device. A Click added to pp-qemu fails here until it is
    ported (playbooks/renode-clicks.md)."""
    from tools.pp_renode.platform import CLICK_MODELS
    qemu = qemu_clicks()
    assert len(qemu) >= 38, sorted(qemu)
    assert not sorted(set(qemu) - set(CLICK_MODELS)), "not on Renode yet"
    assert not sorted(set(CLICK_MODELS) - set(qemu)), "not in pp-qemu's table"
    for cid, (device, kind) in qemu.items():
        spec = CLICK_MODELS[cid]
        assert spec["bus"] == kind, cid
        assert bool(spec["model"]) == bool(device), cid


def test_every_click_is_wired_in_a_socket_and_to_pads(tmp_path):
    """One click_entries() for every kind of bus: each Click of the table
    in EXT1 of the MC00 Curiosity Pro, and its circuit wired to the bare
    chip's pads, gets the same model on the same pads; the model's class is
    in the file the platform lists, after the files it needs."""
    from tools.pp_renode.platform import (CLICK_DEPS, CLICK_FILES,
                                          CLICK_MODELS, MODELS, click_entries,
                                          click_model_files, generate,
                                          socket_pads)
    catalog = store.clicks()
    board, chip = _board("ev15n46a"), _board(CHIP)
    pads = socket_pads(board, next(h for h in board["headers"]
                                   if h.get("slot") == "ext1"))
    where = {"i2c": "sysbus.sercom2.", "spi": "sysbus.sercom1.",
             "uart": "sysbus.sercom3.", "gpio": "sysbus."}
    assert set(CLICK_MODELS) == set(catalog)
    assert {spec["bus"] for spec in CLICK_MODELS.values()} == set(where)
    for cid, spec in CLICK_MODELS.items():
        kind = spec["bus"]
        bus = board["mikrobus_buses"].get(kind)
        socket = click_entries(board, {"ext1": cid})
        wired = click_entries(chip, {"ext1": {"id": cid, "pads": pads, "bus": bus}})
        assert socket == wired, cid
        lines, paths, setup = socket
        for role, level in spec.get("pulls", {}).items():
            pad = pads[role]
            pin = (ord(pad[1]) - 65) * 32 + int(pad[2:])
            assert f"sysbus.port Drive {pin} {level}" in setup, (cid, role)
        if not spec["model"]:
            assert not lines and not paths, cid         # resistors only
            continue
        assert paths == {"ext1": f"{where[kind]}ext1_{cid}"}, cid
        head = f"ext1_{cid}: Miscellaneous.{spec['model']} @ "
        at = [ln[len(head):] for ln in lines if ln.startswith(head)]
        if kind == "i2c":
            addr = int(re.match(r"I2C (0x[0-9A-Fa-f]+)",
                                catalog[cid]["bus"]).group(1), 16)
            assert at == [f"sercom2 0x{addr:X}"], cid
            assert sum(" Miscellaneous.PP_I2CAlias @ sercom2 " in ln
                       for ln in lines) == len(spec.get("also", [])), cid
        else:
            assert at == [{"spi": "sercom1 0", "uart": "sercom3",
                           "gpio": "sysbus"}[kind]], cid
        for param, role in spec.get("pins", {}).items():
            assert any(ln.startswith(f"    {param}: ") for ln in lines) == \
                (role in pads), (cid, param)
        assert (f"{paths['ext1']} Connect" in setup) == bool(spec.get("pads")), cid
        # the files: each there, the model's class in the last one
        names = click_model_files(spec)
        files = [MODELS / f"{CLICK_FILES.get(n, n)}.cs" for n in names]
        assert all(f.is_file() for f in files), (cid, names)
        assert f"class {spec['model']} " in files[-1].read_text(encoding="utf-8"), cid
        listed = generate("ev15n46a", tmp_path, clicks={"ext1": cid}).models
        assert listed[-len(dict.fromkeys(files)):] == list(dict.fromkeys(files)), cid
    assert set(CLICK_DEPS) <= {s["model"] for s in CLICK_MODELS.values()}


def test_one_mcp23x17_under_the_expand_2_and_the_lcd_mini():
    """The MCP23017 (I2C) and the LCD mini's MCP23S17 (SPI) stand on one
    register file, PP_Mcp23x17, which both Clicks' platforms list before
    the model that uses it."""
    from tools.pp_renode.platform import MODELS, click_model_files, CLICK_MODELS
    for cid, model in (("expand2", "PP_Mcp23017"), ("lcdmini", "PP_ClickLcdmini")):
        assert click_model_files(CLICK_MODELS[cid])[-2:] == ["PP_Mcp23x17", model]
        text = (MODELS / f"{model}.cs").read_text(encoding="utf-8")
        assert "new PP_Mcp23x17(" in text and "Gpinten" not in text, model
    assert "class PP_Mcp23x17" in (MODELS / "PP_Mcp23x17.cs").read_text(encoding="utf-8")


@pytest.mark.parametrize("cid", ["expand2", "lcdmini", "oledb", "rn4871"])
def test_a_clicks_files_compile_in_the_order_listed(cid, tmp_path):
    """Without an assembly of the models (PP_RENODE_MODELS=source, a model
    that does not compile yet) Renode compiles a platform's files one by
    one, in order: each Click with files of its own to list (CLICK_DEPS, a
    UART module's base class) compiles after them."""
    _renode()
    from tools.pp_renode.platform import generate
    from tools.pp_renode.session import compile_errors
    models = generate("ev15n46a", tmp_path, clicks={"ext1": cid}).models
    assert compile_errors(models) == ""


def test_a_bad_bench_value_is_said_and_the_monitor_goes_on():
    """A value a Click's control cannot take is an error the monitor says
    (a RecoverableException), as QMP says pp-qemu's; the next command is
    answered. An ArgumentException from a setter ended Renode's monitor
    connection (the Thermo 8's temperature, the POT's position, the
    thumbstick's axes)."""
    _renode()
    from tools.pp_renode.session import monitor
    clicks = {"u1": {"id": "thermo8", "pads": {"int": "PA03"}, "bus": "SERCOM2"},
              "u2": {"id": "pot", "pads": {"an": "PA02"}},
              "u3": {"id": "thumbstick", "pads": {"cs": "PA17", "int": "PA04"},
                     "bus": "SERCOM1"}}
    thermo, pot, stick = ("sysbus.sercom2.u1_thermo8", "sysbus.u2_pot",
                          "sysbus.sercom1.u3_thumbstick")
    said = monitor(CHIP, [
        f"{thermo} Temperature 126000", f"{thermo} Temperature",
        f"{thermo} Temperature 21500", f"{thermo} Temperature",
        f"{pot} Position 1001", f"{pot} Position 250", f"{pot} Position",
        f"{stick} X 1001", f"{stick} Y -1001", f"{stick} X -1000", f"{stick} X",
    ], clicks=clicks)
    assert "temperature out of range" in said[0], said
    assert "per mille" in said[4], said
    assert "x must be -1000 to 1000" in said[7], said
    assert "y must be -1000 to 1000" in said[8], said
    values = [int(said[i].strip(), 0) for i in (1, 3, 6, 10)]
    values[3] -= (1 << 32) if values[3] >= 1 << 31 else 0
    assert values[1:] == [21500, 250, -1000], said
    assert values[0] != 126000, said


def test_values_go_to_the_monitor_one_way():
    """set_click() writes every kind of value through monitor_text(): a
    boolean as true or false, a number as it is, text quoted with the
    quote, the backslash, CR and LF escaped (PP_PadDevice.Unescape() undoes
    the last three; the monitor the quote's). A Click with no model there
    is reported, and nothing is sent."""
    from tools.pp_renode.session import RenodeSession, monitor_text
    assert [monitor_text(v) for v in (True, False, 3, -40000, 2.5)] == \
        ["true", "false", "3", "-40000", "2.5"]
    assert monitor_text("12 -3 1000") == '"12 -3 1000"'
    assert monitor_text('a "b" \\ c\r\n') == r'"a \"b\" \\ c\r\n"'

    class Said:
        def __init__(self):
            self.commands = []

        async def execute(self, command):
            self.commands.append(command)
            return ""

    told = []
    s = RenodeSession({"id": "x"}, Path("x.elf"), told.append)
    s.monitor, s._click_paths = Said(), {"ext1": "sysbus.sercom2.ext1_accel"}
    for prop, value in (("xyz", "0 0 256"), ("pressed", True), ("frame-gen", 7)):
        asyncio.run(s.set_click("ext1", prop, value))
    asyncio.run(s.set_click("ext2", "pressed", True))       # no model there
    assert [m["type"] for m in told] == ["unsupported"], told
    assert s.monitor.commands == [
        'sysbus.sercom2.ext1_accel Xyz "0 0 256"',
        "sysbus.sercom2.ext1_accel Pressed true",
        "sysbus.sercom2.ext1_accel FrameGen 7"]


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

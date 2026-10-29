# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Renode as a second engine (docs/design/packs.md section 5). R1: a board's
platform generated from its device descriptor, its register blocks behaving
as the descriptor says, and hello.elf passing on it. R2: the bench running
blinky on it: the console, an LED and a button."""

from pathlib import Path

import pytest

from tools.pp_renode.platform import generate
from tools.pp_renode.run import RenodeNotFound, find_renode, run

ROOT = Path(__file__).resolve().parents[1]
HELLO = ROOT / "firmware" / "hello" / "build" / "pic32cm_mc00_cpro" / "hello.elf"


class _Request:
    """The request object Renode hands a Python peripheral."""

    def __init__(self, kind="init", offset=0, length=4, value=0):
        self.IsInit, self.IsRead = kind == "init", kind == "read"
        self.IsWrite = kind == "write"
        self.Offset, self.Length, self.Value = offset, length, value


class _Block:
    """A generated register block, run here as Renode runs it."""

    def __init__(self, script: Path):
        self.code = compile(script.read_text(encoding="utf-8"), str(script),
                            "exec")
        self.env = {"self": None}
        self._do(_Request())

    def _do(self, req):
        self.env["request"] = req
        exec(self.code, self.env)
        return req.Value

    def read(self, offset, length=4):
        return self._do(_Request("read", offset, length))

    def write(self, offset, value, length=4):
        self._do(_Request("write", offset, length, value))


def test_platform_from_the_descriptor(tmp_path):
    plat = generate("ev15n46a", tmp_path)
    repl = plat.repl.read_text(encoding="utf-8")
    assert 'cpuType: "cortex-m0+"' in repl
    assert "sercom0: UART.PP_SercomUsart @ sysbus 0x42000400\n" \
           "    IRQ -> nvic@9" in repl
    assert "flash: Memory.MappedMemory @ sysbus 0x0\n    size: 0x20000" in repl
    assert "nvm_rows: Python.PythonPeripheral @ sysbus 0x800000" in repl
    assert "port: GPIOPort.PP_Port @ sysbus 0x41000000\n    groups: 2" in repl
    assert plat.console == "sercom0" and plat.port == "port"
    assert all(m.is_file() for m in plat.models)
    for script in plat.pydev:
        compile(script.read_text(encoding="utf-8"), str(script), "exec")
    jh = generate("ev81x90a", tmp_path / "jh01").repl.read_text(encoding="utf-8")
    assert "port: GPIOPort.PP_Port @ sysbus 0x41000000\n    groups: 3" in jh
    assert "ptc:" not in jh                           # no registers known
    with pytest.raises(ValueError):
        generate("ev66e56a", tmp_path / "avr")        # Renode has no AVR8X


def test_register_blocks_behave_as_described(tmp_path):
    generate("ev15n46a", tmp_path)
    pydev = tmp_path / "pydev"
    dsu = _Block(pydev / "dsu.py")
    assert dsu.read(0x18) == 0x11070106                 # DID, the A2 default
    osc = _Block(pydev / "oscctrl.py")
    assert osc.read(0x0C) & 0x10                        # STATUS.OSC48MRDY
    tc = _Block(pydev / "tc0.py")
    tc.write(0x05, 0x41, length=1)                      # CTRLBSET
    tc.write(0x04, 0x01, length=1)                      # CTRLBCLR
    assert tc.read(0x05, 1) == 0x40                     # CTRLB
    tc.write(0x06, 0x0137, length=2)                    # EVCTRL
    # A word across three registers, byte by byte
    assert tc.read(0x04, 4) == 0x0137_4040
    eic = _Block(pydev / "eic.py")
    eic.write(0x10, 0x3)                                # INTENSET
    eic.write(0x0C, 0x1)                                # INTENCLR
    assert eic.read(0x10) == 0x2
    eic.write(0x14, 0x0000_0001)                        # INTFLAG: w1c
    assert eic.read(0x14) == 0
    rows = _Block(pydev / "nvm_rows.py")
    assert rows.read(0x6020, 4) == 419758014            # OTP5 word 0
    assert rows.read(0x100, 4) == 0xFFFF_FFFF           # erased


def test_hello_on_renode():
    """hello.elf passes every check on the generated platform."""
    try:
        find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))
    if not HELLO.is_file():
        pytest.skip("hello.elf not built (make -C firmware/hello "
                    "BOARD=pic32cm_mc00_cpro)")
    res = run(HELLO, "ev15n46a", seconds=3)
    assert res.firmware_exit == 0, res.uart + res.log[-2000:]
    assert "step 7 sercom0: CTRLA=0x40310106 BAUD=0xF62B CTRLB=0x00030000" \
        in res.uart, res.uart
    assert "irq9: sent by SERCOM0_Handler" in res.uart, res.uart
    assert "calrow: 0xC20641081904FFBE" in res.uart, res.uart



BOARDS = ROOT / "tools" / "pp_web" / "boards"
BUILD = ROOT / "firmware" / "hello" / "build"


@pytest.mark.parametrize("board_id, build", [("ev15n46a", "pic32cm_mc00_cpro"),
                                             ("ev81x90a", "pic32cm_jh01_cpro")])
def test_blinky_on_the_bench(board_id, build):
    """Step R2: blinky on a RenodeSession blinks LED0, says so on the
    console, and SW0 (driven low) counts a press."""
    import asyncio
    import json

    from tools.pp_renode.session import RenodeSession, available
    try:
        find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))
    elf = BUILD / build / "blinky.elf"
    if not elf.is_file():
        pytest.skip(f"blinky.elf not built (make -C firmware/hello "
                    f"BOARD={build})")
    board = json.loads((BOARDS / board_id / "board.json")
                       .read_text(encoding="utf-8"))
    assert available(board)
    led = board["leds"][0]["pin"]                       # "PA24"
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

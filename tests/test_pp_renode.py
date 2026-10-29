# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Renode as a second engine, step R1 (docs/design/packs.md section 5): a
board's platform generated from its device descriptor, its register blocks
behaving as the descriptor says, and hello.elf passing on it."""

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
    assert plat.console == "sercom0" and plat.models[0].is_file()
    for script in plat.pydev:
        compile(script.read_text(encoding="utf-8"), str(script), "exec")
    with pytest.raises(ValueError):
        generate("ev66e56a", tmp_path / "avr")        # Renode has no AVR8X


def test_register_blocks_behave_as_described(tmp_path):
    generate("ev15n46a", tmp_path)
    pydev = tmp_path / "pydev"
    dsu = _Block(pydev / "dsu.py")
    assert dsu.read(0x18) == 0x11070106                 # DID, the A2 default
    osc = _Block(pydev / "oscctrl.py")
    assert osc.read(0x0C) & 0x10                        # STATUS.OSC48MRDY
    port = _Block(pydev / "port.py")
    port.write(0x18, 0x0100_0001)                       # OUTSET
    port.write(0x14, 0x0000_0001)                       # OUTCLR
    assert port.read(0x10) == 0x0100_0000               # OUT
    port.write(0x1C, 0x0100_0000)                       # OUTTGL
    assert port.read(0x10) == 0
    port.write(0x30 + 3, 0x33, length=1)                # PMUX3
    assert port.read(0x30, 4) == 0x3300_0000
    assert port.read(0x30 + 3, 1) == 0x33
    eic = _Block(pydev / "eic.py")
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

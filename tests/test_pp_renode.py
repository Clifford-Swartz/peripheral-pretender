# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Renode as a second engine (docs/design/packs.md section 5). R1: a board's
platform generated from its device descriptor and hello.elf passing on it.
R2: the bench running blinky on it: the console, an LED and a button. R3:
the register blocks behaving as pp-qemu's register file does, the
behaviour models, and the applications whose output silicon gave."""

import asyncio
import json
from pathlib import Path

import pytest

from tools.pp_renode import check
from tools.pp_renode.platform import generate
from tools.pp_renode.run import RenodeNotFound, find_renode, run

ROOT = Path(__file__).resolve().parents[1]
HELLO = ROOT / "firmware" / "hello" / "build" / "pic32cm_mc00_cpro" / "hello.elf"
BOARDS = ROOT / "tools" / "pp_web" / "boards"
BUILD = ROOT / "firmware" / "hello" / "build"


def _renode():
    try:
        find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))


class _Request:
    """The request object Renode hands a Python peripheral."""

    def __init__(self, kind="init", offset=0, length=4, value=0):
        self.IsInit, self.IsRead = kind == "init", kind == "read"
        self.IsWrite = kind == "write"
        self.Offset, self.Length, self.Value = offset, length, value


class _Block:
    """A generated Python peripheral (the NVM rows), run as Renode runs it."""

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


def test_platform_from_the_descriptor(tmp_path):
    plat = generate("ev15n46a", tmp_path)
    repl = plat.repl.read_text(encoding="utf-8")
    assert 'cpuType: "cortex-m0+"' in repl
    assert "sercom0: Miscellaneous.PP_Sercom @ sysbus 0x42000400\n" in repl
    sercom0 = repl[repl.index("\nsercom0:"):].split("\n\n")[0]
    assert "    IRQ -> nvic@9" in sercom0
    # The debugger's data gateway answers on the board's I2C bus
    assert "dgi_i2c: Miscellaneous.PP_DgiTarget @ sercom2 0x28" in repl
    assert "flash: Memory.MappedMemory @ sysbus 0x0\n    size: 0x20000" in repl
    assert "nvm_rows: Python.PythonPeripheral @ sysbus 0x800000" in repl
    # and on the IOBUS (PORT_IOBUS; renode/gen)
    assert ("port: GPIOPort.PP_Port @ { sysbus 0x41000000; sysbus new "
            "Bus.BusRangeRegistration { address: 0x60000000; size: 0x100; "
            "offset: 0x0 } }\n    groups: 2") in repl
    assert "    [0-16] -> eic@[0-16]" in repl
    assert "eic: Miscellaneous.PP_Eic @ sysbus 0x40002800" in repl
    assert "tc0: Miscellaneous.PP_Tc @ sysbus 0x42003000" in repl
    assert "evsys: Miscellaneous.PP_Evsys @ sysbus 0x42000000" in repl
    assert "rtc: Miscellaneous.PP_Rtc @ sysbus 0x40002400" in repl
    assert "freqm: Miscellaneous.PP_Freqm @ sysbus 0x40002C00\n" in repl
    assert "    refChannel: 4" in repl                  # GCLK_ID_REF
    assert "oscctrl: Miscellaneous.PP_Oscctrl" in repl   # renode/pic32cm
    assert '    signals: "' in repl and ":4:tc4:WO:0," in repl   # PA14 E
    assert '    client: "tc1"' in repl                  # COUNT32 pair
    assert "gclk: Miscellaneous.PP_Gclk @ sysbus 0x40001C00" in repl
    assert "    xoscHz: 12000000" in repl
    assert "dsu: Miscellaneous.PP_Dsu @ sysbus 0x41002000" in repl   # samdc, renode/pic32cm
    assert plat.console == "sercom0" and plat.port == "port"
    assert all(m.is_file() for m in plat.models)
    assert plat.setup == [
        'sysbus SetHookAfterPeripheralRead nvic "value = 0x410CC601 '   # M0+ r0p1
        'if offset == 0xD00 else value & 0xFFFFFF1F if offset == 0xD9C '
        'else value & 0x1707FF3F if offset == 0xDA0 else value" <0xD00 0xA4>',
        "sysbus.flash SetRange 0 0x20000 0xFF",                  # erased
        "sysbus.dataflash SetRange 0 0x1000 0xFF",
        "sysbus.port Drive 24 1"]                               # LED0 pull-up
    assert '    arrays: "flash:0x0:0x20000,dataflash:0x400000:0x1000"' in repl
    assert '    inputs: "ccl:IN,pdec:QDI"' in repl
    tcc2 = (tmp_path / "regs" / "tcc2.txt").read_text(encoding="utf-8")
    assert "\nreg PER 64 4 1 4 -1 0xFFFF " in tcc2      # 16-bit counter
    rows = _Block(plat.pydev[0])
    assert rows.read(0x6020, 4) == 419758014            # OTP5 word 0
    assert rows.read(0x100, 4) == 0xFFFF_FFFF           # erased
    jh = generate("ev81x90a", tmp_path / "jh01").repl.read_text(encoding="utf-8")
    assert ("port: GPIOPort.PP_Port @ { sysbus 0x41000000; sysbus new "
            "Bus.BusRangeRegistration { address: 0x60000000; size: 0x200; "
            "offset: 0x0 } }\n    groups: 3") in jh
    assert "\nptc:" not in jh                         # no registers known
    with pytest.raises(ValueError):
        generate("dm164151", tmp_path / "avr")        # AVR Dx: no models yet


def test_register_blocks_behave_as_pp_qemu():
    """PP_RegBlock on Renode: the register file of pp-qemu's
    hw/misc/mchp_regfile.c and mchp_regblock.c."""
    from tools.pp_renode.session import monitor
    _renode()
    tc0, eic, ccl, sercom1 = 0x42003000, 0x40002800, 0x42005C00, 0x42000800

    def w(size, addr, v):
        return f"sysbus Write{size} {addr:#x} {v:#x}"

    def r(size, addr):
        return f"sysbus Read{size} {addr:#x}"

    out = monitor("ev15n46a", [
        r("DoubleWord", 0x41002018),                  # DSU.DID
        r("DoubleWord", 0x4000100C),                  # OSCCTRL.STATUS
        # CTRLBSET DIR and LUPD, CTRLBCLR DIR (CMD is a strobe, reads 0)
        w("Byte", tc0 + 5, 0x03), w("Byte", tc0 + 4, 0x01),
        w("Word", tc0 + 6, 0x0137),                   # EVCTRL
        r("DoubleWord", tc0 + 4),                     # three registers
        w("DoubleWord", eic + 0x10, 3), w("DoubleWord", eic + 0x0C, 1),
        r("DoubleWord", eic + 0x10),                  # INTENSET
        w("DoubleWord", ccl + 4, 0x11),               # SEQCTRL
        w("Byte", ccl, 0x01),                         # CTRL.SWRST
        r("DoubleWord", ccl + 4),
        w("Byte", ccl, 0x02), w("Byte", ccl, 0x42),   # ENABLE, then RUNSTDBY
        r("Byte", ccl),
        w("DoubleWord", sercom1 + 0x0C, 0x12345678),  # USART: BAUD, RXPL
        r("DoubleWord", sercom1 + 0x0C),
        w("DoubleWord", sercom1, 5 << 2),             # CTRLA.MODE I2C host
        w("DoubleWord", sercom1 + 0x0C, 0x12345678),  # I2CM: BAUD, 32 bits
        r("DoubleWord", sercom1 + 0x0C),
    ])
    reads = [int(o, 16) for o in out if o.startswith("0x")]
    assert reads[0] == 0x11070106                     # DID, the A2 default
    assert reads[1] & 0x10                            # OSC48MRDY
    assert reads[2] == 0x0137_0202                    # byte lanes, aliases
    assert reads[3] == 0x2                            # INTENSET after CLR
    assert reads[4] == 0                              # SWRST reset SEQCTRL
    assert reads[5] == 0x02                           # RUNSTDBY enable-protected
    assert reads[6] == 0x0034_5678                    # USART view
    assert reads[7] == 0x1234_5678                    # I2CM view


def test_judging_against_silicon():
    exact = "PP hello: x\r\nPP:EXIT 0\r\n"
    assert check.judge("hello", "vcom", "PP hello: x\nPP:EXIT 0\n", 0,
                       exact).result == "exact"
    o = check.judge("hello", "vcom", "PP hello: y\nPP:EXIT 0\n", 0, exact)
    assert o.result == "differs" and o.detail.startswith("line 1:")
    gold = "adc range v=0x10 ok\nPP:EXIT 0\n"
    assert check.judge("adc", "checked", "adc range v=0x11 ok\nPP:EXIT 0\n",
                       0, gold).result == "passes"
    assert check.judge("adc", "checked", "adc range v=0x11 FAIL\nPP:EXIT 1\n",
                       1, gold).result == "fails"
    assert check.judge("adc", "checked", "adc", None, gold).result == "no exit"


def test_silicon_applications_on_renode():
    """The applications ported so far give silicon's output on Renode
    (py -m tools.pp_renode check shows the rest)."""
    _renode()
    want = {"hello": "exact", "eic": "exact", "tc": "exact", "evsys": "exact",
            "rtc": "exact", "sercom": "exact", "tcc": "exact", "tcio": "passes",
            "freqm": "passes", "adc": "passes", "dac": "passes",
            "adcseq": "passes", "dacbuf": "passes", "dmac": "passes",
            "tsens": "passes", "sdadc": "passes", "wdt": "passes",
            "sleep": "passes", "tcccapt": "passes", "tccfault": "passes",
            "tccwave": "passes", "dmatrig": "passes", "ac": "passes",
            "pdec": "passes", "ccl": "passes", "nvmctrl": "passes"}
    outcomes = {o.app: o for o in check.check("ev15n46a", list(want))}
    if any(o.result == "not built" for o in outcomes.values()):
        pytest.skip("firmware/hello not built for the MC00")
    assert {a: o.result for a, o in outcomes.items()} == want, outcomes


def test_clock_tree():
    """PP_Gclk: a peripheral channel's period, as pp-qemu's clock tree
    gives it (Clock units, 2^-32 ns)."""
    from tools.pp_renode.session import monitor
    _renode()
    out = monitor("ev15n46a", [
        "gclk ChannelPeriod 2",                           # EIC: off
        "sysbus WriteDoubleWord 0x40001C88 0x40",         # PCHCTRL2: GEN0
        "gclk ChannelPeriod 2",                           # OSC48M / 12
        "sysbus WriteByte 0x40001015 0x0",                # OSC48MDIV.DIV 0
        "gclk ChannelPeriod 2",
        "sysbus WriteDoubleWord 0x40001C24 0x00200103",   # GEN1: ULP32K / 32
        "sysbus WriteDoubleWord 0x40001C88 0x41",         # PCHCTRL2: GEN1
        "gclk ChannelPeriod 2",
    ])
    periods = [int(o, 16) for o in out if o.startswith("0x")]
    assert [round(1e9 * 2**32 / p) if p else 0 for p in periods] == \
        [0, 4_000_000, 48_000_000, 1024]


def test_hello_on_renode():
    """hello.elf passes every check on the generated platform."""
    _renode()
    if not HELLO.is_file():
        pytest.skip("hello.elf not built (make -C firmware/hello "
                    "BOARD=pic32cm_mc00_cpro)")
    res = run(HELLO, "ev15n46a", seconds=3)
    assert res.firmware_exit == 0, res.uart + res.log[-2000:]
    assert "step 7 sercom0: CTRLA=0x40310106 BAUD=0xF62B CTRLB=0x00030000" \
        in res.uart, res.uart
    assert "irq9: sent by SERCOM0_Handler" in res.uart, res.uart
    assert "calrow: 0xC20641081904FFBE" in res.uart, res.uart
    assert "scb: CPUID=0x410CC601" in res.uart, res.uart


@pytest.mark.parametrize("board_id, build", [("ev15n46a", "pic32cm_mc00_cpro"),
                                             ("ev81x90a", "pic32cm_jh01_cpro"),
                                             ("ev10n93a", "pic32cm_mc00_cnano"),
                                             ("ev29g58a", "pic32cm_jh01_cnano"),
                                             ("ev16b95a", "pic32cm_jh_vl_cnano")])
def test_blinky_on_the_bench(board_id, build):
    """Step R2: blinky on a RenodeSession blinks LED0, says so on the
    console, and SW0 (driven low) counts a press."""
    from tools.pp_renode.session import RenodeSession, available
    _renode()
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


def test_thermo8_click_on_the_bench():
    """A Click with a Renode model (the Thermo 8's MCP9808) on the bench:
    the temperature control reaches the firmware, ALERT pulls PB02 low and
    LED0 (PA24, active low) follows it, as on QEMU."""
    from tools.pp_renode.session import RenodeSession
    _renode()
    elf = BUILD / "pic32cm_mc00_cpro" / "thermo.elf"
    if not elf.is_file():
        pytest.skip("thermo.elf not built (make -C firmware/hello "
                    "BOARD=pic32cm_mc00_cpro APP=thermo)")
    board = json.loads((BOARDS / "ev15n46a" / "board.json")
                       .read_text(encoding="utf-8"))

    async def scenario():
        uart, levels, pins = [], [], []

        def emit(m):
            if m["type"] == "uart":
                uart.append(m["data"])
            elif m["type"] == "levels":
                levels.append(m["levels"])
            elif m["type"] == "pins":
                pins.append(m["pins"])
        s = RenodeSession(board, elf, emit, clicks={"ext1": "thermo8"})
        await s.start()
        try:
            await asyncio.sleep(2.0)
            cool = (levels[-1]["b"] >> 2) & 1, pins[-1]["a"][24][1]
            await s.set_click("ext1", "temperature", 35500)
            await asyncio.sleep(2.0)
            hot = (levels[-1]["b"] >> 2) & 1, pins[-1]["a"][24][1]
        finally:
            await s.stop()
        return "".join(uart), cool, hot

    uart, cool, hot = asyncio.run(scenario())
    assert "Thermo 8 Click found" in uart, uart
    assert "T=+25.00 C" in uart and "T=+35.50 C HIGH alert" in uart, uart
    assert cool == (1, 0.0) and hot == (0, 1.0), (cool, hot)

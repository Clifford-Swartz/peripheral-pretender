# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The I2C Clicks on Renode, and the SSD1306 display on both buses: each
Click's example (firmware/hello, APP=<click>) shows on Renode what it shows
on pp-qemu, on the PIC32CM MC00 Curiosity Pro with the Click on EXT1 and on
the bare chip with the Click's circuit wired to the same pads.

Each scenario is the Click's pp-qemu test (tests/web/test_pp_web.py,
test_session_<click>) again: the same steps through the page's side of the
server (the catalog's scales, buttons, sticks and text inputs), the same
expectations. Three runs a Click: Renode with the Click in the socket,
Renode with it wired to the chip, pp-qemu; what must be the same in all
three is each scenario's "same"."""
import asyncio
import base64
import json
import re
import time
from pathlib import Path

import pytest

from tools import store

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "firmware" / "hello" / "build" / "pic32cm_mc00_cpro"
DEV, CHIP, SLOT = "ev15n46a", "chip-pic32cm1216mc00048-tqfp48", "ext1"
W, H = 96, 39                           # the MI9639BO's glass


@pytest.fixture(autouse=True)
def _bench_dir(tmp_path, monkeypatch):
    """Never the user's saved benches (~/.pp_web)"""
    monkeypatch.setenv("PP_WEB_BENCH_DIR", str(tmp_path / "benches"))


def _renode():
    from tools.pp_renode.run import RenodeNotFound, find_renode
    try:
        return find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))


def _board(board_id):
    return json.loads((store.board(board_id) / "board.json")
                      .read_text(encoding="utf-8"))


def _pascal(prop):
    return "".join(w[:1].upper() + w[1:] for w in prop.split("-"))


class Run:
    """A Click's example running with the Click on EXT1's pads: what the
    scenarios do to it and read from it, whichever engine and board."""

    def __init__(self, click, elf):
        self.click, self.elf = click, elf
        self.int_edges = []             # INT (PB02) as the session saw it move
        self.errors = []

    def _seen(self, msg):
        if msg["type"] == "levels" and "b" in msg["levels"]:
            level = (msg["levels"]["b"] >> 2) & 1
            if not self.int_edges or self.int_edges[-1] != level:
                self.int_edges.append(level)
        elif msg["type"] == "status" and msg.get("state") == "error":
            self.errors.append(msg.get("error"))

    async def until(self, cond, seconds=40.0):
        """Wait until @cond() (a coroutine function or a plain one) holds"""
        end = time.monotonic() + seconds
        while True:
            now = cond()
            if asyncio.iscoroutine(now):
                now = await now
            if now:
                return
            assert not self.errors, self.errors
            assert time.monotonic() < end, f"{self.click}: timed out\n{self.uart}"
            await asyncio.sleep(0.05)

    async def printed(self, pattern, since=0, seconds=40.0):
        await self.until(lambda: re.search(pattern, self.uart[since:]), seconds)

    def led0(self):
        """LED0 (PA24, active low): how much of the time it is on"""
        return self.session.pins.get("a", [[0, 0]] * 32)[24][1]

    async def get(self, prop, kind=int):
        if self.session.qmp:
            return await self.session.qmp.execute(
                "qom-get", path=f"/machine/{SLOT}-click", property=prop)
        said = (await self.session.monitor.execute(
            f"{self.session._click_paths[SLOT]} {_pascal(prop)}")).strip()
        if kind is int:
            return int(said.split()[-1], 0)
        if kind is bool:
            return said.split()[-1] == "True"
        return said.strip('"')

    async def int_level(self):
        """INT (PB02) now"""
        s = self.session
        if s.qmp:
            pb = await s.qmp.execute("qom-get", path="/machine/soc/port",
                                     property="pb-levels")
        else:
            pb = s._state(await s.monitor.execute(
                f"sysbus.{s._port} State"))[1]["b"]
        return (pb >> 2) & 1


class AppRun(Run):
    """On the dev board through the page's side of the server (server.App),
    as the pp-qemu tests run: the catalog is part of the test."""

    def __init__(self, engine, click, elf):
        super().__init__(click, elf)
        self.engine = engine

    async def __aenter__(self):
        from tools.pp_web import server
        self.app = server.App(DEV, self.elf)
        emit = self.app.emit

        def tap(msg):
            self._seen(msg)
            emit(msg)
        self.app.emit = tap
        twin = self.app.primary
        twin.engine_choice = self.engine
        await self.app.plug(SLOT, self.click)
        assert not self.errors, self.errors
        # on the engine asked for, not on pp-qemu with a reason
        assert twin.running_engine == self.engine, twin.engine_reason
        if self.engine == "renode":     # the board's DGI and nothing else
            assert twin.unsupported == ["the data visualizer (DGI)"]
        self.session = self.app.session
        return self

    async def __aexit__(self, *exc):
        if self.app.session:
            await self.app.session.stop()

    uart = property(lambda self: self.app.uart_log)

    async def control(self, cid, value):
        await self.app.control(SLOT, cid, value)

    async def text(self, iid, text):
        await self.app.click_text(SLOT, iid, text)

    async def stick(self, sid, x, y):
        await self.app.stick(SLOT, sid, x, y, None)


class ChipRun(Run):
    """On Renode, the bare chip with the Click's circuit wired to the pads
    the dev board's socket has (a product board): no server, so the
    catalog's controls are applied here as the server applies them."""

    async def __aenter__(self):
        from tools.pp_renode.platform import CLICK_MODELS, socket_pads
        from tools.pp_renode.session import RenodeSession
        dev = _board(DEV)
        header = next(h for h in dev["headers"] if h.get("slot") == SLOT)
        wired = {SLOT: {"id": self.click, "pads": socket_pads(dev, header),
                        "bus": dev["mikrobus_buses"][
                            CLICK_MODELS[self.click]["bus"]]}}
        self._uart = []

        def emit(msg):
            if msg["type"] == "uart":
                self._uart.append(msg["data"])
            self._seen(msg)
        self.catalog = store.clicks()[self.click]
        self.session = RenodeSession(_board(CHIP), self.elf, emit, clicks=wired)
        await self.session.start()
        for ctl in self.catalog["controls"]:
            await self.session.set_click(SLOT, ctl["property"],
                                         round(ctl["default"] * ctl["scale"]))
        return self

    async def __aexit__(self, *exc):
        await self.session.stop()

    uart = property(lambda self: "".join(self._uart))

    async def control(self, cid, value):
        c = self.catalog
        ctl = next((x for x in c["controls"] if x["id"] == cid), None)
        if ctl:
            return await self.session.set_click(SLOT, ctl["property"],
                                                round(value * ctl["scale"]))
        btn = next(x for x in c.get("buttons", []) + c.get("toggles", [])
                   if x["id"] == cid)
        await self.session.set_click(SLOT, btn["property"], bool(value))

    async def text(self, iid, text):
        inp = next(x for x in self.catalog["inputs"] if x["id"] == iid)
        await self.session.set_click(SLOT, inp["property"], text)

    async def stick(self, sid, x, y):
        from tools.pp_web.server import stick_values
        st = next(k for k in self.catalog["sticks"] if k["id"] == sid)
        for prop, value in stick_values(st, x, y).items():
            await self.session.set_click(SLOT, prop, value)


async def _steps(r, steps, prop=""):
    """The pp-qemu tests' _app_demo: (control or button id, value, a
    pattern the UART prints after it); id None only waits, for text after
    what the step before found (from the start, for the first: the
    firmware may have printed it before the session's start() returned).
    After each step, INT's level and the Click's @prop."""
    samples = []
    mark = 0
    for cid, value, pattern in steps:
        if cid:
            mark = len(r.uart)
            await r.control(cid, value)
        await r.printed(pattern, mark)
        mark += re.search(pattern, r.uart[mark:]).end()
        await asyncio.sleep(0.3)
        samples.append((await r.int_level(), prop and await r.get(prop)))
    return samples


def _upto(uart, text):
    """The UART text up to the end of the first line with @text"""
    assert text in uart, uart
    return uart[:uart.index("\n", uart.index(text)) + 1]


# -- the scenarios: (what was seen, {what every engine and board shows}) -----

async def accel(r):
    """Tilting the Click on the page (the server's tilt mapping) reaches
    the ADXL345's samples; LED0 lights while it leans."""
    await r.printed("flat")
    await r.stick("tilt", 0.6, 0.0)                 # lean right
    await r.until(lambda: "right side down" in r.uart and r.led0() > 0.9)
    led = r.led0()
    await r.stick("tilt", 0.0, -0.8)                # bottom down
    await r.printed("bottom down")
    mark = len(r.uart)
    await r.stick("tilt", 0.0, 0.0)
    await r.printed("flat", mark)
    uart = r.uart
    assert "Accel Click found" in uart, uart
    assert "x=+0 y=+0 z=+1000 mg flat" in uart, uart
    assert "x=-601 y=+0 z=+800 mg right side down" in uart, uart
    assert "y=+800 z=+601 mg bottom down" in uart, uart
    assert led > 0.9
    return {"uart": uart}


async def rtc6(r):
    """The time the page shows (the MCP79411's "time") runs with the twin,
    alarm 0 pulls MFP (INT, PB02) low and the firmware sees it."""
    times = []

    async def alarm_over():
        now = await r.get("time", str)
        if now not in times:
            times.append(now)
        return "ALARM" in r.uart and 0 in r.int_edges and r.int_edges[-1] == 1
    await r.until(alarm_over, 60)
    uart = r.uart
    assert "EUI-48 00:04:A3:00:00:01" in uart and "SRAM ok" in uart, uart
    assert "2026-10-14 12:00:05 ALARM" in uart, uart
    # The clock the firmware set, counting (a read before it set it shows
    # the power-on time: pp-qemu's session holds the CPU while it starts)
    ran = [t for t in times if not t.startswith("2001-01-01 00:00:0")]
    assert len(ran) >= 3 and ran == sorted(ran) == times[-len(ran):], times
    assert all(re.fullmatch(r"2026-10-14 12:00:0\d", t) for t in ran), times
    assert r.int_edges[-3:] == [1, 0, 1], r.int_edges   # asserted, then cleared
    return {"uart": _upto(uart, "ALARM")}


async def servo(r):
    """MikroElektronika's set-up (EXTCLK left clear), 30 Hz, the OFF count
    read back and servo 1's current through the LTC2497 pass; servos 3 and
    4 then hold 45 and 135 degrees and servo 1 sweeps."""
    await r.printed("angle 30")
    seen = set()
    for _ in range(20):
        a = [int(x) for x in (await r.get("angles", str)).split()]
        seen.add(a[0])
        await asyncio.sleep(0.05)
    uart = r.uart
    assert "PP:EXIT 0" in uart and "FAIL" not in uart, uart
    assert a[2] == 45 and a[3] == 135, a
    assert a[4:] == [-1] * 12, a
    assert len(seen) > 3, seen                      # servo 1 moving
    pulses = (await r.get("pulses", str)).split()
    return {"uart": _upto(uart, "PP:EXIT"), "held": a[2:],
            "pulses": pulses[2:], "period": await r.get("period-us")}


async def eeprom3(r):
    """Its checks (blank part, a write with ACK polling through the write
    cycle, current-address reads, page wrap, A17:A16 in the device address,
    wrap-around reads) pass, and the memory view shows what it wrote."""
    await r.printed("PP:EXIT")
    await r.text("at", "0x100")
    view = await r.get("view", str)
    uart = r.uart
    assert "PP:EXIT 0" in uart and "FAIL" not in uart, uart
    assert view.startswith("00100: A3 A4 6B 72 6F 65"), view    # wrapped
    assert "..kroe" in view, view
    # How many times the firmware polled through the 5 ms write cycle
    # depends on the engine's time per instruction
    polls = [int(n) for n in re.findall(r"polls=(\d+)", uart)]
    assert polls and all(n > 10 for n in polls), uart
    return {"uart": re.sub(r"polls=\d+", "polls=N", uart),
            "view": view.replace("\r\n", "\n")}


async def color2(r):
    """MikroElektronika's set-up, the conversion-done interrupt and its
    clearing pass, the default light reads RED, and pure green on the
    page's sliders makes the firmware report GREEN."""
    await r.printed("PP:EXIT")
    await r.control("red", 0)
    await r.control("green", 255)
    await r.printed("GREEN")
    uart = r.uart
    assert "PP:EXIT 0" in uart and "FAIL" not in uart, uart
    assert "B=1 hue=120 GREEN" in uart, uart
    return {"uart": _upto(uart, "PP:EXIT"),
            "green": re.search(r"R=\d+ G=\d+ B=\d+ hue=120 GREEN", uart)[0]}


async def weather(r):
    """MikroElektronika's set-up reads back, the data sheet's compensation
    gives the page's defaults exactly, and a warmer slider shows in the
    readings, eased by the IIR filter (16) toward it."""
    def temps():
        return [float(x) for x in re.findall(r"T=(-?[\d.]+) C", r.uart)]
    await r.printed("PP:EXIT")
    await r.control("temperature", 30)
    await r.until(lambda: temps()[-1] > 25.5, 60)
    uart = r.uart
    assert "PP:EXIT 0" in uart and "FAIL" not in uart, uart
    assert "T=25.00 C P=1013.25 hPa H=50.00 %RH" in uart, uart
    assert 25.5 < temps()[-1] < 30.0, uart
    # The filter's steps toward 30 C are the same on both engines; which
    # of them the firmware's print catches is a matter of timing
    return {"uart": _upto(uart, "PP:EXIT")}


async def fan(r):
    """The EMC2301's identity, a fan at rest reading the 960 rpm floor,
    Direct Setting and the RPM algorithm pass; the fan turns and holding
    it stops it."""
    await r.printed("PP:EXIT")
    spinning = 0

    async def turning():
        nonlocal spinning
        spinning = await r.get("rpm")
        return spinning > 2500
    await r.until(turning, 60)
    await r.control("blocked", 1)
    held = await r.get("rpm")
    uart = r.uart
    assert "PP:EXIT 0" in uart and "FAIL" not in uart, uart
    assert spinning > 2500 and held == 0, (spinning, held)
    return {"uart": _upto(uart, "PP:EXIT")}


async def expand2(r):
    """Holding PB2 low raises the MCP23017's INTA (mirrored), the demo
    reads port B and lights PA2."""
    samples = await _steps(r, [(None, 0, r"low: none"),
                               ("PB2", 1, r"low: PB2"),
                               ("PB2", 0, r"low: none")], "levels")
    uart = r.uart
    assert "low: none\r\nlow: PB2\r\nlow: none" in uart, uart
    levels = [v for _, v in samples]
    assert levels[1] == 0x7B04, hex(levels[1])      # PB2 held, PA2 lit
    assert levels[2] == 0x7F00, hex(levels[2])      # PB0-PB6 pulled up
    return {"uart": uart, "levels": levels}


async def ambient2(r):
    """The OPT3001 reads the illuminance set; INT (open drain, pull-up)
    falls above 1000 lx and rises again below 800 lx."""
    samples = await _steps(r, [
        (None, 0, r"lux 300\.00\r\nINT high"),
        ("lux", 1234.5, r"INT low: above 1000 lx"),
        ("lux", 500, r"lux (499\.\d\d|500\.00)\r\nINT high")])
    uart = r.uart
    assert "manufacturer 0x5449 device 0x3001" in uart, uart
    assert "lux 300.00\r\nINT high" in uart, uart   # the catalog's default
    high = re.search(r"lux (123[34]\.\d\d)\r\nINT low: above 1000 lx", uart)
    assert high, uart
    assert re.search(r"lux (499\.\d\d|500\.00)\r\nINT high", uart), uart
    assert [i for i, _ in samples] == [1, 0, 1], samples
    return {"start": _upto(uart, "INT high"), "above": high[1]}


async def thermok(r):
    """The MCP9600 converts the hot junction set; ALERT1, on INT, goes low
    above 100 C."""
    samples = await _steps(r, [
        (None, 0, r"hot [-\d.]+ C cold"),
        ("temperature", 150, r"ALERT1: above 100 C"),
        ("temperature", 25, r"ALERT1 off")])
    uart = r.uart
    assert "device 0x40 revision 0x10" in uart, uart
    assert "hot 150.00 C cold 25.00 C\r\nALERT1: above 100 C" in uart, uart
    assert "hot 25.00 C cold 25.00 C\r\nALERT1 off" in uart.split(
        "ALERT1: above")[1], uart
    assert [i for i, _ in samples] == [1, 0, 1], samples
    return {"start": _upto(uart, "hot ")}


async def _frame(r):
    raw = base64.b64decode((await r.get("frame", str)).split()[-1])
    return [int.from_bytes(raw[i:i + 2], "big") for i in range(0, len(raw), 2)]


def _edge(x, y):
    return x in (0, W - 1) or y in (0, H - 1)


async def _picture(r, color):
    """The demo's frame on the edges of the 96x39 glass (screen row y = RAM
    line y + 1, column x = RAM column 95 - x) and its 5x5 ball inside,
    which moves."""
    def inside(f):
        return sum(1 for y in range(H) for x in range(W)
                   if f[y * W + x] and not _edge(x, y))
    def edges(f):
        return sum(1 for y in range(H) for x in range(W)
                   if f[y * W + x] and _edge(x, y))
    await r.printed("bouncing ball")
    first = []

    async def whole():
        # A frame read while the demo sends its pages can show the ball's
        # old rows beside its new ones, no ball yet, or (the first picture)
        # the pages sent so far: one between frames has the whole ball and
        # the whole frame
        nonlocal first
        first = await _frame(r)
        return inside(first) == 25 and edges(first) == 2 * W + 2 * (H - 2)
    await r.until(whole)
    assert len(first) == W * H
    assert {v for v in first if v} == {color}
    lit = [(x, y) for y in range(H) for x in range(W) if first[y * W + x]]

    async def moved():
        return await _frame(r) != first
    await r.until(moved)
    assert await r.get("frame-gen") > 0
    return {"frame": sorted(p for p in lit if _edge(*p)),
            "size": [await r.get("panel-width"), await r.get("panel-height")]}


async def oledw(r):
    """MikroElektronika's set-up (MUX 40, C8h, DAh 12h, charge pump on) and
    page-mode writes over SPI: the frame and the ball, in white."""
    return await _picture(r, 0xFFFF)


async def oledb(r):
    """The same picture over I2C (commands to 0x3C with D/C low, data to
    0x3D with D/C high, as MikroElektronika's driver moves SA0), in blue."""
    return await _picture(r, 0x2CBF)


SCENARIOS = {"accel": accel, "rtc6": rtc6, "servo": servo, "eeprom3": eeprom3,
             "color2": color2, "weather": weather, "fan": fan,
             "expand2": expand2, "ambient2": ambient2, "thermok": thermok,
             "oledw": oledw, "oledb": oledb}
CLICKS = sorted(SCENARIOS)
_shown = {}                             # (click, where) -> its "same"


def _elf(click):
    elf = BUILD / f"{click}.elf"
    if not elf.is_file():
        pytest.skip(f"{elf.name} not built (make -C firmware/hello "
                    f"BOARD=pic32cm_mc00_cpro APP={click})")
    return elf


def shown(click, where):
    """What @click's scenario shows on @where ("renode", "chip", "qemu"),
    run once a session; its expectations are asserted in the run."""
    if (click, where) not in _shown:
        elf = _elf(click)

        async def go():
            run = ChipRun(click, elf) if where == "chip" else \
                AppRun(where, click, elf)
            async with run as r:
                return await SCENARIOS[click](r)
        _shown[click, where] = asyncio.run(go())
    return _shown[click, where]


# -- the platform -------------------------------------------------------------

def test_i2c_clicks_are_wired_from_the_socket():
    """An I2C Click is on the socket's I2C host at its address, a device
    with more addresses has an alias at each, its pins are the socket's
    pads, an input's pull resistor is the platform's and an open-drain
    output's pull-up the model's own."""
    from tools.pp_renode.platform import click_entries, socket_pads
    board = _board(DEV)
    pads = socket_pads(board, next(h for h in board["headers"]
                                   if h.get("slot") == SLOT))
    assert pads["int"] == "PB02"
    pin = {role: (ord(p[1]) - 65) * 32 + int(p[2:]) for role, p in pads.items()}

    lines, paths, setup = click_entries(board, {SLOT: "rtc6"})
    text = "\n".join(lines)
    assert "ext1_rtc6: Miscellaneous.PP_Mcp7941x @ sercom2 0x6F" in text
    assert "ext1_rtc6_57: Miscellaneous.PP_I2CAlias @ sercom2 0x57\n" \
           "    device: ext1_rtc6\n    address: 87" in text
    assert "mfpPin: 34" in text and "pullUp: true" in text
    assert paths == {SLOT: "sysbus.sercom2.ext1_rtc6"}
    assert setup == ["sysbus.sercom2.ext1_rtc6 Connect"]     # R2 is the model's

    lines, _, setup = click_entries(board, {SLOT: "eeprom3"})
    assert [ln.split(" @ ")[1] for ln in lines if " @ " in ln] == \
        ["sercom2 0x50", "sercom2 0x51", "sercom2 0x52", "sercom2 0x53"]

    lines, _, setup = click_entries(board, {SLOT: "accel"})
    assert f"    int1Pin: {pin['int']}" in lines
    # R6 on CS and R8 on RST, then the model on its pads
    assert setup == [f"sysbus.port Drive {pin['cs']} 1",
                     f"sysbus.port Drive {pin['rst']} 1",
                     "sysbus.sercom2.ext1_accel Connect"]

    lines, paths, _ = click_entries(board, {SLOT: "oledb", "ext2": "oledw"})
    text = "\n".join(lines)
    assert "ext1_oledb: Miscellaneous.PP_Ssd1306I2c @ sercom2 0x3C" in text
    assert "ext1_oledb_3d: Miscellaneous.PP_I2CAlias @ sercom2 0x3D" in text
    assert "color: 0x2CBF" in text and f"dcPin: {pin['pwm']}" in text
    assert "ext2_oledw: Miscellaneous.PP_Ssd1306 @ sercom1 0" in text
    assert paths["ext2"] == "sysbus.sercom1.ext2_oledw"


def test_every_i2c_click_of_pp_qemu_has_a_model():
    """Each of these Clicks is in the table with a model file that is
    there, and at the address the catalog gives."""
    from tools.pp_renode.platform import CLICK_FILES, CLICK_MODELS, MODELS
    catalog = store.clicks()
    for click in CLICKS:
        spec = CLICK_MODELS[click]
        assert (MODELS / f"{CLICK_FILES.get(spec['model'], spec['model'])}.cs"
                ).is_file(), click
        bus = catalog[click]["bus"]
        assert bus.startswith("I2C 0x" if spec["bus"] == "i2c" else "SPI"), click


# -- the Clicks ---------------------------------------------------------------

@pytest.mark.parametrize("click", CLICKS)
def test_the_example_runs_on_renode(click):
    """The Click's pp-qemu test, on Renode: same steps, same expectations."""
    _renode()
    shown(click, "renode")


@pytest.mark.parametrize("click", CLICKS)
def test_the_chip_with_the_click_wired_to_its_pads(click):
    """A product board: the bare chip, no socket, the Click's circuit on
    the pads the socket's pins had. It shows the same."""
    _renode()
    assert shown(click, "chip") == shown(click, "renode")


@pytest.mark.qemu
@pytest.mark.parametrize("click", CLICKS)
def test_renode_shows_what_pp_qemu_shows(click, qemu_path, qemu_machines):
    """The two engines agree on what the example prints and the Click
    shows."""
    _renode()
    if "pic32cm-mc00-cpro" not in qemu_machines:
        pytest.skip("QEMU build lacks the MC00 board machine")
    assert shown(click, "qemu") == shown(click, "renode")

# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""UART Click boards on Renode: a module on a SERCOM's UART lines
(PP_UartDevice on PP_Sercom) shows the same firmware what pp-qemu's chardev
models show it.

The firmware is firmware/hello's gnss, rn4871 and lr2 (BOARD
pic32cm_mc00_cpro): the Click on EXT1 of the PIC32CM MC00 Curiosity Pro, its
module on the headers' UART (SERCOM3), RESET on RST (PA20). The steps and
expectations are tests/web/test_pp_web.py's test_session_gnss,
test_session_rn4871 and test_session_lr2, which run them on pp-qemu; here
each step waits for the UART's text instead of a fixed time, so the same
script runs on both engines whatever the host's load."""
import asyncio
import contextlib
import json
import re
import tempfile
from pathlib import Path

import pytest

from tools import store

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "firmware" / "hello" / "build" / "pic32cm_mc00_cpro"
CHIP = "chip-pic32cm1216mc00048-tqfp48"
CLICKS = ("gnss", "rn4871", "lr2")


@pytest.fixture(autouse=True)
def _bench_dir(tmp_path, monkeypatch):
    """The web server's benches (the pp-qemu runs) never see the user's."""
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


def _elf(click):
    elf = BUILD / f"{click}.elf"
    if not elf.is_file():
        pytest.skip(f"{click}.elf not built (make -C firmware/hello "
                    f"BOARD=pic32cm_mc00_cpro APP={click})")
    return elf


# -- one twin, either engine ---------------------------------------------------

class Twin:
    """The Click on EXT1 and its panel: the catalog's controls by id, as
    the page sends them."""

    def __init__(self, click):
        self.click, self.info = click, store.clicks()[click]

    def log(self) -> str:
        raise NotImplementedError

    async def until(self, text, seconds=120.0):
        """Wait for @text on the UART (a loaded host is slow, never wrong)."""
        for _ in range(int(seconds / 0.05)):
            if text in self.log():
                return
            await asyncio.sleep(0.05)
        raise AssertionError(f"no {text!r} in {seconds} s:\n{self.log()}")

    def _property(self, kind, cid):
        return next(c for c in self.info.get(kind, []) if c["id"] == cid)


class OnRenode(Twin):
    def __init__(self, click, board, clicks):
        super().__init__(click)
        from tools.pp_renode.session import RenodeSession
        self.uart = []
        self.s = RenodeSession(
            board, _elf(click),
            lambda m: self.uart.append(m["data"]) if m["type"] == "uart" else None,
            clicks=clicks)

    async def start(self):
        await self.s.start()

    def log(self):
        return "".join(self.uart)

    async def control(self, cid, value):
        # tools/pp_web/server.py control(): the slider's value in the
        # property's unit
        ctl = self._property("controls", cid)
        await self.s.set_click("ext1", ctl["property"], round(value * ctl["scale"]))

    async def toggle(self, cid, on):
        await self.s.set_click("ext1", self._property("toggles", cid)["property"], bool(on))

    async def text(self, iid, text):
        await self.s.set_click("ext1", self._property("inputs", iid)["property"], text)

    async def read(self, prop):
        name = "".join(w[:1].upper() + w[1:] for w in prop.split("-"))
        return await self.s.monitor.execute(f"{self.s._click_paths['ext1']} {name}")

    async def stop(self):
        await self.s.stop()


class OnQemu(Twin):
    def __init__(self, click):
        super().__init__(click)
        from tools.pp_web import server
        self.app = server.App("ev15n46a", _elf(click))

    async def start(self):
        await self.app.plug("ext1", self.click)

    def log(self):
        return self.app.uart_log

    async def control(self, cid, value):
        await self.app.control("ext1", cid, value)

    async def toggle(self, cid, on):
        await self.app.control("ext1", cid, 1 if on else 0)

    async def text(self, iid, text):
        await self.app.click_text("ext1", iid, text)

    async def read(self, prop):
        return await self.app.session.qmp.execute(
            "qom-get", path="/machine/ext1-click", property=prop)

    async def stop(self):
        await self.app.session.stop()


# -- the steps of the pp-qemu tests --------------------------------------------

async def gnss_steps(t):
    """The module boots, takes the firmware's PMTK314, sends checksummed
    NMEA, follows the position sliders and loses its fix below 4
    satellites."""
    await t.until("fix lat 3317.7900 N")
    await t.control("lat", -33.8568)            # Sydney
    await t.control("lon", 151.2153)
    await t.control("alt", 12)
    await t.until("fix lat 3351.4080 S lon 15112.9180 E alt 12.0 m sats 8")
    await t.control("sats", 2)
    await t.until("waiting for a fix\r\n")
    return {}


async def rn4871_steps(t):
    """MikroElektronika's start-up sequence reaches command mode, SF,1 and
    SS,C0 hold across R,1; the phone connects, sends a line and reads the
    firmware's echo."""
    await t.until("waiting for a phone")
    await t.toggle("connected", True)
    await t.until("status: STREAM_OPEN")
    await t.text("send", "hello twin\r\n")
    await t.until("phone: hello twin")
    rx = ""
    for _ in range(100):
        rx = await t.read("central-rx")
        if "echo: hello twin" in rx:
            break
        await asyncio.sleep(0.05)
    await t.toggle("connected", False)
    await t.until("status: DISCONNECT")
    return {"rx": rx}


async def lr2_steps(t):
    """The RN2903's boot line after a reset pulse, keys_not_init, an OTAA
    join, an uplink and MikroElektronika's point-to-point packet pass; then
    the page, as the other radio, sends a line the firmware receives, and as
    the network sends a downlink that arrives with the next uplink."""
    await t.until("PP:EXIT", 180)
    await t.text("downlink", "hi node")
    await t.text("peer", "hello twin")
    await t.until("downlink: hi node", 300)
    return {"air": await t.read("air")}


STEPS = {"gnss": gnss_steps, "rn4871": rn4871_steps, "lr2": lr2_steps}


async def run(twin):
    await twin.start()
    try:
        seen = await STEPS[twin.click](twin)
    finally:
        await twin.stop()
    seen["uart"] = twin.log()
    return seen


def _nmea_ok(sentence: str) -> bool:
    body, _, cs = sentence[1:].partition("*")
    x = 0
    for c in body:
        x ^= ord(c)
    return sentence.startswith("$") and cs == f"{x:02X}"


def expect_gnss(seen):
    uart = seen["uart"]
    lines = uart.splitlines()
    assert "module: $PMTK010,001*2E" in lines, uart
    assert "module: $PMTK010,002*2D" in lines, uart
    assert "ack: $PMTK001,314,3*36" in lines, uart
    rmc = next(line[5:] for line in lines if line.startswith("rmc: "))
    assert rmc.startswith("$GNRMC,") and _nmea_ok(rmc), rmc
    assert ",A,3317.7900,N,11153.8200,W," in rmc, rmc
    assert "fix lat 3317.7900 N lon 11153.8200 W alt 370.0 m sats 8" in lines
    assert "fix lat 3351.4080 S lon 15112.9180 E alt 12.0 m sats 8" in lines
    # The twin stops at a moment: the last line may be half sent
    complete = uart.rpartition("\n")[0].splitlines()
    assert complete[-1] == "waiting for a fix", uart


def expect_rn4871(seen):
    uart, rx = seen["uart"], seen["rx"]
    lines = uart.splitlines()
    assert lines.count("module: %REBOOT%") == 3, uart       # reset, SF, R,1
    assert "module: RN4871 V1.40 7/9/2019 (c)Microchip Technology Inc" in lines
    assert "module: Reboot after Factory Reset" in lines, uart
    assert "module: Name=RN4871-0001" in lines and "module: Services=C0" in lines
    assert "module: Err" not in lines, uart
    assert "status: CONNECT,0,D88039FA0001" in lines, uart
    assert "status: STREAM_OPEN" in lines and "phone: hello twin" in lines
    assert "echo: hello twin" in rx, rx
    assert "status: DISCONNECT" in lines, uart


def expect_lr2(seen):
    uart, air = seen["uart"], seen["air"]
    assert "PP:EXIT 0" in uart, uart
    assert "FAIL" not in uart, uart
    assert "received: hello twin" in uart, uart
    assert "downlink: hi node" in uart, uart
    assert "P2P out: MikroE" in air, air


EXPECT = {"gnss": expect_gnss, "rn4871": expect_rn4871, "lr2": expect_lr2}

# The GNSS's time of day and date are the host's, and its checksum with them
RMC_TIME = re.compile(r"(\$G[NP]RMC,)[\d.]+(,.*?,)\d{6}(,.*\*)[0-9A-F]{2}")


def same_text(click, seen):
    """What of a run's UART text is the same whenever the bench acted: all
    of it for the RN4871 (the firmware's lines follow the phone's), the
    module's boot to the first fix for the GNSS (the sliders move between
    two fixes, whichever), the checks up to PP:EXIT for the LR 2 (the loop
    after it meets the other radio and the network when they come)."""
    uart = seen["uart"]
    if click == "gnss":
        head = uart.partition("fix lat")[0]
        assert head != uart
        return RMC_TIME.sub(r"\1<time>\2<date>\3<cs>", head)
    if click == "lr2":
        head, exit_, _ = uart.partition("PP:EXIT 0")
        return head + exit_
    return uart


# -- the platform ----------------------------------------------------------------

def test_uart_clicks_are_wired_from_the_socket():
    """The platform puts the module on the socket's UART (board.json
    mikrobus_buses) with no address, its RESET on the socket's RST pad, the
    Click's pull resistors on the pads, and binds the model once it is
    loaded."""
    from tools.pp_renode.platform import click_entries
    board = _board("ev15n46a")
    assert board["mikrobus_buses"]["uart"] == "SERCOM3"
    for click, model in (("gnss", "PP_QuectelL86"), ("rn4871", "PP_Rn4871"),
                         ("lr2", "PP_Rn2903")):
        lines, paths, setup = click_entries(board, {"ext1": click})
        text = "\n".join(lines)
        assert f"ext1_{click}: Miscellaneous.{model} @ sercom3\n" in text, text
        assert "resetPin: 20" in text                       # PA20
        assert paths == {"ext1": f"sysbus.sercom3.ext1_{click}"}
        assert "sysbus.port Drive 20 1" in setup            # RST's pull-up
        assert setup[-1] == f"sysbus.sercom3.ext1_{click} Connect"
    # GNSS: R4 on CS (PA17); LR 2: UART_CTS (INT, PB02) held low
    assert "sysbus.port Drive 17 1" in click_entries(board, {"ext1": "gnss"})[2]
    assert "sysbus.port Drive 34 0" in click_entries(board, {"ext1": "lr2"})[2]
    # EXT2's RST is PA10
    assert "resetPin: 10" in "\n".join(click_entries(board, {"ext2": "lr2"})[0])


def test_one_uart_takes_one_click():
    """EXT1 and EXT2 share SERCOM3: two UART Clicks do not load, as on
    pp-qemu ("ext1 and ext2 share one UART: plug one UART Click")."""
    from tools.pp_renode.platform import click_entries
    with pytest.raises(ValueError, match="share one UART"):
        click_entries(_board("ev15n46a"), {"ext1": "gnss", "ext2": "lr2"})


def test_a_uart_clicks_model_files(tmp_path):
    """The base classes before the model that derives from them (Renode
    compiles the sources in this order when it has no assembly of them)."""
    from tools.pp_renode.platform import generate
    models = generate("ev15n46a", tmp_path, clicks={"ext1": "rn4871"}).models
    assert all(m.is_file() for m in models)
    assert [m.name for m in models][-3:] == [
        "PP_PadDevice.cs", "PP_UartDevice.cs", "PP_Rnbd451.cs"]


def test_text_goes_to_the_monitor_on_one_line():
    """RenodeSession.set_click() quotes text and escapes CR, LF, the quote
    and the backslash, which PP_PadDevice.Unescape() undoes."""
    from tools.pp_renode.session import RenodeSession

    class Said:
        def __init__(self):
            self.commands = []

        async def execute(self, command):
            self.commands.append(command)
            return ""

    s = RenodeSession({"id": "x"}, Path("x.elf"), lambda m: None)
    s.monitor, s._click_paths = Said(), {"ext1": "sysbus.sercom3.ext1_rn4871"}
    asyncio.run(s.set_click("ext1", "central-tx", 'a "b" \\ c\r\n'))
    asyncio.run(s.set_click("ext1", "lat-udeg", -33856800))
    assert s.monitor.commands == [
        r'sysbus.sercom3.ext1_rn4871 CentralTx "a \"b\" \\ c\r\n"',
        "sysbus.sercom3.ext1_rn4871 LatUdeg -33856800"]


# -- the UART's lines, register by register --------------------------------------

async def _monitor(board_id, clicks, commands):
    """Each command's output on @board_id's platform with @clicks, loaded
    and not started (tools/pp_renode/session.py _monitor(), with Clicks)."""
    from tools.pp_renode.assembly import prelude
    from tools.pp_renode.platform import generate
    from tools.pp_renode.run import _monitor_path, own_config
    from tools.pp_renode.session import Monitor, _connect, _free_port
    renode = _renode()
    with tempfile.TemporaryDirectory(prefix="pp-renode-",
                                     ignore_cleanup_errors=True) as tmp:
        out = Path(tmp)
        plat = generate(board_id, out, clicks=clicks)
        mport = _free_port()
        resc = out / "monitor.resc"
        models, _ = prelude(plat.models, out)
        resc.write_text("\n".join(
            models + [f'mach create "{board_id}"',
                      f"machine LoadPlatformDescription @{_monitor_path(plat.repl)}",
                      *plat.setup, ""]), encoding="utf-8")
        proc = await asyncio.create_subprocess_exec(
            str(renode), "--disable-gui", "--plain", "--port", str(mport),
            *own_config(out), _monitor_path(resc),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        try:
            reader, writer = await _connect(mport, proc, "monitor")
            mon = Monitor(reader, writer, board_id)
            await asyncio.wait_for(mon.wait_prompt(), 60)
            outputs = [await asyncio.wait_for(mon.execute(c), 60) for c in commands]
            writer.write(b"quit\n")
            await writer.drain()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(proc.wait(), 3)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
    return outputs


def _reg(dev, inst, reg, idx=0):
    i = next(i for i in dev["instances"] if i["name"] == inst)
    ip = dev["ips"][i["ip"]]
    view = next((v for v in ip["views"] if v["mode"] == ip.get("default_view")),
                ip["views"][0])
    r = next(r for r in view["registers"] if r["name"] == reg)
    return i["base"] + r["offset"] + idx * r["stride"]


def test_a_module_sends_at_the_uarts_baud_rate():
    """Register by register, no firmware: the L86's boot line waits until
    the receiver is on, then arrives one character per frame at the rate
    BAUD and the GCLK channel give (9600 baud: 1.04 ms; 115200: 87 us), and
    waits in the module while the two-character buffer is full; a
    character whose frame ends with the receiver off is lost. What the MCU
    writes to DATA reaches the module: PMTK251 sets its baud rate."""
    dev = json.loads(store.path("devices/pic32cm1216mc00048.json")
                     .read_text(encoding="utf-8"))
    sercom = next(i for i in dev["instances"] if i["name"] == "SERCOM3")
    base = sercom["base"]
    # The USART view's offsets (DS60001632 30.7): CTRLA 0x00, CTRLB 0x04,
    # BAUD 0x0C, INTFLAG 0x18, DATA 0x28
    ctrla, ctrlb, baud, intflag, data = (base + o for o in (0, 4, 0xC, 0x18, 0x28))
    gclk = 4_000_000                    # OSC48M / 12 after reset, on GCLK0

    def baud_for(rate):
        return round(65536 * (1 - 16 * rate / gclk))

    def nmea(body):
        x = 0
        for c in body:
            x ^= ord(c)
        return f"${body}*{x:02X}\r\n"

    module = "sysbus.sercom3.ext1_gnss"
    commands, at = [], {}

    def step(command, label=None):
        if label:
            at[label] = len(commands)
        commands.append(command)

    def rxc(label):
        step(f"sysbus ReadByte {intflag:#x}", label)

    def read(label):
        step(f"sysbus ReadWord {data:#x}", label)

    def run_for(seconds):
        step(f'emulation RunFor "{seconds}"')

    step("cpu IsHalted true")
    step(f"sysbus WriteDoubleWord {_reg(dev, 'GCLK', 'PCHCTRL', sercom['gclk_core']):#x} 0x40")
    step(f"sysbus WriteDoubleWord {ctrla:#x} 0x40100004")   # USART, RXPO 1, LSB first
    step(f"sysbus WriteWord {baud:#x} {baud_for(9600)}")
    run_for(0.005)
    rxc("off")                          # the receiver is off: it waits
    step(f"sysbus WriteDoubleWord {ctrlb:#x} 0x30000")      # RXEN, TXEN
    step(f"sysbus WriteDoubleWord {ctrla:#x} 0x40100006")   # ENABLE
    run_for(0.0005)
    rxc("half")                         # half a frame: not yet
    run_for(0.0007)
    rxc("one")
    read("$")
    run_for(0.005)                      # two more fill the buffer
    read("P")
    read("M")
    rxc("third")                        # the third left when P was read
    run_for(0.0012)
    read("T")
    # BAUD is enable-protected: off, the new rate, on again. K's frame
    # ends meanwhile, with the receiver off: lost
    step(f"sysbus WriteDoubleWord {ctrla:#x} 0x40100004")
    step(f"sysbus WriteWord {baud:#x} {baud_for(115200)}")
    run_for(0.0015)
    step(f"sysbus WriteDoubleWord {ctrla:#x} 0x40100006")
    rxc("fast")                         # the next is on the line
    run_for(0.0003)                     # two frames at 115200, a third at 9600
    read("0")
    read("1")
    step(f"{module} Baud", "baud")
    for c in nmea("PMTK251,115200"):
        step(f"sysbus WriteWord {data:#x} {ord(c)}")
    step(f"{module} Baud", "baud251")
    out = asyncio.run(_monitor("ev15n46a", {"ext1": "gnss"}, commands))

    def value(label):
        return int(out[at[label]].strip().split()[-1], 16)

    assert not value("off") & 4, out
    assert not value("half") & 4 and value("one") & 4, out
    assert "".join(chr(value(c)) for c in "$PMT01") == "$PMT01", out
    assert not value("third") & 4 and not value("fast") & 4, out
    assert value("baud") == 9600 and value("baud251") == 115200, out


def test_the_benchs_text_reaches_the_module():
    """Register by register, no firmware: text with a quote, a backslash
    and CR LF, as RenodeSession.set_click() puts it on the monitor's line,
    is the packet the other radio sends; the RN2903 takes "mac pause" and
    "radio rx 0" from DATA and receives it."""
    from tools.pp_renode.session import RenodeSession
    dev = json.loads(store.path("devices/pic32cm1216mc00048.json")
                     .read_text(encoding="utf-8"))
    base = next(i for i in dev["instances"] if i["name"] == "SERCOM3")["base"]
    module = "sysbus.sercom3.ext1_lr2"
    text = 'a "b" \\ c\r\n'

    class Said:
        def __init__(self):
            self.commands = []

        async def execute(self, command):
            self.commands.append(command)
            return ""

    s = RenodeSession({"id": "x"}, Path("x.elf"), lambda m: None)
    s.monitor, s._click_paths = Said(), {"ext1": module}
    asyncio.run(s.set_click("ext1", "peer-send", text))
    out = asyncio.run(_monitor("ev15n46a", {"ext1": "lr2"}, [
        "cpu IsHalted true",
        f"sysbus WriteDoubleWord {base:#x} 0x40100004",         # USART
        f"sysbus WriteDoubleWord {base + 4:#x} 0x30000",        # RXEN, TXEN
        f"sysbus WriteDoubleWord {base:#x} 0x40100006",         # ENABLE
        *s.monitor.commands,
        *[f"sysbus WriteWord {base + 0x28:#x} {ord(c)}"
          for c in "mac pause\r\nradio rx 0\r\n"],
        f"{module} Air", f"{module} AirGen"]))
    assert out[-2] == 'P2P in: a "b" \\ c', out
    assert int(out[-1].split()[-1], 16) == 1, out


# -- the firmware, on Renode and against pp-qemu -------------------------------

@pytest.fixture(scope="module")
def on_renode():
    """Each Click's run on the dev board, once."""
    _renode()
    seen = {}

    def get(click):
        if click not in seen:
            seen[click] = asyncio.run(run(OnRenode(
                click, _board("ev15n46a"), {"ext1": click})))
        return seen[click]
    return get


@pytest.mark.parametrize("click", CLICKS)
def test_the_example_runs_on_renode(on_renode, click):
    """The pp-qemu test's steps, with its expectations."""
    EXPECT[click](on_renode(click))


@pytest.mark.parametrize("click", CLICKS)
def test_the_chip_with_the_click_wired_to_its_pads(on_renode, click):
    """A product board: the bare chip, no socket, the module on the pads
    its socket pins had and on the same SERCOM. Same text."""
    from tools.pp_renode.platform import socket_pads
    dev = _board("ev15n46a")
    header = next(h for h in dev["headers"] if h.get("slot") == "ext1")
    wired = {"ext1": {"id": click, "pads": socket_pads(dev, header),
                      "bus": dev["mikrobus_buses"]["uart"]}}
    made = asyncio.run(run(OnRenode(click, _board(CHIP), wired)))
    EXPECT[click](made)
    assert same_text(click, made) == same_text(click, on_renode(click))


@pytest.mark.qemu
@pytest.mark.parametrize("click", CLICKS)
def test_renode_shows_what_pp_qemu_shows(on_renode, click, qemu_path,
                                         qemu_machines):
    """The same steps on pp-qemu: its expectations hold there, and the
    firmware printed the same text on both engines."""
    if "pic32cm-mc00-cpro" not in qemu_machines:
        pytest.skip("QEMU build has no pic32cm-mc00-cpro machine")
    q = asyncio.run(run(OnQemu(click)))
    EXPECT[click](q)
    assert same_text(click, q) == same_text(click, on_renode(click))
    if click == "rn4871":
        assert q["rx"].strip() == on_renode(click)["rx"].strip()

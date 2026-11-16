# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The SPI and GPIO Clicks on Renode (playbooks/renode-clicks.md): each
Click's demo image shows on Renode what it shows on pp-qemu.

Every scenario here is the pp-qemu test of that Click in
tests/web/test_pp_web.py again (its steps, its expectations), written once
for both engines: it runs on Renode, where the expectations must hold, and
on pp-qemu, where they must hold too and what the two engines showed is
compared. The images are firmware/hello's demos for the PIC32CM MC00
Curiosity Pro with the Click on EXT1.

Also here: a device on no bus (the GPIO Clicks, registered on the system
bus), analog levels on pads (the POT Click's AN into ADC0, the ADC Click's
inputs and the DAC Click's output wired to pads), and the Clicks' circuits
on the bare chip (a product board)."""
import asyncio
import json
import re
import time
from pathlib import Path

import pytest

from tools import store

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "firmware" / "hello" / "build" / "pic32cm_mc00_cpro"
BOARD, CHIP = "ev15n46a", "chip-pic32cm1216mc00048-tqfp48"
MACHINE = "pic32cm-mc00-cpro"


def _renode():
    from tools.pp_renode.run import RenodeNotFound, find_renode
    try:
        return find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))


def _board(board_id):
    return json.loads((store.board(board_id) / "board.json")
                      .read_text(encoding="utf-8"))


def _pin(pad: str) -> tuple[str, int]:
    return pad[1].lower(), int(pad[2:])


def _value(text: str):
    """A property as Renode's monitor prints it."""
    text = text.strip()
    if re.fullmatch(r"0x[0-9A-Fa-f]+", text):
        return int(text, 16)
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    return {"True": True, "False": False}.get(text, text)


def _signed(v: int) -> int:
    """An int property Renode's monitor printed in hex."""
    return v - (1 << 32) if v >= 1 << 31 else v


class Twin:
    """An image running with Clicks on one engine: the calls a scenario
    makes, the same on Renode and on pp-qemu."""

    def __init__(self, engine: str, elf: Path, clicks: dict, board: str = BOARD):
        self.engine, self.elf, self.clicks = engine, elf, clicks
        self.board = _board(board)
        self.heard: list[str] = []

    @property
    def uart(self) -> str:
        return "".join(self.heard)

    def _emit(self, msg: dict) -> None:
        if msg["type"] == "uart":
            self.heard.append(msg["data"])

    async def __aenter__(self):
        if self.engine == "renode":
            from tools.pp_renode.session import RenodeSession
            self.s = RenodeSession(self.board, self.elf, self._emit,
                                   clicks=self.clicks)
        else:
            from tools.pp_web.session import Session
            plugged = "".join(f",{slot}={cid}"
                              for slot, cid in sorted(self.clicks.items()))
            self.s = Session(MACHINE + plugged, self.elf, self._emit)
        try:
            await self.s.start()
        except BaseException:
            await self.s.stop()         # no engine left behind
            raise
        return self

    async def __aexit__(self, *exc):
        await self.s.stop()

    async def set(self, slot: str, prop: str, value) -> None:
        await self.s.set_click(slot, prop, value)

    async def get(self, slot: str, prop: str):
        """A Click's reading: QOM property "frame-gen", C# "FrameGen"."""
        if self.engine == "renode":
            name = "".join(w[:1].upper() + w[1:] for w in prop.split("-"))
            return _value(await self.s.monitor.execute(
                f"{self.s._click_paths[slot]} {name}"))
        return await self.s.qmp.execute(
            "qom-get", path=f"/machine/{slot}-click", property=prop)

    async def pad(self, pad: str) -> int:
        """The level on a pad, whoever drives it."""
        g, n = _pin(pad)
        if self.engine == "renode":
            _, levels = self.s._state(
                await self.s.monitor.execute("sysbus.port State"))
            return levels[g] >> n & 1
        return await self.s.qmp.execute(
            "qom-get", path="/machine/soc/port", property=f"p{g}-levels") >> n & 1

    async def press(self, button: str, pressed: bool) -> None:
        await self.s.press(button, pressed)

    async def pause(self) -> None:
        """Stop virtual time (readings that belong together, a long one)."""
        if self.engine == "renode":
            await self.s.monitor.execute("pause")
        else:
            await self.s.qmp.execute("stop")

    async def resume(self) -> None:
        if self.engine == "renode":
            await self.s.monitor.execute("start")
        else:
            await self.s.qmp.execute("cont")

    async def reset(self) -> None:
        await self.s.press("reset", True)
        await self.s.press("reset", False)

    async def until(self, cond, timeout: float = 60.0, each=None) -> bool:
        """Wait for @cond() (an awaitable's result if it returns one),
        running @each() between looks. Both engines keep virtual time with
        the host's, so a loaded host gets there later, not elsewhere."""
        end = time.monotonic() + timeout
        while True:
            if each is not None:
                await each()
            got = cond()
            if asyncio.iscoroutine(got):
                got = await got
            if got:
                return True
            if time.monotonic() > end:
                return False
            await asyncio.sleep(0.03)

    async def said(self, text: str, count: int = 1, each=None) -> bool:
        return await self.until(lambda: self.uart.count(text) >= count,
                                each=each)


# -- the scenarios: (image, Clicks, steps, expectations, what to compare) -------

async def buttons_run(t: Twin) -> dict:
    """test_session_button_g_and_7seg: three presses and a held one."""
    await t.said("SW0 resets")
    await asyncio.sleep(0.3)
    for n in range(1, 5):
        await t.set("ext1", "pressed", True)
        await t.said(f"press count=0x{n:02X}")
        await asyncio.sleep(0.2)
        if n < 4:
            await t.set("ext1", "pressed", False)
            await asyncio.sleep(0.25)
    held = await t.pad("PB10"), await t.pad("PB02")
    await t.set("ext1", "pressed", False)
    await asyncio.sleep(0.3)
    return {"uart": t.uart, "held": held,
            "released": (await t.pad("PB10"), await t.pad("PB02")),
            "outputs": await t.get("ext2", "outputs")}


def buttons_check(o: dict) -> None:
    assert "press count=0x04" in o["uart"], o["uart"]
    assert "press count=0x05" not in o["uart"], o["uart"]
    # PWM (the button's LED, PB10) follows INT (PB02): R2/R3 pull it down
    assert o["held"] == (1, 1) and o["released"] == (0, 0)
    # U1 (bits 7:0) is the left digit: 0; U2 the right digit: 4
    assert o["outputs"] == 0xCA << 8 | 0x7E, hex(o["outputs"])


NOTES = (523, 659, 784, 1047)


async def buzz_run(t: Twin) -> dict:
    """test_session_buzz: the tune TCC0 plays on PB10, rests, A4 on SW0."""
    tones = []

    async def listen():
        f, duty = await t.get("ext1", "frequency"), await t.get("ext1", "duty")
        if await t.get("ext1", "frequency") == f:   # not across a note's end
            tones.append((f, duty))

    def whole_tune():
        heard = {f for f, _ in tones}
        return 0 in heard and all(any(abs(f - n) <= 1 for f in heard)
                                  for n in NOTES)

    await t.until(whole_tune, each=listen)
    tune = list(tones)
    await t.press("sw0", True)
    await t.until(lambda: tones[-1][0] == 440, each=listen)
    held = tones[-1]
    await t.press("sw0", False)
    await t.until(lambda: tones[-1][0] != 440, each=listen)
    return {"uart": t.uart, "tune": tune, "held": held, "after": tones[-1],
            "periods": await t.get("ext1", "periods")}


def buzz_check(o: dict) -> None:
    assert "note 523 Hz" in o["uart"] and "note 1047 Hz" in o["uart"], o["uart"]
    heard = {f for f, _ in o["tune"] if f}
    for note in NOTES:
        assert any(abs(f - note) <= 1 for f in heard), (note, heard)
    # CC = (PER + 1) / 2 in NPWM: 50 % exactly, on both engines (a pad
    # device times a timer's edge at the timer's instant)
    assert all(d == 500 for f, d in o["tune"] if f), o["tune"]
    assert (0, 0) in o["tune"]                  # rests are silent
    assert o["held"] == (440, 500), o["held"]
    assert o["after"][0] != 440, o["after"]
    assert o["periods"] > 100


def _pot_mv(uart: str) -> list[int]:
    return [int(line.split()[1]) for line in uart.splitlines()
            if line.startswith("pot ") and line.endswith(" mV")]


async def pot_run(t: Twin) -> dict:
    """test_session_pot: the knob at its default, at the top, at 10 %."""
    def near(mv):
        return lambda: _pot_mv(t.uart) and abs(_pot_mv(t.uart)[-1] - mv) <= 8

    await t.until(lambda: _pot_mv(t.uart))
    await asyncio.sleep(0.3)
    mid = _pot_mv(t.uart)
    await t.set("ext1", "position", 1000)
    await t.until(near(2048))
    await asyncio.sleep(0.2)
    led = await t.pad("PA24")                   # driven low: lit
    top = _pot_mv(t.uart)
    await t.set("ext1", "position", 100)
    await t.until(near(205))
    await asyncio.sleep(0.2)
    return {"mid": mid, "top": top, "low": _pot_mv(t.uart), "led": led,
            "led_low": await t.pad("PA24")}


def pot_check(o: dict) -> None:
    assert o["mid"] and abs(o["mid"][0] - 1024) <= 8, o["mid"]    # default 50 %
    assert abs(o["top"][-1] - 2048) <= 8, o["top"]
    assert abs(o["low"][-1] - 205) <= 8, o["low"]
    assert o["led"] == 0 and o["led_low"] == 1  # LED0 lit above half travel


async def dcmotor_run(t: Twin) -> dict:
    """test_session_dcmotor: forward at full drive, backward at half, a
    round with no fault, then the fault toggle stops the bridge."""
    fwd, rev = [], []

    def rpm(into):
        async def sample():
            into.append(_signed(await t.get("ext1", "rpm")))
        return sample

    await t.said("forward 100 %")
    await t.said("brake", each=rpm(fwd))
    await t.said("reverse 50 %")
    await t.said("coast", each=rpm(rev))
    await t.said("PP:EXIT")
    await t.said("forward 100 %", 2)
    nfault = await t.pad("PB02")
    await t.set("ext1", "fault", True)
    await asyncio.sleep(0.3)
    return {"uart": t.uart, "fwd": max(fwd), "rev": min(rev),
            "state": await t.get("ext1", "state"), "nfault": nfault,
            "nfault_low": await t.pad("PB02"),
            "drive": await t.get("ext1", "drive")}


def dcmotor_check(o: dict) -> None:
    assert "PP:EXIT 0" in o["uart"], o["uart"]
    assert o["fwd"] > 2500, o["fwd"]
    assert -1600 < o["rev"] < -1300, o["rev"]
    assert o["state"] == "coast" and _signed(o["drive"]) == 0
    assert o["nfault"] == 1 and o["nfault_low"] == 0    # R4, then the fault


SMILEY = "3c 42 a9 85 85 a9 42 3c"
# firmware/hello/tests/matrix.c's text: every window the scroll shows, as
# the MAX7219's digits 0-7 (digit 7 is the left column)
MATRIX_TEXT = [0xFE, 0x90, 0x90, 0x90, 0x60, 0x00, 0x00, 0x82, 0xFE, 0x82, 0x00,
               0x00, 0x7C, 0x82, 0x82, 0x82, 0x44, 0x00, 0x00, 0x00, 0x00, 0x00,
               0x00, 0x00]
MATRIX_WINDOWS = {" ".join(f"{MATRIX_TEXT[(pos + 7 - d) % 24]:02x}"
                           for d in range(8)) for pos in range(24)}


async def matrix_run(t: Twin) -> dict:
    """test_session_ev66e56a_blinky_and_8x8g's matrix part, on the MC00:
    the smiley, then the text scrolls through the display property."""
    frames = []

    async def look():
        f = await t.get("ext1", "display")
        if not frames or frames[-1] != f:
            frames.append(f)

    # the smiley stays a second after the report of it
    await t.said("PP:EXIT 0", each=look)
    await look()
    await t.until(lambda: len(set(frames) & MATRIX_WINDOWS) >= 6, each=look)
    return {"uart": t.uart, "frames": frames, "smiley": SMILEY in frames,
            "intensity": await t.get("ext1", "intensity")}


def matrix_check(o: dict) -> None:
    assert "frame: 3C 42 A9 85 85 A9 42 3C" in o["uart"], o["uart"]
    frames = o["frames"]
    assert o["smiley"], frames
    assert all(len(f.split()) == 8 for f in frames), frames
    # the text scrolls: windows of it, a column further each time
    assert len(set(frames) & MATRIX_WINDOWS) >= 3, frames
    assert o["intensity"] == 4


async def thumbstick_run(t: Twin) -> dict:
    """test_session_thumbstick: up, right, pushed; LED0 follows the switch."""
    await t.said("centre")
    await t.set("ext1", "y", 1000)                          # up
    await t.said(" up\r\n")
    await t.set("ext1", "y", 0)
    await t.said("centre", 2)
    await t.set("ext1", "x", 900)                           # right
    await t.said(" right\r\n")
    await t.set("ext1", "x", 0)
    await t.said("centre", 3)
    await t.set("ext1", "pressed", True)                    # push
    await t.said("centre pushed")
    await asyncio.sleep(0.2)
    pushed = await t.pad("PA24"), await t.pad("PB02")
    await t.set("ext1", "pressed", False)
    await t.said("centre", 5)
    await asyncio.sleep(0.2)
    return {"uart": t.uart, "pushed": pushed,
            "released": (await t.pad("PA24"), await t.pad("PB02"))}


def thumbstick_check(o: dict) -> None:
    uart = o["uart"]
    assert "stick x=2048 y=2048 centre" in uart, uart
    assert "y=0 up" in uart, uart
    assert "x=3891 y=2048 right" in uart, uart
    assert "centre pushed" in uart, uart
    assert o["pushed"] == (0, 0)                # INT low, LED0 on (active low)
    assert o["released"] == (1, 1)              # R3 pulls INT up again


ADC_ZERO = "CH0 0.000 V  CH1 0.000 V  CH2 0.000 V  CH3 0.000 V"
ADC_SET = "CH0 0.000 V  CH1 1.650 V  CH2 0.000 V  CH3 3.299 V"


async def adc_run(t: Twin) -> dict:
    """test_session_adc_click: the MCP3204's channels read the voltages set
    on its inputs (VREF 3.3 V)."""
    await t.said(ADC_ZERO)
    await t.set("ext1", "in1", 1650)
    await t.set("ext1", "in3", 3300)
    await t.said(ADC_SET)
    return {"uart": t.uart}


def adc_check(o: dict) -> None:
    assert ADC_ZERO in o["uart"], o["uart"]
    assert ADC_SET in o["uart"], o["uart"]


async def dac_run(t: Twin) -> dict:
    """test_session_dac_click: the MCP4921's readout follows the codes."""
    shown = []

    async def read():
        r = (await t.get("ext1", "readout"), await t.get("ext1", "vout"),
             await t.get("ext1", "code"))
        # not across a write
        if r not in shown and await t.get("ext1", "readout") == r[0]:
            shown.append(r)

    await t.said("code 4095", each=read)
    return {"uart": t.uart, "shown": shown}


def dac_check(o: dict) -> None:
    assert "code 2048 VOUT 1.650 V" in o["uart"], o["uart"]
    assert {"VOUT 0.000 V", "VOUT 0.825 V", "VOUT 1.650 V"} <= \
        {r for r, _, _ in o["shown"]}, o["shown"]
    assert ("VOUT 1.650 V", 1650, 2048) in o["shown"], o["shown"]


def _lines(text: str) -> list[str]:
    """The LCD's two lines; Renode's monitor trims the answer's ends."""
    return [line.strip() for line in text.split("\n")]


async def lcdmini_run(t: Twin) -> dict:
    """test_session_lcdmini: the two lines written through the MCP23S17 in
    4-bit mode, the seconds counting; and the picture of each second."""
    pictures = {}

    async def look():
        key = "|".join(_lines(await t.get("ext1", "text")))
        if key in pictures or not re.search(r"\d\d:\d\d$", key):
            return
        await t.pause()                 # the picture takes a while to fetch
        try:
            key = "|".join(_lines(await t.get("ext1", "text")))
            pictures.setdefault(key, await t.get("ext1", "frame"))
        finally:
            await t.resume()

    await t.said("LCD: Peripheral / Pretender")
    await t.until(lambda: len(pictures) >= 8, each=look)
    return {"uart": t.uart, "pictures": pictures,
            "text": await t.get("ext1", "text"),
            "backlight": await t.get("ext1", "backlight-on"),
            "contrast": await t.get("ext1", "contrast"),
            "int": await t.pad("PB02")}


def lcdmini_check(o: dict) -> None:
    assert "LCD: Peripheral / Pretender" in o["uart"], o["uart"]
    text = _lines(o["text"])
    assert text[0] == "Peripheral", text        # "   Peripheral   "
    assert re.fullmatch(r"Pretender  00:[0-5]\d", text[1]), text
    assert o["backlight"] is True
    assert o["contrast"] == 255 - 200           # the demo's contrast, 200
    assert o["int"] == 1                        # INTB idle: push-pull, high
    # the seconds count: a picture each, no two alike
    seconds = sorted(o["pictures"])
    assert len(seconds) >= 8 and all(
        re.fullmatch(r"Peripheral\|Pretender  00:[0-5]\d", k) for k in seconds), seconds
    assert len(set(o["pictures"].values())) == len(seconds)


# Click: (image, Clicks by slot, steps, expectations, what both engines
# must show alike)
SCENARIOS = {
    "buttong": ("clicks", {"ext1": "buttong", "ext2": "7seg"}, buttons_run,
                buttons_check, lambda o: (o["uart"], o["held"], o["released"],
                                          o["outputs"])),
    "buzz": ("buzz", {"ext1": "buzz"}, buzz_run, buzz_check,
             lambda o: (sorted({n for f, _ in o["tune"] for n in (0,) + NOTES
                                if abs(f - n) <= 1}), o["held"][0])),
    "pot": ("pot", {"ext1": "pot"}, pot_run, pot_check,
            lambda o: (o["mid"][0], o["top"][-1], o["low"][-1], o["led"])),
    "dcmotor": ("dcmotor", {"ext1": "dcmotor"}, dcmotor_run, dcmotor_check,
                lambda o: (o["state"], o["nfault"], o["nfault_low"],
                           _signed(o["drive"]))),
    "8x8g": ("matrix", {"ext1": "8x8g"}, matrix_run, matrix_check,
             lambda o: (o["uart"], o["smiley"], o["intensity"])),
    "thumbstick": ("thumbstick", {"ext1": "thumbstick"}, thumbstick_run,
                   thumbstick_check,
                   lambda o: (o["pushed"], o["released"],
                              sorted(set(o["uart"].splitlines())))),
    "adc": ("adcclick", {"ext1": "adc"}, adc_run, adc_check,
            lambda o: o["uart"].strip().splitlines()[-1]),
    # each code stays a second: all but the last were surely looked at
    "dac": ("dacclick", {"ext1": "dac"}, dac_run, dac_check,
            lambda o: sorted(r for r in o["shown"] if r[2] < 4095)),
    "lcdmini": ("lcdmini", {"ext1": "lcdmini"}, lcdmini_run, lcdmini_check,
                lambda o: (_lines(o["text"])[0], o["backlight"], o["contrast"],
                           o["int"])),
}
# Clicks that differ from another only in the colour of their LEDs
VARIANTS = {"buttonr": "buttong", "buttony": "buttong",
            "8x8r": "8x8g", "8x8y": "8x8g", "8x8b": "8x8g"}


def _image(name: str) -> Path:
    elf = BUILD / f"{name}.elf"
    if not elf.is_file():
        pytest.skip(f"{elf.name} not built (make -C firmware/hello "
                    f"BOARD=pic32cm_mc00_cpro APP={name})")
    return elf


def observe(engine: str, click: str, clicks: dict | None = None,
            board: str = BOARD) -> dict:
    """What @click's scenario shows on @engine."""
    image, plugged, run, _, _ = SCENARIOS[VARIANTS.get(click, click)]
    if clicks is None:
        clicks = {s: click if c == VARIANTS.get(click, click) else c
                  for s, c in plugged.items()}
    elf = _image(image)

    async def scenario():
        async with Twin(engine, elf, clicks, board) as t:
            return await run(t)

    return asyncio.run(scenario())


@pytest.fixture(scope="module")
def on_renode():
    """Each Click's scenario on Renode, run once."""
    _renode()
    seen = {}

    def run(click: str) -> dict:
        if click not in seen:
            seen[click] = observe("renode", click)
        return seen[click]

    return run


# -- the platform ---------------------------------------------------------------

def test_the_table_is_pp_qemus():
    """Every SPI and GPIO Click of pp-qemu's mikrobus_clicks[] this part
    covers has its entry, with the Click's pull resistors: on the pad
    ("pulls") or, for a pin the model drives, as the model's idle level."""
    from tools.pp_renode.platform import CLICK_MODELS, MODELS, CLICK_FILES
    want = {"buttong": "PP_ClickButton", "buttonr": "PP_ClickButton",
            "buttony": "PP_ClickButton", "buzz": "PP_ClickBuzzer",
            "pot": "PP_ClickPot", "dcmotor": "PP_ClickDcmotor",
            "8x8g": "PP_Max7219", "8x8r": "PP_Max7219", "8x8y": "PP_Max7219",
            "8x8b": "PP_Max7219", "thumbstick": "PP_ClickThumbstick",
            "adc": "PP_Mcp3204", "dac": "PP_Mcp4921", "lcdmini": "PP_ClickLcdmini"}
    for cid, model in want.items():
        spec = CLICK_MODELS[cid]
        assert spec["model"] == model and spec["pads"], cid
        source = MODELS / f"{CLICK_FILES.get(model, model)}.cs"
        assert f"class {model} " in source.read_text(encoding="utf-8"), cid
    assert {c: CLICK_MODELS[c]["bus"] for c in ("buttong", "buzz", "pot", "dcmotor")} \
        == dict.fromkeys(("buttong", "buzz", "pot", "dcmotor"), "gpio")
    # hw/misc/mikrobus.c: INT 0 (button), PWM 0 (buzz), AN 1 and INT 1
    # (dcmotor), INT 1 and CS 1 (thumbstick), CS 1 (adc, dac), CS, AN and
    # PWM 1 (lcdmini); the 8x8 and POT Clicks have none
    assert CLICK_MODELS["buttong"]["params"] == {"releasedLevel": "0"}
    assert CLICK_MODELS["buzz"]["pulls"] == {"pwm": 0}
    assert CLICK_MODELS["dcmotor"]["pulls"] == {"an": 1}
    assert CLICK_MODELS["dcmotor"]["params"] == {"pull": "1"}
    assert CLICK_MODELS["thumbstick"]["pulls"] == {"cs": 1}
    assert CLICK_MODELS["thumbstick"]["params"] == {"pull": "1"}
    assert CLICK_MODELS["adc"]["pulls"] == CLICK_MODELS["dac"]["pulls"] == {"cs": 1}
    assert CLICK_MODELS["lcdmini"]["pulls"] == {"cs": 1, "an": 1, "pwm": 1}
    assert "pulls" not in CLICK_MODELS["8x8g"] and "pulls" not in CLICK_MODELS["pot"]


def test_a_click_on_no_bus_is_on_the_system_bus():
    """A GPIO Click's model has no bus to sit on: it is registered on the
    system bus with no address, which gives it a monitor path and the
    machine's reset; its pins are on the socket's pads as an SPI Click's."""
    from tools.pp_renode.platform import click_entries
    board = _board(BOARD)
    lines, paths, setup = click_entries(board, {"ext1": "dcmotor", "ext2": "pot"})
    text = "\n".join(lines)
    assert "ext1_dcmotor: Miscellaneous.PP_ClickDcmotor @ sysbus\n" in text
    assert "ext2_pot: Miscellaneous.PP_ClickPot @ sysbus\n" in text
    # EXT1: PWM PB10, RST PA20, CS PA17, AN PB08, INT PB02; EXT2: AN PA08
    for line in ("pwmPin: 42", "sel1Pin: 20", "sel2Pin: 17", "nsleepPin: 40",
                 "nfaultPin: 34", "pull: 1", "anPin: 8"):
        assert f"    {line}\n" in text, line
    assert paths == {"ext1": "sysbus.ext1_dcmotor", "ext2": "sysbus.ext2_pot"}
    # R3 pulls nSLEEP up on its pad; then the models are bound
    assert setup == ["sysbus.port Drive 40 1", "sysbus.ext1_dcmotor Connect",
                     "sysbus.ext2_pot Connect"]
    # No socket: the circuit's pins on the pads a product board gives them
    lines, paths, _ = click_entries(_board(CHIP), {
        "u1": {"id": "buttong", "pads": {"int": "PA03"}}})
    assert "u1_buttong: Miscellaneous.PP_ClickButton @ sysbus" in "\n".join(lines)
    assert "    outPin: 3" in lines and paths == {"u1": "sysbus.u1_buttong"}


def test_analog_levels_on_pads():
    """Millivolts on a pad from off the chip (IPP_AnalogPads): set, read
    back and let go through the monitor; the pad's digital level and its
    external driver are not touched."""
    _renode()
    from tools.pp_renode.session import monitor
    said = monitor(BOARD, ["sysbus.port PadMv 40", "sysbus.port DriveMv 40 1650",
                           "sysbus.port PadMv 40", "sysbus.port PadMv 8",
                           "sysbus.port State", "sysbus.port DriveMv 40 -1",
                           "sysbus.port PadMv 40"])
    assert [_signed(_value(said[i])) for i in (0, 2, 3, 6)] == \
        [-1, 1650, -1, -1], said
    pads_b = int(said[4].split()[4], 16)        # DRIVEN PADS PULLS per group
    assert pads_b >> 8 & 1 == 0, said[4]


# -- each Click on Renode -------------------------------------------------------

@pytest.mark.parametrize("click", sorted(SCENARIOS))
def test_the_click_runs_on_renode(click, on_renode):
    """The Click's pp-qemu test, on Renode: same steps, same expectations."""
    SCENARIOS[click][3](on_renode(click))


@pytest.mark.parametrize("click", sorted(VARIANTS))
def test_the_colour_variants_run_on_renode(click, on_renode):
    """Button R and Y behave as Button G, the 8x8 R, Y and B as the 8x8 G
    (test_session_button_variants, test_session_8x8_variants)."""
    SCENARIOS[VARIANTS[click]][3](on_renode(click))


@pytest.mark.qemu
@pytest.mark.parametrize("click", sorted(SCENARIOS))
def test_renode_shows_what_pp_qemu_shows(click, on_renode, qemu_path,
                                         qemu_machines):
    """The same steps on pp-qemu: its expectations hold there too, and the
    two engines show the same readings."""
    if MACHINE not in qemu_machines:
        pytest.skip("QEMU build lacks the MC00 board machine")
    _, _, _, check, same = SCENARIOS[click]
    r = on_renode(click)
    q = observe("qemu", click)
    check(q)
    assert same(r) == same(q)
    if click == "lcdmini":
        # dot for dot: the picture of each second both engines drew
        both = set(r["pictures"]) & set(q["pictures"])
        assert len(both) >= 3, (sorted(r["pictures"]), sorted(q["pictures"]))
        for text in both:
            assert r["pictures"][text] == q["pictures"][text], text


# -- reset, and the Clicks' circuits on a product board ---------------------------

def test_a_click_on_no_bus_is_reset_with_the_machine():
    """The reset button resets the Buzz Click's model with the machine (its
    period count starts again) and the Button Click keeps being held."""
    _renode()
    elf = _image("buzz")

    async def scenario():
        async with Twin("renode", elf, {"ext1": "buzz", "ext2": "buttong"}) as t:
            await t.said("note 523 Hz")
            await t.set("ext2", "pressed", True)
            async def sounded():
                return await t.get("ext1", "periods") >= 100

            await t.until(sounded)
            before = await t.get("ext1", "periods")
            await t.s.monitor.execute("pause")
            await t.reset()
            after = await t.get("ext1", "periods"), await t.get("ext2", "pressed")
            held = await t.pad("PA28")              # EXT2's INT
            await t.s.monitor.execute("start")
            await t.said("note 523 Hz", 2)
            return before, after, held, await t.get("ext1", "periods")

    before, after, held, again = asyncio.run(scenario())
    assert before >= 100, before
    assert after == (0, True) and held == 1
    assert again > 0


def test_a_models_timer_runs_on_after_a_reset():
    """The DC Motor Click's 10 ms tick is a timer of the model's own: after
    the reset button the motor stands (pp-qemu's dcm_reset()), and it runs
    again when the firmware drives the bridge again."""
    _renode()
    elf = _image("dcmotor")

    async def scenario():
        async with Twin("renode", elf, {"ext1": "dcmotor"}) as t:
            async def running():
                return await t.get("ext1", "state") == "forward" and \
                    _signed(await t.get("ext1", "rpm")) > 1000

            await t.said("forward 50 %")
            before = await t.until(running)
            await t.s.monitor.execute("pause")
            await t.reset()
            stood = await t.get("ext1", "state"), await t.get("ext1", "rpm")
            await t.s.monitor.execute("start")
            await t.said("forward 50 %", 2)
            return before, stood, await t.until(running)

    assert asyncio.run(scenario()) == (True, ("sleep", 0), True)


def _wired(click: str, extra: dict | None = None) -> dict:
    """@click's circuit on the bare chip, on the pads EXT1 gives it on the
    dev board (and @extra: its terminals on pads)."""
    from tools.pp_renode.platform import CLICK_MODELS, socket_pads
    dev = _board(BOARD)
    header = next(h for h in dev["headers"] if h.get("slot") == "ext1")
    wired = {"id": click, "pads": {**socket_pads(dev, header), **(extra or {})}}
    if CLICK_MODELS[click]["bus"] == "spi":
        wired["bus"] = dev["mikrobus_buses"]["spi"]
    return wired


@pytest.mark.parametrize("click", ["pot", "thumbstick"])
def test_the_chip_with_the_click_wired_to_its_pads(click, on_renode):
    """A product board: the bare chip, no socket, the Click's circuit on the
    pads its socket pins had: a GPIO Click with an analog pin (POT) and an
    SPI one. The same readings as on the dev board."""
    _, _, _, check, same = SCENARIOS[click]
    made = observe("renode", click, {"ext1": _wired(click)}, CHIP)
    check(made)
    assert same(made) == same(on_renode(click))


def test_analog_terminals_wired_to_pads():
    """The ADC Click's CH1 and the DAC Click's VOUT are terminals: wired to
    pads on a product board, the MCP3204 converts what an analog source
    puts on CH1's pad (the bench's voltage again once it lets go) and the
    MCP4921's VOUT is an analog level on its pad."""
    _renode()
    adc_elf, dac_elf = _image("adcclick"), _image("dacclick")

    async def adc():
        clicks = {"u1": _wired("adc", {"ch1": "PA03"})}
        async with Twin("renode", adc_elf, clicks, CHIP) as t:
            port = t.s.monitor.execute
            await t.said(ADC_ZERO)
            await port("sysbus.port DriveMv 3 1650")    # a source on PA03
            await t.set("u1", "in3", 3300)              # the bench, on CH3
            await t.said(ADC_SET)
            await port("sysbus.port DriveMv 3 -1")      # let go: the bench's
            await t.set("u1", "in1", 825)
            await t.said("CH1 0.825 V")
            return t.uart

    async def dac():
        clicks = {"u1": _wired("dac", {"vout": "PA03"})}
        async with Twin("renode", dac_elf, clicks, CHIP) as t:
            seen = set()

            async def read():
                vout = await t.get("u1", "vout")
                pad = _value(await t.s.monitor.execute("sysbus.port PadMv 3"))
                if await t.get("u1", "vout") == vout:   # not across a write
                    seen.add((vout, pad))

            await t.said("code 3072", each=read)
            return seen

    uart = asyncio.run(adc())
    assert ADC_SET in uart and "CH1 0.825 V" in uart, uart
    seen = asyncio.run(dac())
    assert {(0, 0), (825, 825), (1650, 1650)} <= seen, seen
    assert all(vout == pad for vout, pad in seen), seen


def test_what_the_data_sheets_say_and_no_demo_uses():
    """The parts' behaviour the demos leave out, by the data sheets pp-qemu's
    models cite, byte by byte on the bare chip: the test drives each part's
    chip select pad and clocks characters into the model (its SpiTransfer),
    the machine paused.

    - MCP4921 (DS21897B, section 5): GA# 0 doubles the output, which stops
      at VDD; SHDN# 0 turns it off; fewer than sixteen clocks abort the
      write; a write to DAC B is ignored.
    - MCP3204 (DS21298, sections 5 and 6.1): differential pairs, a negative
      difference reads 0, the result again LSB first while CS stays low,
      nothing while CS is high.
    - MAX7219 (19-4452): DOUT is DIN sixteen clocks later; LOAD latches the
      last sixteen bits; blank in shutdown; Code B decoding with DP; the
      scan limit; No-Op; display test over everything."""
    _renode()
    elf = _image("blinky")
    cs = {"dac": "PA17", "adc": "PA15", "max": "PA20"}
    clicks = {slot: {"id": {"max": "8x8g"}.get(slot, slot), "pads": {"cs": pad},
                     "bus": "SERCOM1"} for slot, pad in cs.items()}

    async def scenario():
        async with Twin("renode", elf, clicks, CHIP) as t:
            say = t.s.monitor.execute
            await say("pause")

            async def frame(cid, *chars):
                """CS low, the characters, CS high: what came back."""
                g, n = _pin(cs[cid])
                pad = (ord(g) - ord("a")) * 32 + n
                await say(f"sysbus.port Drive {pad} 0")
                back = [_value(await say(
                    f"{t.s._click_paths[cid]} SpiTransfer {c}")) for c in chars]
                await say(f"sysbus.port Drive {pad} 1")
                return back

            async def dac(*chars):
                await frame("dac", *chars)
                return await t.get("dac", "vout"), await t.get("dac", "readout")

            seen = {}
            seen["dac 1x"] = await dac(0x34, 0x00)          # GA# 1, code 1024
            seen["dac 2x"] = await dac(0x14, 0x00)          # GA# 0
            seen["dac vdd"] = await dac(0x1F, 0xFF)         # 2 x 3299 mV
            seen["dac short"] = await dac(0x34)             # eight clocks
            seen["dac b"] = await dac(0xB4, 0x00)           # A/B 1
            seen["dac off"] = await dac(0x24, 0x00)         # SHDN# 0

            for ch, mv in enumerate((2475, 1650, 0, 3300)):
                await t.set("adc", f"in{ch}", mv)
            # start, SGL/DIFF, D2 | D1, D0, sample, null, B11-B8 | B7-B0
            seen["adc ch1"] = await frame("adc", 0x06, 0x40, 0x00)
            seen["adc ch3"] = await frame("adc", 0x06, 0xC0, 0x00)
            seen["adc ch0-ch1"] = await frame("adc", 0x04, 0x00, 0x00)
            seen["adc ch1-ch0"] = await frame("adc", 0x04, 0x40, 0x00)
            seen["adc lsb first"] = await frame("adc", 0x06, 0x40, 0x00, 0x00, 0x00, 0x00)
            seen["adc unselected"] = [_value(await say(
                f"{t.s._click_paths['adc']} SpiTransfer {c}")) for c in (0x06, 0x40, 0x00)]

            async def matrix(*chars):
                back = await frame("max", *chars)
                return back, await t.get("max", "display")

            seen["max power-up"] = await matrix(0x00, 0x00)
            seen["max shutdown"] = await matrix(0x01, 0xA5)     # digit 0
            seen["max on"] = await matrix(0x0C, 0x01)
            seen["max last 16"] = await matrix(0xFF, 0x02, 0xFF)    # digit 1
            seen["max scan 7"] = await matrix(0x0B, 0x07)
            seen["max code b"] = (await matrix(0x09, 0x01), await matrix(0x01, 0x85))[1]
            seen["max no-op"] = await matrix(0x00, 0xFF)
            seen["max scan 0"] = await matrix(0x0B, 0x00)
            seen["max test"] = (await matrix(0x0C, 0x00), await matrix(0x0F, 0x01))[1]
            return seen

    seen = asyncio.run(scenario())
    # VREF 3.3 V: 3300 x 1024 / 4096
    assert seen["dac 1x"] == (825, "VOUT 0.825 V")
    assert seen["dac 2x"] == (1650, "VOUT 1.650 V")
    assert seen["dac vdd"] == (3300, "VOUT 3.300 V")
    assert seen["dac short"] == seen["dac b"] == (3300, "VOUT 3.300 V")
    assert seen["dac off"] == (0, "VOUT off")
    # 4096 x Vin / 3.3 V: 1.65 V is 2048, 3.3 V clips to 4095
    assert [seen["adc ch1"][1] & 0x1F, seen["adc ch1"][2]] == [0x08, 0x00]
    assert [seen["adc ch3"][1] & 0x1F, seen["adc ch3"][2]] == [0x0F, 0xFF]
    # CH0 - CH1 = 0.825 V: 1024; CH1 - CH0 is negative: 0
    assert [seen["adc ch0-ch1"][1] & 0x1F, seen["adc ch0-ch1"][2]] == [0x04, 0x00]
    assert seen["adc ch1-ch0"] == [0, 0, 0]
    # 2048 again from B1 up: B11 is the eleventh bit, then zeros
    assert seen["adc lsb first"][3:] == [0x00, 0x20, 0x00]
    assert seen["adc unselected"] == [0, 0, 0]
    blank = " ".join(["00"] * 8)
    assert seen["max power-up"][1] == seen["max shutdown"][1] == blank
    assert seen["max on"][1] == "a5" + " 00" * 7
    # DOUT: what went in sixteen clocks before
    assert seen["max on"][0] == [0x01, 0xA5] and seen["max last 16"][0][2] == 0xFF
    assert seen["max last 16"][1] == "a5 00" + " 00" * 6   # digit 1: past the limit
    assert seen["max scan 7"][1] == "a5 ff" + " 00" * 6
    assert seen["max code b"][1] == "db ff" + " 00" * 6    # "5" with DP
    assert seen["max no-op"][1] == seen["max code b"][1]
    assert seen["max scan 0"][1] == "db" + " 00" * 7
    assert seen["max test"][1] == " ".join(["ff"] * 8)     # shut down, test on

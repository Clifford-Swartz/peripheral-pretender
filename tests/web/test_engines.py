# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The web workspace on both engines (docs/design/renode-workspace.md).

Renode is becoming the main engine and pp-qemu the reference: each case
here sets the same workspace up twice, once on each engine, drives it the
way the page does (App.request, the template, the bench) and compares what
the views get: the console's text, the LEDs' pads, the pads' levels, what
the Clicks show ("clickstate"), the solved bench ("benchstate"), the
timeline's rows.

- a dev board with an LED, a button and the console, both ways;
- Clicks in sockets with their panels and controls (the mc00-rotary-oled
  template: the OLED's picture, the LED ring, the encoder's knob);
- loose parts wired to pads (an LED, a button, a potentiometer into the
  ADC: what the bench's solver reads and drives);
- a product board with the Clicks' circuits wired to the chip's pads (the
  mc00-rotary-oled-board template);
- the timeline's pads.

And the choice itself: board.json "engine", the workspace's, a board's
own; pp-qemu with the reason said when Renode cannot run what is there.
"""
import asyncio
import json
import re
import time
from pathlib import Path

import pytest

from tools import store
from tools.pp import trace as tr
from tools.pp_web import server
from tools.pp_web.server import App

ROOT = Path(__file__).resolve().parents[2]
CPRO = ROOT / "firmware/hello/build/pic32cm_mc00_cpro"
NANO = ROOT / "firmware/hello/build/pic32cm_mc00_cnano"
ROTARY = ROOT / ("examples/mplab/rotary_oledc_angle/firmware/"
                 "pic32cm_mc00_curiosity_pro.X/dist/pic32cm_mc00_curiosity_pro/"
                 "production/pic32cm_mc00_curiosity_pro.X.production.elf")
BOTH = ("qemu", "renode")


# -- running a workspace and taking what the page gets ---------------------

class Views:
    """Every message the page would get, in order, with the host's time"""

    def __init__(self):
        self.msgs: list[tuple[float, dict]] = []

    def __call__(self, msg: dict) -> None:
        self.msgs.append((time.monotonic(), msg))

    def of(self, kind: str, since: int = 0) -> list[dict]:
        return [m for _, m in self.msgs[since:] if m.get("type") == kind]

    def last(self, kind: str) -> dict | None:
        found = self.of(kind)
        return found[-1] if found else None

    @property
    def uart(self) -> str:
        return "".join(m["data"] for m in self.of("uart"))

    async def until(self, what, timeout: float = 30.0) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if what():
                return True
            await asyncio.sleep(0.02)
        return bool(what())

    def level(self, group: str, bit: int) -> int | None:
        """A pad's level as the page last got it"""
        last = self.last("levels")
        return last["levels"][group] >> bit & 1 \
            if last and group in last["levels"] else None

    async def settled(self, group: str, bit: int, want: int) -> int | None:
        """The pad's level once the page got @want (or what it has after
        two seconds)"""
        await self.until(lambda: self.level(group, bit) == want, 2.0)
        return self.level(group, bit)

    def led(self, group: str, bit: int, since: int = 0) -> list[list[float]]:
        """The [driven-high, driven-low] fractions of a pad, frame by frame"""
        return [m["pins"][group][bit] for m in self.of("pins", since)
                if group in m["pins"] and bit < len(m["pins"][group])]


async def on_engine(engine, folder, setup, play):
    """A workspace on @engine: @setup(app) puts the board there, @play(app,
    views) drives it and returns what was seen."""
    folder.mkdir(parents=True, exist_ok=True)
    app = App(None, None, workspace=folder / f"{engine}.json")
    app.engine_choice = engine
    views = Views()
    app.emit = views
    try:
        await setup(app)
        twin = app.twins[0]
        assert twin.session, views.of("status")[-2:]
        assert twin.running_engine == engine, twin.engine_reason
        seen = await play(app, views)
        seen["unsupported"] = list(twin.unsupported)
        seen["engine_msg"] = views.last("engine")
        return seen
    finally:
        for t in list(app.twins):
            await t.stop()
        app._stop_analog()


def both(folder, setup, play) -> dict:
    return {e: asyncio.run(on_engine(e, folder, setup, play)) for e in BOTH}


def board_with(board: str, elf: Path, clicks: dict | None = None):
    async def setup(app):
        await app.add_board(board, clicks=clicks, elf=elf)
    return setup


def template(tid: str):
    async def setup(app):
        await app.apply_template(tid)
    return setup


def edges(app, pad: str, t0: int, t1: int) -> list[int]:
    """The times of @pad's edges from @t0 to @t1, virtual ns"""
    st = app.session.trace_store
    data = tr.pad_trace(st.window(t0, t1), [st.pad_number(pad)])[pad]
    return [t for t, _ in data["edges"]]


def need(*elves, machines=(), have=()):
    from tools.pp_renode.run import RenodeNotFound, find_renode
    try:
        find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))
    for elf in elves:
        if not elf.is_file():
            pytest.skip(f"{elf.name} is not built")
    missing = set(machines) - set(have)
    if missing:
        pytest.skip(f"QEMU build lacks {sorted(missing)}")


# -- the choice --------------------------------------------------------------

def quiet(monkeypatch):
    async def start(twin, elf=None):
        twin.elf = elf
    monkeypatch.setattr(server.Twin, "start", start)
    monkeypatch.setattr(server, "renode_available", lambda board: True)


def test_the_engine_is_the_boards_then_the_workspaces_then_the_twins(
        tmp_path, monkeypatch):
    """board.json "engine" (or $PP_TWIN_ENGINE) picks, the workspace's
    choice goes over it, a board's own over that; all of it is saved."""
    quiet(monkeypatch)
    monkeypatch.delenv("PP_TWIN_ENGINE", raising=False)
    mc00 = json.loads((store.board("ev15n46a") / "board.json")
                      .read_text(encoding="utf-8"))
    assert server.board_engine(mc00) == "renode"
    assert server.board_engine({**mc00, "engine": "qemu"}) == "qemu"
    assert server.board_engine({**mc00, "engine": "renode"}) == "renode"
    assert server.board_engine({**mc00, "engine": "bochs"}) == "renode"
    monkeypatch.setenv("PP_TWIN_ENGINE", "qemu")
    assert server.board_engine(mc00) == "qemu"
    monkeypatch.setenv("PP_TWIN_ENGINE", "renode")
    assert server.board_engine(mc00) == "renode"
    monkeypatch.delenv("PP_TWIN_ENGINE")
    # A kit that only Renode has is never offered pp-qemu
    mm = json.loads((store.board("dm320101") / "board.json")
                    .read_text(encoding="utf-8"))
    assert server.board_engines(mm) == ["renode"]
    assert server.board_engine(mm) == "renode"

    ws = tmp_path / "workspace.json"
    app = App("ev15n46a", None, workspace=ws)
    app.emit = lambda m: None
    t = app.twin("b1")
    assert (t.engine, t.engine_choice, t.engines) == \
        ("renode", None, ["qemu", "renode"])
    assert t.describe()["engine_default"] == "renode"
    # The board's own field
    t.board["engine"] = "renode"
    assert t.engine == "renode" and t.describe()["engine_default"] == "renode"
    del t.board["engine"]
    # The workspace's, for every board without a choice of its own
    asyncio.run(app.request({"type": "engine", "engine": "renode"}))
    assert t.engine == "renode" and t.engine_choice is None
    assert json.loads(ws.read_text(encoding="utf-8"))["engine"] == "renode"
    # The board's own choice, over the workspace's
    asyncio.run(app.request({"type": "engine", "twin": "b1",
                             "engine": "qemu"}))
    assert t.engine == "qemu"
    saved = json.loads(ws.read_text(encoding="utf-8"))
    assert saved["boards"][0]["engine"] == "qemu"
    again = App(None, None, workspace=ws)
    assert again.engine_choice == "renode"
    assert again.twin("b1").engine_choice == "qemu"
    # "auto" gives the choice back
    asyncio.run(app.request({"type": "engine", "twin": "b1",
                             "engine": "auto"}))
    assert t.engine == "renode"
    assert "engine" not in json.loads(ws.read_text("utf-8"))["boards"][0]


def test_what_renode_cannot_run_is_said_and_goes_to_pp_qemu(tmp_path,
                                                            monkeypatch):
    """pick_engine(): Renode when it can; pp-qemu with every reason when
    it cannot (a Click with no model, a recording, a debugger, a fault, a
    board's own parts); nothing at all for a board only Renode has."""
    quiet(monkeypatch)
    from tools.pp_renode.platform import CLICK_MODELS
    app = App("ev15n46a", None, workspace=tmp_path / "w.json")
    app.emit = lambda m: None
    app.engine_choice = "renode"
    t = app.twin("b1")
    assert t.pick_engine() == ("renode", None)
    # A Click Renode has a model of, and one it has not: every Click of
    # the catalog has one now, so one is taken out of the table, as a
    # Click new to pp-qemu is until it is ported
    assert not set(server.CLICKS) - set(CLICK_MODELS)
    asyncio.run(app.plug("ext1", "oledc"))
    assert t.pick_engine() == ("renode", None)
    absent = "accel"
    monkeypatch.delitem(CLICK_MODELS, absent)
    asyncio.run(app.plug("ext2", absent))
    assert t.pick_engine() == \
        ("qemu", f"the {absent} Click has no Renode model yet")
    asyncio.run(app.plug("ext2", None))
    # What only pp-qemu does
    assert t.pick_engine(record=True) == \
        ("qemu", "record and replay need pp-qemu's event recorder")
    assert t.pick_engine(debug=True) == ("renode", None)
    t.engine_choice='qemu'
    assert t.pick_engine(debug=True) == ('qemu', None)
    t.engine_choice=None
    t.faults = [{"kind": "short", "pad": "PA24", "level": 0}]
    assert t.pick_engine() == ("qemu", "injected faults are pp-qemu's")
    t.faults = []
    # A board with parts of its own that have no model there
    pykit = App("pykit", None, workspace=tmp_path / "p.json").twin("b1")
    pykit.app.engine_choice = "renode"
    engine, why = pykit.pick_engine()
    assert engine == "qemu" and "the CIRCUITPY drive" in why and \
        "(lcd, neopixels, speaker, imu) have no Renode model yet" in why
    # A circuit that changes in time runs in ngspice beside pp-qemu
    monkeypatch.setattr(server.ngspice_lib, "available", lambda: True)
    rc = App(None, None, workspace=tmp_path / "rc.json")
    rc.emit = lambda m: None
    rc.engine_choice = "renode"
    asyncio.run(rc.apply_template("mc00-rc"))
    engine, why = rc.twins[0].pick_engine()
    assert engine == "qemu" and "it runs in ngspice in lockstep with " \
        "pp-qemu" in why
    # Renode's own kit: there is no pp-qemu to go to
    mm = App("dm320101", None, workspace=tmp_path / "m.json").twin("b1")
    assert mm.engine == "renode" and mm.pick_engine() == ("renode", None)
    assert mm.pick_engine(record=True) == \
        (None, "record and replay need pp-qemu's event recorder")
    # A chip whose pads are not PP_Port's: no bench there
    from tools.pp_renode import session as rs
    avr = json.loads((store.board("ev66e56a") / "board.json")
                     .read_text(encoding="utf-8"))
    assert rs.features(avr)["bench"] is False
    assert rs.features(t.board) == {
        "bench": True, "clicks": True, "duty": True, "timeline": True,
        "timeline_rows": ["pad"], "record": False, "faults": False,
        "debug": True, "dgi": False, "cosim": False}


def test_toggles_text_and_monitors_reach_a_click_on_renode(tmp_path,
                                                           monkeypatch):
    """A Click's panel is more than sliders: a toggle (the phone is
    connected), a line of text (what it sends), a monitor (what it got).
    The server sends and polls all of them on Renode as on pp-qemu, by the
    model's C# names, text quoted on the monitor's one line; a property
    the model lacks is reported, once, and left out."""
    quiet(monkeypatch)
    from tools.pp_renode.session import RenodeSession
    app = App("ev15n46a", None, workspace=tmp_path / "w.json")
    views = Views()
    app.emit = views
    t = app.twin("b1")
    asyncio.run(app.plug("ext1", "rn4871"))
    watch = t.click_watch()
    assert ("ext1.connected", "/machine/ext1-click", "connected") in watch
    assert ("ext1.central-rx", "/machine/ext1-click", "central-rx") in watch

    said = {"Connected": "False", "CentralRx": "echo: hello twin"}
    sent = []

    class Monitor:
        async def execute(self, command):
            sent.append(command)
            where, name, *value = command.split(" ", 2)
            assert where == "sysbus.sercom3.ext1_rn4871"
            if value and name == "Connected":
                said[name] = value[0].capitalize()
            return said.get(name, "") if name in said or value else \
                f"There was an error executing command '{command}'"

    s = RenodeSession(t.board, Path("x.elf"), t.emit,
                      watch=[*watch, ("ext1.rssi", "/machine/ext1-click",
                                      "rssi")])
    s.monitor = Monitor()
    s._click_paths = {"ext1": "sysbus.sercom3.ext1_rn4871"}
    t.session, t.running_engine = s, "renode"

    async def play():
        await app.request({"type": "control", "slot": "ext1",
                           "id": "connected", "value": 1})
        await app.request({"type": "click-text", "slot": "ext1",
                           "id": "send", "text": 'say "hi"\r\n'})
        await s._watched()
        await s._watched()
    asyncio.run(play())
    t.session = None
    assert sent[:2] == [
        "sysbus.sercom3.ext1_rn4871 Connected true",
        'sysbus.sercom3.ext1_rn4871 CentralTx "say \\"hi\\"\\r\\n"']
    assert views.last("clickstate")["state"] == {
        "ext1.connected": True, "ext1.central-rx": "echo: hello twin"}
    # Asked for once, said once, never shown
    assert sent.count("sysbus.sercom3.ext1_rn4871 Rssi") == 1
    assert t.unsupported == ["ext1.rssi: sysbus.sercom3.ext1_rn4871 has no "
                             "Rssi on Renode (rssi)"]
    assert views.last("engine")["unsupported"] == t.unsupported


@pytest.mark.qemu
def test_a_twin_falls_back_while_it_must_and_says_why(
        qemu_path, qemu_machines, tmp_path, monkeypatch):
    """Chosen for Renode with a Click Renode has no model of: the twin
    runs on pp-qemu and every status says so and why; without the Click it
    is on Renode again; a recording takes it to pp-qemu."""
    blinky = CPRO / "blinky.elf"
    need(blinky, machines=["pic32cm-mc00-cpro"], have=qemu_machines)
    from tools.pp_renode.platform import CLICK_MODELS
    # No Click of the catalog is without a model: one is taken out of the
    # table for this, as a Click new to pp-qemu is until it is ported
    absent = "accel"
    monkeypatch.delitem(CLICK_MODELS, absent)

    async def scenario():
        app = App(None, None, workspace=tmp_path / "w.json")
        app.engine_choice = "renode"
        views = Views()
        app.emit = views
        seen = {}
        try:
            await app.add_board("ev15n46a", clicks={"ext1": absent},
                                elf=blinky)
            t = app.twins[0]
            await views.until(lambda: "PP blinky" in t.uart_log)
            seen["first"] = (t.running_engine, t.engine_reason,
                             views.last("status"), t.summary()["engine"])
            mark = len(views.msgs)
            await app.plug("ext1", None)
            await views.until(lambda: "PP blinky" in t.uart_log)
            seen["second"] = (t.running_engine, t.engine_reason,
                              [m for m in views.of("status", mark)
                               if m["state"] == "running"][-1])
            ok = await t.run(blinky, deterministic=True)
            seen["third"] = (ok, t.running_engine, t.engine_reason,
                             bool(t.session and t.session.deterministic))
        finally:
            for t in app.twins:
                await t.stop()
        return seen

    seen = asyncio.run(scenario())
    why = f"the {absent} Click has no Renode model yet"
    engine, reason, status, summary = seen["first"]
    assert (engine, reason, summary) == ("qemu", why, "qemu")
    assert status["engine"] == "qemu" and status["engine_reason"] == why
    engine, reason, status = seen["second"]
    assert (engine, reason) == ("renode", None)
    assert status["engine"] == "renode" and "engine_reason" not in status
    assert seen["third"] == (True, "qemu", "record and replay need "
                             "pp-qemu's event recorder", True)


# -- (a) a dev board: LED, button, console ----------------------------------

async def blink(app, views):
    """blinky: LED0 (PA24, active low) toggles every 250 ms, every 62 ms
    while SW0 (PA25) is held, and each press is said on the console."""
    s = app.session
    await views.until(lambda: "hold SW0" in views.uart)
    await s.sleep(0.5)
    store_ = s.trace_store
    t0, mark = store_.now, len(views.msgs)
    await s.sleep(2.0)
    t1 = store_.now
    slow = edges(app, "PA24", t0, t1)
    slow_led = views.led("a", 24, mark)
    up = await views.settled("a", 25, 1)
    await app.request({"type": "button", "id": "sw0", "pressed": True})
    await views.until(lambda: "SW0 pressed" in views.uart)
    down = await views.settled("a", 25, 0)
    t2 = store_.now
    await s.sleep(2.0)
    t3 = store_.now
    fast = edges(app, "PA24", t2, t3)
    await app.request({"type": "button", "id": "sw0", "pressed": False})
    await s.sleep(0.5)
    again = await views.settled("a", 25, 1)
    return {"uart": views.uart, "sw0": (up, down, again),
            "slow": len(slow) / ((t1 - t0) / 1e9),
            "fast": len(fast) / ((t3 - t2) / 1e9),
            "gaps": sorted({round((b - a) / 1e6) for a, b in
                            zip(slow, slow[1:])}),
            "lit": any(lo > 0.9 for _, lo in slow_led),
            "dark": any(hi > 0.9 for hi, _ in slow_led),
            "summary": app.twins[0].summary()}


@pytest.fixture(scope="module")
def blinky(qemu_path, qemu_machines, tmp_path_factory):
    elf = CPRO / "blinky.elf"
    need(elf, machines=["pic32cm-mc00-cpro"], have=qemu_machines)
    return both(tmp_path_factory.mktemp("blinky"),
                board_with("ev15n46a", elf), blink)


@pytest.mark.qemu
def test_led_button_and_console_agree(blinky):
    q, r = blinky["qemu"], blinky["renode"]
    # The console says the same, the press included
    assert q["uart"] == r["uart"]
    assert "PP blinky" in r["uart"] and \
        r["uart"].endswith("SW0 pressed count=0x0001\r\n")
    # SW0's pad: up by the PORT's pull, low while held, up again
    assert q["sw0"] == r["sw0"] == (1, 0, 1)
    for e in BOTH:
        seen = blinky[e]
        # LED0's pad toggles 4 times a second, 16 while SW0 is held, in
        # the twin's time; the page saw the LED both lit and dark
        assert 3.5 <= seen["slow"] <= 4.5, (e, seen["slow"])
        assert 14 <= seen["fast"] <= 17.5, (e, seen["fast"])
        assert seen["lit"] and seen["dark"], e
        led0 = next(x for x in seen["summary"]["leds"] if x["id"] == "LED0")
        assert led0["on"] in (True, False) and seen["summary"]["running"]
    # 250 ms a half period on both, to the millisecond
    assert q["gaps"] == r["gaps"] == [250]
    # What Renode cannot show there, it says: this board has DGI
    assert q["unsupported"] == []
    assert r["unsupported"] == ["the data visualizer (DGI)"]
    assert r["engine_msg"]["running"] == "renode" and \
        not r["engine_msg"]["reason"]


@pytest.mark.qemu
def test_a_dimmed_led_shows_at_its_brightness(qemu_path, qemu_machines,
                                              tmp_path):
    """breathe: TCC1 dims LED0 with a 10 kHz PWM whose duty goes up and
    down every two seconds. The page gets the pad's duty cycle on both
    engines, not a level sampled at the frame."""
    elf = CPRO / "breathe.elf"
    need(elf, machines=["pic32cm-mc00-cpro"], have=qemu_machines)

    async def play(app, views):
        await views.until(lambda: "breathes" in views.uart)
        mark = len(views.msgs)
        await app.session.sleep(4.2)
        return {"uart": views.uart, "duty": views.led("a", 24, mark)}

    seen = both(tmp_path, board_with("ev15n46a", elf), play)
    assert seen["qemu"]["uart"] == seen["renode"]["uart"]
    for e in BOTH:
        duty = seen[e]["duty"]
        low = [lo for hi, lo in duty]
        # Driven all the time, lit from nothing to nearly all of it, with
        # the brightnesses in between
        assert all(0.97 <= hi + lo <= 1.03 for hi, lo in duty), e
        assert min(low) < 0.1 and max(low) > 0.85, (e, min(low), max(low))
        assert sum(1 for x in low if 0.25 < x < 0.75) >= 8, (e, low)


@pytest.mark.qemu
def test_the_console_goes_both_ways(qemu_path, qemu_machines, tmp_path):
    """The MC00 Curiosity Nano's echo: what the page types comes back."""
    elf = NANO / "uart_echo.elf"
    need(elf, machines=["pic32cm-mc00-cnano"], have=qemu_machines)

    async def play(app, views):
        await views.until(lambda: "UART ready" in views.uart)
        await app.request({"type": "uart", "data": "Nano loopback 123\n"})
        await views.until(lambda: "loopback 123" in views.uart, 10)
        await app.session.sleep(0.2)
        return {"uart": views.uart,
                "groups": sorted(views.last("levels")["levels"])}

    seen = both(tmp_path, board_with("ev10n93a", elf), play)
    assert "Nano loopback 123" in seen["renode"]["uart"]
    assert seen["qemu"]["uart"] == seen["renode"]["uart"]
    assert seen["qemu"]["groups"] == seen["renode"]["groups"] == ["a"]


# -- (b) Clicks in sockets, (d) their circuits on a product board ------------

async def turn_the_knob(app, views):
    """The rotary/OLED example: the OLED's picture and the LED ring at
    rest, three detents clockwise, and after a push of the knob."""
    twin = app.twins[0]

    async def settle(key):
        last, same = None, 0
        for _ in range(150):
            await asyncio.sleep(0.1)
            now = app.session.click_state.get(key)
            same = same + 1 if now and now == last else 0
            last = now
            if same >= 6:
                break
        return last

    seen, t0 = {}, time.monotonic()
    await views.until(lambda: views.last("clickstate") is not None)
    seen["first_frame_s"] = round(time.monotonic() - t0, 2)
    for step in ("rest", "turned", "pushed"):
        if step == "turned":
            before = app.session.click_state.get("ext2.outputs")
            t = time.monotonic()
            await app.request({"type": "control", "slot": "ext2",
                               "id": "position", "value": 3})
            await views.until(lambda: app.session.click_state.get(
                "ext2.outputs") != before, 10)
            seen["knob_ms"] = round((time.monotonic() - t) * 1000)
        elif step == "pushed":
            await app.request({"type": "control", "slot": "ext2",
                               "id": "push", "value": 1})
            await asyncio.sleep(0.4)
            await app.request({"type": "control", "slot": "ext2",
                               "id": "push", "value": 0})
        await asyncio.sleep(0.6)
        seen[step] = (await settle("ext1.frame"),
                      app.session.click_state.get("ext2.outputs"))
    seen["uart"] = twin.uart_log
    seen["keys"] = sorted(app.session.click_state)
    seen["parts"] = len(app.bench.data["parts"])
    seen["warnings"] = list(app.wired_warnings)
    seen["wired"] = {k: w["plugged"] for k, w in app.wired.items()}
    seen["clicks"] = views.last("clicks")["clicks"]
    seen["bench"] = views.last("benchstate")
    return seen


def lit(frame):
    import base64
    raw = base64.b64decode(frame or "")
    return sum(1 for i in range(0, len(raw), 2) if raw[i] | raw[i + 1])


@pytest.mark.parametrize("tid", ["mc00-rotary-oled", "mc00-rotary-oled-board"])
def test_rotary_templates_run_on_renode_by_default(tid, tmp_path, monkeypatch):
    """A fresh workspace needs no engine override to run either design."""
    need(ROTARY)
    monkeypatch.delenv("PP_TWIN_ENGINE", raising=False)

    async def scenario():
        app = App(None, None, workspace=tmp_path / "fresh.json")
        views = Views()
        app.emit = views
        try:
            await app.apply_template(tid)
            twin = app.twins[0]
            assert app.engine_choice is None and twin.engine_choice is None
            assert twin.running_engine == "renode", twin.engine_reason
            seen = await turn_the_knob(app, views)
            assert lit(seen["rest"][0]) > 100
            assert seen["turned"][0] != seen["rest"][0]
            assert seen["turned"][1] != seen["rest"][1]
            assert seen["pushed"] == seen["rest"]
            assert "angle 36\r\n" in seen["uart"]
        finally:
            for twin in list(app.twins):
                await twin.stop()
            app._stop_analog()

    asyncio.run(scenario())


def same_pictures(q, r):
    assert q["keys"] == r["keys"] == ["ext1.frame", "ext2.outputs"]
    for step in ("rest", "turned", "pushed"):
        assert q[step][1] == r[step][1], f"LED ring, {step}"
        assert q[step][0] == r[step][0], f"OLED picture, {step}"
    assert lit(r["rest"][0]) > 100 and r["rest"][0] != r["turned"][0]
    assert bin(r["rest"][1]).count("1") == 1 and r["rest"][1] != r["turned"][1]
    assert r["pushed"] == r["rest"]
    # The same banner, the same angles at the ends (the engines' time per
    # instruction differs: one may redraw once across two detents, see
    # playbooks/renode-clicks.md)
    for seen in (q, r):
        assert "Rotary angle on an OLED C" in seen["uart"]
        assert "angle 0\r\n" in seen["uart"] and "angle 36\r\n" in seen["uart"]
        assert seen["uart"].rstrip().endswith("angle 0")
    assert q["uart"].split("angle")[0] == r["uart"].split("angle")[0]


@pytest.fixture(scope="module")
def rotary(qemu_path, qemu_machines, tmp_path_factory):
    need(ROTARY, machines=["pic32cm-mc00-cpro", "pic32cm1216mc00048-chip"],
         have=qemu_machines)
    folder = tmp_path_factory.mktemp("rotary")
    return {tid: both(folder / tid, template(tid), turn_the_knob)
            for tid in ("mc00-rotary-oled", "mc00-rotary-oled-board")}


@pytest.mark.qemu
def test_clicks_in_sockets_show_the_same(rotary):
    """mc00-rotary-oled: the OLED C's picture frame for frame, the Rotary
    R's LED ring, its knob and its push, on both engines."""
    q, r = (rotary["mc00-rotary-oled"][e] for e in BOTH)
    same_pictures(q, r)
    assert q["clicks"] == r["clicks"]
    assert q["clicks"]["ext2"]["values"] == {"position": 3.0}
    assert r["unsupported"] == ["the data visualizer (DGI)"]


@pytest.mark.qemu
def test_a_product_board_shows_the_same(rotary):
    """mc00-rotary-oled-board: the bare chip with each Click's circuit on
    its pads (80 parts on the bench, the models on the pads the nets
    reach, on both SERCOMs those pads belong to): the same pictures on
    both engines, and the same as the prototype's."""
    q, r = (rotary["mc00-rotary-oled-board"][e] for e in BOTH)
    same_pictures(q, r)
    for seen in (q, r):
        assert seen["parts"] == 80 and seen["warnings"] == []
        assert seen["wired"] == {"ext1": True, "ext2": True}
    assert r["unsupported"] == []
    proto = rotary["mc00-rotary-oled"]["renode"]
    for step in ("rest", "turned", "pushed"):
        assert r[step] == proto[step], step
    # The solved bench the page draws: the same parts lit, the same pads
    qb, rb = q["bench"], r["bench"]
    assert qb["solver"] == rb["solver"] == "dc"
    assert set(qb["parts"]) == set(rb["parts"]) and qb["parts"]
    assert set(qb["pads"]) == set(rb["pads"])
    assert qb["warnings"] == rb["warnings"]


# -- (c) loose parts on pads ------------------------------------------------

def part(kind, pid, **props):
    from tools.pp_web import bench
    return {**bench.new_part(kind, pid), **props}


async def press_a_bench_button(app, views):
    """blinky with a bench button from PA25 (SW0's pad) to GND and a bench
    LED from 3V3 through 330 ohm into PA24 (LED0's pad)."""
    s = app.session
    await views.until(lambda: "hold SW0" in views.uart)
    await app.request({"type": "bench", "bench": {
        "parts": [part("button", "sw1"), part("resistor", "r1"),
                  part("led", "d1")],
        "wires": [["pin:PA25", "sw1.a"], ["sw1.b", "rail:GND"],
                  ["rail:3V3", "r1.a"], ["r1.b", "d1.a"],
                  ["d1.k", "pin:PA24"]]}})
    await s.sleep(0.5)
    store_ = s.trace_store
    t0, mark = store_.now, len(views.msgs)
    await s.sleep(2.0)
    t1 = store_.now
    slow = [m["parts"]["d1"] for m in views.of("benchstate", mark)]
    up = await views.settled("a", 25, 1)
    await app.request({"type": "bench-prop", "id": "sw1", "prop": "pressed",
                       "value": True})
    await views.until(lambda: "SW0 pressed" in views.uart)
    down = await views.settled("a", 25, 0)
    t2 = store_.now
    await s.sleep(2.0)
    t3 = store_.now
    await app.request({"type": "bench-prop", "id": "sw1", "prop": "pressed",
                       "value": False})
    await s.sleep(0.5)
    again = await views.settled("a", 25, 1)
    state = views.last("benchstate")
    return {"uart": views.uart, "sw": (up, down, again),
            "slow": len(edges(app, "PA24", t0, t1)) / ((t1 - t0) / 1e9),
            "fast": len(edges(app, "PA24", t2, t3)) / ((t3 - t2) / 1e9),
            "bright": sorted({round(p["brightness"], 2) for p in slow}),
            "led": sorted(slow[-1]), "pads": sorted(state["pads"]),
            "solver": state["solver"], "warnings": state["warnings"],
            "applied": dict(app.twins[0].bench_applied)}


@pytest.mark.qemu
def test_a_bench_button_and_led_on_pads_agree(qemu_path, qemu_machines,
                                              tmp_path):
    elf = CPRO / "blinky.elf"
    need(elf, machines=["pic32cm-mc00-cpro"], have=qemu_machines)
    seen = both(tmp_path, board_with("ev15n46a", elf), press_a_bench_button)
    q, r = seen["qemu"], seen["renode"]
    assert q["uart"] == r["uart"] and "SW0 pressed" in r["uart"]
    # The solver read SW0's pull-up through the engine and put the
    # button's level on the pad: up, low while pressed, up again
    assert q["sw"] == r["sw"] == (1, 0, 1)
    assert q["applied"] == r["applied"] == {"a": f"{1 << 25:x} {1 << 25:x}"}
    for e in BOTH:
        assert 3.5 <= seen[e]["slow"] <= 4.5, (e, seen[e]["slow"])
        assert 14 <= seen[e]["fast"] <= 17.5, (e, seen[e]["fast"])
        # The bench LED follows LED0's pad: dark and at its full current
        assert seen[e]["bright"][0] == 0 and seen[e]["bright"][-1] > 0.15, e
    assert q["bright"][-1] == r["bright"][-1]
    assert (q["led"], q["pads"], q["solver"], q["warnings"]) == \
        (r["led"], r["pads"], r["solver"], r["warnings"])
    assert r["unsupported"] == ["the data visualizer (DGI)"]


async def turn_a_bench_pot(app, views):
    """pot.elf reads PB08 (ADC0 AIN2) every 50 ms and says the voltage
    when it moves; LED0 lights above 1.024 V. A bench potentiometer from
    3V3 to GND has its wiper on PB08; a bench LED is on LED0's pad."""
    s = app.session
    await views.until(lambda: "turn the POT" in views.uart)
    seen = {"said": [], "led": [], "volts": []}
    for position in (0.25, 0.75, 0.1):
        await app.request({"type": "bench", "bench": {
            "parts": [part("pot", "rv1", position=position),
                      part("resistor", "r1"), part("led", "d1")],
            "wires": [["rail:3V3", "rv1.a"], ["rv1.b", "rail:GND"],
                      ["rv1.w", "pin:PB08"], ["rail:3V3", "r1.a"],
                      ["r1.b", "d1.a"], ["d1.k", "pin:PA24"]]}})
        await s.sleep(0.6)
        state = views.last("benchstate")
        seen["said"].append(re.findall(r"pot (\d+) mV", views.uart)[-1:])
        seen["led"].append(round(state["parts"]["d1"]["brightness"], 2))
        seen["volts"].append(round(state["pads"]["b1/PB08"]["volts"], 3)
                             if isinstance(state["pads"].get("b1/PB08"), dict)
                             and "volts" in state["pads"]["b1/PB08"] else None)
    seen["uart"] = views.uart
    seen["ain"] = dict(app.twins[0].ain_applied)
    return seen


@pytest.mark.qemu
def test_a_bench_potentiometer_into_the_adc_agrees(qemu_path, qemu_machines,
                                                   tmp_path):
    elf = CPRO / "pot.elf"
    need(elf, machines=["pic32cm-mc00-cpro"], have=qemu_machines)
    seen = both(tmp_path, board_with("ev15n46a", elf), turn_a_bench_pot)
    q, r = seen["qemu"], seen["renode"]
    # The ADC read the wiper's voltage: the firmware says the same
    # millivolts on both, and they are the potentiometer's
    assert q["said"] == r["said"]
    said = [int(v[0]) for v in r["said"]]
    assert abs(said[0] - 2475) < 40 and abs(said[1] - 825) < 40 and \
        abs(said[2] - 2970) < 40, said
    assert q["ain"] == r["ain"] and r["ain"]["/machine/soc/adc0"][2] > 0
    # LED0's pad lights the bench LED above 1.024 V: lit, dark, lit
    assert q["led"] == r["led"]
    assert r["led"][0] > 0.15 and r["led"][1] == 0 and r["led"][2] > 0.15
    assert q["uart"] == r["uart"]


# -- (e) the timeline ---------------------------------------------------------

async def read_the_timeline(app, views):
    s = app.session
    await views.until(lambda: "hold SW0" in views.uart)
    await s.sleep(2.5)
    first = app.timeline_message({"span": 2_000_000_000, "suggest": True})
    # LED0's pad, SW0's pressed, a pad nothing is on, and the console
    rows = [{"id": "pad:PA24", "kind": "pad", "pad": "PA24", "label": "LED0"},
            {"id": "pad:PA25", "kind": "pad", "pad": "PA25", "label": "SW0"},
            {"id": "pad:PB09", "kind": "pad", "pad": "PB09", "label": "PB09"},
            {"id": "uart:sercom0", "kind": "uart", "src": "sercom0",
             "label": "VCOM"}]
    req = {"rows": rows, "span": 1_500_000_000}
    await app.request({"type": "button", "id": "sw0", "pressed": True})
    await s.sleep(0.5)
    await app.request({"type": "button", "id": "sw0", "pressed": False})
    await s.sleep(0.5)
    second = app.timeline_message(req)
    by = {r["id"]: r for r in second["rows"]}
    led = next(r for r in first["rows"] if r["id"] == "pad:PA24")["data"]
    return {
        "available": first["available"], "engine": first.get("engine"),
        "not_seen": first.get("unsupported", []),
        "suggested": [r["id"] for r in first["suggested"]
                      if r["kind"] == "pad"],
        "kinds": sorted({r["kind"] for r in first["suggested"]}),
        "led_gaps": sorted({round((b[0] - a[0]) / 1e6) for a, b in
                            zip(led["edges"], led["edges"][1:])}),
        "led_edges": len(led["edges"]),
        "sw0": [lv for _, lv in by["pad:PA25"]["data"]["edges"]],
        "sw0_level": by["pad:PA25"]["data"]["level"],
        "idle": by["pad:PB09"]["data"],
        "uart": by["uart:sercom0"]["data"],
        "timeline": app.twins[0].summary()["timeline"]}


@pytest.mark.qemu
def test_the_timelines_pads_agree(qemu_path, qemu_machines, tmp_path):
    """Pad rows are the same on both engines: LED0's edges 250 ms apart in
    the twin's time, SW0's press and release, a quiet pad's flat line.
    Renode's PORT records the pads and nothing else, and says so: no bus
    traffic, no exceptions."""
    elf = CPRO / "blinky.elf"
    need(elf, machines=["pic32cm-mc00-cpro"], have=qemu_machines)
    seen = both(tmp_path, board_with("ev15n46a", elf), read_the_timeline)
    q, r = seen["qemu"], seen["renode"]
    for e in BOTH:
        s = seen[e]
        assert s["available"] and s["timeline"] and s["engine"] == e
        assert s["suggested"][:2] == ["pad:PA24", "pad:PA25"], e
        assert s["led_gaps"] == [250] and 7 <= s["led_edges"] <= 8, e
        assert s["sw0"] == [0, 1] and s["sw0_level"] == 1, e
        assert s["idle"]["edges"] == [] and s["idle"]["level"] == 0, e
    # pp-qemu's recorder has the buses and the exceptions too
    assert q["not_seen"] == [] and "uart" in q["kinds"] and q["uart"]["items"]
    # Renode's has the pads; the rest it says it has not, and shows none
    assert r["not_seen"] == ["uart", "spi", "i2c", "irq"]
    assert r["kinds"] == ["pad"] and r["uart"] is None


# -- every Click's panel on Renode -------------------------------------------

# The Clicks with a demo image for the MC00 Curiosity Pro (firmware/hello,
# the Click on EXT1) whose own tests do not go through the server (the I2C
# Clicks' do: tests/renode/test_renode_clicks_i2c.py)
PANELS = {"thermo8": "thermo", "buttong": "clicks", "buzz": "buzz",
          "pot": "pot", "dcmotor": "dcmotor", "8x8g": "matrix",
          "thumbstick": "thumbstick", "adc": "adcclick", "dac": "dacclick",
          "lcdmini": "lcdmini", "gnss": "gnss", "rn4871": "rn4871",
          "lr2": "lr2"}


@pytest.mark.parametrize("click", sorted(PANELS))
def test_a_clicks_panel_is_whole_on_renode(click, tmp_path):
    """A Click's panel as the page has it, on Renode through the server:
    the twin runs on Renode with the Click (nothing sends it to pp-qemu),
    every property the catalog names for the panel is one the model has (a
    control, a button, a toggle, a line of text, a stick: none reported as
    not on Renode), a control's value reads back from the model, and what
    the panel shows reaches the page."""
    elf = CPRO / f"{PANELS[click]}.elf"
    need(elf)
    info = server.CLICKS[click]

    async def play(app, views):
        t = app.twins[0]
        await views.until(lambda: views.uart)
        want = {}
        for ctl in info["controls"]:
            steps = round((ctl["max"] - ctl["min"]) * 0.75 / ctl["step"])
            value = ctl["min"] + steps * ctl["step"]
            await app.request({"type": "control", "slot": "ext1",
                               "id": ctl["id"], "value": value})
            want[ctl["property"]] = round(value * ctl["scale"])
        for b in info.get("buttons", [])[:1] + info.get("toggles", []):
            await app.request({"type": "control", "slot": "ext1",
                               "id": b["id"], "value": 1})
        for i in info.get("inputs", []):
            await app.request({"type": "click-text", "slot": "ext1",
                               "id": i["id"], "text": "hi"})
        for k in info.get("sticks", []):
            await app.request({"type": "stick", "slot": "ext1", "id": k["id"],
                               "x": 0.5, "y": -0.25, "pressed": False})
        got = {p: await t.session.get_prop("/machine/ext1-click", p)
               for p in want}
        keys = {w[0] for w in t.click_watch()}

        def shown():
            return {k for m in views.of("clickstate") for k in m["state"]}
        await views.until(lambda: keys <= shown(), 10.0)
        return {"want": want, "got": got, "keys": keys, "shown": shown(),
                "uart": views.uart}

    seen = asyncio.run(on_engine(
        "renode", tmp_path, board_with("ev15n46a", elf, {"ext1": click}), play))
    assert seen["uart"], "the demo printed nothing"
    # the board's DGI, and nothing of the Click's
    assert seen["unsupported"] == ["the data visualizer (DGI)"]
    assert {p: (seen["got"][p] - v) % (1 << 32) for p, v in seen["want"].items()} \
        == dict.fromkeys(seen["want"], 0), (seen["want"], seen["got"])
    assert seen["keys"] <= seen["shown"], seen["keys"] - seen["shown"]

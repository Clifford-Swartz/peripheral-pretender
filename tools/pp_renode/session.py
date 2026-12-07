# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""A board's twin on Renode for the bench (docs/design/packs.md, step R2):
the interface and messages of tools/pp_web/session.Session for what runs
on Renode: the console both ways, the pads (LEDs with their duty cycles,
levels), the board's buttons and reset, the Click boards that have a model
(in a socket or wired to pads) with their controls and what they show
("clickstate"), the parts bench (the pads' drive, pulls and analog
outputs to the solver; its levels and voltages back onto the pads and the
ADC), and the timeline's pads (docs/design/renode-workspace.md).

What Renode does not have is said, never made up: features() says what a
board's platform can do before it starts (the server runs the twin on
pp-qemu when it needs more, saying why), and a session that meets
something it cannot do while running (a property a model lacks) sends
{"type": "unsupported", "what": [...]} and leaves the value out. Not here:
record and replay, injected faults, DGI, bus traffic and
exceptions on the timeline, the analog co-simulation.
Supported Cortex-M platforms expose an owned loopback GDB endpoint for the
shared PP debugger (docs/design/renode-debugger.md).

Renode runs headless with its monitor on a local port and the console
SERCOM on a socket terminal; each frame the PORT model's State() gives
every group's driven pads (by the PORT or a peripheral), levels and pulls,
and its Stats() each pad's time driven high and low, as pp-qemu's
"pX-stats" (PP_Port; the PIC16 port has its own). A long value (a panel's
picture, a burst of edges) comes through a file (PP_Port.Save): the
monitor's terminal is slow (24 KiB in 150 ms, 3 ms by file).

Pacing: Renode charges each instruction at the CPU's PerformanceInMips,
however fast the host runs it, so a firmware polling a register runs
slower than real time (blinky at 100 MIPS: 0.13 of it). Every second the
session compares virtual and host time and sets PerformanceInMips a little
under what the host keeps up with, so Renode's own sync to the host holds
virtual time at real time, never above the chip's own rate (48 MIPS for a
48 MHz Cortex-M0+), as QEMU's -icount shift=auto does. Measured on the MC00
blinky: LED0 at 1.99 Hz for 2, 7.8 Hz for 8 with SW0 held.
"""

from __future__ import annotations

import asyncio
import codecs
import contextlib
import functools
import json
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable

from tools import store

from .assembly import prelude
from .platform import (CLICK_MODELS, CPU_TYPES, DEFAULT_CPU_HZ,
                       console_sercom, generate, has_cpu, has_recorder,
                       tlib_core)
from .run import _monitor_path, find_renode, own_config

POLL_S = 1 / 20
PACE_S = 1.0
STOP_S = 3.0
IAC = re.compile(rb"\xff\xfa.*?\xff\xf0|\xff[\xfb-\xfe].|\xff[\xf0-\xfa]", re.S)
TIME = re.compile(r"Elapsed (Virtual|Host) Time: (\d+):(\d+):([\d.]+)")
HEX3 = re.compile(r"([0-9A-F]{8}) ([0-9A-F]{8}) ([0-9A-F]{8})")
# What the monitor says when a command fails (pp_accept, tools group)
MONITOR_ERROR = "There was an error executing command"
PORT_PATH = "/machine/soc/port"         # pp-qemu's PORT, as the server says
PAD_GROUP = re.compile(r"p([a-z])-(bench|short)")
EDGE = re.compile(r"^\s*(\d+) (\d+) ([01])\s*$", re.M)
EDGE_LIMIT = 20000              # edges the PORT keeps between two frames
# sleep(): N virtual seconds may take this many times N of the host's
SLEEP_LIMIT = 20


class SetupError(RuntimeError):
    """A command before start failed: the board cannot do what was asked."""


class Unsupported(RuntimeError):
    """What was asked for is not on Renode (yet): the reason, for the page."""


def member(prop: str) -> str:
    """A model's C# member for pp-qemu's property: "frame-gen", "FrameGen"."""
    return "".join(w[:1].upper() + w[1:] for w in prop.split("-"))


def monitor_text(value) -> str:
    """@value as the monitor takes a property's value on its one line: a
    boolean as true or false, a number as it is (35500), text quoted
    ("0=1200"), with the backslash, the quote, CR and LF escaped. The
    monitor undoes the quote's escape; a model that takes free text undoes
    the rest (PP_PadDevice.Unescape). Every value a session sets goes
    through here (set_prop(), and set_click() through it)."""
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, str):
        return '"' + value.replace("\\", "\\\\").replace(
            '"', '\\"').replace("\r", "\\r").replace("\n", "\\n") + '"'
    return str(value)


def monitor_value(text: str, exact: bool = False):
    """What the monitor printed for a property, as QMP gives pp-qemu's:
    "0x00000100" is 256, "True" is True, anything else the string. @exact:
    the value as PP_Port.Save wrote it, a string to the character (a
    module's text keeps its CR LF, which the monitor's terminal drops)."""
    t = text if exact else text.strip()
    if t in ("True", "False"):
        return t == "True"
    if re.fullmatch(r"-?0x[0-9A-Fa-f]+", t):
        return int(t, 16)
    if re.fullmatch(r"-?\d+", t):
        return int(t)
    return t if exact else t.strip('"')


def _free_port() -> int:
    from tools.pp.ports import free_port as pick
    return pick()


async def _connect(port: int, proc, what: str, timeout: float = 60.0):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        try:
            return await asyncio.open_connection("127.0.0.1", port)
        except OSError:
            if loop.time() > deadline or proc.returncode is not None:
                raise RuntimeError(f"Renode did not open its {what}")
            await asyncio.sleep(0.2)


class Monitor:
    """Renode's monitor over TCP: one command at a time, its output back."""

    def __init__(self, reader, writer, prompt: str, timeout: float = 30.0):
        self.reader, self.writer = reader, writer
        self.prompt = f"({prompt}) "
        self.lock = asyncio.Lock()
        self.timeout = timeout
        self.failed = False

    async def wait_prompt(self) -> str:
        buf = bytearray()
        end = self.prompt.encode()
        while True:
            chunk = await self.reader.read(65536)
            if not chunk:
                raise ConnectionError("Renode's monitor closed")
            buf += chunk
            # A panel's picture comes in many small pieces: the whole of it
            # is looked at only once its end could be the prompt
            if not (buf.endswith(end) or 0xFF in buf[-8:]):
                continue
            text = IAC.sub(b"", bytes(buf)).decode(errors="replace") \
                .replace("\r", "")
            if text.endswith(self.prompt):
                return text[:-len(self.prompt)]

    async def execute(self, command: str, *, timeout: float | None = None) -> str:
        async with self.lock:
            if self.failed:
                raise ConnectionError("Renode's monitor lost synchronization; restart the session")
            async def exchange():
                self.writer.write(command.encode() + b"\n")
                await self.writer.drain()
                return await self.wait_prompt()
            try:
                text = await asyncio.wait_for(exchange(), self.timeout if timeout is None else timeout)
            except (asyncio.TimeoutError, asyncio.CancelledError, ConnectionError) as error:
                # A late prompt must never be treated as the next command's
                # answer. Cancellation is also a partial protocol exchange.
                self.failed = True
                self.writer.close()
                if isinstance(error, asyncio.TimeoutError):
                    raise ConnectionError("Renode's monitor timed out; restart the session") from error
                raise
        # The echoed command, then its output
        lines = text.split("\n")
        return "\n".join(lines[1:]).strip()


@dataclass
class RenodeSession:
    """@board (a board.json) running @elf on Renode; @emit(dict) gets the
    same state updates a QEMU Session sends."""

    board: dict
    elf: Path
    emit: Callable[[dict], None]
    groups: tuple[str, ...] = ("a", "b")
    # slot -> Click id (in that socket), or {"id", "pads": {mikroBUS pin:
    # pad}, "bus": its SERCOMs} for a Click's circuit wired to pads
    clicks: dict[str, str | dict] = field(default_factory=dict)
    cpu_hz: int = DEFAULT_CPU_HZ
    engine: str = "renode"
    # What the server looks for on a QEMU session and Renode has not
    qmp: None = None
    dgi_port: None = None
    deterministic: bool = False
    running: bool = False
    # renode/web: the workspace's session, as tools/pp_web/session.Session
    # has it. Properties the page shows: (key, pp-qemu's QOM path, property
    # [, generation property]); the path is resolved here (_resolve)
    watch: list[tuple[str, ...]] = field(default_factory=list)
    # Called each frame with {"pins", "pulls", "analog"} while the parts
    # bench has anything on this board's pads
    bench: Callable[[dict], Awaitable[None]] | None = None
    bench_active: bool = False
    bench_groups: tuple[str, ...] = ()
    bench_analog: tuple[tuple[str, str, str], ...] = ()
    # Each pad's time driven high and low between frames (a dimmed LED at
    # its brightness), where the PORT keeps them; else its level at the frame
    duty: bool = False
    # The timeline: the PORT records every pad's edges in virtual time
    # into a trace store (tools/pp/trace.py), where it can (features())
    trace: bool = False
    trace_store: object | None = None
    # Loaded and not started until release(): the Clicks' controls are in
    # place before the firmware's first instruction
    hold: bool = False
    # Seconds a frame (the reading of the pads included); frames read
    frame_s: float = POLL_S
    frames: int = 0
    unsupported: list[str] = field(default_factory=list)
    virtual_ns: int = 0
    click_state: dict = field(default_factory=dict)
    _gens: dict = field(default_factory=dict)
    _pp_port: bool = False
    _bench_ok: bool = False
    _started: bool = False
    _wake: asyncio.Event = field(default_factory=asyncio.Event)
    _n: int = 0
    pins: dict[str, list[list[float]]] = field(default_factory=dict)
    levels: dict[str, int] = field(default_factory=dict)
    mips: float = 0.0
    proc: asyncio.subprocess.Process | None = None
    monitor: Monitor | None = None
    uart_writer: asyncio.StreamWriter | None = None
    tasks: list[asyncio.Task] = field(default_factory=list)
    _tmp: tempfile.TemporaryDirectory | None = None
    _port: str = ""
    _stats: dict | None = None
    _click_paths: dict[str, str] = field(default_factory=dict)
    # pp_accept (tools group): Renode's log to this file; monitor commands
    # after the platform loads and before the CPU starts, each of which
    # must succeed (start() raises SetupError with Renode's words if not)
    log_file: Path | None = None
    before_start: tuple[str, ...] = ()
    # False: the CPU stays at the chip's rate and virtual time goes as fast
    # as the host can carry it (acceptance waits in virtual time)
    pace: bool = True
    revision: int | None = None
    debug_endpoint: str | None = None

    async def virtual_s(self) -> float | None:
        """Renode's virtual time in seconds (pp_accept, tools group)."""
        t = await self._times()
        return t[0] if t else None

    async def start(self) -> None:
        renode = find_renode()
        self._tmp = tempfile.TemporaryDirectory(prefix="pp-renode-")
        out = Path(self._tmp.name)
        plat = generate(self.board["id"], out, self.cpu_hz, clicks=self.clicks,
                        elf=self.elf, revision=self.revision)
        self._click_paths = plat.clicks
        if not plat.console or not plat.port:
            raise RuntimeError(f"{self.board['id']}: no console or PORT on "
                               "Renode")
        self._port = plat.port
        # renode/web: what this platform's PORT can do for the workspace
        self._pp_port = any(m.name == "PP_Port.cs" for m in plat.models)
        for slot, plugged in self.clicks.items():
            cid = plugged["id"] if isinstance(plugged, dict) else plugged
            why = click_gap(cid) or (
                None if slot in plat.clicks or not CLICK_MODELS[cid]["model"]
                else f"the {cid} Click cannot be attached to "
                     f"{self.board['id']} on Renode ({slot})")
            if why:
                raise Unsupported(why)
        self._bench_ok = features(self.board)["bench"]
        if (self.bench_active or self.bench_groups) and not self._bench_ok:
            raise Unsupported(PORT_GAP.format(what="The parts bench"))
        if self.trace and self._pp_port:
            from tools.pp import trace as tr
            self.trace_store = tr.Store()
            self.trace_store.parser.names[tr.SRC_PORT] = "PORT"
        # renode/pic16: its recorder's statistics, always; PP_Port's on request
        self._stats = {} if plat.recorder or (self.duty and self._pp_port) \
            else None
        self.mips = self.cpu_hz / 1e6
        mport, uport = _free_port(), _free_port()
        resc = out / "bench.resc"
        models, _ = prelude(plat.models, out)
        resc.write_text("\n".join(
            models +
            ([f"logFile @{_monitor_path(self.log_file)} true"]
             if self.log_file else []) + [
                f'mach create "{self.board["id"]}"',
                f"machine LoadPlatformDescription @{_monitor_path(plat.repl)}",
                *plat.setup,
                *plat.load(self.elf),
                *([] if plat.own_rate else
                  [f"cpu PerformanceInMips {int(self.mips)}"]),
                f'emulation CreateServerSocketTerminal {uport} "vcom" false',
                f"connector Connect sysbus.{plat.console} vcom",
                *([] if self.before_start or self.hold else ["start"]), ""]),
            encoding="utf-8")
        self.proc = await asyncio.create_subprocess_exec(
            str(renode), "--disable-gui", "--plain", "--port", str(mport),
            *own_config(out), _monitor_path(resc),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        reader, writer = await _connect(mport, self.proc, "monitor")
        self.monitor = Monitor(reader, writer, self.board["id"])
        # The script has run once its machine's prompt shows
        await asyncio.wait_for(self.monitor.wait_prompt(), 60)
        if plat.own_rate:
            # renode/pic16: the device's rate is the chip's, and the top
            said = await self.monitor.execute("cpu PerformanceInMips")
            m = re.search(r"0x[0-9A-Fa-f]+|\d+", said)     # "0x00000008"
            if m:
                self.mips = float(int(m.group(0), 0))
                self.cpu_hz = int(self.mips * 1e6)
        for command in self.before_start:
            said = await self.monitor.execute(command)
            if MONITOR_ERROR in said:
                raise SetupError(f"{command}: {said.strip()[-300:]}")
        ureader, self.uart_writer = await _connect(uport, self.proc, "console")
        if self.trace_store is not None:
            await self._record_pads()
        # Asked for and not on this board's port model: said, not made up
        if self.trace and self.trace_store is None:
            self.report("the timeline (this board's port model records no "
                        "edges for it)")
        if self.duty and self._stats is None:
            self.report("LED brightness (this board's port model gives each "
                        "pad's level at the frame, not its duty cycle)")
        self.tasks = [asyncio.create_task(self._uart(ureader)),
                      asyncio.create_task(self._poll()),
                      asyncio.create_task(self._watch())]
        if not self.hold:
            await self.release()

    async def start_gdb(self, port: int) -> str:
        """Attach a halted GDB provider; all board controls are already set.
        The first GDB connection starts time with the CPU halted; release()
        only marks this held session ready. GDB continue starts instructions.
        """
        from .gdb import listener_script
        if not self.monitor or not self.hold or self._started or self.debug_endpoint:
            raise SetupError('GDB must attach once before releasing a held session')
        receipt = Path(self._tmp.name) / 'gdb-endpoint.txt'
        script = Path(self._tmp.name) / 'local-gdb.py'
        script.write_text(listener_script(port, receipt), encoding='utf8')
        said = await self.monitor.execute('include @' + _monitor_path(script))
        if MONITOR_ERROR in said or not receipt.is_file():
            raise SetupError('Renode local GDB setup failed: ' + said[-1500:])
        endpoint = receipt.read_text(encoding='utf8')
        if endpoint != f'127.0.0.1:{port}':
            raise SetupError('Renode did not attest the requested loopback endpoint')
        self.debug_endpoint = endpoint
        return endpoint

    async def release(self) -> None:
        """Run a held session (hold): its settings are in place. Once."""
        if self._started:
            return
        self._started = True
        if (self.before_start or self.hold) and not self.debug_endpoint:
            await self.monitor.execute("start")
        self.running = True
        if self.pace and not self.debug_endpoint:
            self.tasks.append(asyncio.create_task(self._pace()))
        self.emit({"type": "status", "state": "running",
                   "elf": self.elf.name, "engine": "renode"})

    async def _uart(self, reader: asyncio.StreamReader) -> None:
        # UTF-8, terminal control sequences dropped (as on pp-qemu)
        from tools.pp_web.session import plain_text
        dec = codecs.getincrementaldecoder("utf-8")(errors="replace")
        pending = ""
        while data := await reader.read(4096):
            text, pending = plain_text(pending, dec.decode(data))
            if text:
                self.emit({"type": "uart", "data": text})

    # -- renode/web: what Renode cannot do, said ---------------------------

    def report(self, what: str) -> None:
        """Tell the page, once, of something this session cannot do."""
        if what not in self.unsupported:
            self.unsupported.append(what)
            self.emit({"type": "unsupported", "engine": "renode",
                       "what": list(self.unsupported)})

    def _resolve(self, path: str) -> str | None:
        """The monitor's name for pp-qemu's QOM @path: the PORT, a
        peripheral of the chip, a Click by its slot; None for what has no
        model here (a board's own parts)."""
        if path == PORT_PATH:
            return f"sysbus.{self._port}"
        if path.startswith("/machine/soc/"):
            return "sysbus." + path[len("/machine/soc/"):]
        m = re.fullmatch(r"/machine/(.+)-click", path)
        if m:
            return self._click_paths.get(m.group(1))
        return None

    async def get_prop(self, path: str, prop: str, exact: bool = False):
        """pp-qemu's property @prop of QOM @path, from the model that
        stands for it: its value as QMP would give it. @exact: through a
        file (PP_Port.Save), for a long value (a panel's picture) or text
        that must come to the character. Unsupported if there is none."""
        where = self._resolve(path)
        if not where:
            raise Unsupported(f"{path} has no model on Renode")
        if exact and self._pp_port:
            self._n += 1
            file = Path(self._tmp.name) / f"value{self._n % 4}.txt"
            said = await self.monitor.execute(
                f'sysbus.{self._port} Save "{where}" "{member(prop)}" '
                f'"{_monitor_path(file)}"')
            if not said.strip():
                raw = await asyncio.to_thread(file.read_bytes)
                return monitor_value(raw.decode("utf-8", "replace"), True)
        said = await self.monitor.execute(f"{where} {member(prop)}")
        if MONITOR_ERROR in said:
            raise Unsupported(f"{where} has no {member(prop)} on Renode "
                              f"({prop})")
        return monitor_value(said)

    async def _watched(self) -> None:
        """What the Clicks show ("clickstate"), each sent on change; a
        picture is fetched only when its generation moved."""
        state = {}
        for entry in list(self.watch):
            key, path, prop, *gen = entry
            try:
                if gen:
                    g = await self.get_prop(path, gen[0])
                    if key in self.click_state and self._gens.get(key) == g:
                        state[key] = self.click_state[key]
                        continue
                    self._gens[key] = g
                state[key] = await self.get_prop(path, prop, exact=True)
            except Unsupported as e:
                self.watch.remove(entry)
                self.report(f"{key}: {e}")
        if state != self.click_state:
            self.click_state = state
            self.emit({"type": "clickstate", "state": state})

    async def _bench_frame(self) -> None:
        """The pads' drive, pulls and analog outputs to the bench's solver."""
        pulls, analog = {}, {}
        for g in self.bench_groups:
            said = (await self.monitor.execute(
                f"sysbus.{self._port} Pull {ord(g) - ord('a')}")).split()
            if len(said) == 2:
                pulls[g] = (int(said[0], 16), int(said[1], 16))
        for pad, path, prop in self.bench_analog:
            try:
                analog[pad] = int(await self.get_prop(path, prop))
            except (Unsupported, ValueError) as e:
                self.report(f"{pad} as an analog output: {e}")
        await self.bench({"pins": self.pins, "pulls": pulls,
                          "analog": analog})

    async def _record_pads(self) -> None:
        """Before the first instruction: the PORT records every pad's
        edges from now on, and the store starts with each pad's level (as
        pp-qemu's recorder says them in its HELLO)."""
        from tools.pp import trace as tr
        port = f"sysbus.{self._port}"
        await self.monitor.execute(f"{port} EdgeLimit {EDGE_LIMIT}")
        said = await self.monitor.execute(f"{port} ProbeAll")
        if MONITOR_ERROR in said:
            self.trace_store = None
            self.report("the timeline: this PORT model records no edges")
            return
        _, levels = self._state(await self.monitor.execute(f"{port} State"))
        for g, pads in sorted(levels.items()):
            for n in range(32):
                self.trace_store.add(0, tr.PAD, tr.SRC_PORT,
                                     (ord(g) - ord("a")) * 32 + n,
                                     pads >> n & 1)

    async def _edges(self) -> None:
        """The probed pads' edges since the last frame, into the store."""
        from tools.pp import trace as tr
        store = self.trace_store
        try:
            text = await self.get_prop(PORT_PATH, "edges", exact=True)
        except Unsupported:
            return
        if self._stats is None:         # no statistics to say the time
            now = await self._times()
            if now:
                self.virtual_ns = max(self.virtual_ns, round(now[0] * 1e9))
        for m in EDGE.finditer(str(text)):
            store.add(int(m.group(1)), tr.PAD, tr.SRC_PORT, int(m.group(2)),
                      int(m.group(3)))
        store.parser.now = max(store.parser.now, self.virtual_ns)
        if self._n % 40 == 0:           # what the PORT dropped, now and then
            with contextlib.suppress(Unsupported, TypeError, ValueError):
                store.parser.lost = int(await self.get_prop(PORT_PATH,
                                                            "lost-edges"))

    async def sleep(self, seconds: float) -> None:
        """Wait @seconds of the twin's virtual time (the host's while it is
        not known), as tools/pp_web/session.Session.sleep()."""
        loop = asyncio.get_running_loop()
        start = await self._times()
        limit = loop.time() + seconds * SLEEP_LIMIT + 1
        if not start:
            await asyncio.sleep(seconds)
            return
        while loop.time() < limit and self.proc.returncode is None:
            now = await self._times()
            if not now or now[0] - start[0] >= seconds:
                break
            await asyncio.sleep(0.01)
    # -- end renode/web ----------------------------------------------------

    def _state(self, text: str) -> tuple[dict, dict]:
        pins, levels = {}, {}
        for i, m in enumerate(HEX3.finditer(text)):
            g = chr(ord("a") + i)
            # PP_Port.State(): driven pads, every pad's level, pulls
            d, pads, _ = (int(x, 16) for x in m.groups())
            levels[g] = pads
            pins[g] = [[1.0 if d >> n & 1 and pads >> n & 1 else 0.0,
                        1.0 if d >> n & 1 and not pads >> n & 1 else 0.0]
                       for n in range(32)]
        return pins, levels

    async def _duty(self, pins: dict) -> dict:
        """renode/pic16: each pad's [driven-high, driven-low] fractions
        since the last poll, from the port's statistics (pp-qemu's
        pX-stats, as tools/pp_web/session.py reads them)"""
        out = {}
        for i, g in enumerate(sorted(pins)):
            stats = [int(v) for v in (await self.monitor.execute(
                f"sysbus.{self._port} Stats {i}")).split() if v.isdigit()]
            prev = self._stats.get(g)
            self._stats[g] = stats
            if stats:
                self.virtual_ns = max(self.virtual_ns, stats[0])
            if not prev or not stats or stats[0] <= prev[0]:
                out[g] = pins[g]
                continue
            dt = stats[0] - prev[0]
            out[g] = [[round((stats[1 + 2 * n] - prev[1 + 2 * n]) / dt, 2),
                       round((stats[2 + 2 * n] - prev[2 + 2 * n]) / dt, 2)]
                      for n in range((len(stats) - 1) // 2)] + pins[g][(len(stats) - 1) // 2:]
        return out

    async def _poll(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            began = loop.time()
            self._wake.clear()
            pins, levels = self._state(
                await self.monitor.execute(f"sysbus.{self._port} State"))
            if pins and self._stats is not None:
                pins = await self._duty(pins)
            if pins and pins != self.pins:
                self.pins = pins
                self.emit({"type": "pins", "pins": pins})
            if levels and levels != self.levels:
                self.levels = levels
                self.emit({"type": "levels", "levels": levels})
            # renode/web: the bench, what the Clicks show, the timeline
            self._n += 1
            self.frames += 1
            if self.bench and self.bench_active and self._bench_ok:
                await self._bench_frame()
            if self.watch:
                await self._watched()
            if self.trace_store is not None:
                await self._edges()
            # A frame every frame_s, the reading included; sooner after an
            # input (a button, a knob), so the page shows its effect at once
            rest = max(0.005, self.frame_s - (loop.time() - began))
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._wake.wait(), rest)

    async def _times(self) -> tuple[float, float] | None:
        found = dict((k, int(h) * 3600 + int(m) * 60 + float(s))
                     for k, h, m, s in TIME.findall(
                         await self.monitor.execute(
                             "emulation GetTimeSourceInfo")))
        return (found["Virtual"], found["Host"]) \
            if {"Virtual", "Host"} <= set(found) else None

    async def _pace(self) -> None:
        """Keep virtual time with the host, at most at the chip's rate."""
        top = self.cpu_hz / 1e6
        last = await self._times()
        while True:
            await asyncio.sleep(PACE_S)
            now = await self._times()
            if not (last and now) or now[1] <= last[1]:
                last = now
                continue
            ratio = (now[0] - last[0]) / (now[1] - last[1])
            last = now
            # A little under what the host keeps up with, so Renode's own
            # sync to the host holds virtual time at real time; then up
            # again in steps, in case the firmware got lighter
            # Renode takes whole MIPS: the target is kept exact, so small
            # steps up add up
            want, now_mips = self.mips, int(self.mips)
            if ratio < 0.97:
                want = max(1.0, now_mips * max(ratio, 0.25) * 0.95)
            elif ratio > 0.99 and self.mips < top:
                want = min(top, self.mips * 1.1)
            self.mips = want
            if int(want) != now_mips:
                await self.monitor.execute(
                    f"cpu PerformanceInMips {int(want)}")

    async def _watch(self) -> None:
        err = await self.proc.stderr.read()
        code = await self.proc.wait()
        self.running = False
        self.emit({"type": "status", "state": "stopped", "code": code,
                   "stderr": err.decode(errors="replace")[-2000:]})

    def _button_pin(self, action: str) -> int | None:
        for b in self.board.get("buttons", []):
            if b.get("action") == action and b.get("pin"):
                pin = b["pin"]
                return (ord(pin[1].upper()) - ord("A")) * 32 + int(pin[2:])
        return None

    async def press(self, button: str, pressed: bool,
                    prop: str | None = None) -> None:
        """A board button: "reset", or one with a pin (to ground while
        pressed, let go after, as the board's buttons are)."""
        if button == "reset":
            if pressed:
                await self.monitor.execute("machine Reset")
            return
        pin = self._button_pin(button)
        if pin is not None:
            # [bz] a board pull-up holds a released switch at 1 (sw0-pullup)
            release = 1 if any(b.get("action") == button and b.get("pullup")
                               for b in self.board.get("buttons", [])) else -1
            await self.monitor.execute(
                f"sysbus.{self._port} Drive {pin} {0 if pressed else release}")
            self._wake.set()

    async def set_click(self, slot: str, prop: str, value) -> None:
        """Set property @prop ("temperature") of the Click in @slot: its
        model's C# property, "Temperature". A Click or a property with no
        model is reported, not made up."""
        if not self.monitor:
            return
        if slot not in self._click_paths:
            self.report(f"{slot}.{prop}: no model of that Click on Renode")
            return
        await self.set_prop(f"/machine/{slot}-click", prop, value)
        self._wake.set()

    async def set_prop(self, path: str, prop: str, value) -> None:
        """Set pp-qemu's property @prop of QOM @path on the model that
        stands for it here: the PORT's "pX-bench" (the parts bench's levels
        on pads), a peripheral's or a Click's property by its C# name
        ("ain" is Ain). What has no model is reported (report())."""
        where = self._resolve(path)
        if not where or not self.monitor:
            self.report(f"{path} {prop}: no model on Renode")
            return
        m = PAD_GROUP.fullmatch(prop) if path == PORT_PATH else None
        if m and m.group(2) == "bench" and self._bench_ok:
            mask, level = (int(x, 16) for x in str(value).split())
            command = (f"{where} Bench {ord(m.group(1)) - ord('a')} "
                       f"0x{mask:X} 0x{level:X}")
        elif m:
            # A short (an injected fault), or a PORT without the bench
            if str(value).split() != ["0", "0"]:
                self.report(f"{prop} on this board's PORT: not on Renode")
            return
        else:
            command = f"{where} {member(prop)} {monitor_text(value)}"
        said = await self.monitor.execute(command)
        if MONITOR_ERROR in said:
            self.report(f"{where} has no {member(prop)} on Renode ({prop})")

    async def go(self) -> None:
        """Nothing to start: Renode sessions are not deterministic."""

    async def uart_send(self, text: str) -> None:
        if self.uart_writer:
            self.uart_writer.write(text.encode("latin-1", errors="replace"))
            await self.uart_writer.drain()

    async def stop(self) -> None:
        tasks = [task for task in self.tasks if task is not asyncio.current_task()]
        for t in tasks:
            t.cancel()
        if self.monitor:
            with contextlib.suppress(Exception):
                self.monitor.writer.write(b"quit\n")
                await asyncio.wait_for(self.monitor.writer.drain(), STOP_S)
        if self.proc and self.proc.returncode is None:
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.proc.wait(), STOP_S)
        if self.proc and self.proc.returncode is None:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/T", "/F", "/PID",
                                str(self.proc.pid)], capture_output=True)
            else:
                with contextlib.suppress(ProcessLookupError):
                    self.proc.kill()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.proc.wait(), STOP_S)
        self.running = False
        await asyncio.gather(*tasks, return_exceptions=True)
        self.tasks = []
        for writer in [self.uart_writer, self.monitor.writer if self.monitor else None]:
            if writer:
                writer.close()
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(writer.wait_closed(), 1)
        if self._tmp:
            with contextlib.suppress(OSError):
                self._tmp.cleanup()
            self._tmp = None


@functools.lru_cache(maxsize=None)
def _architecture(device: str) -> str | None:
    if not device:
        return None
    dev = store.path(f"devices/{device}.json")
    if dev.is_file():
        doc = json.loads(dev.read_text(encoding="utf-8"))
    else:
        from . import atdf_cache
        try:
            doc = atdf_cache.load_or_compile_device(device)
        except Exception:
            return None
    # the 8-bit PICs' descriptors name the device and the architecture apart
    return doc["device"]["architecture"] if isinstance(doc.get("device"), dict) else doc.get("architecture")


# -- renode/web: what a board's platform can do for the web workspace ------

PORT_GAP = ("{what} on Renode needs the PIC32CM/SAM PORT model (PP_Port); "
            "this board's chip has another port")


def click_gap(cid: str) -> str | None:
    """Why the Click @cid cannot run on Renode (None: it has a model)."""
    return None if cid in CLICK_MODELS else \
        f"the {cid} Click has no Renode model yet"


@functools.lru_cache(maxsize=None)
def _pp_port(device: str) -> bool:
    """Whether @device's pads on Renode are PP_Port's (the generic Cortex-M
    platform of platform.generate(): not a classic SAM's PIO, an AVR's, a
    PIC's)."""
    if not device:
        return False
    path = store.path(f"devices/{device}.json")
    if path.is_file():
        dev = json.loads(path.read_text(encoding="utf-8"))
    else:
        from . import atdf_cache
        try:
            dev = atdf_cache.load_or_compile_device(device)
        except Exception:
            return False
    if not isinstance(dev.get("device"), dict):
        return False                    # an 8-bit PIC's descriptor
    from . import avr, dspic33a, mips, pic16, pic18, pic24, sam
    if (pic18.is_pic18(dev) or avr.is_avr8x(dev) or pic16.is_pic16(dev) or
            pic24.is_pic24(dev) or mips.is_mips(dev) or dspic33a.is_dspic33a(dev)):
        return False
    return dev["device"].get("architecture") in CPU_TYPES and \
        not sam.is_classic_sam(dev)


def features(board: dict) -> dict:
    """What the web workspace gets from @board on Renode, before a session
    starts: "bench" (the parts bench: its levels on pads, the pulls, the
    ADC's inputs), "clicks" (Click boards in sockets and wired to pads),
    "duty" (each pad's time driven high and low: a dimmed LED), and
    "timeline" (the pads' edges in virtual time; no buses, no exceptions).
    Cortex-M platforms also provide "debug" (GDB on loopback only).
    Nowhere: "record" (record and replay), "faults", "dgi", "cosim"
    (a circuit in ngspice)."""
    device = board.get("device", "")
    pp = _pp_port(device)
    # The PIC32 MIPS parts' GPIO blocks drive a PP_Port too: its statistics
    # and edges, not its pulls (theirs are CNPU and CNPD: no bench)
    pads = pp or tlib_core(device) == "mips"
    return {"bench": pp, "clicks": pp,
            "duty": pads or has_recorder(device),
            "timeline": pads, "timeline_rows": ["pad"] if pads else [],
            "record": False, "faults": False,
            "debug": (_architecture(device) or '').startswith('CORTEX-M'), "dgi": False,
            "cosim": False}


def available(board: dict) -> bool:
    """Whether @board can run on Renode here: a CPU Renode has, a console
    SERCOM (or Renode-only board definition), and Renode installed."""
    from tools.pp import kits
    try:
        find_renode()
    except Exception:
        return False
    dev = board.get("device", "")
    if not (has_cpu(_architecture(dev), dev) and store.board(board["id"]) is not None):
        return False
    return True if kits.renode_only(board) else bool(console_sercom(board))


async def _monitor(board_id: str, commands: list[str],
                   clicks: dict | None = None) -> list[str]:
    renode = find_renode()
    with tempfile.TemporaryDirectory(prefix="pp-renode-",
                                     ignore_cleanup_errors=True) as tmp:
        out = Path(tmp)
        plat = generate(board_id, out, clicks=clicks)
        mport = _free_port()
        resc = out / "monitor.resc"
        models, _ = prelude(plat.models, out)
        resc.write_text("\n".join(
            models + [
                f'mach create "{board_id}"',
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
            outputs = [await mon.execute(c) for c in commands]
            writer.write(b"quit\n")
            await writer.drain()
            # the outputs are in: a Renode slow to quit (a loaded host) is
            # killed below, not a failure
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(proc.wait(), STOP_S)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
    return outputs


def monitor(board_id: str, commands: list[str],
            clicks: dict | None = None) -> list[str]:
    """Each of @commands' output on @board_id's platform, loaded and not
    started: register-level checks ("sysbus WriteByte 0x... 1"). @clicks:
    the Clicks on it, as generate() takes them. In the shared Renode while
    one is active (host.shared())."""
    from .host import current
    if current() is not None:
        return _monitor_shared(current(), board_id, commands, clicks)
    return asyncio.run(_monitor(board_id, commands, clicks))


def _monitor_shared(host, board_id: str, commands: list[str],
                    clicks: dict | None = None) -> list[str]:
    from .host import HostDead
    with tempfile.TemporaryDirectory(prefix="pp-renode-",
                                     ignore_cleanup_errors=True) as tmp:
        out = Path(tmp)
        plat = generate(board_id, out, clicks=clicks)
        host.begin(out / "renode.log")
        try:
            for command in [f'mach create "{board_id}"',
                            "machine LoadPlatformDescription "
                            f"@{_monitor_path(plat.repl)}", *plat.setup]:
                host.execute(command)
            return [host.execute(c) for c in commands]
        except HostDead:
            host.close()
            raise
        finally:
            host.end()


async def _compile_errors(models: list[Path]) -> str:
    renode = find_renode()
    mport = _free_port()
    home = Path(tempfile.mkdtemp(prefix="pp-renode-"))
    proc = await asyncio.create_subprocess_exec(
        str(renode), "--disable-gui", "--plain", "--port", str(mport),
        *own_config(home), stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    try:
        reader, writer = await _connect(mport, proc, "monitor")
        mon = Monitor(reader, writer, "monitor")
        await asyncio.wait_for(mon.wait_prompt(), 60)
        errors = []
        for m in models:
            out = await asyncio.wait_for(
                mon.execute(f"include @{_monitor_path(m)}", timeout=120), 120)
            if out:
                errors.append(out)
        writer.write(b"quit\n")
        await writer.drain()
        with contextlib.suppress(asyncio.TimeoutError):  # killed below
            await asyncio.wait_for(proc.wait(), STOP_S)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    return "\n".join(errors)


def compile_errors(models: list[Path]) -> str:
    """What Renode says compiling @models in order (empty: they compile).
    A headless run whose include fails says nothing; this says why."""
    return asyncio.run(_compile_errors(models))

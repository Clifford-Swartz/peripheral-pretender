# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""A board's twin on Renode for the bench (docs/design/packs.md, step R2):
the interface and messages of tools/pp_web/session.Session for what runs
on Renode today: the console both ways, the pads (LEDs, levels), the
board's buttons and reset. What it does not have (Click models, the event
recorder, faults, replay, DGI) it leaves out: no QMP, no trace store, so
the server's QEMU-only paths stay off.

Renode runs headless with its monitor on a local port and the console
SERCOM on a socket terminal; each frame the PORT model's State() gives
every group's driven pads (by the PORT or a peripheral), levels and pulls.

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
from typing import Callable

from tools import store

from .assembly import prelude
from .platform import (DEFAULT_CPU_HZ, console_sercom, generate,
                       has_cpu)
from .run import _monitor_path, find_renode, own_config

POLL_S = 1 / 20
PACE_S = 1.0
STOP_S = 3.0
IAC = re.compile(rb"\xff\xfa.*?\xff\xf0|\xff[\xfb-\xfe].|\xff[\xf0-\xfa]", re.S)
TIME = re.compile(r"Elapsed (Virtual|Host) Time: (\d+):(\d+):([\d.]+)")
HEX3 = re.compile(r"([0-9A-F]{8}) ([0-9A-F]{8}) ([0-9A-F]{8})")
# What the monitor says when a command fails (pp_accept, tools group)
MONITOR_ERROR = "There was an error executing command"


class SetupError(RuntimeError):
    """A command before start failed: the board cannot do what was asked."""


def monitor_value(value) -> str:
    """@value as the monitor takes a property's value on its one line: a
    boolean as true or false, a number as it is, text quoted, with the
    backslash, the quote, CR and LF escaped. The monitor undoes the quote's
    escape; a model that takes free text undoes the rest
    (PP_PadDevice.Unescape)."""
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, str):
        return '"' + value.replace("\\", "\\\\").replace(
            '"', '\\"').replace("\r", "\\r").replace("\n", "\\n") + '"'
    return str(value)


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

    def __init__(self, reader, writer, prompt: str):
        self.reader, self.writer = reader, writer
        self.prompt = f"({prompt}) "
        self.lock = asyncio.Lock()

    async def wait_prompt(self) -> str:
        buf = b""
        while True:
            chunk = await self.reader.read(4096)
            if not chunk:
                raise ConnectionError("Renode's monitor closed")
            buf += chunk
            text = IAC.sub(b"", buf).decode(errors="replace").replace("\r", "")
            if text.endswith(self.prompt):
                return text[:-len(self.prompt)]

    async def execute(self, command: str) -> str:
        async with self.lock:
            self.writer.write(command.encode() + b"\n")
            await self.writer.drain()
            text = await self.wait_prompt()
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
    clicks: dict[str, str] = field(default_factory=dict)    # slot -> Click id
    cpu_hz: int = DEFAULT_CPU_HZ
    engine: str = "renode"
    # What the server looks for on a QEMU session: none of it here
    qmp: None = None
    trace_store: None = None
    dgi_port: None = None
    deterministic: bool = False
    running: bool = False
    bench_active: bool = False
    bench_groups: tuple[str, ...] = ()
    click_state: dict = field(default_factory=dict)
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

    async def virtual_s(self) -> float | None:
        """Renode's virtual time in seconds (pp_accept, tools group)."""
        t = await self._times()
        return t[0] if t else None

    async def start(self) -> None:
        renode = find_renode()
        self._tmp = tempfile.TemporaryDirectory(prefix="pp-renode-")
        out = Path(self._tmp.name)
        plat = generate(self.board["id"], out, self.cpu_hz, clicks=self.clicks,
                        elf=self.elf)               # group tz, samdc, pic32cm: its fuses
        self._click_paths = plat.clicks
        if not plat.console or not plat.port:
            raise RuntimeError(f"{self.board['id']}: no console or PORT on "
                               "Renode")
        self._port = plat.port
        self._stats = {} if plat.recorder else None     # renode/pic16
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
                *([] if self.before_start else ["start"]), ""]),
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
        if self.before_start:
            await self.monitor.execute("start")
        self.running = True
        self.tasks = [asyncio.create_task(self._uart(ureader)),
                      asyncio.create_task(self._poll()),
                      *([asyncio.create_task(self._pace())] if self.pace
                        else []),
                      asyncio.create_task(self._watch())]
        self.emit({"type": "status", "state": "running",
                   "elf": self.elf.name, "engine": "renode"})

    async def _uart(self, reader: asyncio.StreamReader) -> None:
        dec = codecs.getincrementaldecoder("utf-8")(errors="replace")
        while data := await reader.read(4096):
            text = dec.decode(data)
            if text:
                self.emit({"type": "uart", "data": text})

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
            if not prev or not stats or stats[0] <= prev[0]:
                out[g] = pins[g]
                continue
            dt = stats[0] - prev[0]
            out[g] = [[round((stats[1 + 2 * n] - prev[1 + 2 * n]) / dt, 2),
                       round((stats[2 + 2 * n] - prev[2 + 2 * n]) / dt, 2)]
                      for n in range((len(stats) - 1) // 2)] + pins[g][(len(stats) - 1) // 2:]
        return out

    async def _poll(self) -> None:
        while True:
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
            await asyncio.sleep(POLL_S)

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

    async def set_click(self, slot: str, prop: str, value) -> None:
        """Set property @prop ("temperature") of the Click in @slot, if it
        has a Renode model: its C# property, "Temperature"."""
        path = self._click_paths.get(slot)
        if path and self.monitor:
            name = "".join(w[:1].upper() + w[1:] for w in prop.split("-"))
            await self.monitor.execute(
                f"{path} {name} {monitor_value(value)}")

    async def set_prop(self, path: str, prop: str, value) -> None:
        """No QOM properties on Renode."""

    async def go(self) -> None:
        """Nothing to start: Renode sessions are not deterministic."""

    async def uart_send(self, text: str) -> None:
        if self.uart_writer:
            self.uart_writer.write(text.encode("latin-1", errors="replace"))
            await self.uart_writer.drain()

    async def stop(self) -> None:
        for t in self.tasks:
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
        if self._tmp:
            with contextlib.suppress(OSError):
                self._tmp.cleanup()
            self._tmp = None


@functools.lru_cache(maxsize=None)
def _architecture(device: str) -> str | None:
    dev = store.path(f"devices/{device}.json")
    if not dev.is_file():
        return None
    doc = json.loads(dev.read_text(encoding="utf-8"))
    # the 8-bit PICs' descriptors name the device and the architecture apart
    return doc["device"]["architecture"] if isinstance(doc["device"], dict) else doc.get("architecture")


def available(board: dict) -> bool:
    """Whether @board can run on Renode here: a CPU Renode has, a console
    SERCOM, and Renode installed."""
    try:
        find_renode()
    except Exception:
        return False
    return (has_cpu(_architecture(board.get("device", "")), board.get("device", "")) and
            bool(console_sercom(board)) and store.board(board["id"]) is not None)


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
                mon.execute(f"include @{_monitor_path(m)}"), 120)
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

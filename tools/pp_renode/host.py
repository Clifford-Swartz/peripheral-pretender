# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""One Renode kept running for many runs (tests, the silicon scoreboard).

Starting Renode costs seconds (.NET, its type scan, our models); a run of a
few virtual seconds often costs less. A Host is one Renode with the models
loaded, its monitor on a local port; each use starts from a cleared
emulation (EmulationManager.Clear(): a new Emulation, so no machine, no
time source, no monitor variable, no host-side terminal survives from the
use before), and its log goes to the use's own file. What lives through a
clear is what Renode keeps per process: the loaded assemblies (ours hold no
mutable static state) and the logger's levels, which no use here changes.

run.run() and session.monitor() use the shared Host while one is active:

    with host.shared():
        run(elf, board)          # in the shared Renode
        monitor(board, [...])

A Renode that dies or stops answering is replaced on the next use, and the
use that saw it fails as it would have on its own Renode. One monitor takes
one use at a time: only the thread that opened shared() uses the shared
Renode; runs on other threads (check.py's pool) start their own as before.
"""

from __future__ import annotations

import atexit
import contextlib
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from .run import _monitor_path, find_renode, own_config

START_S = 180           # .NET, the type scan, the models on a busy host
ANSWER_S = 60
# The monitor's prompt: "(monitor) " or "(<machine>) " at the end of output
PROMPT = re.compile(r"\(([^()\r\n]*)\) $")
IAC = re.compile(rb"\xff\xfa.*?\xff\xf0|\xff[\xfb-\xfe].|\xff[\xf0-\xfa]", re.S)
# What the monitor says when a command fails (as session.MONITOR_ERROR)
MONITOR_ERROR = "There was an error executing command"
CLEAR = ('python "from Antmicro.Renode.Core import EmulationManager; '
         'EmulationManager.Instance.Clear()"')


class HostDead(RuntimeError):
    """The shared Renode died or stopped answering."""


class Host:
    """A Renode with our models loaded, cleared before each use."""

    def __init__(self):
        self.proc: subprocess.Popen | None = None
        self.sock: socket.socket | None = None
        self._tmp: tempfile.TemporaryDirectory | None = None
        self.home: Path | None = None
        self.uses = 0
        self.starts = 0

    # -- process ----------------------------------------------------------

    def start(self) -> None:
        from .assembly import prelude, sources
        self.starts += 1
        self._tmp = tempfile.TemporaryDirectory(prefix="pp-renode-host-",
                                                ignore_cleanup_errors=True)
        self.home = Path(self._tmp.name)
        port = _free_port()
        models, _ = prelude(sources(), self.home)
        resc = self.home / "host.resc"
        resc.write_text("\n".join(models + [""]), encoding="utf-8")
        self.console = self.home / "console.txt"
        # A Python that ends without close() (an exception, ^C) takes its
        # Renode with it, not leave it idling
        atexit.register(self.close)
        with self.console.open("wb") as out:
            self.proc = subprocess.Popen(
                [str(find_renode()), "--disable-gui", "--plain", "--port",
                 str(port), *own_config(self.home), _monitor_path(resc)],
                stdin=subprocess.DEVNULL, stdout=out,
                stderr=subprocess.STDOUT)
        deadline = time.monotonic() + START_S
        while True:
            try:
                self.sock = socket.create_connection(("127.0.0.1", port), 2)
                break
            except OSError:
                if self.proc.poll() is not None or \
                        time.monotonic() > deadline:
                    self.close()
                    raise HostDead("Renode did not open its monitor")
                time.sleep(0.2)
        # The prompt shows before and after the script: read up to an
        # answer of our own so the next one is the next command's
        text = self._read(START_S)
        self._send('echo "PP_SYNC"')
        while text.count("PP_SYNC") < 2:
            text += self._read(START_S)
        if MONITOR_ERROR in text or "error CS" in text:
            self.close()
            raise HostDead("Renode model bootstrap failed: " + text[-2500:])
        said = self.execute('echo "PP_LOADED"')
        if MONITOR_ERROR in said or "PP_LOADED" not in said:
            raise HostDead(f"Renode did not load the models: {said[-500:]}")

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def close(self) -> None:
        sock, self.sock = self.sock, None
        if sock:
            with contextlib.suppress(OSError):
                sock.sendall(b"quit\n")
            with contextlib.suppress(OSError):
                sock.close()
        if self.proc:
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                if sys.platform == "win32":
                    subprocess.run(["taskkill", "/T", "/F", "/PID",
                                    str(self.proc.pid)], capture_output=True)
                else:
                    self.proc.kill()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    self.proc.wait(10)
            self.proc = None
        if self._tmp:
            self._tmp.cleanup()
            self._tmp = None

    # -- the monitor ------------------------------------------------------

    def _send(self, command: str) -> None:
        try:
            self.sock.sendall(command.encode() + b"\n")
        except OSError as exc:
            raise HostDead(f"Renode gone: {exc}") from None

    def _read(self, timeout: float) -> str:
        """Up to the next prompt; the text before it."""
        buf = b""
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise HostDead(f"no answer in {timeout:g} s")
            self.sock.settimeout(min(left, 1.0))
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                if not self.alive():
                    raise HostDead("Renode died") from None
                continue
            except OSError as exc:
                raise HostDead(f"Renode gone: {exc}") from None
            if not chunk:
                raise HostDead("Renode's monitor closed")
            buf += chunk
            text = IAC.sub(b"", buf).decode(errors="replace").replace("\r", "")
            m = PROMPT.search(text)
            if m:
                return text[:m.start()]

    def execute(self, command: str, timeout: float = ANSWER_S) -> str:
        """@command's output (the echoed command left out)."""
        self._send(command)
        text = self._read(timeout)
        return "\n".join(text.split("\n")[1:]).strip()

    # -- a use --------------------------------------------------------------

    def begin(self, log: Path | None = None) -> None:
        """A cleared emulation, Renode's log to @log; a new Renode if this
        one is gone."""
        if not self.alive():
            self.close()
            self.start()
        self.uses += 1
        try:
            self.execute(CLEAR)
            said = self.execute(f"logFile @{_monitor_path(log or self.home / 'idle.log')} true")
            if MONITOR_ERROR in said:
                raise HostDead("Renode log file could not be opened: " + said)
        except HostDead:
            self.close()
            self.start()
            said = self.execute(f"logFile @{_monitor_path(log or self.home / 'idle.log')} true")
            if MONITOR_ERROR in said:
                raise HostDead("Renode log file could not be opened: " + said)

    def end(self) -> None:
        """Let go of the use's files: its machines, terminals and log."""
        if not self.alive():
            self.close()
            return
        try:
            self.execute(CLEAR)
            self.execute(f"logFile @{_monitor_path(self.home / 'idle.log')} true")
        except HostDead:
            self.close()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


_shared: Host | None = None
_owner: int | None = None       # the thread that opened shared()


def current() -> Host | None:
    """The shared Host, while one is active, on the thread that opened it."""
    return _shared if threading.get_ident() == _owner else None


@contextlib.contextmanager
def shared():
    """Runs and monitor checks in this block (on this thread) share one
    Renode."""
    global _shared, _owner
    if _shared is not None:
        yield _shared
        return
    _shared, _owner = Host(), threading.get_ident()
    try:
        yield _shared
    finally:
        host, _shared, _owner = _shared, None, None
        host.close()

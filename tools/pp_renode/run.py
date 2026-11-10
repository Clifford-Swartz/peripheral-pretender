# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Run firmware on a board's Renode platform, headless, and read its
console (docs/design/packs.md section 5, step R1).

    py -m tools.pp_renode run <elf> --board ev15n46a [--seconds 3]

Renode comes from $PP_RENODE (renode.exe), the renode pack, or
C:/pp/renode/*/renode.exe.
The platform is generated into a temporary folder for each run; the
console UART writes to a file there, read back when the run ends.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from tools import store

from .platform import generate

EXIT = re.compile(r"PP:EXIT (\d+)")


class RenodeNotFound(RuntimeError):
    pass


@dataclass
class Result:
    uart: str
    firmware_exit: int | None
    seconds: float              # virtual time run
    log: str                    # Renode's own output


def find_renode() -> Path:
    env = os.environ.get("PP_RENODE")
    if env and Path(env).is_file():
        return Path(env)
    packed = store.find("renode/renode.exe")
    if packed:
        return packed
    for p in sorted(Path("C:/pp/renode").glob("*/renode.exe"), reverse=True):
        return p
    found = shutil.which("renode")
    if found:
        return Path(found)
    raise RenodeNotFound("Renode not found: set PP_RENODE to renode.exe "
                         "(the portable build unpacks to C:/pp/renode)")


def own_config(folder: Path) -> list[str]:
    """Renode's options for a configuration of its own in @folder: its
    monitor history there, not in the user's one, which Renodes side by
    side collide writing (%APPDATA% does not move it: .NET asks Windows)."""
    cfg = Path(folder) / "renode.config"
    cfg.write_text("[general]\nhistory-path = "
                   f"{(Path(folder) / 'history').as_posix()}\n", encoding="utf-8")
    return ["--config", _monitor_path(cfg)]


def _monitor_path(p: Path) -> str:
    """A path the Renode monitor takes after @: no spaces (the 8.3 name on
    Windows), forward slashes."""
    p = p.resolve()
    if sys.platform == "win32" and " " in str(p):
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        if ctypes.windll.kernel32.GetShortPathNameW(str(p), buf, 1024):
            p = Path(buf.value)
    return p.as_posix()


def run(elf: Path, board: str = "ev15n46a", seconds: float = 3.0,
        timeout_s: float = 120.0, *, mips: int | None = None,
        revision: int | None = None, serial: list[int] | None = None,
        clicks: dict[str, str] | None = None) -> Result:
    """Run @elf for @seconds of virtual time; @mips: the CPU's rate
    (Renode's default otherwise); @revision, @serial, @clicks (slot ->
    catalog id): as generate(). In the shared Renode while one is
    active (host.shared())."""
    from .host import current
    if current() is not None:
        return _run_shared(current(), elf, board, seconds, timeout_s,
                           mips=mips, revision=revision, serial=serial,
                           clicks=clicks)
    renode = find_renode()
    with tempfile.TemporaryDirectory(prefix="pp-renode-") as tmp:
        out = Path(tmp)
        plat = generate(board, out, revision=revision, serial=serial,
                        clicks=clicks, elf=elf)     # group tz, samdc, pic32cm: its fuses
        if not plat.console:
            raise ValueError(f"{board}: no console SERCOM")
        uart = out / "uart.txt"
        resc = out / "run.resc"
        from .assembly import prelude
        models, dll = prelude(plat.models, out)
        resc.write_text("\n".join(
            models + [
                f'mach create "{board}"',
                f"machine LoadPlatformDescription @{_monitor_path(plat.repl)}",
                *plat.setup,
                f"sysbus LoadELF @{_monitor_path(Path(elf))}",
                *([f"cpu PerformanceInMips {mips}"] if mips else []),
                f"{plat.console} CreateFileBackend "
                f"@{_monitor_path(out)}/uart.txt true",
                f'emulation RunFor "{seconds}"',
                "quit", ""]), encoding="utf-8")
        try:
            proc = subprocess.run(
                [str(renode), "--disable-gui", "--plain", "--port", "-1",
                 *own_config(out), _monitor_path(resc)],
                capture_output=True, text=True, errors="replace",
                timeout=timeout_s, stdin=subprocess.DEVNULL)
            log = proc.stdout + proc.stderr
        except subprocess.TimeoutExpired as exc:
            # A failed command leaves Renode at its monitor: show its log
            log = "".join(x.decode(errors="replace") if isinstance(x, bytes)
                          else x for x in (exc.stdout, exc.stderr) if x)
            log += f"\n[pp_renode] Renode did not quit in {timeout_s:g} s\n"
        text = uart.read_text(encoding="utf-8", errors="replace") \
            if uart.is_file() else ""
        if not text and dll is None:
            # Nothing at all: a model that does not compile stops the
            # script without a word in the log (a DLL compiled already)
            from .session import compile_errors
            log += compile_errors(plat.models)
    m = EXIT.search(text)
    return Result(text, int(m.group(1)) if m else None, seconds, log)


def _run_shared(host, elf: Path, board: str, seconds: float,
                timeout_s: float, *, mips: int | None, **opts) -> Result:
    """run() in @host: the same commands, through its monitor."""
    from .host import MONITOR_ERROR, HostDead
    with tempfile.TemporaryDirectory(prefix="pp-renode-",
                                     ignore_cleanup_errors=True) as tmp:
        out = Path(tmp)
        plat = generate(board, out, elf=elf, **opts)
        if not plat.console:
            raise ValueError(f"{board}: no console SERCOM")
        uart, logf = out / "uart.txt", out / "renode.log"
        extra = ""
        host.begin(logf)
        try:
            for command in [
                    f'mach create "{board}"',
                    f"machine LoadPlatformDescription "
                    f"@{_monitor_path(plat.repl)}",
                    *plat.setup,
                    f"sysbus LoadELF @{_monitor_path(Path(elf))}",
                    *([f"cpu PerformanceInMips {mips}"] if mips else []),
                    f"{plat.console} CreateFileBackend "
                    f"@{_monitor_path(out)}/uart.txt true"]:
                said = host.execute(command)
                if MONITOR_ERROR in said:
                    # As a script stops at a failed command
                    extra = f"\n{command}: {said}\n"
                    break
            else:
                host.execute(f'emulation RunFor "{seconds}"', timeout_s)
        except HostDead as exc:
            extra += f"\n[pp_renode] {exc}\n"
            host.close()
        finally:
            host.end()
        text = uart.read_text(encoding="utf-8", errors="replace") \
            if uart.is_file() else ""
        log = (logf.read_text(encoding="utf-8", errors="replace")
               if logf.is_file() else "") + extra
    m = EXIT.search(text)
    return Result(text, int(m.group(1)) if m else None, seconds, log)

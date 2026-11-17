# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Run firmware on a board's Renode platform, headless, and read its
console (docs/design/packs.md section 5, step R1).

    py -m tools.pp_renode run <elf> --board ev15n46a [--seconds 3]
        [--circuit board.cir]

--circuit: a SPICE netlist simulated alongside, in lockstep (cosim.py); the
run then ends at the firmware's PP:EXIT, or after --seconds.

Renode comes from $PP_RENODE (renode.exe), the renode pack, or
C:/pp/renode/*/renode.exe.
The platform is generated into a temporary folder for each run; the
console UART writes to a file there, read back when the run ends.
"""

from __future__ import annotations

import json
import hashlib
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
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
    # With a circuit: the analog host's report ({"samples", "ticks",
    # "events", "steps", "errors"}) and, under "twin", what Renode's end
    # counted (cosim.stats())
    analog: dict | None = None
    host_s: float = 0.0         # host seconds the virtual time took
    diagnostics: dict | None = None
    execution: dict | None = None
    nvm_timing: dict | None = None
    uart_stimulus: dict | None = None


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
        # Log files do not exist yet. Resolve the existing ancestor's short
        # name, then append the new components; querying the new file fails.
        ancestor, missing = p, []
        while not ancestor.exists() and ancestor.parent != ancestor:
            missing.insert(0, ancestor.name)
            ancestor = ancestor.parent
        buf = ctypes.create_unicode_buffer(1024)
        if ctypes.windll.kernel32.GetShortPathNameW(str(ancestor), buf, 1024):
            p = Path(buf.value).joinpath(*missing)
    return p.as_posix()


def run(elf: Path, board: str = "ev15n46a", seconds: float = 3.0,
        timeout_s: float = 120.0, *, mips: int | None = None,
        max_block_size: int | None = None,
        nvm_timing_profile: str | None = None,
        revision: int | None = None, serial: list[int] | None = None,
        clicks: dict[str, str] | None = None,
        circuit: str | os.PathLike[str] | None = None,
        tick_us: float = 1000.0, wave: str | os.PathLike[str] | None = None,
        cosim_log: str | os.PathLike[str] | None = None,
        until_exit: bool = False, diagnostics: bool = False,
        uart_input: bytes | None = None, uart_input_delay_s: float = 0.01) -> Result:
    """Run @elf for @seconds of virtual time; @mips: the CPU's rate
    (Renode's default otherwise; with a circuit, cosim.MIPS, pp-qemu's
    rate in its circuit runs); @revision, @serial, @clicks (slot ->
    catalog id): as generate(). In the shared Renode while one is
    active (host.shared()).

    @circuit: a SPICE netlist simulated alongside, in lockstep (cosim.py;
    @tick_us: how often input pads read it; @wave, @cosim_log: files for
    the circuit's waveform and the link's messages). With a circuit, or
    @until_exit, the run ends at the firmware's PP:EXIT if that comes
    before @seconds."""
    from .host import Host, current
    from .execution import settings
    if uart_input is not None:
        if not isinstance(uart_input, bytes) or not 1 <= len(uart_input) <= 1024:
            raise ValueError('UART input must contain 1..1024 bytes')
        if type(uart_input_delay_s) not in (int, float) or not math.isfinite(uart_input_delay_s) or not 0 <= uart_input_delay_s < seconds:
            raise ValueError('UART input delay must fit within the requested virtual run')
        if circuit is not None:
            raise ValueError('UART input with analog co-simulation requires a reviewed combined schedule')
    requested_execution = settings(mips, max_block_size)
    nvm_options = {}
    if nvm_timing_profile is not None:
        from .nvm_timing import profile
        folder = store.board(board)
        if folder is None:
            raise ValueError('Unknown simulation board: ' + board)
        selected_board = json.loads((folder / 'board.json').read_text(encoding='utf8'))
        profile(nvm_timing_profile, selected_board['device'], revision)
        nvm_options['nvm_timing_profile'] = nvm_timing_profile
    until_exit = until_exit or circuit is not None
    if circuit is not None and mips is None:
        from .cosim import MIPS as mips
    if current() is not None or until_exit or diagnostics or requested_execution or nvm_options or uart_input is not None:
        # A run that ends at PP:EXIT is driven through the monitor: a
        # Renode of its own when none is shared
        host = current() or Host()
        try:
            return _run_shared(host, elf, board, seconds, timeout_s,
                               mips=mips, max_block_size=max_block_size,
                               requested_execution=requested_execution, revision=revision, serial=serial,
                               clicks=clicks, circuit=circuit,
                               tick_us=tick_us, wave=wave,
                               cosim_log=cosim_log, until_exit=until_exit,
                               diagnostics=diagnostics, uart_input=uart_input,
                               uart_input_delay_s=uart_input_delay_s, **nvm_options)
        finally:
            if current() is None:
                host.close()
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
                *plat.load(elf),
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


def _analog_host(circuit, tick_us: float, wave, cosim_log):
    """The analog host serving @circuit, started (tools/pp_analog)."""
    from tools.pp_analog.launch import HostProcess
    return HostProcess(circuit, tick_us=tick_us, wave=wave, log=cosim_log)


def _exit_hook(console: str, flag: Path) -> str:
    """The monitor command that makes @flag when the console prints its
    PP:EXIT line (Renode keeps the console's file to itself while it is
    open, so the line cannot be read there during the run)."""
    return (f'{console} AddLineHook "PP:EXIT" '
            f'"open(\'{_monitor_path(flag.parent)}/{flag.name}\', \'w\')'
            '.close()"')


def _run_sliced(host, flag: Path, seconds: float, timeout_s: float) -> float:
    """Run up to @seconds of virtual time, a slice at a time, until the
    console has printed PP:EXIT (_exit_hook()); the virtual time run."""
    from .cosim import SLICE_S
    deadline = time.monotonic() + timeout_s
    done = 0.0
    while done < seconds - 1e-9:
        step = min(SLICE_S, seconds - done)
        left = deadline - time.monotonic()
        if left <= 0:
            break
        host.execute(f'emulation RunFor "{step:.6f}"', left)
        done += step
        if flag.is_file():
            break
    return done


def _run_shared(host, elf: Path, board: str, seconds: float,
                timeout_s: float, *, mips: int | None,
                max_block_size: int | None = None, requested_execution: dict | None = None,
                circuit=None, tick_us: float = 1000.0, wave=None,
                cosim_log=None, until_exit: bool = False,
                diagnostics: bool = False, uart_input: bytes | None = None,
                uart_input_delay_s: float = 0.01, **opts) -> Result:
    """run() in @host: the same commands, through its monitor."""
    from . import cosim
    from .host import MONITOR_ERROR, HostDead
    analog_host = None
    twin: dict = {}
    ran, host_s = seconds, 0.0
    stimulus = None
    token = uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix="pp-renode-",
                                     ignore_cleanup_errors=True) as tmp:
        out = Path(tmp)
        plat = generate(board, out, elf=elf, **opts)
        from .nvm_timing import receipt as nvm_receipt
        timing_expected = nvm_receipt(getattr(plat, 'nvm_timing', None), plat.repl)
        timing_result = None
        if not plat.console:
            raise ValueError(f"{board}: no console SERCOM")
        uart, logf = out / "uart.txt", out / "renode.log"
        flag = out / "exit.flag"
        extra = ""
        execution = None
        if circuit is not None:
            if not plat.port:
                raise cosim.CosimError(f"{board}: no PORT model on Renode "
                                       "to put a circuit on")
            analog_host = _analog_host(circuit, tick_us, wave, cosim_log)
        host.begin(logf)
        try:
            if diagnostics:
                from .diagnostics import marker_command, markers
                for command in ["logLevel -1 file", marker_command(markers(token)[0])]:
                    said = host.execute(command)
                    if MONITOR_ERROR in said:
                        raise ValueError("Renode diagnostic logging could not be enabled: " + said)
            from .execution import commands as execution_commands, observe
            for command in [
                    f'mach create "{board}"',
                    f"machine LoadPlatformDescription "
                    f"@{_monitor_path(plat.repl)}",
                    *plat.setup,
                    *plat.load(elf),          # the core's loader (wave2)
                    *execution_commands(mips, max_block_size),
                    f"{plat.console} CreateFileBackend "
                    f"@{_monitor_path(out)}/uart.txt true",
                    *([_exit_hook(plat.console, flag)] if until_exit
                      else []),
                    *(cosim.commands(plat, board, analog_host.port)
                      if analog_host else [])]:
                said = host.execute(command)
                if MONITOR_ERROR in said:
                    # As a script stops at a failed command
                    extra = f"\n{command}: {said}\n"
                    break
            else:
                if requested_execution:
                    execution = {"requested": requested_execution,
                                 "before": observe(host, requested_execution), "verified": False}
                t0 = time.monotonic()
                warmup = 0.0
                if uart_input is not None:
                    def remaining():
                        left = timeout_s - (time.monotonic() - t0)
                        if left <= 0:
                            raise TimeoutError('UART stimulus exceeded the Renode host deadline')
                        return left
                    warmup = uart_input_delay_s
                    if warmup:
                        host.execute(f'emulation RunFor "{warmup}"', remaining())
                    if flag.exists():
                        raise ValueError('Firmware exited before its requested UART stimulus')
                    for value in uart_input:
                        said = host.execute(f'{plat.console} WriteChar {value}', remaining())
                        if MONITOR_ERROR in said:
                            raise ValueError('Renode rejected the UART stimulus: ' + said)
                    stimulus = dict(bytes=len(uart_input), sha256=hashlib.sha256(uart_input).hexdigest(),
                                    delay_s=warmup, transport='Renode console WriteChar queue')
                if until_exit:
                    ran = warmup + _run_sliced(host, flag, seconds-warmup,
                                              remaining() if uart_input is not None else timeout_s)
                else:
                    host.execute(f'emulation RunFor "{seconds-warmup}"',
                                 remaining() if uart_input is not None else timeout_s)
                host_s = time.monotonic() - t0
                if analog_host:
                    twin = cosim.stats(host.execute(
                        f"{cosim.path(plat)} Stats"))
                    host.execute(f"{cosim.path(plat)} Disconnect")
                if execution is not None:
                    execution["after"] = observe(host, requested_execution)
                    if execution["after"] != execution["before"]:
                        raise ValueError("Renode execution settings changed during simulation")
                    execution["verified"] = True
                if timing_expected is not None:
                    if nvm_receipt(getattr(plat, 'nvm_timing', None), plat.repl) != timing_expected:
                        raise ValueError('NVM timing platform configuration changed during simulation')
                    timing_result = timing_expected
        except HostDead as exc:
            extra += f"\n[pp_renode] {exc}\n"
            host.close()
        except BaseException:
            if analog_host:
                analog_host.kill()
            raise
        finally:
            try:
                if diagnostics and host.alive():
                    try:
                        host.execute(marker_command(markers(token)[1], drain=True))
                    finally:
                        # Restore the shared host's normal level for its next use.
                        host.execute("logLevel 1 file")
            finally:
                host.end()
        analog = None
        if analog_host:
            if not twin:
                analog_host.kill()      # no twin came, or Renode went
            # Its twin has gone (Disconnect, or the cleared emulation)
            analog = analog_host.finish(timeout=10)
            analog["twin"] = twin
        text = uart.read_text(encoding="utf-8", errors="replace") \
            if uart.is_file() else ""
        log = (logf.read_text(encoding="utf-8", errors="replace")
               if logf.is_file() else "") + extra
        if timing_expected is not None and timing_result is None:
            raise ValueError('NVM timing configuration was not loaded and verified')
    m = EXIT.search(text)
    from .diagnostics import summarize
    return Result(text, int(m.group(1)) if m else None, ran, log, analog,
                  host_s, summarize(log, token) if diagnostics else None, execution, timing_result, stimulus)

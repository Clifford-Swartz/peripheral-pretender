# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Every kit on Renode, with no firmware from anywhere: the gate of
tests/accept/test_every_kit.py and the register sweep of sweep.py, on each
board Renode can generate (a CPU in tools/pp_renode/platform.CPU_TYPES).

One Renode for all of them: the C# models load once (precompiled, see
tools/pp_renode/assembly.py), then each
board is a machine created, checked and cleared in turn through Renode's
monitor, so a check of thirty boards costs about what one QEMU check does.

    sleep   the tiny image of tiny.py (a vector table, wfi, a branch back)
            runs a second of virtual time and the CPU is still in its loop,
            with nothing in Renode's log saying the CPU aborted
    reset   every register reads its reset value after power-on, as
            sweep.sweep_reset reads them through qtest
    mask    a write sticks in the bits the table allows, and only those
            (sweep.sweep_mask)
    fuzz    seeded random writes with time passing must not bring Renode
            down (sweep.fuzz_ops; slow on Renode: each access is a monitor
            round trip)

The reads and writes are the monitor's "sysbus ReadDoubleWord" and the
like: the bus as firmware sees it, side effects included, as qtest's are.

    py -m tools.pp_accept sweep --engine renode [--boards ...] [--kinds ...]
"""

from __future__ import annotations

import asyncio
import json
import re
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from tools import store

from . import sweep, tiny

VECTORS = 256           # 16 exceptions and 240 interrupts: every Cortex-M here
START_S = 180           # compiling the models, on a busy host
ANSWER_S = 60           # one monitor command
FATAL = re.compile(r"CPU abort|Unhandled exception|\[ERROR\]")

# The tlib cores (tools.pp_renode.platform.tlib_core()) whose kits the
# Renode sweep and still_running() cover; renode/mips added the PIC32MX470
# Curiosity. The others have their own tests (tests/renode/test_renode_*.py)
# and join when their kits pass the sweep.
SWEPT_TLIB_CORES = {"mips"}


def renode_boards() -> dict[str, dict]:
    """Board id -> board.json for each board Renode can generate here: the
    Cortex-M kits, and the kits of the tlib cores in SWEPT_TLIB_CORES."""
    from tools.pp_renode.platform import CPU_TYPES, tlib_core
    from tools.pp_renode.session import _architecture

    def renode_runs(device: str) -> bool:
        arch = _architecture(device)
        return arch in CPU_TYPES or tlib_core(device) in SWEPT_TLIB_CORES
    return {k: b for k, b in sweep.boards().items()
            if renode_runs(b.get("device", ""))}


class Bench:
    """One Renode with every model compiled, a board loaded at a time;
    read/write/step as sweep.QTest has them, so sweep's checks run as
    they are."""

    def __init__(self, boards: list[str], home: Path):
        from tools.pp_renode.platform import MODELS, generate
        self.home = home
        self.plats, self.unbuilt = {}, {}
        for b in boards:
            try:
                self.plats[b] = generate(b, home / b)
            except Exception as exc:        # a board Renode cannot generate
                self.unbuilt[b] = f"{type(exc).__name__}: {exc}"[:300]
        base = MODELS / "PP_RegBlock.cs"
        # PP_RegBlock first: the others derive from it and meet only
        # through its interfaces. [sam7] Then each platform's models in its
        # own order: a model can derive from another file's (PP_SamBlock.cs
        # before PP_SamPmc.cs, PP_Sercom.cs before PP_Pic32cSercom.cs)
        self.models = [base]
        for p in self.plats.values():
            self.models += [m for m in p.models if m not in self.models]
        self.starts = 0
        self.log = home / "renode-0.log"
        self.loop = None
        self.proc = self.mon = None
        self.board = None
        self.bytewise = False

    # -- process ----------------------------------------------------------

    def start(self) -> None:
        self.starts += 1
        self.log = self.home / f"renode-{self.starts}.log"
        self.board = None
        self.loop = asyncio.new_event_loop()
        try:
            self.loop.run_until_complete(self._start())
        except (OSError, asyncio.TimeoutError) as exc:
            # What Renode said before it went: the only trace of why
            raise RuntimeError(
                f"Renode {self.starts} did not start ({exc!r}); exit "
                f"{self.proc.returncode if self.proc else None}; console: "
                f"{self.last_words()}") from exc

    def restart(self) -> None:
        """After a death: a new Renode, the same models and platforms."""
        self.close()
        self.start()

    def recover(self) -> None:
        """After a failure: this Renode with its machine removed if it still
        answers (a platform that did not load), else a new one."""
        if self.proc is not None and self.proc.returncode is None:
            try:
                if self.board:
                    self.clear()
                return
            except sweep.Dead:
                pass
        self.restart()

    async def _start(self) -> None:
        from tools.pp_renode.assembly import prelude
        from tools.pp_renode.run import _monitor_path, find_renode, own_config
        from tools.pp_renode.session import Monitor, _connect, _free_port
        resc = self.home / "bench.resc"
        models, _ = prelude(self.models, self.home)
        resc.write_text("\n".join(
            models +
            [f"logFile @{_monitor_path(self.log)} true",
             "emulation SetGlobalAdvanceImmediately true", ""]),
            encoding="utf-8")
        port = _free_port()
        # Renode's console: where an exception that kills it is written
        self.console = self.home / f"console-{self.starts}.txt"
        with self.console.open("wb") as out:
            self.proc = await asyncio.create_subprocess_exec(
                str(find_renode()), "--disable-gui", "--plain", "--port",
                str(port), *own_config(self.home), _monitor_path(resc),
                stdin=asyncio.subprocess.DEVNULL, stdout=out,
                stderr=asyncio.subprocess.STDOUT)
        reader, writer = await _connect(port, self.proc, "monitor", START_S)
        self.mon = Monitor(reader, writer, "monitor")
        await asyncio.wait_for(self.mon.wait_prompt(), START_S)
        # The monitor shows its prompt before and after the script: read
        # up to an answer of our own so the next one is the next command's
        writer.write(b"echo PP_SYNC\n")
        await writer.drain()
        text = ""
        while text.count("PP_SYNC") < 2:       # the echo, then the answer
            text += await asyncio.wait_for(self.mon.wait_prompt(), ANSWER_S)

    def close(self) -> None:
        if self.proc is None:
            if self.loop:
                self.loop.close()
                self.loop = None
            return
        try:
            self.mon.writer.write(b"quit\n")
            self.loop.run_until_complete(
                asyncio.wait_for(self.proc.wait(), 10))
        except Exception:
            pass
        if self.proc.returncode is None:
            if sys.platform == "win32":     # Renode's own children too
                subprocess.run(["taskkill", "/T", "/F", "/PID",
                                str(self.proc.pid)], capture_output=True)
            else:
                self.proc.kill()
            self.loop.run_until_complete(self.proc.wait())
        self.loop.close()
        self.loop = self.proc = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.close()

    # -- the monitor ------------------------------------------------------

    def ask(self, command: str, prompt: str | None = None) -> str:
        """@command's answer; @prompt: the prompt it leaves (a machine's
        name after mach create). Dead if Renode is gone or silent."""
        from tools.pp_renode.session import MONITOR_ERROR
        if prompt is not None:
            self.mon.prompt = f"({prompt}) "
        try:
            said = self.loop.run_until_complete(
                asyncio.wait_for(self.mon.execute(command), ANSWER_S))
        except asyncio.TimeoutError:
            raise sweep.Dead(f"no answer in {ANSWER_S} s to {command!r}") \
                from None
        except (ConnectionError, OSError) as exc:
            raise sweep.Dead(f"Renode gone ({exc}): "
                             f"{self.last_words()}") from None
        if MONITOR_ERROR in said:
            raise sweep.Dead(" ".join(said.split())[-300:])
        return said

    def load(self, board: str, elf: Path | None = None) -> None:
        """@board's platform as the current machine, @elf loaded."""
        from tools.pp_renode.run import _monitor_path
        if self.board:
            self.clear()
        plat = self.plats[board]
        self.ask(f'mach create "{board}"', prompt=board)
        self.board = board
        self.ask(f"machine LoadPlatformDescription @{_monitor_path(plat.repl)}")
        for command in plat.setup:
            self.ask(command)
        if elf:
            for command in plat.load(elf):
                self.ask(command)
        else:
            # No firmware: the CPU stays out of it, as under qtest (it would
            # fetch erased flash and lock up while time is stepped)
            self.ask("cpu IsHalted true")

    def clear(self) -> None:
        """Remove the current machine ("mach clear" only deselects it)."""
        self.ask(f'mach rem "{self.board}"', prompt="monitor")
        self.board = None

    def last_words(self) -> str:
        """The innermost exception on Renode's console, and where."""
        try:
            text = self.console.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        found = list(re.finditer(r"Inner exception:|Unhandled exception",
                                 text))
        if not found:
            return " ".join(text.split())[-200:]
        # The message, then the first frames
        return " ".join(text[found[-1].start():].split())[:300]

    def log_size(self) -> int:
        return self.log.stat().st_size if self.log.is_file() else 0

    def log_since(self, size: int) -> str:
        if not self.log.is_file():
            return ""
        with self.log.open("rb") as f:
            f.seek(size)
            return f.read().decode("utf-8", "replace")

    # -- sweep.QTest's interface ------------------------------------------

    def read(self, addr: int, size: int) -> int:
        name = {1: "ReadByte", 2: "ReadWord", 4: "ReadDoubleWord"}[size]
        said = self.ask(f"sysbus {name} 0x{addr:X}").split()
        return int(said[-1], 16)

    def write(self, addr: int, size: int, value: int) -> None:
        name = {1: "WriteByte", 2: "WriteWord", 4: "WriteDoubleWord"}[size]
        self.ask(f"sysbus {name} 0x{addr:X} 0x{value:X}")

    def step(self, ns: int) -> None:
        self.run_for(ns / 1e9)

    def run_for(self, seconds: float) -> None:
        self.ask(f'emulation RunFor "{seconds:.9f}"')

    def pc(self) -> int:
        return int(self.ask("cpu PC").split()[-1], 16)


def still_running(bench: Bench, key: str, board: dict,
                  hello: Path, seconds: float = 1.0) -> str | None:
    """Why @board does not outlive a sleep on Renode; None when it does."""
    from tools.pp.qemu import machine_target
    mips = machine_target(board["machine"]) == "mips"         # renode/mips
    with tempfile.TemporaryDirectory() as d:
        elf = Path(d) / "sleep.elf"
        elf.write_bytes(tiny.sleep_image(hello, False, target="mips" if mips else ""))
        addr, _ = (tiny.MIPS_RESET - 8, 0) if mips else tiny.vectors(hello.read_bytes())
        mark = bench.log_size()
        try:
            bench.load(key, elf)
            bench.run_for(seconds)
            pc = bench.pc()
        except sweep.Dead as exc:
            return str(exc)[:300]
    # the wfi, the branch back (MIPS: the wait, the branch back, its slot)
    loop = (addr + 8, addr + 12, addr + 16) if mips else (addr + 8, addr + 10)
    fatal = FATAL.search(bench.log_since(mark))
    if fatal:
        text = bench.log_since(mark)
        start = text.rfind("\n", 0, fatal.start()) + 1
        return text[start:text.find("\n", fatal.start())][-300:]
    if pc not in loop:
        return f"PC 0x{pc:X} after {seconds:g} s, not in the loop at " \
               f"0x{loop[0]:X}"
    return None


def every_kit(boards: list[str] | None = None, home: Path | None = None
              ) -> tuple[dict[str, str], list[str]]:
    """tiny.every_kit on Renode: (board -> why it did not survive, boards
    not tried: no hello to say where an image goes)."""
    found = renode_boards()
    chosen = {k: b for k, b in found.items() if not boards or k in boards}
    work, skipped = {}, []
    for key, board in chosen.items():
        if board.get("kind") == "chip":
            continue  # bare package views: no board demo (as tiny.every_kit)
        hello = tiny.hello_of(board)
        if hello:
            work[key] = (board, hello)
        else:
            skipped.append(key)
    died = {}
    with tempfile.TemporaryDirectory(prefix="pp-renode-kits-",
                                     dir=home, ignore_cleanup_errors=True) as d:
        with Bench(sorted(work), Path(d)) as bench:
            died.update(bench.unbuilt)
            for key, (board, hello) in sorted(work.items()):
                if key in bench.unbuilt:
                    continue
                why = still_running(bench, key, board, hello)
                if why:
                    died[key] = why
                    bench.recover()
    return died, sorted(skipped)


def parked_image(hello: Path) -> bytes:
    """tiny's sleep image with every vector on its loop: whatever a fuzz
    write enables or resets, the CPU comes back to sleep. Under qtest the
    CPU never runs; on Renode it does, after any reset."""
    from tools.pp.hex2elf import make_elf
    addr, sp = tiny.vectors(hello.read_bytes())
    loop = addr + 4 * VECTORS
    table = struct.pack("<I", sp) + struct.pack("<I", loop | 1) * (VECTORS - 1)
    return make_elf([(addr, table + tiny.ARM_WFI)], loop | 1)


def sweep_board(bench: Bench, key: str, board: dict, kinds, seed: int,
                writes: int) -> list[sweep.Finding]:
    device = json.loads(store.path(
        f"devices/{board['device'].lower()}.json").read_text(encoding="utf-8"))
    name, out = device["device"]["name"], []
    try:
        bench.load(key)
        if "reset" in kinds:
            sweep.sweep_reset(bench, key, device, out)
        if "mask" in kinds:
            sweep.sweep_mask(bench, key, device, out)
    except sweep.Dead as exc:
        out.append(sweep.Finding("crash", key, name, "", "", str(exc)[:300]))
        return out
    if "fuzz" in kinds and writes:
        ops = sweep.fuzz_ops(device, key, seed, writes)
        mark = bench.log_size()
        hello = tiny.hello_of(board)
        try:
            if hello:
                parked = bench.home / f"parked-{key}.elf"
                parked.write_bytes(parked_image(hello))
                bench.load(key, parked)
            else:
                bench.load(key)
            for op in ops:
                if op[0] == "w":
                    bench.write(op[1], op[2], op[3])
                elif op[0] == "r":
                    bench.read(op[1], op[2])
                else:
                    bench.step(op[1])
            fatal = FATAL.search(bench.log_since(mark))
            if fatal:
                raise sweep.Dead(bench.log_since(mark)[fatal.start():][:200])
        except sweep.Dead as exc:
            kind = "hang" if "no answer" in str(exc) else "crash"
            tail = [op for op in ops if op[0] == "w"][-6:]
            out.append(sweep.Finding(
                kind, key, name, tail[-1][4].split(".")[0] if tail else "",
                tail[-1][4] if tail else "",
                f"seed {seed}: {str(exc)[:200]} after "
                f"{sweep.describe(tail)}"))
    return out


def run(keys: list[str] | None = None, seed: int = 1, writes: int = 0,
        kinds=("reset", "mask"), home: Path | None = None,
        log=lambda *_: None) -> list[sweep.Finding]:
    """sweep.run on Renode, every board in one Renode."""
    found = renode_boards()
    chosen = {k: b for k, b in sorted(found.items()) if not keys or k in keys}
    out: list[sweep.Finding] = []
    with tempfile.TemporaryDirectory(prefix="pp-renode-sweep-",
                                     dir=home, ignore_cleanup_errors=True) as d:
        bench = Bench(sorted(chosen), Path(d))
        out += [sweep.Finding("crash", k, chosen[k]["device"], "", "",
                              f"no platform: {why}")
                for k, why in bench.unbuilt.items()]
        bench.start()
        try:
            for key, board in chosen.items():
                if key in bench.unbuilt:
                    continue
                t0 = time.monotonic()
                try:
                    got = sweep_board(bench, key, board, kinds, seed, writes)
                except sweep.Dead as exc:
                    got = [sweep.Finding("crash", key, board["device"], "",
                                         "", str(exc)[:300])]
                bench.recover()
                out += got
                log(f"{key}: {len(got)} findings, "
                    f"{time.monotonic() - t0:.0f} s")
        finally:
            bench.close()
    return out


def loaded(findings: list[sweep.Finding],
           boards: list[str] | None = None) -> list[str]:
    """Of @boards swept on Renode (default: those with findings), the ones
    whose platform loaded: no death outside a register (a fuzz death
    names one; a platform that does not load names none)."""
    swept = set(boards) if boards else {f.board for f in findings}
    dead = {f.board for f in findings
            if f.kind in ("crash", "hang") and not f.ip}
    return sorted(swept - dead)


def versus(renode: list[sweep.Finding], qemu: list[sweep.Finding]) -> str:
    """Every register the two engines read differently, board by board:
    pp-qemu's models are the model of record, so a line here is Renode's
    to explain (or a QEMU bug to show with evidence)."""
    boards = set(loaded(renode))
    r = {(f.board, f.detail) for f in renode if f.board in boards}
    q = {(f.board, f.detail) for f in qemu if f.board in boards}
    lines = [f"  renode only  {b:16} {d}" for b, d in sorted(r - q)]
    lines += [f"  qemu only    {b:16} {d}" for b, d in sorted(q - r)]
    lines.append(f"{len(r & q)} findings on both, {len(r - q)} on Renode "
                 f"only, {len(q - r)} on QEMU only")
    return "\n".join(lines)

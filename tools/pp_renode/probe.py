# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Probed pads on Renode (renode/pic16): a firmware run with a logic
analyzer's pads, as tools/instruments/wire.run_probed() does on pp-qemu.

The platform's port records every pad edge in virtual time (the event
recorder; PP_Pic16Port.Record/TakeRecords) and its serial models draw
their frames on probed pads bit by bit; the console UART's characters
come with the time each went into the shift register (TakeSent). Only
platforms with a recorder (Platform.recorder: the PIC16 kits) can.

    run = run_probed(elf, "dm164144", ["RB4"], seconds=1.0)
    run.pad("RB4")      # {"level": at 0, "edges": [(t_ns, level)], "busy": []}
    run.uart_tx()       # the console's bytes
"""

from __future__ import annotations

import asyncio
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .assembly import prelude
from .platform import generate
from .run import _monitor_path, find_renode, own_config
from .session import Monitor, _connect, _free_port


@dataclass
class ProbedRun:
    now_ns: int
    levels: dict[str, int]                      # every pad at the start
    edges: dict[str, list] = field(default_factory=dict)
    sent: list[tuple[int, int]] = field(default_factory=list)  # console (t, byte)
    log: str = ""

    def pad(self, name: str) -> dict:
        return {"level": self.levels.get(name, 0), "edges": self.edges.get(name, []),
                "busy": []}

    def uart_tx(self) -> bytes:
        return bytes(b for _, b in self.sent)


def parse_records(text: str, edges: dict[str, list]) -> None:
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[0].isdigit():
            edges.setdefault(parts[1], []).append((int(parts[0]), int(parts[2])))


async def _run(elf: Path, board: str, probes: list[str], seconds: float,
               step_s: float, out: Path) -> ProbedRun:
    plat = generate(board, out / "plat")
    if not plat.recorder:
        raise ValueError(f"{board}: its Renode platform has no event recorder")
    port = _free_port()
    log = out / "renode.log"
    resc = out / "probe.resc"
    resc.write_text("\n".join(
        prelude(plat.models, out)[0] + [
            f"logFile @{_monitor_path(log)} true",
            f'mach create "{board}"',
            f"machine LoadPlatformDescription @{_monitor_path(plat.repl)}",
            *plat.setup, *plat.load(elf),
            f'sysbus.{plat.port} Probe "{",".join(probes)}"',
            f"sysbus.{plat.port} Record true", ""]), encoding="utf-8")
    proc = await asyncio.create_subprocess_exec(
        str(find_renode()), "--disable-gui", "--plain", "--port", str(port),
        *own_config(out), _monitor_path(resc), stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    try:
        reader, writer = await _connect(port, proc, "monitor")
        mon = Monitor(reader, writer, board)
        await asyncio.wait_for(mon.wait_prompt(), 180)
        levels = {}
        for line in (await mon.execute(f"sysbus.{plat.port} Levels")).splitlines():
            parts = line.split()
            if len(parts) == 2:
                levels[parts[0]] = int(parts[1])
        run = ProbedRun(0, levels)
        steps = max(1, int(round(seconds / step_s)))
        for _ in range(steps):
            await asyncio.wait_for(mon.execute(f'emulation RunFor "{step_s:.9f}"'), 600)
            parse_records(await mon.execute(f"sysbus.{plat.port} TakeRecords"), run.edges)
            for line in (await mon.execute(f"sysbus.{plat.console} TakeSent")).splitlines():
                parts = line.split()
                if len(parts) == 2 and parts[0].isdigit():
                    run.sent.append((int(parts[0]), int(parts[1])))
        run.now_ns = int(round(steps * step_s * 1e9))
        writer.write(b"quit\n")
        await writer.drain()
        await asyncio.wait_for(proc.wait(), 20)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    run.log = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
    return run


def run_probed(elf: Path, board: str, probes: list[str], *, seconds: float = 1.0,
               step_s: float = 0.1, out: Path | None = None) -> ProbedRun:
    """Run @elf on @board's Renode platform for @seconds of virtual time
    with @probes ("RB4") probed: their edges and the console's bytes."""
    out = Path(out or tempfile.mkdtemp(prefix="pp-renode-probe-"))
    out.mkdir(parents=True, exist_ok=True)
    return asyncio.run(_run(Path(elf), board, probes, seconds, step_s, out))

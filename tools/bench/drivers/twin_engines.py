# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The engines behind the twin backend: pp-qemu and Renode.

The twin instrument (twin.py) is engine-neutral: it asks an engine to run
an ELF for a span of virtual time and gets back a RunData, the same shape
from both:

- pad(name): the pad's level at the start and its changes (t ns, level);
- console: the console UART's characters, (t ns, byte);
- resolution_ns: how exact a pad edge's time is;
- features: what this engine can and cannot show.

QEMU (pp-qemu) runs with the captured pads probed: serial models draw their
frames on them bit by bit, and the event recorder sends every edge, exact
to the instruction (-icount; 16 ns at shift 4). Its console comes from the
recorder's UART_TX records of the board's VCOM UART. A SPICE circuit can
run alongside (tools/pp_analog).

Renode runs the board's generated platform (tools/pp_renode), stepped from
its monitor in fixed slices of virtual time (emulation RunFor), reading the
PORT's pad levels (PP_Port.State) and the console's bytes after each slice.
So a pad's edges are known to one slice (resolution_ns = the step), and
what a pad does inside a slice is not seen. Renode's serial models do not
draw frames on pads: no probed-pad waveforms, so a UART, SPI or I2C line
cannot be captured or decoded from its pads there, only the console's
bytes. No circuit co-simulation either. These are features["pad_waveforms"]
and features["cosim"]: false, and the twin raises Unsupported for them
rather than return a flat line. renode/mips: the exception is a platform
that probes (tools.pp_renode.platform.pad_waveforms(): the PIC32MX470
Curiosity). There the captured pads are probed on the PORT (PP_Port.Probe),
which records each of their edges at its virtual time (Edges(), read after
each step; exact to an instruction at the CPU's rate), and the UARTs draw
their frames on the pads PPS gives them, as pp-qemu's do.

renode/pic16: a platform with an event recorder (Platform.recorder: the
PIC16 kits) has its port record every pad edge in virtual time and its
serial models draw their frames on the captured pads (probed), as pp-qemu
does: pads come back edge by edge, exact to the nanosecond, the console
with each character's own time, and features["pad_waveforms"] is true.

choose() picks the engine for a kit: the "engine" option ("qemu",
"renode", "auto"); with "auto" ($PP_TWIN_ENGINE, else board.json
"engine", else renode): Renode first, with QEMU as the fallback when
Renode is unavailable for a board.
"""

from __future__ import annotations

import asyncio
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from tools.instruments import wire
from tools.pp.qemu import QemuNotFound

from ..capabilities import InstrumentError, Unsupported

ENGINES = ("qemu", "renode")
VCOM = re.compile(r"^\s*(\w+)\s*\(([A-Z]{1,2}\d+)/")
# renode/mips: PP_Port.Edges(), "t_ns pin level" a line
EDGE = re.compile(r"^\s*(\d+) (\d+) ([01])\s*$", re.M)


def vcom(board: dict | None) -> tuple[str | None, str | None]:
    """(the console UART's name, its TX pad) from board.json "vcom", e.g.
    "SERCOM0 (PA06/PA07), EDBG virtual COM port" -> ("SERCOM0", "PA06")."""
    m = VCOM.match((board or {}).get("vcom", ""))
    return (m.group(1), m.group(2)) if m else (None, None)


@dataclass
class RunData:
    engine: str
    now_ns: int
    resolution_ns: float
    pads: dict[str, dict] = field(default_factory=dict)
    console: list[tuple[int, int]] = field(default_factory=list)
    cosim: list = field(default_factory=list)
    probed: object = None           # QEMU: the ProbedRun

    def pad(self, name: str) -> dict:
        """{"level": level at 0, "edges": [(t ns, level)], "busy": [...]}"""
        if self.probed is not None:
            return self.probed.pad(name)
        if name not in self.pads:
            raise Unsupported(f"{self.engine}: pad {name} was not watched")
        return self.pads[name]


class QemuEngine:
    name = "qemu"
    features = {"pad_waveforms": True, "pad_edges": "every edge",
                "console": True, "cosim": True}

    def __init__(self, tw):
        self.tw = tw

    def available(self) -> tuple[bool, str]:
        if not self.tw.machine:
            return False, "no QEMU machine for this board"
        return True, ""

    def resolution_ns(self) -> float:
        return 2 ** self.tw.shift

    def run(self, elf: Path, pads: list[str], span_s: float, stop) -> RunData:
        tw = self.tw
        host, extra = None, []
        cosim: list = []
        try:
            if tw.options.get("circuit"):
                from tools.pp_analog.launch import HostProcess
                host = HostProcess(tw.options["circuit"], on_state=lambda t, avg:
                                   cosim.append((t, avg)))
                extra = host.qemu_args()
            workdir = tw.options.get("workdir") or tempfile.mkdtemp(
                prefix="pp-bench-twin-")
            run = wire.run_probed(
                elf, tw.machine, pads, until=None,
                timeout_s=float(tw.options.get("timeout_s", 120.0)),
                icount=f"shift={tw.shift},sleep=off", extra=extra,
                workdir=workdir, virtual_s=span_s, stop=stop)
        except (QemuNotFound, RuntimeError, OSError) as e:
            raise InstrumentError(f"twin (QEMU) run failed: {e}") from None
        finally:
            if host is not None:
                host.finish(timeout=5)
        console = []
        uart, _ = vcom(tw.board)
        if uart:
            from tools.pp import trace
            src = run.store.source(uart)
            if src is not None:
                w = run.store.window(run.store.start, run.store.now)
                console = [(r[0], r[3] & 0xFF)
                           for r in w.of(src, (trace.UART_TX,))]
        return RunData("qemu", run.store.now, self.resolution_ns(),
                       console=console, cosim=cosim, probed=run)


class RenodeEngine:
    name = "renode"
    features = {"pad_waveforms": False, "pad_edges": "sampled each step",
                "console": True, "cosim": False}
    # renode/mips: a platform whose PORT records probed pads and whose UARTs
    # draw their frames on them (the PIC32MX470 Curiosity)
    probed_features = {"pad_waveforms": True, "pad_edges": "every edge",
                       "console": True, "cosim": False}

    def __init__(self, tw):
        self.tw = tw
        self.step_s = float(tw.options.get("renode_step_s", 1e-3))
        # renode/pic16: the recorder's edges and frames on probed pads
        # (has_recorder()); renode/mips: the PORT's probes (pad_waveforms())
        self.probes = False
        if tw.board:
            try:
                from tools.pp_renode.platform import pad_waveforms
                self.probes = pad_waveforms(tw.board["id"])
            except (ImportError, OSError, KeyError, ValueError):
                self.probes = False
        if self.probes or self._recorder():
            self.features = dict(self.probed_features)
        self._resolution_ns: float | None = None

    def _recorder(self) -> bool:
        """renode/pic16: whether the board's platform has the recorder"""
        try:
            from tools.pp_renode.platform import has_recorder
        except ImportError:
            return False
        return bool(self.tw.board) and has_recorder(self.tw.board.get("device", ""))

    def available(self) -> tuple[bool, str]:
        try:
            from tools.pp_renode.session import available
        except ImportError:
            return False, "the Renode tools are not installed"
        if not self.tw.board:
            return False, "Renode needs a board (board.json)"
        if not available(self.tw.board):
            return False, ("Renode is not installed, or has no CPU or "
                           "console for this board")
        return True, ""

    def resolution_ns(self) -> float:
        """A pad's edge to a step; on a probing platform, to an instruction
        at the CPU's rate (the PORT says, once a run has started); with the
        recorder (renode/pic16), to the nanosecond."""
        if self.probes and self._resolution_ns is not None:
            return self._resolution_ns
        if self.features["pad_waveforms"] and not self.probes:
            return 1.0
        return self.step_s * 1e9

    def run(self, elf: Path, pads: list[str], span_s: float, stop) -> RunData:
        if self.tw.options.get("circuit"):
            raise Unsupported("the circuit co-simulation runs on QEMU only")
        try:
            return asyncio.run(self._run(elf, pads, span_s, stop))
        except (OSError, RuntimeError, asyncio.TimeoutError) as e:
            raise InstrumentError(f"twin (Renode) run failed: {e}") from None

    async def _run(self, elf, pads, span_s, stop) -> RunData:
        from tools.pp_renode.assembly import prelude
        from tools.pp_renode.platform import generate
        from tools.pp_renode.run import _monitor_path, find_renode, own_config
        from tools.pp_renode.session import (HEX3, Monitor, _connect,
                                             _free_port)
        board = self.tw.board
        out = Path(tempfile.mkdtemp(prefix="pp-bench-renode-"))
        plat = generate(board["id"], out, elf=elf)
        if not plat.console or not plat.port:
            raise Unsupported(f"{board['id']}: no console or PORT on Renode")
        mport, uport = _free_port(), _free_port()
        rec = plat.recorder         # renode/pic16
        resc = out / "bench.resc"
        resc.write_text("\n".join(
            prelude(plat.models, out)[0] + [
                f'mach create "{board["id"]}"',
                f"machine LoadPlatformDescription @{_monitor_path(plat.repl)}",
                *plat.setup, *plat.load(elf),
                *([f'sysbus.{plat.port} Probe "{",".join(pads)}"',
                   f"sysbus.{plat.port} Record true"] if rec else []),
                f'emulation CreateServerSocketTerminal {uport} "vcom" false',
                f"connector Connect sysbus.{plat.console} vcom", ""]),
            encoding="utf-8")
        proc = await asyncio.create_subprocess_exec(
            str(find_renode()), "--disable-gui", "--plain", "--port",
            str(mport), *own_config(out), _monitor_path(resc),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL)
        log = self.tw.log
        try:
            r, w = await _connect(mport, proc, "monitor")
            mon = Monitor(r, w, board["id"])
            await asyncio.wait_for(mon.wait_prompt(), 180)
            # Keep the writer: dropping it closes the socket
            ureader, uwriter = await _connect(uport, proc, "console")
            groups = {}
            want = {p: (ord(p[1].upper()) - ord("A"), int(p[2:])) for p in pads}

            async def levels() -> dict[str, int]:
                text = await mon.execute(f"sysbus.{plat.port} State")
                g = [int(m.group(2), 16) for m in HEX3.finditer(text)]
                return {p: (g[gi] >> n) & 1 if gi < len(g) else 0
                        for p, (gi, n) in want.items()}
            start = await levels()
            for p, lv in start.items():
                groups[p] = {"level": lv, "edges": [], "busy": []}
            if rec:
                # renode/pic16: the recorder's levels at the start
                from tools.pp_renode.probe import parse_records
                for line in (await mon.execute(
                        f"sysbus.{plat.port} Levels")).splitlines():
                    pad_lv = line.split()
                    if len(pad_lv) == 2 and pad_lv[0] in groups:
                        groups[pad_lv[0]]["level"] = int(pad_lv[1])
            # renode/mips: probe the pads, so the PORT records every edge of
            # them at its virtual time and the UARTs draw their frames
            pin_of = {gi * 32 + n: p for p, (gi, n) in want.items()}
            if self.probes:
                for pin in pin_of:
                    await mon.execute(f"sysbus.{plat.port} Probe {pin}")
                text = await mon.execute(
                    f"sysbus.{plat.port} EdgeResolutionNs")
                m = re.search(r"\d+(?:\.\d+)?", text)
                self._resolution_ns = float(m.group(0)) if m else None

            async def probed_edges() -> None:
                text = await mon.execute(f"sysbus.{plat.port} Edges")
                for m in EDGE.finditer(text):
                    p = pin_of.get(int(m.group(2)))
                    if p is not None:
                        groups[p]["edges"].append((int(m.group(1)),
                                                   int(m.group(3))))
            console: list[tuple[int, int]] = []
            # renode/pic16: the recorder keeps every edge; a step is how often
            # a stop is seen
            step_s = max(self.step_s, 0.05) if rec else self.step_s
            step_ns = int(round(step_s * 1e9))
            t = 0
            steps = max(1, int(round(span_s / step_s)))
            log("api", f"renode: {steps} steps of {step_s:g} s, "
                f"pads {','.join(pads) or '-'}")
            for _ in range(steps):
                if stop.is_set():
                    break
                await mon.execute(f'emulation RunFor "{step_s:.9f}"')
                t += step_ns
                if rec:
                    # renode/pic16: every edge, and each character's time
                    edges: dict = {}
                    parse_records(await mon.execute(
                        f"sysbus.{plat.port} TakeRecords"), edges)
                    for p in groups:
                        groups[p]["edges"] += edges.get(p, [])
                    for line in (await mon.execute(
                            f"sysbus.{plat.console} TakeSent")).splitlines():
                        tb = line.split()
                        if len(tb) == 2 and tb[0].isdigit():
                            console.append((int(tb[0]), int(tb[1])))
                    continue
                if self.probes:
                    await probed_edges()
                for p, lv in ([] if self.probes else
                              (await levels()).items()):
                    g = groups[p]
                    last = g["edges"][-1][1] if g["edges"] else g["level"]
                    if lv != last:
                        g["edges"].append((t, lv))
                while True:
                    try:
                        data = await asyncio.wait_for(ureader.read(4096),
                                                      0.001)
                    except asyncio.TimeoutError:
                        break
                    if not data:
                        break
                    console += [(t, b) for b in data]
            w.write(b"quit\n")
            await w.drain()
            await asyncio.wait_for(proc.wait(), 10)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        return RunData("renode", t, self.resolution_ns(), groups, console)


def choose(tw) -> tuple[object, str]:
    """The engine for @tw (a TwinInstrument) and why."""
    wanted = (tw.options.get("engine") or "auto").lower()
    if wanted not in ENGINES + ("auto",):
        raise InstrumentError(f"engine {wanted!r}: qemu, renode or auto")
    if wanted != "auto":
        eng = (QemuEngine if wanted == "qemu" else RenodeEngine)(tw)
        ok, why = eng.available()
        if not ok:
            raise InstrumentError(f"the twin cannot run on {wanted}: {why}")
        return eng, f"{wanted} (asked for)"
    pick = (os.environ.get("PP_TWIN_ENGINE") or
            (tw.board or {}).get("engine") or
            ((tw.board or {}).get("kit") or {}).get("engine") or "renode").lower()
    if pick == "renode":
        eng = RenodeEngine(tw)
        ok, why = eng.available()
        if ok:
            return eng, "renode (preferred engine)"
        q = QemuEngine(tw)
        if q.available()[0]:
            return q, f"qemu (fallback: {why})"
        raise InstrumentError(f"no engine for this board: {why}")
    return QemuEngine(tw), "qemu"

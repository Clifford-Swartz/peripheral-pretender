# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The twin as an instrument: logic analyzer, scope, meter, supply and
programmer for every net of the board, behind the same calls as a bench.

- Programming stores the ELF; running starts pp-qemu on the board's
  machine with the captured pads probed (`-global pp-trace.probe=...`,
  tools/instruments/wire.py), so the serial models draw their frames on
  them bit by bit, and the event recorder sends every edge.
- Time is the twin's virtual time from reset, deterministic
  (-icount shift=4 by default: 16 ns an instruction, which is also each
  edge's resolution). A capture of T seconds runs the firmware T seconds
  of virtual time from reset; a capture armed with a trigger runs until
  the trigger (at most trigger_timeout_s more) and puts it at 0.
- Analog: a pad is drawn at its ideal logic levels (0 V and the board's
  VDD; no edge rate, no load, no noise) and a rail at its nominal voltage.
  With a circuit (options "circuit": a SPICE netlist, tools/pp_analog),
  a pad the circuit has comes from the co-simulation instead: ngspice's
  node voltage, averaged over about 1/30 s of host time per sample. That
  is right for DC levels and slow signals, not for edges.
- The supply is virtual: settings go through the same safety checks as a
  bench's and are recorded, but the twin runs at its own VDD.

Options (bench file or Bench.twin()): board (an id), machine (else the
board's), icount_shift (4), timeout_s (wall seconds a run may take, 120),
trigger_timeout_s (1.0), circuit, vdd (else board.json "vdd", else 3.3),
workdir.
"""

from __future__ import annotations

import bisect
import math
import tempfile
import threading
from pathlib import Path

from tools.instruments import wire
from tools.pp.qemu import QemuNotFound

from .. import vocabulary as v
from ..benchfile import board_pads, board_rails, read_board
from ..capabilities import (Instrument, InstrumentError, LogicAnalyzer,
                            Meter, PowerSupply, Programmer, Scope,
                            Unsupported)
from ..results import AnalogTrace, DigitalTrace, Measurement

MAX_SAMPLES = 1_000_000


def _pad(net: str) -> str:
    return net.split(":", 1)[1] if net.startswith("pin:") else net


class TwinInstrument(Instrument, LogicAnalyzer, Scope, Meter, PowerSupply,
                     Programmer):
    driver = "twin"
    description = "The digital twin (pp-qemu): every pad and rail of the board"

    def __init__(self, id="twin", **kw):
        super().__init__(id, **kw)
        o = self.options
        self.board = read_board(o["board"]) if o.get("board") else None
        self.machine = o.get("machine") or (self.board or {}).get("machine")
        self.shift = int(o.get("icount_shift", 4))
        self.vdd = float(o.get("vdd") or (self.board or {}).get("vdd") or 3.3)
        self.elf: Path | None = None
        self._logic: dict | None = None     # {"channels", "duration", "trigger"}
        self._analog: dict | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._result = None                 # ProbedRun
        self._error: Exception | None = None
        self._cosim: list[tuple[float, dict]] = []
        self._supply: dict[str, dict] = {}
        self.halted = True

    # -- what it has --------------------------------------------------------------

    def identify(self):
        return {"manufacturer": "Peripheral Pretender", "model": "pp-qemu twin",
                "serial": self.machine or "", "firmware": ""}

    def channels(self, capability):
        pads = sorted(board_pads(self.board)) if self.board else []
        rails = sorted(board_rails(self.board))
        if capability in (v.LOGIC,):
            return [f"pin:{p}" for p in pads]
        if capability in (v.SCOPE, v.MEASURE):
            return [f"pin:{p}" for p in pads] + [f"rail:{r}" for r in rails]
        if capability == v.SUPPLY:
            return [f"rail:{r}" for r in rails if r != "GND"]
        if capability == v.PROGRAMMER:
            return ["target"]
        return []

    def accepts(self, channel: str) -> bool:
        """The twin takes any pad or rail net, known to the board or not."""
        return channel.startswith(("pin:", "rail:", "target"))

    def describe(self):
        return {**super().describe(), "machine": self.machine,
                "virtual_time": f"-icount shift={self.shift}",
                "vdd": self.vdd}

    # -- programmer ---------------------------------------------------------------

    def program(self, image):
        image = Path(image)
        if not image.is_file():
            raise InstrumentError(f"no firmware image {image}")
        self.reset(halt=True)
        self.elf = image
        self.log("api", f"program {image}")

    def reset(self, halt=False):
        if self._thread is not None:
            self._stop.set()
            self._thread.join()
        self._thread, self._result, self._error = None, None, None
        self._stop = threading.Event()
        self.halted = True
        self.log("api", f"reset{' halt' if halt else ''}")
        if not halt:
            self.run()

    def run(self):
        if self.elf is None:
            raise InstrumentError("the twin has no firmware: program it first")
        if not self.machine:
            raise InstrumentError("the twin has no machine: give a board or "
                                  "a machine")
        if self._thread is not None:
            return                          # already running from reset
        armed = [x for x in (self._logic, self._analog) if x]
        pads = sorted({_pad(c) for x in armed for c in x["channels"]
                       if c.startswith("pin:")})
        span = max([x["duration"] for x in armed] or
                   [float(self.options.get("run_s", 1.0))])
        if any(x.get("trigger") for x in armed):
            span += float(self.options.get("trigger_timeout_s", 1.0))
        self.halted = False
        self.log("api", f"run {self.elf.name} on {self.machine} for "
                 f"{span:g} s virtual, probes {','.join(pads) or '-'}")
        self._thread = threading.Thread(target=self._run, args=(pads, span),
                                        daemon=True)
        self._thread.start()

    def halt(self):
        self._stop.set()
        self.log("api", "halt")

    def _run(self, pads: list[str], span: float) -> None:
        host = None
        extra = []
        try:
            if self.options.get("circuit"):
                from tools.pp_analog.launch import HostProcess
                self._cosim = []
                host = HostProcess(self.options["circuit"],
                                   on_state=lambda t, avg:
                                   self._cosim.append((t, avg)))
                extra = host.qemu_args()
            workdir = self.options.get("workdir") or tempfile.mkdtemp(
                prefix="pp-bench-twin-")
            self._result = wire.run_probed(
                self.elf, self.machine, pads or ["PA00"], until=None,
                timeout_s=float(self.options.get("timeout_s", 120.0)),
                icount=f"shift={self.shift},sleep=off", extra=extra,
                workdir=workdir, virtual_s=span, stop=self._stop)
        except (QemuNotFound, RuntimeError, OSError) as e:
            self._error = e
        finally:
            if host is not None:
                host.finish(timeout=5)
            self.halted = True

    def _wait(self, timeout_s: float):
        if self._thread is None:
            # The twin records from reset: a capture with no run runs one
            self.run()
        self._thread.join(timeout_s)
        if self._thread.is_alive():
            self._stop.set()
            self._thread.join()
        if self._error is not None:
            raise InstrumentError(f"twin run failed: {self._error}")
        if self._result is None:
            raise InstrumentError("the twin run produced nothing")
        return self._result

    # -- logic --------------------------------------------------------------------

    def start_logic(self, channels, *, duration_s, sample_rate_hz=None,
                    threshold_v=None, trigger=None):
        bad = [c for c in channels if not c.startswith("pin:")]
        if bad:
            raise Unsupported(f"the twin captures pads (pin:...), not "
                              f"{', '.join(bad)}")
        self._logic = {"channels": list(channels), "duration": duration_s,
                       "trigger": trigger}
        self.log("api", f"start_logic {','.join(channels)} {duration_s:g} s")

    def _window(self, req: dict, run) -> tuple[float, float, float]:
        """(t0, t1, shift) in seconds of the requested window."""
        d = req["duration"]
        trig = req.get("trigger")
        if not trig:
            return 0.0, d, 0.0
        pad = _pad(trig.source)
        info = run.pad(pad)
        want = {"rising": (1,), "falling": (0,), "either": (0, 1)}[trig.edge]
        level = info["level"]
        for t, lv in info["edges"]:
            if lv != level and lv in want:
                tt = t / 1e9
                t0 = tt - trig.position * d
                return t0, t0 + d, -tt
            level = lv
        raise InstrumentError(f"no {trig.edge} edge on {pad}: the trigger "
                              "never came")

    def _trace(self, run, pad: str, t0: float, t1: float, shift: float
               ) -> DigitalTrace:
        info = run.pad(pad)
        level = info["level"] if info["level"] is not None else 0
        edges = []
        for t, lv in info["edges"]:
            ts = t / 1e9
            if ts <= t0:
                level = lv
                continue
            if ts > t1:
                break
            if lv != (edges[-1][1] if edges else level):
                edges.append((ts + shift, lv))
        gaps = [(a / 1e9 + shift, b / 1e9 + shift) for a, b, *_ in info["busy"]
                if b / 1e9 > t0 and a / 1e9 < t1]
        return DigitalTrace(level, edges, t0 + shift, t1 + shift,
                            resolution_s=2 ** self.shift * 1e-9, gaps=gaps)

    def fetch_logic(self, timeout_s=60.0):
        if not self._logic:
            raise InstrumentError("no logic capture armed")
        req, self._logic = self._logic, None
        run = self._wait(timeout_s)
        t0, t1, shift = self._window(req, run)
        if run.store.now / 1e9 < t1:
            self.log("api", f"run ended at {run.store.now / 1e9:g} s virtual, "
                     f"before {t1:g} s")
        return {c: self._trace(run, _pad(c), t0, t1, shift)
                for c in req["channels"]}

    # -- analog --------------------------------------------------------------------

    def start_analog(self, channels, *, duration_s, sample_rate_hz=None,
                     trigger=None):
        self._analog = {"channels": dict(channels), "duration": duration_s,
                        "trigger": trigger, "rate": sample_rate_hz}
        self.log("api", f"start_analog {','.join(channels)} {duration_s:g} s")

    def _rail_v(self, channel: str) -> float:
        name = channel.split(":", 1)[1]
        if name == "GND":
            return 0.0
        if name == "5V":
            return 5.0
        return self.vdd

    def _cosim_values(self, pad: str):
        keys = (pad.lower(), f"v({pad.lower()})")
        pts = [(t, next((avg[k] for k in keys if k in avg), None))
               for t, avg in self._cosim]
        return [(t, x) for t, x in pts if x is not None]

    def fetch_analog(self, timeout_s=60.0):
        if not self._analog:
            raise InstrumentError("no analog capture armed")
        req, self._analog = self._analog, None
        need_run = any(c.startswith("pin:") for c in req["channels"])
        run = self._wait(timeout_s) if need_run else None
        t0, t1, shift = self._window(req, run) if run else \
            (0.0, req["duration"], 0.0)
        rate = req["rate"] or 1e8
        n = max(2, min(MAX_SAMPLES, int((t1 - t0) * rate) + 1))
        dt = (t1 - t0) / (n - 1)
        out = {}
        for ch in req["channels"]:
            if ch.startswith("rail:"):
                out[ch] = AnalogTrace.from_values(
                    t0 + shift, dt, [self._rail_v(ch)] * n, resolution=1e-3,
                    note="nominal rail voltage (model)")
                continue
            pad = _pad(ch)
            pts = self._cosim_values(pad) if self._cosim else []
            if pts:
                times = [p[0] for p in pts]
                vals = []
                for k in range(n):
                    i = bisect.bisect_right(times, t0 + k * dt)
                    vals.append(pts[max(0, i - 1)][1])
                out[ch] = AnalogTrace.from_values(
                    t0 + shift, dt, vals, resolution=1e-4,
                    note="co-simulation (ngspice): node voltage averaged "
                         "over ~1/30 s of host time per point")
                continue
            tr = self._trace(run, pad, t0, t1, 0.0)
            times = [t for t, _ in tr.edges]
            vals = []
            for k in range(n):
                i = bisect.bisect_right(times, t0 + k * dt)
                lv = tr.edges[i - 1][1] if i else tr.initial
                vals.append(self.vdd if lv else 0.0)
            out[ch] = AnalogTrace.from_values(
                t0 + shift, dt, vals, resolution=1e-3,
                note="ideal logic levels: no edge rate, load or noise")
        return out

    # -- meter: rails, and circuit nodes ------------------------------------------------

    quantities = ("voltage_dc",)

    def measure(self, channel, quantity, **settings):
        if quantity != "voltage_dc":
            raise Unsupported(f"the twin computes {quantity} from a capture")
        if channel.startswith("rail:"):
            return Measurement("voltage_dc", self._rail_v(channel), "V",
                               channel, 0.0, self.id, "model",
                               note="nominal rail voltage")
        pts = self._cosim_values(_pad(channel)) if self._cosim else []
        if not pts:
            raise Unsupported(f"{channel}: no circuit node (computed from "
                              "a capture instead)")
        vals = [x for _, x in pts]
        return Measurement("voltage_dc", sum(vals) / len(vals), "V", channel,
                           None, self.id, "model",
                           note="co-simulation average over the last run")

    # -- the virtual supply ----------------------------------------------------------

    def _rail(self, channel):
        return self._supply.setdefault(channel, {"volts": 0.0, "amps": 0.0,
                                                 "on": False})

    def set_voltage(self, channel, volts):
        self._rail(channel)["volts"] = volts
        self.log("api", f"supply {channel} {volts:g} V (virtual)")

    def set_current_limit(self, channel, amps):
        self._rail(channel)["amps"] = amps
        self.log("api", f"supply {channel} limit {amps:g} A (virtual)")

    def set_supply_output(self, channel, on):
        self._rail(channel)["on"] = bool(on)
        self.log("api", f"supply {channel} {'on' if on else 'off'} (virtual)")

    def supply_output(self, channel):
        return self._rail(channel)["on"]

    def measure_voltage(self, channel):
        r = self._rail(channel)
        return Measurement("voltage_dc", r["volts"] if r["on"] else 0.0, "V",
                           channel, 0.0, self.id, "model",
                           note="virtual supply: the twin runs at its own VDD")

    def measure_current(self, channel):
        return Measurement("current_dc", math.nan, "A", channel, None, self.id,
                           "model", note="the twin does not model supply "
                           "current")

# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The twin as an instrument: logic analyzer, scope, meter, supply and
programmer for every net of the board, behind the same calls as a bench.

Engine-neutral: the engine (twin_engines.py) is pp-qemu or Renode, chosen
per kit (option "engine": qemu, renode, auto). What differs is in
features (describe() lists them):

- QEMU: the captured pads are probed (`-global pp-trace.probe=...`), so
  the serial models draw their frames on them bit by bit and the recorder
  sends every edge, exact to the instruction (-icount shift=4: 16 ns).
- Renode: pad levels are read from its PORT model after each step of
  virtual time (renode_step_s, 1 ms by default), so an edge is known to a
  step; its serial models draw nothing on pads, so a serial line cannot be
  captured from its pads there (Unsupported, not a flat line). The
  console's bytes come from both, as console_frames(). renode/mips: on a
  platform that probes (the PIC32MX470 Curiosity), the captured pads are
  probed on Renode too: every edge at its virtual time, and the UARTs'
  frames drawn on the pads PPS gives them (features["pad_waveforms"]).

- Programming stores the ELF. Time is the twin's virtual time from reset.
  A capture of T seconds runs the firmware T seconds of virtual time from
  reset; a capture armed with a trigger runs until the trigger (at most
  trigger_timeout_s more) and puts it at 0.
- Analog: a pad is drawn at its ideal logic levels (0 V and the board's
  VDD; no edge rate, no load, no noise) and a rail at its nominal voltage.
  With a circuit (options "circuit": a SPICE netlist, tools/pp_analog),
  a pad the circuit has comes from the co-simulation instead: ngspice's
  node voltage, averaged over about 1/30 s of host time per sample. That
  is right for DC levels and slow signals, not for edges.
- The supply is virtual: settings go through the same safety checks as a
  bench's and are recorded, but the twin runs at its own VDD.

Options (bench file or Bench.twin()): board (an id), engine (auto),
machine (else the board's), icount_shift (4), renode_step_s (0.001),
timeout_s (wall seconds a QEMU run may take, 120), trigger_timeout_s (1.0),
circuit (QEMU), vdd (else board.json "vdd", else 3.3), workdir.
"""

from __future__ import annotations

import bisect
import math
import tempfile
import threading
from pathlib import Path

from .. import vocabulary as v
from ..benchfile import board_pads, board_rail, board_rails, read_board
from ..capabilities import (Instrument, InstrumentError, LogicAnalyzer,
                            Meter, PowerSupply, Programmer, Scope,
                            Unsupported)
from ..results import AnalogTrace, DigitalTrace, Frame, Measurement
from .twin_engines import choose, vcom

MAX_SAMPLES = 1_000_000


def _pad(net: str) -> str:
    return net.split(":", 1)[1] if net.startswith("pin:") else net


class TwinInstrument(Instrument, LogicAnalyzer, Scope, Meter, PowerSupply,
                     Programmer):
    driver = "twin"
    description = ("The digital twin (pp-qemu or Renode): every pad and "
                   "rail of the board")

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
        self._result = None                 # twin_engines.RunData
        self.engine, self.engine_why = choose(self)
        self._error: Exception | None = None
        self._supply: dict[str, dict] = {}
        self.halted = True
        self._run_s: float | None = None

    # -- what it has --------------------------------------------------------------

    def identify(self):
        return {"manufacturer": "Peripheral Pretender",
                "model": f"{self.engine.name} twin",
                "serial": (self.board or {}).get("id") or self.machine or "",
                "firmware": ""}

    @property
    def features(self) -> dict:
        """What the engine can show: pad_waveforms (serial frames drawn on
        pads), pad_edges, console, cosim."""
        return dict(self.engine.features)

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
        return {**super().describe(), "engine": self.engine.name,
                "engine_choice": self.engine_why, "features": self.features,
                "machine": self.machine,
                "edge_resolution_ns": self.engine.resolution_ns(),
                "console_pad": vcom(self.board)[1], "vdd": self.vdd}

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
        if self._thread is not None:
            return                          # already running from reset
        armed = [x for x in (self._logic, self._analog) if x]
        pads = sorted({_pad(c) for x in armed for c in x["channels"]
                       if c.startswith("pin:")})
        span = max([x["duration"] for x in armed] +
                   [self._run_s or 0.0] or [float(self.options.get("run_s", 1.0))])
        span = span or float(self.options.get("run_s", 1.0))
        if any(x.get("trigger") for x in armed):
            span += float(self.options.get("trigger_timeout_s", 1.0))
        self.halted = False
        self.log("api", f"run {self.elf.name} on {self.engine.name} for "
                 f"{span:g} s virtual, probes {','.join(pads) or '-'}")
        self._thread = threading.Thread(target=self._run, args=(pads, span),
                                        daemon=True)
        self._thread.start()

    def halt(self):
        self._stop.set()
        self.log("api", "halt")

    def _run(self, pads: list[str], span: float) -> None:
        try:
            self._result = self.engine.run(self.elf, pads, span, self._stop)
        except Exception as e:          # reported by the fetch that waits
            self._error = e
        finally:
            self.halted = True

    def run_for(self, duration_s: float) -> None:
        """Run at least @duration_s of virtual time when run() starts,
        whatever is captured (the console, for one)."""
        self._run_s = duration_s

    def _wait(self, timeout_s: float):
        if self._thread is None:
            # The twin records from reset: a capture with no run runs one
            self.run()
        self._thread.join(timeout_s)
        if self._thread.is_alive():
            self._stop.set()
            self._thread.join()
        if self._error is not None:
            if isinstance(self._error, InstrumentError):
                raise self._error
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
        self._no_waveforms(channels)
        self._logic = {"channels": list(channels), "duration": duration_s,
                       "trigger": trigger}
        self.log("api", f"start_logic {','.join(channels)} {duration_s:g} s")

    def _no_waveforms(self, channels) -> None:
        """A serial line's pad on an engine that draws no frames on pads:
        refuse rather than return a flat line."""
        if self.engine.features["pad_waveforms"]:
            return
        tx = vcom(self.board)[1]
        serial = set(self.options.get("serial_pads") or []) | ({tx} if tx
                                                               else set())
        hit = [c for c in channels if _pad(c) in serial]
        if hit:
            raise Unsupported(
                f"{', '.join(hit)}: a serial line; the {self.engine.name} "
                "twin draws no frames on pads (probed-pad waveforms are QEMU "
                "only). Its bytes are in console_frames().")

    def console_frames(self, t0_s: float = 0.0, t1_s: float | None = None
                       ) -> list[Frame]:
        """The console UART's characters from the last run, each at the time
        the engine sent it (QEMU: the recorder's; Renode: the end of the step
        it came in)."""
        run = self._wait(60.0)
        return [Frame(t / 1e9, b, "data") for t, b in run.console
                if t / 1e9 >= t0_s and (t1_s is None or t / 1e9 <= t1_s)]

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
                            resolution_s=run.resolution_ns * 1e-9, gaps=gaps)

    def fetch_logic(self, timeout_s=60.0):
        if not self._logic:
            raise InstrumentError("no logic capture armed")
        req, self._logic = self._logic, None
        run = self._wait(timeout_s)
        t0, t1, shift = self._window(req, run)
        if run.now_ns / 1e9 < t1:
            self.log("api", f"run ended at {run.now_ns / 1e9:g} s virtual, "
                     f"before {t1:g} s")
        return {c: self._trace(run, _pad(c), t0, t1, shift)
                for c in req["channels"]}

    # -- analog --------------------------------------------------------------------

    def start_analog(self, channels, *, duration_s, sample_rate_hz=None,
                     trigger=None):
        self._no_waveforms([c for c in channels if c.startswith("pin:")])
        self._analog = {"channels": dict(channels), "duration": duration_s,
                        "trigger": trigger, "rate": sample_rate_hz}
        self.log("api", f"start_analog {','.join(channels)} {duration_s:g} s")

    def _rail_v(self, channel: str) -> float:
        name = channel.split(":", 1)[1]
        if name == "GND":
            return 0.0
        if name == "5V":
            return 5.0
        # A rail the board's power block gives a nominal voltage, other
        # than the MCU's own VDD, which is the twin's
        rail = board_rail(self.board, name)
        pins = ((self.board or {}).get("power") or {}).get("pins") or {}
        if rail and rail.get("nominal_v") is not None and \
                board_rail(self.board, pins.get("vdd_rail", "")) is not rail:
            return float(rail["nominal_v"])
        return self.vdd

    @property
    def _cosim(self) -> list:
        return self._result.cosim if self._result is not None else []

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

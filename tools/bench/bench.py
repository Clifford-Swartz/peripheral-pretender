# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""A bench: instruments wired to one board, behind calls that name nets.

    with Bench.load("desk.yaml") as b:              # every output off
        b.arm("rail:3V3")                           # a person may approve
        b.set_supply("rail:3V3", 3.3, 0.05, on=True)
        cap = b.capture_logic(["pin:PC0"], 0.05)    # edges per net
        frames = b.decode("uart", {"rx": "pin:PC0"}, {"baud": 115200},
                          capture=cap)
        freq = b.measure("pin:PB3", "frequency")
    # leaving the block (or an exception) turns every output off

Bench.twin("ev66e56a") is the same object over the twin: every pad and
rail of the board is wired to it, so the same calls run there.

Times: a capture's times are seconds on this bench's timeline. On the
twin that is virtual time from reset. On a bench it is host time since
the bench opened (or since mark_origin()), each instrument's capture
placed at the moment its start was sent (the capture began during that
call: the capture's meta gives the call's length as the offset's
uncertainty), except a triggered capture, whose trigger is at 0.
"""

from __future__ import annotations

import atexit
import time
import weakref
from pathlib import Path

from . import benchfile, decode as decoders, measure as measures, registry
from . import vocabulary as v
from .audit import AuditLog
from .benchfile import BenchSpec, Route
from .capabilities import (Instrument, InstrumentError, NotMeasurable,
                           Unsupported)
from .results import (AnalogCapture, DigitalTrace, Frames, LogicCapture,
                      Measurement)
from .safety import Guard, Limit, SafetyError


class BenchError(RuntimeError):
    """A call the bench cannot make (no instrument on that net...)."""


_OPEN: "weakref.WeakSet[Bench]" = weakref.WeakSet()


@atexit.register
def _all_off_at_exit() -> None:
    for b in list(_OPEN):
        b.close()


class Bench:
    def __init__(self, spec: BenchSpec, *, approver=None,
                 audit: AuditLog | None = None, dry_run: bool = False,
                 instruments: dict[str, Instrument] | None = None):
        self.spec = spec
        self.audit = audit or AuditLog(spec.safety.get("audit_log"))
        s = spec.safety
        self.guard = Guard(self.audit, limits=spec.limits,
                           ramp_v_per_s=s.get("ramp_v_per_s"),
                           ramp_step_v=float(s.get("ramp_step_v", 0.1)),
                           approval=s.get("approval", "arm"),
                           approver=approver)
        self._dry_run = False
        self.dry_run = dry_run
        self.instruments: dict[str, Instrument] = instruments or {
            iid: registry.create(iid, entry, self.audit)
            for iid, entry in spec.instruments.items()}
        for inst in self.instruments.values():
            inst.audit = self.audit
        self.origin = time.monotonic()
        self.is_open = False
        self._setpoint: dict[str, float] = {}
        self._pending_logic: list = []
        self._pending_analog: list = []

    # -- making one ---------------------------------------------------------------

    @classmethod
    def load(cls, path: str | Path, **kw) -> "Bench":
        return cls(benchfile.load(path), **kw)

    @classmethod
    def twin(cls, board: str | None = None, *, machine: str | None = None,
             limits: dict[str, Limit] | None = None, safety: dict | None = None,
             name: str = "twin", **options) -> "Bench":
        """The twin of @board (or of @machine), every net wired to it.
        Outputs need arming as on a bench; approval is off unless @safety
        says otherwise. @options go to the twin driver (icount_shift,
        circuit, timeout_s, ...)."""
        board_json = benchfile.read_board(board) if board else None
        lim = benchfile.board_limits(board_json, board) if board_json else {}
        for net, l in (limits or {}).items():
            lim[net] = lim[net].tighter(l) if net in lim else l
        entry = {"driver": "twin", **({"board": board} if board else {}),
                 **({"machine": machine} if machine else {}), **options}
        spec = BenchSpec(name, board, {"twin": entry}, [], "twin", lim,
                         {"approval": "none", **(safety or {})},
                         board_json=board_json)
        return cls(spec)

    @classmethod
    def named(cls, name: str, **kw) -> "Bench":
        """A bench file's path, or "twin:<board>" ("twin:<board>@renode",
        "@qemu" to choose the twin's engine)."""
        if name.startswith("twin:"):
            board, _, engine = name[5:].partition("@")
            return cls.twin(board, **({"engine": engine} if engine else {}))
        return cls.load(name, **kw)

    @classmethod
    def twin_of(cls, bench: "Bench", **options) -> "Bench":
        """The twin of @bench's board, with the same limits and ramp: what a
        dry run rehearses on."""
        safety = {k: v_ for k, v_ in bench.spec.safety.items()
                  if k in ("ramp_v_per_s", "ramp_step_v")}
        return cls.twin(bench.spec.board, limits=dict(bench.spec.limits),
                        safety={**safety, "ramp_v_per_s": None},
                        name=f"{bench.spec.name} (twin)", **options)

    @property
    def dry_run(self) -> bool:
        """Outputs and the programmer are checked and logged, not sent."""
        return self._dry_run

    @dry_run.setter
    def dry_run(self, on: bool) -> None:
        self._dry_run = self.guard.rehearse = bool(on)

    @property
    def is_twin(self) -> bool:
        return all(i.driver == "twin" for i in self.instruments.values())

    def twin_instrument(self):
        """The twin instrument of a twin bench (its engine, features and
        console), else None."""
        if not self.is_twin:
            return None
        return next(iter(self.instruments.values()))

    # -- life cycle -----------------------------------------------------------------

    def open(self) -> "Bench":
        """Connect every instrument, then turn every output off."""
        if self.is_open:
            return self
        opened = []
        try:
            for inst in self.instruments.values():
                inst.open()
                opened.append(inst)
            self.is_open = True
            _OPEN.add(self)
            self.all_off()
        except Exception:
            for inst in opened:
                try:
                    inst.close()
                except Exception:
                    pass
            self.is_open = False
            raise
        self.mark_origin()
        return self

    def mark_origin(self) -> None:
        """Make now time 0 of this bench's timeline."""
        self.origin = time.monotonic()

    def all_off(self) -> list[str]:
        """Every output of every instrument off; the problems, if any (it
        goes on past a failing instrument)."""
        problems = []
        for inst in self.instruments.values():
            if not inst.is_open:
                continue
            try:
                inst.all_off()
            except Exception as e:      # keep turning the others off
                problems.append(f"{inst.id}: {e}")
                self.audit.record(inst.id, "safety", "all off failed",
                                  error=str(e))
        for net in list(self.guard.armed):
            self.guard.disarmed(net)
        self.audit.record("safety", "safety", "all outputs off"
                          + (f" ({len(problems)} failed)" if problems else ""))
        return problems

    def close(self) -> None:
        if not self.is_open:
            return
        try:
            self.all_off()
        finally:
            for inst in self.instruments.values():
                try:
                    inst.close()
                except Exception as e:
                    self.audit.record(inst.id, "api", "close", error=str(e))
            self.is_open = False
            _OPEN.discard(self)

    def __enter__(self) -> "Bench":
        return self.open()

    def __exit__(self, *exc) -> None:
        self.close()

    def _need_open(self) -> None:
        if not self.is_open:
            raise BenchError("the bench is not open (Bench.open() or with)")

    # -- nets to instrument channels ----------------------------------------------------

    def routes(self, net: str, capability: str) -> list[tuple[Instrument, Route]]:
        out = []
        for r in self.spec.routes_of(net):
            inst = self.instruments[r.instrument]
            if capability in inst.capabilities():
                chans = inst.channels(capability)
                if not chans or r.channel in chans:
                    out.append((inst, r))
        if not out:
            for inst in self.instruments.values():
                accepts = getattr(inst, "accepts", None)
                if accepts and accepts(net) and \
                        capability in inst.capabilities():
                    out.append((inst, Route(net, inst.id, net)))
        return out

    def route(self, net: str, capability: str) -> tuple[Instrument, Route]:
        found = self.routes(net, capability)
        if not found:
            wired = [f"{r.instrument}.{r.channel}"
                     for r in self.spec.routes_of(net)]
            raise BenchError(f"no {capability} instrument on {net}"
                             + (f" (it is wired to {', '.join(wired)})"
                                if wired else " (not wired)"))
        return found[0]

    def _group(self, nets, capability):
        groups: dict[str, tuple[Instrument, dict[str, str], dict[str, Route]]] = {}
        for net in nets:
            inst, r = self.route(net, capability)
            g = groups.setdefault(inst.id, (inst, {}, {}))
            g[1][r.channel] = net
            g[2][net] = r
        return list(groups.values())

    # -- captures -------------------------------------------------------------------

    def _trigger_for(self, trigger: v.Trigger | None, inst, capability):
        if trigger is None:
            return None
        for i, r in self.routes(trigger.source, capability):
            if i is inst:
                return v.Trigger(r.channel, trigger.edge, trigger.level_v,
                                 trigger.position)
        raise BenchError(f"trigger net {trigger.source} is not on {inst.id}")

    def start_logic(self, nets: list[str], duration_s: float, *,
                    sample_rate_hz: float | None = None,
                    threshold_v: float | None = None,
                    trigger: v.Trigger | None = None) -> None:
        """Arm a logic capture of @nets for @duration_s seconds; trigger
        on a net (Trigger.source names a net)."""
        self._need_open()
        if duration_s <= 0:
            raise BenchError("duration_s must be above 0")
        self._pending_logic = []
        for inst, chans, _ in self._group(nets, v.LOGIC):
            before = time.monotonic()
            inst.start_logic(list(chans), duration_s=duration_s,
                             sample_rate_hz=sample_rate_hz,
                             threshold_v=threshold_v,
                             trigger=self._trigger_for(trigger, inst, v.LOGIC))
            self._pending_logic.append((inst, chans, before, time.monotonic(),
                                        trigger is not None))

    def fetch_logic(self, timeout_s: float = 60.0) -> LogicCapture:
        if not self._pending_logic:
            raise BenchError("no logic capture armed")
        traces, meta = {}, {"instruments": {}}
        for inst, chans, before, after, triggered in self._pending_logic:
            got = inst.fetch_logic(timeout_s)
            host = not (triggered or inst.driver == "twin")
            shift = before - self.origin if host else 0.0
            for ch, net in chans.items():
                traces[net] = got[ch].shifted(shift) if shift else got[ch]
            meta["instruments"][inst.id] = {
                "channels": chans, "timeline_offset_s": round(shift, 6),
                "time_base": ("twin virtual time" if inst.driver == "twin"
                              else "trigger at 0" if triggered
                              else "host time when the start was sent"),
                **({"offset_uncertainty_s": round(after - before, 6)}
                   if host else {})}
        self._pending_logic = []
        source = "+".join(meta["instruments"])
        return LogicCapture(traces, source, meta)

    def capture_logic(self, nets: list[str], duration_s: float, **kw
                      ) -> LogicCapture:
        """start_logic() then fetch_logic()."""
        timeout = kw.pop("timeout_s", 60.0 + duration_s)
        self.start_logic(nets, duration_s, **kw)
        return self.fetch_logic(timeout)

    def start_analog(self, nets: list[str], duration_s: float, *,
                     sample_rate_hz: float | None = None,
                     setups: dict[str, v.ChannelSetup] | None = None,
                     trigger: v.Trigger | None = None) -> None:
        """Arm an analog capture. Each net's probe attenuation is the
        bench file's; @setups may set range, offset, coupling."""
        self._need_open()
        self._pending_analog = []
        for inst, chans, routes in self._group(nets, v.SCOPE):
            before = time.monotonic()
            cs = {}
            for ch, net in chans.items():
                s = (setups or {}).get(net) or v.ChannelSetup()
                s.probe = routes[net].probe
                cs[ch] = s
            inst.start_analog(cs, duration_s=duration_s,
                              sample_rate_hz=sample_rate_hz,
                              trigger=self._trigger_for(trigger, inst, v.SCOPE))
            self._pending_analog.append((inst, chans, before,
                                         trigger is not None))

    def fetch_analog(self, timeout_s: float = 60.0) -> AnalogCapture:
        if not self._pending_analog:
            raise BenchError("no analog capture armed")
        traces, meta = {}, {"instruments": {}}
        for inst, chans, started, triggered in self._pending_analog:
            got = inst.fetch_analog(timeout_s)
            shift = 0.0 if (triggered or inst.driver == "twin") else \
                started - self.origin
            for ch, net in chans.items():
                tr = got[ch]
                tr.t0_s += shift
                traces[net] = tr
            meta["instruments"][inst.id] = {"channels": chans,
                                            "timeline_offset_s": round(shift, 6)}
        self._pending_analog = []
        return AnalogCapture(traces, "+".join(meta["instruments"]), meta)

    def capture_analog(self, nets: list[str], duration_s: float, **kw
                       ) -> AnalogCapture:
        timeout = kw.pop("timeout_s", 60.0 + duration_s)
        self.start_analog(nets, duration_s, **kw)
        return self.fetch_analog(timeout)

    # -- decode and measure ------------------------------------------------------------

    def decode(self, protocol: str, lines: dict[str, str],
               settings: dict | None = None, *, capture: LogicCapture | None = None,
               duration_s: float | None = None, using: str = "pp") -> Frames:
        """Decode @protocol on @lines (role -> net). From @capture, or a
        capture of @duration_s made now. @using "pp" decodes with
        tools/bench/decode.py (the same code for twin and bench);
        "instrument" asks the instrument's own decoder."""
        settings = decoders.check(protocol, lines, dict(settings or {}))
        if using == "instrument":
            inst, _ = self.route(next(iter(lines.values())), v.DECODE)
            chans = {role: self.route(net, v.DECODE)[1].channel
                     for role, net in lines.items()}
            if capture is None and duration_s:
                self.capture_logic(list(lines.values()), duration_s)
            frames = inst.decode(protocol, chans, settings)
            return Frames(protocol, dict(lines), settings, frames, inst.id,
                          decoder=inst.driver)
        if capture is None:
            if not duration_s:
                raise BenchError("decode needs a capture or a duration_s")
            capture = self.capture_logic(list(lines.values()), duration_s)
        return decoders.decode_capture(protocol, capture, lines, settings)

    def measure(self, net: str, quantity: str, *, capture=None,
                duration_s: float = 0.01, **settings) -> Measurement:
        """@quantity on @net: by the instrument when one wired there can
        (a scope's measure menu, a supply's readback, a DMM), else computed
        from @capture or from a capture of @duration_s made now."""
        v.unit_of(quantity)
        self._need_open()
        m, why = None, ""
        if capture is None:
            try:
                m = self._instrument_measure(net, quantity, settings)
            except NotMeasurable as e:
                why = f"computed from a capture: {e}"
        if m is None:
            if capture is None:
                if quantity in measures.DIGITAL and self.routes(net, v.LOGIC):
                    capture = self.capture_logic([net], duration_s)
                elif quantity in measures.ANALOG and self.routes(net, v.SCOPE):
                    capture = self.capture_analog([net], duration_s)
                else:
                    raise BenchError(f"nothing on {net} can measure {quantity}")
            tr = capture.traces[net]
            if capture.kind == "edges":
                m = measures.digital(tr, quantity, net=net, source=capture.source,
                                     nominal_baud=settings.get("nominal_baud"))
            else:
                m = measures.analog(tr, quantity, net=net, source=capture.source)
            m.note = "; ".join(x for x in (m.note, why) if x)
        m.net = net
        return m

    def _instrument_measure(self, net, quantity, settings):
        unmeasurable = None
        for inst, r in self.routes(net, v.MEASURE):
            try:
                return inst.measure(r.channel, quantity, **settings)
            except NotMeasurable as e:
                unmeasurable = e
            except Unsupported:
                pass
        if quantity in ("voltage_dc", "current_dc"):
            for inst, r in self.routes(net, v.SUPPLY):
                if quantity == "voltage_dc":
                    return inst.measure_voltage(r.channel)
                return inst.measure_current(r.channel)
        for inst, r in self.routes(net, v.DMM):
            try:
                return inst.read(quantity, channel=r.channel)
            except Unsupported:
                pass
        if unmeasurable is not None:
            raise unmeasurable
        return None

    # -- outputs, through the safety layer ------------------------------------------------

    def _output_route(self, net: str) -> tuple[str, Instrument, Route]:
        for cap in (v.SUPPLY, v.SOURCE):
            found = self.routes(net, cap)
            if found:
                return (cap, *found[0])
        raise BenchError(f"no supply or source on {net}")

    def arm(self, net: str, reason: str = "") -> v.Change:
        """Allow @net's output (supply, source, or the programmer:
        net "target") to be turned on and changed. The output stays off;
        with the approval policy a person approves first. Arming a supply
        programs its own protection (OVP at the limit, OCP) if it has
        any."""
        self._need_open()
        if net == benchfile.TARGET:
            inst = self.programmer()
            change = v.Change(net, inst.id, "target", "arm", {}, reason)
            self.guard.arm(change)
            return change
        cap, inst, r = self._output_route(net)
        lim = self.guard.limit_for(net)
        if lim is not None and not lim.feed:
            self.guard._refuse(net, "must not be driven: the board says "
                               f"feed: false (from {', '.join(lim.source)})")
        if lim is None or lim.max_v is None or \
                (cap == v.SUPPLY and lim.max_a is None):
            self.guard._refuse(net, "no limits known (max_v" + (
                ", max_a" if cap == v.SUPPLY else "") + "): add them to the "
                "bench file")
        change = v.Change(net, inst.id, r.channel, "arm",
                          {"max_v": lim.max_v, "max_a": lim.max_a}, reason)
        self.guard.arm(change)
        if cap == v.SUPPLY and not self.dry_run:
            try:
                inst.set_protection(r.channel, ovp_v=lim.max_v, ocp=True)
            except Unsupported:
                pass
            except Exception:
                self.disarm(net)
                raise
        return change

    def disarm(self, net: str) -> None:
        """Turn @net's output off and forbid it again."""
        self._need_open()
        try:
            if net != benchfile.TARGET:
                cap, inst, r = self._output_route(net)
                if not self.dry_run:
                    if cap == v.SUPPLY:
                        inst.set_supply_output(r.channel, False)
                    else:
                        inst.set_source_output(r.channel, False)
        finally:
            self.guard.disarmed(net)

    def _do(self, inst: Instrument, what: str, fn, *args) -> None:
        if self.dry_run:
            self.audit.record(inst.id, "dry-run", what)
            return
        fn(*args)

    def set_supply(self, net: str, volts: float, current_limit_a: float, *,
                   on: bool | None = None) -> dict:
        """Set an armed supply: @volts (V) with a @current_limit_a (A),
        then turn it on or off if @on says. A change while it is on, and
        turning it on, ramp under the ramp policy (from 0 V when off)."""
        self._need_open()
        inst, r = self.route(net, v.SUPPLY)
        self.guard.check_voltage(net, volts)
        self.guard.check_current(net, current_limit_a)
        self.guard.change(v.Change(net, inst.id, r.channel, "set",
                                   {"volts": volts, "amps": current_limit_a}))
        ch = r.channel
        is_on = False if self.dry_run else inst.supply_output(ch)
        self._do(inst, f"current limit {current_limit_a:g} A",
                 inst.set_current_limit, ch, current_limit_a)
        turning_on = on is True and not is_on
        if turning_on:
            self.guard.change(v.Change(net, inst.id, ch, "on"))
            start = 0.0 if self.guard.ramp_v_per_s else volts
            self._do(inst, f"voltage {start:g} V", inst.set_voltage, ch, start)
            self._do(inst, "output on", inst.set_supply_output, ch, True)
            self._setpoint[net] = start
            is_on = True
        if is_on or self.dry_run:
            for step_v, dwell in self.guard.ramp(self._setpoint.get(net, 0.0),
                                                 volts):
                self._do(inst, f"voltage {step_v:g} V", inst.set_voltage, ch,
                         step_v)
                if dwell and not self.dry_run:
                    self.guard.sleep(dwell)
        else:
            self._do(inst, f"voltage {volts:g} V", inst.set_voltage, ch, volts)
        self._setpoint[net] = volts
        if on is False:
            self._do(inst, "output off", inst.set_supply_output, ch, False)
        return {"net": net, "volts": volts, "current_limit_a": current_limit_a,
                "on": bool(is_on and on is not False)}

    def supply_output(self, net: str, on: bool) -> None:
        self._need_open()
        inst, r = self.route(net, v.SUPPLY)
        if not on:
            self._do(inst, "output off", inst.set_supply_output, r.channel,
                     False)
            return
        if net not in self._setpoint:
            raise SafetyError(f"{net}: set a voltage and a current limit "
                              "(set_supply) before turning it on")
        self.guard.change(v.Change(net, inst.id, r.channel, "on"))
        self._do(inst, "output on", inst.set_supply_output, r.channel, True)

    def read_supply(self, net: str) -> dict:
        """On or off, and the readbacks. A readback the supply does not
        have (Unsupported) is None, with the reason under "unsupported"."""
        self._need_open()
        inst, r = self.route(net, v.SUPPLY)
        out = {"net": net, "on": inst.supply_output(r.channel)}
        for key, fn in (("voltage", inst.measure_voltage),
                        ("current", inst.measure_current)):
            try:
                out[key] = fn(r.channel).to_json()
            except Unsupported as e:
                out[key] = None
                out.setdefault("unsupported", {})[key] = str(e)
        return out

    def set_source(self, net: str, waveform: v.Waveform, *,
                   on: bool | None = None) -> None:
        self._need_open()
        inst, r = self.route(net, v.SOURCE)
        self.guard.check_waveform(net, waveform)
        self.guard.change(v.Change(net, inst.id, r.channel, "set",
                                   waveform.to_json()))
        self._do(inst, f"waveform {waveform.to_json()}", inst.set_waveform,
                 r.channel, waveform)
        if on is not None:
            if on:
                self.guard.change(v.Change(net, inst.id, r.channel, "on"))
            self._do(inst, f"output {'on' if on else 'off'}",
                     inst.set_source_output, r.channel, bool(on))

    def set_pattern(self, net: str, pattern: DigitalTrace, *,
                    repeat: bool = False, on: bool | None = None) -> None:
        """Load a logic @pattern (levels over time, from its t_start_s) on
        an armed pattern-generator net, played once or with @repeat; then
        turn it on or off if @on says. The pattern drives 0 V and the
        channel's logic-high voltage, which must be known (the model
        file's logic_high_v for the channel, or the bench file's
        logic_high_v option on the instrument) and within the net's
        limits."""
        self._need_open()
        inst, r = self.route(net, v.SOURCE)
        high = inst.options.get("logic_high_v")
        if high is None and inst.model is not None:
            high = inst.model.limit(v.SOURCE, r.channel, "logic_high_v")
        if high is None:
            self.guard._refuse(net, f"the logic-high voltage of {inst.id} "
                               f"{r.channel} is unknown: give logic_high_v "
                               "on the instrument in the bench file")
        self.guard.check_voltage(net, float(high))
        self.guard.check_voltage(net, 0.0)
        self.guard.change(v.Change(net, inst.id, r.channel, "set", {
            "pattern_edges": len(pattern.edges), "repeat": repeat,
            "logic_high_v": float(high)}))
        self._do(inst, f"pattern {len(pattern.edges)} edges"
                 + (" repeated" if repeat else ""), inst.load_pattern,
                 r.channel, pattern, repeat)
        if on is not None:
            if on:
                self.guard.change(v.Change(net, inst.id, r.channel, "on"))
            self._do(inst, f"output {'on' if on else 'off'}",
                     inst.set_source_output, r.channel, bool(on))

    def dmm(self, net: str, quantity: str, range_: float | None = None
            ) -> Measurement:
        self._need_open()
        inst, r = self.route(net, v.DMM)
        m = inst.read(quantity, range_=range_, channel=r.channel)
        m.net = net
        return m

    # -- the programmer ----------------------------------------------------------------

    def programmer(self) -> Instrument:
        iid = self.spec.target
        if iid is None:
            raise BenchError("no programmer: wire one as 'target' in the "
                             "bench file")
        inst = self.instruments[iid]
        if v.PROGRAMMER not in inst.capabilities():
            raise BenchError(f"{iid} is not a programmer")
        return inst

    def _target(self, action: str, fn, *args) -> None:
        self._need_open()
        inst = self.programmer()
        self.guard.change(v.Change(benchfile.TARGET, inst.id, "target",
                                   action, {"args": [str(a) for a in args]}))
        self._do(inst, f"{action} {' '.join(map(str, args))}".strip(), fn,
                 *args)

    def program(self, image: str | Path) -> None:
        """Write firmware to the target (armed "target" first)."""
        self._target("program", self.programmer().program, Path(image))

    def reset(self, halt: bool = False) -> None:
        self._target("reset", self.programmer().reset, halt)

    def run(self) -> None:
        self._target("run", self.programmer().run)

    def halt(self) -> None:
        self._target("halt", self.programmer().halt)

    # -- what it is -------------------------------------------------------------------

    def describe(self) -> dict:
        insts = {}
        for iid, inst in self.instruments.items():
            d = inst.describe()
            if inst.is_open:
                try:
                    d["identity"] = inst.identify()
                except InstrumentError as e:
                    d["identity_error"] = str(e)
            insts[iid] = d
        return {"name": self.spec.name, "board": self.spec.board,
                "twin": self.is_twin, "open": self.is_open,
                "dry_run": self.dry_run, "instruments": insts,
                "wiring": [r.to_json() for r in self.spec.routes],
                "target": self.spec.target,
                "limits": {k: l.to_json() for k, l in self.spec.limits.items()},
                "safety": {"approval": self.guard.approval,
                           "ramp_v_per_s": self.guard.ramp_v_per_s,
                           "audit_log": self.spec.safety.get("audit_log")},
                "armed": sorted(self.guard.armed),
                "warnings": self.spec.warnings}

# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Sessions: the same steps on the twin and on the bench, then the diff.

A Plan is the steps: power, program, capture nets for a time, decode,
measure. Session.run() runs it on the twin first, then (unless dry run)
on the bench, and compares the two (tools/bench/compare.py):

    plan = Plan(firmware="hello.elf", capture=["pin:PC0"], duration_s=0.02,
                decode=[DecodeStep("uart", {"rx": "pin:PC0"}, {"baud": 115200})],
                measure=[MeasureStep("pin:PC0", "baud")])
    result = Session(bench).run(plan)
    print(result.report())

The order on a backend: arm and set the supplies, arm the target and
program it (held halted), start the captures, run the target, collect,
decode, measure; then every output off, whatever happened.

Dry run (Session(..., dry_run=True)) runs the plan on the twin and walks
the bench's steps through the safety layer without sending anything:
limits, arming and wiring are checked, and the audit log lists what
would have been sent. A plan the safety layer refuses fails on the twin
first, before any instrument is touched.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import vocabulary as v
from .bench import Bench, BenchError
from .capabilities import Unsupported
from .results import Frames
from .compare import Comparison, compare


@dataclass
class SupplyStep:
    net: str
    volts: float
    current_limit_a: float


@dataclass
class DecodeStep:
    protocol: str
    lines: dict[str, str]
    settings: dict = field(default_factory=dict)


@dataclass
class MeasureStep:
    net: str
    quantity: str
    abs_tol: float = 0.0
    rel_tol: float = 0.01
    settings: dict = field(default_factory=dict)


@dataclass
class Plan:
    capture: list[str]
    duration_s: float
    firmware: str | None = None
    supplies: list[SupplyStep] = field(default_factory=list)
    decode: list[DecodeStep] = field(default_factory=list)
    measure: list[MeasureStep] = field(default_factory=list)
    sample_rate_hz: float | None = None
    threshold_v: float | None = None
    trigger: v.Trigger | None = None
    align: str = "first_edge"           # first_edge | frame | trigger | none
    align_net: str | None = None
    tolerance_s: float | None = None    # edge timing; default from the captures

    @classmethod
    def from_json(cls, d: dict) -> "Plan":
        d = dict(d)
        d["supplies"] = [SupplyStep(**s) for s in d.get("supplies", [])]
        d["decode"] = [DecodeStep(**s) for s in d.get("decode", [])]
        d["measure"] = [MeasureStep(**s) for s in d.get("measure", [])]
        if d.get("trigger"):
            d["trigger"] = v.Trigger(**d["trigger"])
        return cls(**d)

    def to_json(self) -> dict:
        return asdict(self)


@dataclass
class SessionResult:
    twin: dict
    bench: dict | None
    comparison: Comparison | None
    dry_run: bool
    audit: list[dict]

    @property
    def ok(self) -> bool:
        if self.comparison is None:
            return not self.twin.get("error")
        return self.comparison.ok

    def report(self) -> str:
        lines = []
        for name, side in (("twin", self.twin), ("bench", self.bench)):
            if side is None:
                continue
            if side.get("error"):
                lines.append(f"{name}: FAILED: {side['error']}")
                continue
            lines += [f"{name}: note: {n}" for n in side.get("notes", [])]
            for f in side.get("frames", []):
                if f is None:
                    continue
                lines.append(f"{name} {f.protocol}: {len(f.frames)} frames: "
                             f"{f.text()[:80]!r}")
            for m in side.get("measurements", []):
                unc = f" +/- {m.uncertainty:.3g}" if m.uncertainty else ""
                lines.append(f"{name} {m.quantity} {m.net}: {m.value:.6g}"
                             f"{unc} {m.unit}")
        if self.dry_run:
            would = [e for e in self.audit if e["kind"] == "dry-run"]
            lines.append(f"dry run: the bench was not touched; {len(would)} "
                         "commands would have been sent")
            lines += [f"  would: {e['instrument']}: {e['command']}"
                      for e in would[:20]]
        if self.comparison is not None:
            lines.append(self.comparison.report())
        return "\n".join(lines)

    def to_json(self) -> dict:
        def side(s):
            if s is None:
                return None
            out = {"error": s.get("error"), "notes": s.get("notes", [])}
            if s.get("capture") is not None:
                out["capture"] = s["capture"].to_json()
            out["frames"] = [f.to_json() if f else None
                             for f in s.get("frames", [])]
            out["measurements"] = [m.to_json() for m in
                                   s.get("measurements", [])]
            return out
        return {"ok": self.ok, "dry_run": self.dry_run,
                "twin": side(self.twin), "bench": side(self.bench),
                "comparison": self.comparison.to_json()
                if self.comparison else None,
                "audit_tail": self.audit[-50:]}


class Session:
    """@bench: the real bench (a Bench, opened or not); the twin is
    Bench.twin_of(bench) unless @twin is given. Without a bench, the plan
    runs on the twin alone."""

    def __init__(self, bench: Bench | None = None, *, twin: Bench | None = None,
                 dry_run: bool = False, approver=None):
        if bench is None and twin is None:
            raise ValueError("a session needs a bench or a twin")
        self.bench = bench
        self.twin = twin or Bench.twin_of(bench)
        self.dry_run = dry_run
        if approver is not None and bench is not None:
            bench.guard.approver = approver

    def run_on(self, b: Bench, plan: Plan, *, rehearse: bool = False) -> dict:
        """The plan's steps on @b; @rehearse: through the safety layer
        only (dry run). Returns {"capture", "frames", "measurements",
        "uart", "error"}."""
        out = {"capture": None, "frames": [], "measurements": [], "uart": {},
               "error": None, "notes": []}
        for d in plan.decode:
            if d.protocol == "uart" and d.settings.get("baud"):
                out["uart"][d.lines["rx"]] = float(d.settings["baud"])
        was_open = b.is_open
        b.dry_run = rehearse
        try:
            if not was_open:
                b.open()
            b.mark_origin()
            for s in plan.supplies:
                b.arm(s.net, "session")
                b.set_supply(s.net, s.volts, s.current_limit_a, on=True)
            programmed = False
            if plan.firmware and b.spec.target is None:
                out["notes"].append("no programmer on this bench: the "
                                    "firmware is taken to be running already")
            elif plan.firmware:
                b.arm("target", "session: program and run")
                b.program(plan.firmware)
                b.reset(halt=True)
                programmed = True
            if rehearse:
                # Check the wiring of every net the plan names
                for net in plan.capture:
                    b.route(net, v.LOGIC)
                return out
            # A twin engine that draws no frames on pads (Renode) gives the
            # console's bytes for a UART on the console pad instead
            tw = b.twin_instrument()
            console = {}
            if tw is not None and not tw.features["pad_waveforms"]:
                pad = tw.describe().get("console_pad")
                console = {d.lines["rx"]: d for d in plan.decode
                           if d.protocol == "uart" and
                           d.lines.get("rx") == f"pin:{pad}"}
                out["notes"].append(
                    f"twin engine {tw.engine.name}: no frames on pads; "
                    + (f"{', '.join(console)} compared as console bytes, "
                       "not edges" if console else "serial lines cannot be "
                       "captured"))
            nets = [n for n in plan.capture if n not in console]
            out["span"] = (0.0, plan.duration_s)
            if tw is not None:
                tw.run_for(plan.duration_s)
                out["resolution_s"] = tw.engine.resolution_ns() * 1e-9
            if nets:
                b.start_logic(nets, plan.duration_s,
                              sample_rate_hz=plan.sample_rate_hz,
                              threshold_v=plan.threshold_v,
                              trigger=plan.trigger)
            if programmed:
                b.run()
            cap = b.fetch_logic(timeout_s=120.0 + plan.duration_s) \
                if nets else None
            out["capture"] = cap
            for d in plan.decode:
                try:
                    if d.lines.get("rx") in console:
                        out["frames"].append(Frames(
                            "uart", dict(d.lines), dict(d.settings),
                            tw.console_frames(0.0, plan.duration_s),
                            tw.id, decoder="console"))
                    else:
                        out["frames"].append(b.decode(
                            d.protocol, d.lines, d.settings, capture=cap))
                except (Unsupported, BenchError, ValueError, KeyError) as e:
                    out["frames"].append(None)
                    out["notes"].append(f"decode {d.protocol} "
                                        f"{d.lines}: {e}")
            for m in plan.measure:
                kw = dict(m.settings)
                if cap is not None and m.net in cap.traces:
                    kw["capture"] = cap
                try:
                    out["measurements"].append(b.measure(m.net, m.quantity,
                                                         **kw))
                except (Unsupported, BenchError, ValueError, KeyError) as e:
                    out["notes"].append(f"measure {m.quantity} {m.net}: {e}")
        except Exception as e:
            out["error"] = f"{type(e).__name__}: {e}"
        finally:
            b.all_off()
            if not was_open:
                b.close()
            b.dry_run = False
        return out

    def run(self, plan: Plan) -> SessionResult:
        twin = self.run_on(self.twin, plan)
        bench = None
        if self.bench is not None and not twin["error"]:
            bench = self.run_on(self.bench, plan, rehearse=self.dry_run)
        comparison = None
        if bench is not None and not self.dry_run and not bench["error"]:
            tol = {(m.net, m.quantity): (m.abs_tol, m.rel_tol)
                   for m in plan.measure}
            comparison = compare(twin, bench, align=plan.align,
                                 align_net=plan.align_net,
                                 tolerance_s=plan.tolerance_s,
                                 measure_tolerances=tol)
        audit = (self.bench or self.twin).audit.tail(200)
        return SessionResult(twin, bench, comparison, self.dry_run, audit)

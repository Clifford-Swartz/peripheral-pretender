# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Twin against bench: line the two timelines up, then diff them.

Alignment ("align"):
- "first_edge": the first edge of a net (align_net, default the first
  net captured) on each side is the same instant;
- "frame": the first decoded frame of the first decode is the same instant;
- "trigger": both captures were triggered, so 0 is already shared;
- "none": the timelines are compared as they are.

Then, per net, each bench edge is paired with the twin's edge of the same
direction nearest to it (within half the shortest twin interval), giving
a timing error per edge (twin minus bench, seconds) and the edges one
side has and the other lacks. A UART net is also compared bit by bit
(tools/instruments/saleae_export.compare_uart_edges, which lines each
side up on its own first start bit). Decoded frames are compared value by
value, measurements within their tolerance (plus both uncertainties).

Comparison.report() is text for a person; to_json() the same for an
agent, with "ok" and every number behind it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from tools.instruments.saleae_export import compare_uart_edges

from .results import DigitalTrace, Frames, LogicCapture, Measurement

MAX_LISTED = 20


@dataclass
class EdgeDiff:
    net: str
    paired: int
    errors_s: list[float]               # twin - bench per paired edge
    twin_only: int
    bench_only: int
    tolerance_s: float
    bits: int | None = None             # UART: bit periods compared
    mismatched_bits: list[tuple[int, int, int]] = field(default_factory=list)
    baud: float | None = None
    filtered: int = 0                   # edges of pulses too short for one side

    @property
    def max_error_s(self) -> float:
        return max((abs(e) for e in self.errors_s), default=0.0)

    @property
    def ok(self) -> bool:
        return (not self.twin_only and not self.bench_only
                and self.max_error_s <= self.tolerance_s
                and not self.mismatched_bits)

    def to_json(self) -> dict:
        d = {"net": self.net, "ok": self.ok, "paired_edges": self.paired,
             "max_error_s": self.max_error_s,
             "mean_error_s": (sum(self.errors_s) / len(self.errors_s)
                              if self.errors_s else 0.0),
             "tolerance_s": self.tolerance_s, "twin_only_edges": self.twin_only,
             "bench_only_edges": self.bench_only,
             "short_pulse_edges_ignored": self.filtered,
             "worst_edges": sorted(self.errors_s, key=abs,
                                   reverse=True)[:MAX_LISTED]}
        if self.bits is not None:
            d.update(uart_baud=self.baud, bits_compared=self.bits,
                     mismatched_bits=len(self.mismatched_bits),
                     first_mismatched_bits=[
                         {"bit": k, "bench": b, "twin": t}
                         for k, b, t in self.mismatched_bits[:MAX_LISTED]])
        return d


@dataclass
class FrameDiff:
    protocol: str
    lines: dict
    twin: int
    bench: int
    mismatches: list[dict]
    twin_errors: int
    bench_errors: int

    @property
    def ok(self) -> bool:
        return not self.mismatches and self.twin == self.bench and \
            self.twin_errors == self.bench_errors

    def to_json(self) -> dict:
        return {"protocol": self.protocol, "lines": self.lines, "ok": self.ok,
                "twin_frames": self.twin, "bench_frames": self.bench,
                "mismatched_frames": len(self.mismatches),
                "first_mismatches": self.mismatches[:MAX_LISTED],
                "twin_flagged": self.twin_errors,
                "bench_flagged": self.bench_errors}


@dataclass
class MeasureDiff:
    twin: Measurement
    bench: Measurement
    abs_tol: float
    rel_tol: float

    @property
    def ok(self) -> bool:
        return self.twin.within(self.bench, self.abs_tol, self.rel_tol)

    def to_json(self) -> dict:
        return {"net": self.twin.net, "quantity": self.twin.quantity,
                "ok": self.ok, "unit": self.twin.unit,
                "twin": self.twin.value, "bench": self.bench.value,
                "difference": self.twin.value - self.bench.value,
                "abs_tol": self.abs_tol, "rel_tol": self.rel_tol,
                "twin_uncertainty": self.twin.uncertainty,
                "bench_uncertainty": self.bench.uncertainty}


@dataclass
class Comparison:
    align: dict
    edges: list[EdgeDiff] = field(default_factory=list)
    frames: list[FrameDiff] = field(default_factory=list)
    measurements: list[MeasureDiff] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(x.ok for x in [*self.edges, *self.frames,
                                  *self.measurements])

    def to_json(self) -> dict:
        return {"ok": self.ok, "align": self.align,
                "edges": [e.to_json() for e in self.edges],
                "frames": [f.to_json() for f in self.frames],
                "measurements": [m.to_json() for m in self.measurements],
                "notes": self.notes}

    def report(self) -> str:
        """For a person: one line per check, then the details of each
        failure."""
        a = self.align
        out = [f"twin vs bench: {'MATCH' if self.ok else 'DIFFER'}",
               f"aligned on {a['how']}"
               + (f" of {a['net']}" if a.get("net") else "")
               + f": bench time = twin time + {a['offset_s'] * 1e3:.6f} ms"]
        for e in self.edges:
            line = (f"  {'ok  ' if e.ok else 'FAIL'} {e.net}: {e.paired} edges "
                    f"paired, max timing error {e.max_error_s * 1e9:.0f} ns "
                    f"(tolerance {e.tolerance_s * 1e9:.0f} ns), "
                    f"{e.twin_only} twin-only, {e.bench_only} bench-only")
            if e.bits is not None:
                line += (f"; UART {e.baud:g} baud: {len(e.mismatched_bits)} "
                         f"of {e.bits} bits differ")
            out.append(line)
        for f in self.frames:
            out.append(f"  {'ok  ' if f.ok else 'FAIL'} {f.protocol} "
                       f"{','.join(f'{k}={n}' for k, n in f.lines.items())}: "
                       f"twin {f.twin} frames, bench {f.bench}, "
                       f"{len(f.mismatches)} differ"
                       + (f", flagged twin {f.twin_errors} bench "
                          f"{f.bench_errors}" if f.twin_errors or
                          f.bench_errors else ""))
            for mm in f.mismatches[:5]:
                out.append(f"       frame {mm['index']}: twin {mm['twin']} "
                           f"bench {mm['bench']} at bench {mm['t_bench_s']}")
        for m in self.measurements:
            j = m.to_json()
            out.append(f"  {'ok  ' if m.ok else 'FAIL'} {j['quantity']} "
                       f"{j['net']}: twin {j['twin']:.6g} {j['unit']}, bench "
                       f"{j['bench']:.6g} {j['unit']} (tolerance "
                       f"{m.abs_tol:g} + {m.rel_tol:.1%})")
        out += [f"  note: {n}" for n in self.notes]
        return "\n".join(out)


# -- alignment ---------------------------------------------------------------------

def first_edge(trace: DigitalTrace) -> float | None:
    return trace.edges[0][0] if trace.edges else None


def alignment(twin: LogicCapture, bench: LogicCapture, how: str = "first_edge",
              net: str | None = None, twin_frames: Frames | None = None,
              bench_frames: Frames | None = None) -> dict:
    """{"how", "net", "offset_s"}: bench time = twin time + offset_s."""
    if how == "none" or how == "trigger":
        return {"how": how, "net": None, "offset_s": 0.0}
    if how == "frame":
        if not (twin_frames and bench_frames and twin_frames.frames
                and bench_frames.frames):
            raise ValueError("align on a frame needs frames on both sides")
        return {"how": "frame", "net": next(iter(twin_frames.lines.values())),
                "offset_s": bench_frames.frames[0].t_s
                - twin_frames.frames[0].t_s,
                "twin_t_s": twin_frames.frames[0].t_s}
    if how != "first_edge":
        raise ValueError(f"align {how!r}: first_edge, frame, trigger or none")
    net = net or next(iter(twin.traces))
    tt, bt = twin.traces[net], bench.traces[net]
    if not tt.edges or not bt.edges:
        raise ValueError(f"no edge on {net} in the "
                         + ("twin" if not tt.edges else "bench") + " capture")
    # The first edge of the same direction on both sides: a line may come
    # out of reset low on one and already idle on the other
    level = bt.edges[0][1]
    b = bt.edges[0][0]
    a = next((t for t, lv in tt.edges if lv == level), None)
    if a is None:
        raise ValueError(f"no {'rising' if level else 'falling'} edge on "
                         f"{net} in the twin capture")
    return {"how": "first_edge", "net": net, "offset_s": b - a, "twin_t_s": a}


# -- the diffs ---------------------------------------------------------------------

def deglitch(edges: list, min_s: float) -> tuple[list, int]:
    """@edges without the pulses shorter than @min_s (both edges of each);
    and how many edges went."""
    if min_s <= 0:
        return edges, 0
    out: list = []
    for e in edges:
        if out and e[0] - out[-1][0] < min_s and e[1] != out[-1][1]:
            out.pop()
            continue
        out.append(e)
    return out, len(edges) - len(out)


def diff_edges(net: str, twin: DigitalTrace, bench: DigitalTrace,
               offset_s: float, tolerance_s: float | None = None,
               baud: float | None = None, from_s: float | None = None
               ) -> EdgeDiff:
    """Pair edges in the window both captures cover (from @from_s, the
    alignment instant on the twin's timeline, when given: what came before
    it is not comparable)."""
    b = bench.shifted(-offset_s)
    lo, hi = max(twin.t_start_s, b.t_start_s), min(twin.t_end_s, b.t_end_s)
    if from_s is not None:
        lo = max(lo, from_s - 1e-12)
    te = [e for e in twin.edges if lo <= e[0] <= hi]
    be = [e for e in b.edges if lo <= e[0] <= hi]
    # A pulse shorter than the coarser capture's resolution (a Renode step,
    # an analyzer's sample) cannot be in that capture: drop it from both
    coarse = max(twin.resolution_s or 0.0, bench.resolution_s or 0.0)
    te, ft = deglitch(te, coarse)
    be, fb = deglitch(be, coarse)
    gaps = [y[0] - x[0] for x, y in zip(te, te[1:]) if y[0] > x[0]]
    window = min(gaps) / 2 if gaps else (1.0 / baud / 2 if baud else 1e-3)
    if tolerance_s is None:
        res = (twin.resolution_s or 0) + (bench.resolution_s or 0)
        tolerance_s = 2 * res + (0.02 / baud if baud else 0.0)
    errors, used, j = [], set(), 0
    for t, lv in be:
        best = None
        while j < len(te) and te[j][0] < t - window:
            j += 1
        k = j
        while k < len(te) and te[k][0] <= t + window:
            if te[k][1] == lv and k not in used and (
                    best is None or abs(te[k][0] - t) < abs(te[best][0] - t)):
                best = k
            k += 1
        if best is not None:
            used.add(best)
            errors.append(te[best][0] - t)
    paired = len(errors)
    d = EdgeDiff(net, paired, errors, len(te) - paired, len(be) - paired,
                 tolerance_s, baud=baud, filtered=ft + fb)
    if baud:
        try:
            cmp = compare_uart_edges(bench.edges, bench.initial,
                                     twin.edges_ns(), twin.initial, baud)
            d.bits, d.mismatched_bits = cmp.bits, cmp.mismatched_bits
        except ValueError:
            d.bits = 0
    return d


def diff_frames(twin: Frames, bench: Frames, offset_s: float = 0.0,
                window: tuple[float, float] | None = None) -> FrameDiff:
    """Frame by frame, those whole inside @window (twin time) on each side:
    a capture that started later or ended sooner is not a difference."""
    def inside(f, shift):
        if window is None:
            return True
        end = f.t_end_s if f.t_end_s is not None else f.t_s
        return window[0] - 1e-12 <= f.t_s - shift and             end - shift <= window[1] + 1e-12
    tf = [f for f in twin.frames if inside(f, 0.0)]
    bf = [f for f in bench.frames if inside(f, offset_s)]
    mism = []
    for i in range(min(len(tf), len(bf))):
        a, b = tf[i], bf[i]
        if (a.kind, a.value, a.miso) != (b.kind, b.value, b.miso) or \
                sorted(a.flags) != sorted(b.flags):
            mism.append({"index": i, "twin": _fv(a), "bench": _fv(b),
                         "t_twin_s": round(a.t_s, 9),
                         "t_bench_s": round(b.t_s, 9)})
    return FrameDiff(twin.protocol, twin.lines, len(tf), len(bf), mism,
                     len(twin.errors()), len(bench.errors()))


def _fv(f) -> str:
    s = f.kind if f.value is None else f"0x{f.value:02X}"
    if 32 <= (f.value or 0) < 127:
        s += f" {chr(f.value)!r}"
    return s + (f" [{','.join(f.flags)}]" if f.flags else "")


def compare(twin: dict, bench: dict, *, align: str = "first_edge",
            align_net: str | None = None, tolerance_s: float | None = None,
            measure_tolerances: dict | None = None) -> Comparison:
    """@twin and @bench are what Session.run_on() returns: {"capture":
    LogicCapture, "frames": [Frames], "measurements": [Measurement],
    "uart": {net: baud}}. @measure_tolerances: (net, quantity) ->
    (abs_tol, rel_tol); default 0 and 1 %."""
    notes = []
    tc, bc = twin.get("capture"), bench.get("capture")
    al = {"how": "none", "net": None, "offset_s": 0.0}
    tfr = next((f for f in twin.get("frames") or [] if f), None)
    bfr = next((f for f in bench.get("frames") or [] if f), None)
    shared = [n for n in (tc.traces if tc else {})
              if bc is not None and n in bc.traces]
    if align == "first_edge" and not (shared and (align_net is None or
                                                   align_net in shared)):
        # The twin did not capture the net (an engine without pad
        # waveforms): line up on the first frame instead
        align = "frame" if tfr and bfr and tfr.frames and bfr.frames \
            else "none"
        notes.append(f"aligned on {align}: no net captured on both sides")
    if align == "frame" or (tc is not None and bc is not None):
        al = alignment(tc, bc, align, align_net, tfr, bfr)
    result = Comparison(al, notes=notes)
    if bc is not None:
        for net in bc.traces:
            if tc is None or net not in tc.traces:
                notes.append(f"{net}: captured on the bench only (the twin's "
                             "engine cannot capture it)")
    if tc is not None and bc is not None:
        uart = twin.get("uart") or {}
        for net in tc.traces:
            if net not in bc.traces:
                notes.append(f"{net}: captured on the twin only")
                continue
            result.edges.append(diff_edges(net, tc.traces[net], bc.traces[net],
                                           al["offset_s"], tolerance_s,
                                           uart.get(net), al.get("twin_t_s")))
    slack = 2 * max(twin.get("resolution_s") or 0.0,
                    bench.get("resolution_s") or 0.0)
    for tf, bf in zip(twin.get("frames") or [], bench.get("frames") or []):
        if tf is None or bf is None:
            notes.append("a decode ran on one side only")
            continue
        window = None
        nets = [n for n in tf.lines.values() if bc is not None
                and n in bc.traces]
        if nets:
            b = bc.traces[nets[0]]
            t = tc.traces.get(nets[0]) if tc is not None else None
            t0, t1 = (t.t_start_s, t.t_end_s) if t is not None else \
                twin.get("span") or (b.t_start_s - al["offset_s"],
                                     b.t_end_s - al["offset_s"])
            lo = max(t0, b.t_start_s - al["offset_s"])
            if al.get("twin_t_s") is not None:
                lo = max(lo, al["twin_t_s"])
            window = (lo - slack, min(t1, b.t_end_s - al["offset_s"]) + slack)
        result.frames.append(diff_frames(tf, bf, al["offset_s"], window))
    tol = measure_tolerances or {}
    bm = {(m.net, m.quantity): m for m in bench.get("measurements") or []}
    for m in twin.get("measurements") or []:
        other = bm.get((m.net, m.quantity))
        if other is None:
            notes.append(f"{m.quantity} {m.net}: measured on the twin only")
            continue
        a, r = tol.get((m.net, m.quantity), (0.0, 0.01))
        result.measurements.append(MeasureDiff(m, other, a, r))
    return result

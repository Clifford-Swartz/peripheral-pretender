# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Measurements computed from a capture: the same arithmetic for the twin
and the bench.

From edges (DigitalTrace): frequency, period, duty, pulse widths, edges,
baud. From samples (AnalogTrace): those (after a mid-level threshold with
hysteresis) and voltage_dc, voltage_rms, vmax, vmin, vpp, rise_time,
fall_time.

Uncertainty, when given, comes only from the time resolution of the
capture (a logic analyzer's sample period, the twin's instruction
quantum), propagated to the result. It does not include an instrument's
time-base or gain error; None means not known.
"""

from __future__ import annotations

import math

from tools.instruments import wire

from . import vocabulary as v
from .results import AnalogTrace, DigitalTrace, Measurement

DIGITAL = ("frequency", "period", "duty", "pulse_width_high",
           "pulse_width_low", "edges", "baud")
ANALOG = DIGITAL[:-1] + ("voltage_dc", "voltage_rms", "vmax", "vmin", "vpp",
                         "rise_time", "fall_time")


class MeasureError(ValueError):
    pass


def _m(quantity, value, net, unc=None, note="", source=""):
    return Measurement(quantity, value, v.unit_of(quantity), net, unc,
                       source, "computed", note=note)


def _edges(trace: DigitalTrace, level: int) -> list[float]:
    return [t for t, lv in trace.edges if lv == level]


def digital(trace: DigitalTrace, quantity: str, *, net: str = "",
            source: str = "", nominal_baud: float | None = None
            ) -> Measurement:
    """@quantity of a logic line."""
    if quantity not in DIGITAL:
        raise MeasureError(f"{quantity} is not measured on a logic line "
                           f"(these are: {', '.join(DIGITAL)})")
    r = trace.resolution_s or 0.0
    if quantity == "edges":
        return _m(quantity, float(len(trace.edges)), net, 0.0, source=source)
    if quantity == "baud":
        return _baud(trace, net, source, nominal_baud)
    rises, falls = _edges(trace, 1), _edges(trace, 0)
    if len(rises) < 2:
        raise MeasureError(f"{net or 'the line'}: fewer than two rising "
                           "edges: no period")
    n = len(rises) - 1
    period = (rises[-1] - rises[0]) / n
    unc_p = 2 * r / n if r else None
    if quantity == "period":
        return _m(quantity, period, net, unc_p, source=source)
    if quantity == "frequency":
        return _m(quantity, 1 / period, net,
                  unc_p / period ** 2 if unc_p is not None else None,
                  source=source)
    # high time in each whole period from the first rise to the last
    highs = []
    for a, b in zip(rises, rises[1:]):
        f = next((t for t in falls if a < t < b), None)
        if f is not None:
            highs.append(f - a)
    if not highs:
        raise MeasureError("no complete pulse")
    high = sum(highs) / len(highs)
    unc_w = 2 * r / math.sqrt(len(highs)) if r else None
    if quantity == "pulse_width_high":
        return _m(quantity, high, net, unc_w, source=source)
    if quantity == "pulse_width_low":
        return _m(quantity, period - high, net, unc_w, source=source)
    duty = high / period
    return _m("duty", duty, net,
              (unc_w / period) if unc_w is not None else None, source=source)


def _shortest_common(gaps: list[float]) -> float:
    """The shortest interval that recurs (three more within 25 %): one bit
    on a serial line, ignoring a glitch at reset."""
    srt = sorted(gaps)
    for g in srt:
        near = sum(1 for x in srt if abs(x - g) <= 0.25 * g)
        if near >= 4:
            return g
    return srt[len(srt) // 2]


def _baud(trace, net, source, nominal_baud) -> Measurement:
    """The bit rate a serial line's edges show: least-squares bit time
    over intervals that are whole numbers of bits."""
    times = [t for t, _ in trace.edges]
    gaps = [b - a for a, b in zip(times, times[1:]) if b > a]
    if len(gaps) < 2:
        raise MeasureError(f"{net or 'the line'}: too few edges for a bit rate")
    nominal = 1 / nominal_baud if nominal_baud else _shortest_common(gaps)
    edges_ns = trace.edges_ns()
    bit_ns = wire.bit_period_ns(edges_ns, nominal * 1e9)
    if not bit_ns:
        raise MeasureError("no intervals near whole bits")
    # Bits spanned, for the uncertainty: sum n^2 as bit_period_ns weights it
    den = 0.0
    for (a, _), (b, _) in zip(edges_ns, edges_ns[1:]):
        k = round((b - a) / bit_ns)
        if 1 <= k <= 10 and abs(b - a - k * bit_ns) < bit_ns / 4:
            den += k * k
    baud = 1e9 / bit_ns
    r = trace.resolution_s or 0.0
    unc = baud * (2 * r * 1e9 / math.sqrt(den)) / bit_ns if r and den else None
    return _m("baud", baud, net, unc, source=source,
              note=f"bit time {bit_ns:.1f} ns")


# -- analog -------------------------------------------------------------------------

def threshold(trace: AnalogTrace, *, low: float | None = None,
              high: float | None = None) -> DigitalTrace:
    """A logic line from samples: high above @high, low below @low
    (defaults: 60 % and 40 % of vmin..vmax), crossing times interpolated."""
    vals = trace.values
    if not vals:
        raise MeasureError("no samples")
    vmin, vmax = min(vals), max(vals)
    span = vmax - vmin
    hi = high if high is not None else vmin + 0.6 * span
    lo = low if low is not None else vmin + 0.4 * span
    level = 1 if vals[0] >= (hi + lo) / 2 else 0
    initial, edges = level, []
    for k in range(1, len(vals)):
        a, b = vals[k - 1], vals[k]
        if level == 0 and b >= hi:
            level = 1
        elif level == 1 and b <= lo:
            level = 0
        else:
            continue
        mid = (hi + lo) / 2
        frac = (mid - a) / (b - a) if b != a else 1.0
        edges.append((trace.time(k - 1) + max(0.0, min(1.0, frac))
                      * trace.dt_s, level))
    return DigitalTrace(initial, edges, trace.t0_s, trace.t_end_s,
                        resolution_s=trace.dt_s)


def _transitions(trace: AnalogTrace, rising: bool) -> list[float]:
    vals = trace.values
    vmin, vmax = min(vals), max(vals)
    p10, p90 = vmin + 0.1 * (vmax - vmin), vmin + 0.9 * (vmax - vmin)
    a, b = (p10, p90) if rising else (p90, p10)
    out, start = [], None

    def crossed(x, y, level):
        return (x < level <= y) if rising else (x > level >= y)

    def at(k, level):
        x, y = vals[k - 1], vals[k]
        f = (level - x) / (y - x) if y != x else 1.0
        return trace.time(k - 1) + f * trace.dt_s
    for k in range(1, len(vals)):
        x, y = vals[k - 1], vals[k]
        if crossed(x, y, a):
            start = at(k, a)
        if start is not None and crossed(x, y, b):
            out.append(at(k, b) - start)
            start = None
    return out


def analog(trace: AnalogTrace, quantity: str, *, net: str = "",
           source: str = "") -> Measurement:
    if quantity not in ANALOG:
        raise MeasureError(f"{quantity} is not measured on samples "
                           f"(these are: {', '.join(ANALOG)})")
    vals = trace.values
    if not vals:
        raise MeasureError("no samples")
    if quantity in ("voltage_dc", "voltage_rms", "vmax", "vmin", "vpp"):
        value = {"voltage_dc": lambda: sum(vals) / len(vals),
                 "voltage_rms": lambda: math.sqrt(sum(x * x for x in vals)
                                                  / len(vals)),
                 "vmax": lambda: max(vals), "vmin": lambda: min(vals),
                 "vpp": lambda: max(vals) - min(vals)}[quantity]()
        if trace.unit != "V":
            raise MeasureError(f"{quantity} of samples in {trace.unit}")
        return _m(quantity, value, net, source=source)
    if quantity in ("rise_time", "fall_time"):
        times = _transitions(trace, quantity == "rise_time")
        if not times:
            raise MeasureError(f"no complete {quantity.split('_')[0]}ing edge")
        return _m(quantity, sum(times) / len(times), net, trace.dt_s,
                  source=source)
    return digital(threshold(trace), quantity, net=net, source=source)

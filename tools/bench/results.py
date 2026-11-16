# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The four result formats every backend returns, and their JSON.

- edges per channel (DigitalTrace, in a LogicCapture),
- analog samples with a time base and a scale (AnalogTrace, in an
  AnalogCapture),
- decoded frames with timestamps (Frame, in Frames),
- scalar measurements with a unit and, when known, an uncertainty
  (Measurement).

Times are seconds on the session's timeline: on the twin, virtual time
from reset; on a bench, from the session's start (an instrument's own
clock is offset onto it by its driver). A capture keyed by net names
("pin:PC0") means the same on both, so twin and bench results compare
directly.

Every result has to_json() -> a plain dict (with "kind") and
from_json(); result_from_json() reads any of them back.
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field

SCHEMA = "pp-bench/1"


def _r(t: float) -> float:
    """A time for JSON: picoseconds are plenty."""
    return round(t, 12)


# -- edges ------------------------------------------------------------------------

@dataclass
class DigitalTrace:
    """One logic line: @initial, its level at @t_start_s, then each change
    as (time s, level after it). @resolution_s is how exact an edge time
    is: a logic analyzer's sample period, the twin's instruction quantum.
    @gaps are spans with no data (an instrument that dropped samples)."""
    initial: int
    edges: list[tuple[float, int]]
    t_start_s: float
    t_end_s: float
    resolution_s: float | None = None
    gaps: list[tuple[float, float]] = field(default_factory=list)

    def level_at(self, t: float) -> int:
        i = bisect.bisect_right([e[0] for e in self.edges], t)
        return self.edges[i - 1][1] if i else self.initial

    def shifted(self, dt: float) -> "DigitalTrace":
        """The same line with every time moved by @dt seconds."""
        return DigitalTrace(self.initial, [(t + dt, v) for t, v in self.edges],
                            self.t_start_s + dt, self.t_end_s + dt,
                            self.resolution_s,
                            [(a + dt, b + dt) for a, b in self.gaps])

    def edges_ns(self) -> list[tuple[float, int]]:
        """(t ns, level) pairs, as tools/instruments/wire.py takes them."""
        return [(t * 1e9, v) for t, v in self.edges]

    def to_json(self) -> dict:
        return {"initial": self.initial,
                "edges": [[_r(t), v] for t, v in self.edges],
                "t_start_s": _r(self.t_start_s), "t_end_s": _r(self.t_end_s),
                "resolution_s": self.resolution_s,
                "gaps": [[_r(a), _r(b)] for a, b in self.gaps]}

    @classmethod
    def from_json(cls, d: dict) -> "DigitalTrace":
        return cls(int(d["initial"]), [(float(t), int(v)) for t, v in d["edges"]],
                   float(d["t_start_s"]), float(d["t_end_s"]),
                   d.get("resolution_s"),
                   [(float(a), float(b)) for a, b in d.get("gaps", [])])

    @classmethod
    def from_levels(cls, initial: int, transitions: list[float],
                    t_start_s: float, t_end_s: float, **kw) -> "DigitalTrace":
        """From toggle times (Saleae's export form)."""
        level, edges = initial, []
        for t in transitions:
            level ^= 1
            edges.append((t, level))
        return cls(initial, edges, t_start_s, t_end_s, **kw)


@dataclass
class LogicCapture:
    """Edges per net (or per instrument channel, below the bench)."""
    traces: dict[str, DigitalTrace]
    source: str = ""                # "twin", or the instrument's id
    meta: dict = field(default_factory=dict)
    kind = "edges"

    def __getitem__(self, net: str) -> DigitalTrace:
        return self.traces[net]

    def to_json(self) -> dict:
        return {"kind": self.kind, "schema": SCHEMA, "source": self.source,
                "meta": self.meta,
                "traces": {k: v.to_json() for k, v in self.traces.items()}}

    @classmethod
    def from_json(cls, d: dict) -> "LogicCapture":
        return cls({k: DigitalTrace.from_json(v)
                    for k, v in d["traces"].items()},
                   d.get("source", ""), d.get("meta", {}))


# -- analog samples ------------------------------------------------------------------

@dataclass
class AnalogTrace:
    """Samples at a fixed rate: sample k is at t0_s + k * dt_s and reads
    codes[k] * scale + offset in @unit. A scope's raw ADC codes go here
    unchanged with its scale and offset; other sources quantise with
    from_values(). Values are at the probe tip (attenuation applied)."""
    t0_s: float
    dt_s: float
    codes: list[int]
    scale: float = 1.0
    offset: float = 0.0
    unit: str = "V"
    bandwidth_hz: float | None = None
    note: str = ""                  # e.g. "ideal logic levels"

    @property
    def values(self) -> list[float]:
        return [c * self.scale + self.offset for c in self.codes]

    @property
    def t_end_s(self) -> float:
        return self.t0_s + self.dt_s * max(0, len(self.codes) - 1)

    def time(self, k: int) -> float:
        return self.t0_s + k * self.dt_s

    @classmethod
    def from_values(cls, t0_s: float, dt_s: float, values: list[float], *,
                    unit: str = "V", resolution: float = 1e-4,
                    **kw) -> "AnalogTrace":
        """Quantise @values to steps of @resolution (in @unit)."""
        return cls(t0_s, dt_s, [round(v / resolution) for v in values],
                   resolution, 0.0, unit, **kw)

    def to_json(self) -> dict:
        return {"t0_s": _r(self.t0_s), "dt_s": self.dt_s, "unit": self.unit,
                "scale": self.scale, "offset": self.offset,
                "codes": list(self.codes), "bandwidth_hz": self.bandwidth_hz,
                "note": self.note}

    @classmethod
    def from_json(cls, d: dict) -> "AnalogTrace":
        return cls(float(d["t0_s"]), float(d["dt_s"]),
                   [int(c) for c in d["codes"]], float(d["scale"]),
                   float(d["offset"]), d.get("unit", "V"),
                   d.get("bandwidth_hz"), d.get("note", ""))


@dataclass
class AnalogCapture:
    traces: dict[str, AnalogTrace]
    source: str = ""
    meta: dict = field(default_factory=dict)
    kind = "analog"

    def __getitem__(self, net: str) -> AnalogTrace:
        return self.traces[net]

    def to_json(self) -> dict:
        return {"kind": self.kind, "schema": SCHEMA, "source": self.source,
                "meta": self.meta,
                "traces": {k: v.to_json() for k, v in self.traces.items()}}

    @classmethod
    def from_json(cls, d: dict) -> "AnalogCapture":
        return cls({k: AnalogTrace.from_json(v)
                    for k, v in d["traces"].items()},
                   d.get("source", ""), d.get("meta", {}))


# -- decoded frames ----------------------------------------------------------------

@dataclass
class Frame:
    """One decoded unit: a UART character, an SPI word, an I2C byte or
    condition. @kind: "data" (value set), "start", "stop" (I2C
    conditions). @flags name what went wrong: "framing", "parity", "nack".
    @miso is SPI's second line."""
    t_s: float
    value: int | None = None
    kind: str = "data"
    t_end_s: float | None = None
    flags: list[str] = field(default_factory=list)
    miso: int | None = None

    def to_json(self) -> dict:
        d = {"t_s": _r(self.t_s), "kind": self.kind, "value": self.value}
        if self.t_end_s is not None:
            d["t_end_s"] = _r(self.t_end_s)
        if self.flags:
            d["flags"] = list(self.flags)
        if self.miso is not None:
            d["miso"] = self.miso
        return d

    @classmethod
    def from_json(cls, d: dict) -> "Frame":
        return cls(float(d["t_s"]), d.get("value"), d.get("kind", "data"),
                   d.get("t_end_s"), list(d.get("flags", [])), d.get("miso"))


@dataclass
class Frames:
    """A decode: the protocol, which net plays which role ({"rx":
    "pin:PC0"}, {"sck":..., "mosi":...}, {"scl":..., "sda":...}), the
    settings used and the frames in time order."""
    protocol: str
    lines: dict[str, str]
    settings: dict
    frames: list[Frame]
    source: str = ""
    decoder: str = "pp"             # "pp" (tools/bench/decode.py) or the instrument's
    kind = "frames"

    def data(self) -> bytes:
        """The data values, as bytes (UART text, SPI MOSI, I2C bytes)."""
        return bytes(f.value & 0xFF for f in self.frames
                     if f.kind == "data" and f.value is not None)

    def text(self) -> str:
        return self.data().decode("latin-1")

    def errors(self) -> list[Frame]:
        return [f for f in self.frames if f.flags]

    def to_json(self) -> dict:
        return {"kind": self.kind, "schema": SCHEMA, "protocol": self.protocol,
                "lines": self.lines, "settings": self.settings,
                "source": self.source, "decoder": self.decoder,
                "frames": [f.to_json() for f in self.frames]}

    @classmethod
    def from_json(cls, d: dict) -> "Frames":
        return cls(d["protocol"], d["lines"], d.get("settings", {}),
                   [Frame.from_json(f) for f in d["frames"]],
                   d.get("source", ""), d.get("decoder", "pp"))


# -- scalar measurements -----------------------------------------------------------------

@dataclass
class Measurement:
    """A number with its unit. @uncertainty is a +/- bound in the same
    unit when the source states one (a data sheet accuracy, a sample
    period), else None: unknown, not zero. @method: "instrument" (the
    instrument measured it), "computed" (from a capture, by
    tools/bench/measure.py), "model" (the twin's model says so)."""
    quantity: str
    value: float
    unit: str
    net: str = ""
    uncertainty: float | None = None
    source: str = ""
    method: str = "computed"
    t_s: float | None = None
    note: str = ""
    kind = "measurement"

    def within(self, other: "Measurement", abs_tol: float = 0.0,
               rel_tol: float = 0.0) -> bool:
        """Do the two agree within the tolerances plus both uncertainties?"""
        if self.unit != other.unit:
            return False
        if math.isnan(self.value) or math.isnan(other.value):
            return False
        slack = (abs_tol + rel_tol * max(abs(self.value), abs(other.value))
                 + (self.uncertainty or 0.0) + (other.uncertainty or 0.0))
        return abs(self.value - other.value) <= slack * (1 + 1e-9) + 1e-15

    def to_json(self) -> dict:
        d = {"kind": self.kind, "schema": SCHEMA, "quantity": self.quantity,
             "value": self.value, "unit": self.unit, "net": self.net,
             "uncertainty": self.uncertainty, "source": self.source,
             "method": self.method}
        if self.t_s is not None:
            d["t_s"] = _r(self.t_s)
        if self.note:
            d["note"] = self.note
        return d

    @classmethod
    def from_json(cls, d: dict) -> "Measurement":
        return cls(d["quantity"], float(d["value"]), d["unit"],
                   d.get("net", ""), d.get("uncertainty"), d.get("source", ""),
                   d.get("method", "computed"), d.get("t_s"),
                   d.get("note", ""))


KINDS = {"edges": LogicCapture, "analog": AnalogCapture, "frames": Frames,
         "measurement": Measurement}


def result_from_json(d: dict):
    """Any result from its to_json() dict."""
    try:
        return KINDS[d["kind"]].from_json(d)
    except KeyError:
        raise ValueError(f"not a bench result (kind {d.get('kind')!r})") \
            from None

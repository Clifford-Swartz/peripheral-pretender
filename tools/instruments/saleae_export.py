# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Saleae Logic 2's digital binary export, and comparing it with a twin pad.

Logic 2 cannot import data, and Saleae calls its .sal format undocumented
and unstable, so twin-vs-Saleae comparisons read its documented export
(File > Export Raw Data > Binary, one file per channel):

- Version 0 ("Binary export format - Logic 2"; Logic 8, Logic Pro 8 and
  Logic Pro 16 still write it):
    byte[8] "<SALEAE>", int32 version (0), int32 type (0: digital),
    uint32 initial_state, double begin_time, double end_time,
    uint64 num_transitions, double transition_time[num_transitions]
- Version 1 ("Binary and CSV export formats (2025 update)"):
    byte[8] "<SALEAE>", int32 version (1), int32 type (0: digital),
    uint64 chunk_count, then per chunk: uint32 initial_state,
    double sample_rate, double begin_time, double end_time,
    uint64 num_transitions, double transition_time[num_transitions]
    Gaps between chunks are data the capture lost (a channel off, USB
    bandwidth).

All little-endian, no padding; times in seconds, absolute; the level
toggles at each transition, starting from initial_state. Version 0 carries
no sample rate.

Also here: the nearest (digital, analog) sample-rate pair a device allows
(Logic 2 refuses any other and lists the allowed pairs in its
InvalidRequestError), and a bit-level comparison of a UART line captured
by Saleae with the same line on a probed twin pad.
"""
from __future__ import annotations

import json
import math
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

MAGIC = b"<SALEAE>"
DIGITAL = 0
ANALOG = 1


class ExportError(ValueError):
    pass


@dataclass
class Chunk:
    initial_state: int
    begin_time: float
    end_time: float
    transitions: list[float]
    sample_rate: float | None = None    # version 1 only

    def edges(self) -> list[tuple[float, int]]:
        """(time, level after it) of each transition."""
        level = self.initial_state
        out = []
        for t in self.transitions:
            level ^= 1
            out.append((t, level))
        return out


@dataclass
class DigitalExport:
    version: int
    chunks: list[Chunk] = field(default_factory=list)

    @property
    def initial_state(self) -> int:
        return self.chunks[0].initial_state if self.chunks else 0

    @property
    def begin_time(self) -> float:
        return self.chunks[0].begin_time if self.chunks else 0.0

    @property
    def end_time(self) -> float:
        return self.chunks[-1].end_time if self.chunks else 0.0

    @property
    def sample_rate(self) -> float | None:
        return self.chunks[0].sample_rate if self.chunks else None

    def edges(self) -> list[tuple[float, int]]:
        """Every chunk's edges in time order. A chunk that starts at
        another level than the last one left adds an edge at its start."""
        out: list[tuple[float, int]] = []
        level = None
        for c in self.chunks:
            if level is not None and c.initial_state != level:
                out.append((c.begin_time, c.initial_state))
            out += c.edges()
            level = c.edges()[-1][1] if c.transitions else c.initial_state
        return out

    def gaps(self) -> list[tuple[float, float]]:
        """Spans between chunks: no data."""
        return [(a.end_time, b.begin_time)
                for a, b in zip(self.chunks, self.chunks[1:])
                if b.begin_time > a.end_time]


def _take(buf: bytes, pos: int, fmt: str):
    size = struct.calcsize(fmt)
    if pos + size > len(buf):
        raise ExportError(f"file ends at byte {len(buf)}; {size} more "
                          f"wanted at {pos}")
    return struct.unpack_from(fmt, buf, pos), pos + size


def _times(buf: bytes, pos: int, n: int) -> tuple[list[float], int]:
    if pos + 8 * n > len(buf):
        raise ExportError(f"{n} transitions do not fit in the file")
    return list(struct.unpack_from(f"<{n}d", buf, pos)), pos + 8 * n


def parse_digital(buf: bytes) -> DigitalExport:
    """A digital binary export (version 0 or 1) from its bytes."""
    (magic, version, kind), pos = _take(buf, 0, "<8sii")
    if magic != MAGIC:
        raise ExportError(f"not a Saleae binary export (starts {magic!r})")
    if kind != DIGITAL:
        raise ExportError(f"type {kind}: not digital data")
    if version == 0:
        (state, begin, end, n), pos = _take(buf, pos, "<IddQ")
        times, pos = _times(buf, pos, n)
        chunks = [Chunk(state, begin, end, times)]
    elif version == 1:
        (count,), pos = _take(buf, pos, "<Q")
        chunks = []
        for _ in range(count):
            (state, rate, begin, end, n), pos = _take(buf, pos, "<IdddQ")
            times, pos = _times(buf, pos, n)
            chunks.append(Chunk(state, begin, end, times, rate))
    else:
        raise ExportError(f"version {version} not known (0 and 1 are)")
    if pos != len(buf):
        raise ExportError(f"{len(buf) - pos} bytes after the data")
    for c in chunks:
        if c.initial_state not in (0, 1):
            raise ExportError(f"initial state {c.initial_state}")
    return DigitalExport(version, chunks)


def read_digital(path) -> DigitalExport:
    return parse_digital(Path(path).read_bytes())


def write_digital(path, export: DigitalExport) -> Path:
    """Write @export in its version's layout (tests, and twin edges for
    tools that read Saleae's export)."""
    out = bytearray(struct.pack("<8sii", MAGIC, export.version, DIGITAL))
    if export.version == 0:
        if len(export.chunks) != 1:
            raise ExportError("version 0 holds one span")
        c = export.chunks[0]
        out += struct.pack("<IddQ", c.initial_state, c.begin_time,
                           c.end_time, len(c.transitions))
        out += struct.pack(f"<{len(c.transitions)}d", *c.transitions)
    elif export.version == 1:
        out += struct.pack("<Q", len(export.chunks))
        for c in export.chunks:
            out += struct.pack("<IdddQ", c.initial_state, c.sample_rate or 0.0,
                               c.begin_time, c.end_time, len(c.transitions))
            out += struct.pack(f"<{len(c.transitions)}d", *c.transitions)
    else:
        raise ExportError(f"version {export.version} not known")
    Path(path).write_bytes(bytes(out))
    return Path(path)


# -- sample rates -----------------------------------------------------------

_NUM = r"(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*([kKMG]?)(?:\s*(?:S/s|Sa/s|Hz|sps))?"
_SCALE = {"": 1, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9}


def _rate(num: str, unit: str) -> int:
    return round(float(num) * _SCALE[unit])


def parse_rate_pairs(text: str) -> list[tuple[int, int]]:
    """The (digital, analog) pairs an error message lists: "(500000000,
    0)", "digital: 500 MS/s, analog: 50 MS/s" and the like, or the JSON
    objects Logic 2.4.48 lists ({"digital":500000000,"isAnalogDownsampled":
    false}; no "analog" key is analog 0)."""
    pairs = []
    for m in re.finditer(r"\{[^{}]*\}", text):
        try:
            obj = json.loads(m.group(0))
        except ValueError:
            continue
        if isinstance(obj, dict) and "digital" in obj:
            pairs.append((int(obj["digital"]), int(obj.get("analog") or 0)))
    if pairs:
        return sorted(set(pairs))
    for m in re.finditer(r"\(\s*" + _NUM + r"\s*,\s*" + _NUM + r"\s*\)", text):
        pairs.append((_rate(m[1], m[2]), _rate(m[3], m[4])))
    if not pairs:
        for m in re.finditer(r"digital\w*\W+" + _NUM + r"\W+analog\w*\W+"
                             + _NUM, text, re.IGNORECASE):
            pairs.append((_rate(m[1], m[2]), _rate(m[3], m[4])))
    return sorted(set(pairs))


def nearest_sample_rates(digital: float, analog: float,
                         allowed) -> tuple[int, int]:
    """The allowed (digital, analog) pair nearest to the one wanted: an
    InvalidRequestError's text or a list of pairs. A digital rate at least
    the one wanted comes first (it still resolves the signal), then the
    nearest digital rate by ratio, then the nearest analog rate. Analog 0
    means no analog channels; a pair with analog is only taken for 0 when
    none without is allowed."""
    pairs = parse_rate_pairs(allowed) if isinstance(allowed, str) else \
        sorted({(int(d), int(a)) for d, a in allowed})
    if not pairs:
        raise ValueError("no allowed (digital, analog) pairs given")

    def dist(want, have):
        if want <= 0 or have <= 0:
            return 0.0 if want <= 0 and have <= 0 else math.inf
        return abs(math.log(have / want))

    def score(p):
        d, a = p
        return (digital > 0 and d < digital, dist(digital, d),
                dist(analog, a), -d, -a)
    return min(pairs, key=score)


# -- comparison ---------------------------------------------------------------

@dataclass
class EdgeComparison:
    baud: float
    bits: int                           # bit periods compared
    edges: int                          # edge pairs compared
    errors_ns: list[float]              # twin - Saleae, per edge, aligned
    mismatched_bits: list[tuple[int, int, int]]   # (bit, saleae, twin)
    extra_edges: int                    # edges one side has and not the other

    @property
    def max_error_ns(self) -> float:
        return max((abs(e) for e in self.errors_ns), default=0.0)

    @property
    def match(self) -> bool:
        return not self.mismatched_bits and not self.extra_edges

    def report(self) -> str:
        return (f"{self.bits} bits at {self.baud:g} baud: "
                f"{len(self.mismatched_bits)} mismatched, {self.edges} edges "
                f"compared, timing error max {self.max_error_ns:.0f} ns "
                f"({self.max_error_ns * self.baud / 1e9:.1%} of a bit), "
                f"{self.extra_edges} unpaired edges")


def _first_start(edges, level0: int) -> int | None:
    """Index of the first falling edge from idle high: a start bit."""
    level = level0
    for i, (_, v) in enumerate(edges):
        if v == 0 and level == 1:
            return i
        level = v
    return None


def compare_uart_edges(saleae: list[tuple[float, int]], saleae_level0: int,
                       twin: list[tuple[float, int]], twin_level0: int,
                       baud: float, *, max_bits: int | None = None
                       ) -> EdgeComparison:
    """Line a Saleae capture (edges in s) up with a twin pad (edges in ns)
    on each one's first start bit, then compare bit by bit: the level at
    each bit's middle, and the time of each edge (twin minus Saleae).
    Both are cut at the shorter of the two."""
    sa = [(t * 1e9, v) for t, v in saleae]
    i0, j0 = _first_start(sa, saleae_level0), _first_start(twin, twin_level0)
    if i0 is None or j0 is None:
        raise ValueError("no start bit in "
                         + ("the Saleae capture" if i0 is None else "the twin"))
    ts0, tt0 = sa[i0][0], twin[j0][0]
    a = [(t - ts0, v) for t, v in sa[i0:]]
    b = [(t - tt0, v) for t, v in twin[j0:]]
    bit = 1e9 / baud
    span = min(a[-1][0], b[-1][0]) + bit
    nbits = int(span // bit)
    if max_bits is not None:
        nbits = min(nbits, max_bits)
    end = nbits * bit

    def level(edges, t):
        lv = 1
        for te, v in edges:
            if te > t:
                break
            lv = v
        return lv

    mism = []
    for k in range(nbits):
        t = (k + 0.5) * bit
        ls, lt = level(a, t), level(b, t)
        if ls != lt:
            mism.append((k, ls, lt))
    ea = [e for e in a if e[0] < end]
    eb = [e for e in b if e[0] < end]
    errors = []
    jb = 0
    paired = 0
    for t, v in ea:
        # The twin's edge of the same direction within half a bit
        best = None
        for j in range(jb, len(eb)):
            if eb[j][0] - t > bit / 2:
                break
            if eb[j][1] == v and abs(eb[j][0] - t) <= bit / 2:
                best = j
                break
        if best is not None:
            errors.append(eb[best][0] - t)
            jb = best + 1
            paired += 1
    extra = (len(ea) - paired) + (len(eb) - paired)
    return EdgeComparison(baud, nbits, paired, errors, mism, extra)

# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""A circuit's waveform as the analog host records it (serve --wave, pp run
--circuit ... --wave): a "# t_s node..." line, then every accepted time
point, the virtual time in seconds and each node's voltage.

Two runs of one circuit (on pp-qemu and on Renode) are compared with it:
ngspice chooses its own time points in each, so a node is read between
them (straight lines, as ngspice's own output is drawn)."""

from __future__ import annotations

import bisect
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Wave:
    nodes: list[str]
    t: list[float]                  # seconds, ascending
    v: dict[str, list[float]]       # node -> volts at each time

    def at(self, node: str, t: float) -> float:
        """@node's voltage at @t."""
        ts, vs = self.t, self.v[node.lower()]
        i = bisect.bisect_right(ts, t)
        if i <= 0:
            return vs[0]
        if i >= len(ts):
            return vs[-1]
        a, b = ts[i - 1], ts[i]
        return vs[i - 1] + (vs[i] - vs[i - 1]) * (t - a) / (b - a) \
            if b > a else vs[i]

    def crossing(self, node: str, level: float, rising: bool = True,
                 after: float = 0.0) -> float | None:
        """When @node first crosses @level after @after (None: never)."""
        ts, vs = self.t, self.v[node.lower()]
        for i in range(max(1, bisect.bisect_right(ts, after)), len(ts)):
            a, b = vs[i - 1], vs[i]
            if (a < level <= b) if rising else (a > level >= b):
                return ts[i - 1] + (ts[i] - ts[i - 1]) * (level - a) / (b - a)
        return None


def load(path: str | Path) -> Wave:
    nodes: list[str] = []
    t: list[float] = []
    cols: list[list[float]] = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            w = line.split()
            if not w:
                continue
            if w[0] == "#":
                nodes = w[2:]
                cols = [[] for _ in nodes]
            elif len(w) == len(nodes) + 1:      # a line cut short: the end
                t.append(float(w[0]))
                for col, x in zip(cols, w[1:]):
                    col.append(float(x))
    return Wave(nodes, t, dict(zip(nodes, cols)))


def worst(a: Wave, b: Wave, node: str, start: float, end: float,
          step: float, a0: float = 0.0, b0: float = 0.0) -> tuple[float, float]:
    """The largest difference of @node between two runs, read every @step
    seconds from @start to @end after each run's own origin (@a0, @b0: an
    edge both have); (volts, when after the origin)."""
    big, when = 0.0, start
    n = int((end - start) / step)
    for k in range(n + 1):
        x = start + k * step
        d = abs(a.at(node, a0 + x) - b.at(node, b0 + x))
        if d > big:
            big, when = d, x
    return big, when

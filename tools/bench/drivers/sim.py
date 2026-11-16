# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""A simulated logic analyzer that plays known waveforms.

For tests and rehearsals with no hardware: a bench file can wire nets to a
`sim` instrument whose channels play what its options say, sampled like a
real analyzer would (each edge moved to its sample, at sample_rate_hz).

    instruments:
      la: {driver: sim, sample_rate_hz: 50e6, channels: {
             "0": {uart: {text: "hello\\r\\n", baud: 115200, start_s: 0.001}},
             "1": {square: {frequency_hz: 1000, duty: 0.25}},
             "2": {vcd: capture.vcd, signal: tx},
             "3": {initial: 1, edges: [[0.001, 0], [0.002, 1]]}}}

Code can also hand it a DigitalTrace (set_trace()). A capture returns the
part of each waveform from 0 to the duration, or from its trigger.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

from .. import vocabulary as v
from ..capabilities import Instrument, InstrumentError, LogicAnalyzer
from ..results import DigitalTrace


def uart_edges(data: bytes, baud: float, *, start_s: float = 0.0,
               data_bits: int = 8, parity: str | None = None,
               stop_bits: int = 1, gap_bits: float = 0.0,
               lsb_first: bool = True) -> list[tuple[float, int]]:
    """The edges of @data sent on an idle-high UART line at @baud."""
    bit = 1.0 / baud
    levels: list[tuple[float, int]] = []
    t = start_s
    for byte in data:
        bits = [(byte >> k) & 1 for k in range(data_bits)]
        if not lsb_first:
            bits.reverse()
        frame = [0] + bits
        if parity is not None:
            frame.append((sum(bits) + (parity == "odd")) % 2)
        frame += [1] * stop_bits
        for b in frame:
            levels.append((t, b))
            t += bit
        t += gap_bits * bit
    edges, level = [], 1
    for t, b in levels:
        if b != level:
            edges.append((t, b))
            level = b
    return edges


def square_edges(frequency_hz: float, duty: float, t_end: float,
                 start_s: float = 0.0) -> list[tuple[float, int]]:
    period = 1.0 / frequency_hz
    edges = []
    k = 0
    while True:
        t = start_s + k * period
        if t > t_end:
            break
        edges.append((t, 1))
        if t + duty * period <= t_end:
            edges.append((t + duty * period, 0))
        k += 1
    return edges


def read_vcd(path: str | Path, signal: str) -> tuple[int, list[tuple[float, int]]]:
    """One wire of a VCD: (initial level, edges in seconds)."""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    scale = 1e-9
    m = re.search(r"\$timescale\s+(\d+)\s*(s|ms|us|ns|ps)\s+\$end", text)
    if m:
        scale = int(m.group(1)) * {"s": 1, "ms": 1e-3, "us": 1e-6, "ns": 1e-9,
                                   "ps": 1e-12}[m.group(2)]
    ident = None
    for vm in re.finditer(r"\$var\s+\w+\s+\d+\s+(\S+)\s+(\S+)", text):
        if vm.group(2) == signal:
            ident = vm.group(1)
    if ident is None:
        raise InstrumentError(f"{path}: no signal {signal!r}")
    body = text.split("$enddefinitions", 1)[1]
    t, initial, edges, level = 0.0, None, [], None
    for tok in body.split():
        if tok.startswith("#"):
            t = int(tok[1:]) * scale
        elif tok[1:] == ident and tok[0] in "01":
            lv = int(tok[0])
            if initial is None:
                initial = level = lv
            elif lv != level:
                edges.append((t, lv))
                level = lv
    return initial or 0, edges


class SimInstrument(Instrument, LogicAnalyzer):
    driver = "sim"
    description = "Simulated logic analyzer playing known waveforms"

    def __init__(self, id, **kw):
        super().__init__(id, **kw)
        self.rate = float(self.options.get("sample_rate_hz", 100e6))
        self.traces: dict[str, tuple[int, list[tuple[float, int]]]] = {}
        self._armed: dict | None = None
        for ch, spec in (self.options.get("channels") or {}).items():
            self.traces[str(ch)] = self._from_spec(spec)

    def _from_spec(self, spec: dict) -> tuple[int, list]:
        if "uart" in spec:
            u = dict(spec["uart"])
            data = u.pop("text", "").encode("latin-1") + \
                bytes(u.pop("bytes", []))
            return 1, uart_edges(data, float(u.pop("baud")), **u)
        if "square" in spec:
            s = spec["square"]
            return 0, square_edges(float(s["frequency_hz"]),
                                   float(s.get("duty", 0.5)),
                                   float(s.get("t_end_s", 10.0)),
                                   float(s.get("start_s", 0.0)))
        if "vcd" in spec:
            return read_vcd(spec["vcd"], spec.get("signal", "tx"))
        if "edges" in spec:
            return int(spec.get("initial", 0)), [(float(t), int(lv))
                                                 for t, lv in spec["edges"]]
        raise InstrumentError(f"{self.id}: a channel needs uart, square, vcd "
                              "or edges")

    def set_trace(self, channel: str, trace: DigitalTrace) -> None:
        """Play @trace on @channel (times as they are)."""
        self.traces[channel] = (trace.initial, list(trace.edges))

    def channels(self, capability):
        if capability == v.LOGIC:
            n = int(self.options.get("channel_count", 16))
            return sorted(set(self.traces) | {str(i) for i in range(n)},
                          key=lambda c: (len(c), c))
        return []

    def identify(self):
        return {"manufacturer": "Peripheral Pretender", "model": "sim",
                "serial": self.id, "firmware": ""}

    def start_logic(self, channels, *, duration_s, sample_rate_hz=None,
                    threshold_v=None, trigger=None):
        rate = sample_rate_hz or self.rate
        self._armed = {"channels": list(channels), "duration": duration_s,
                       "rate": rate, "trigger": trigger}
        self.log("api", f"start_logic {','.join(channels)} {duration_s:g} s "
                 f"at {rate:g} S/s")

    def fetch_logic(self, timeout_s=60.0):
        if not self._armed:
            raise InstrumentError(f"{self.id}: no capture armed")
        req, self._armed = self._armed, None
        dt = 1.0 / req["rate"]
        d = req["duration"]
        t0 = 0.0
        trig = req["trigger"]
        if trig is not None:
            initial, edges = self.traces.get(trig.source, (0, []))
            want = {"rising": (1,), "falling": (0,), "either": (0, 1)}[trig.edge]
            hit = next((t for t, lv in edges if lv in want), None)
            if hit is None:
                raise InstrumentError(f"{self.id}: trigger never came")
            t0 = hit - trig.position * d
        shift = -(t0 + trig.position * d) if trig is not None else 0.0
        out = {}
        for ch in req["channels"]:
            initial, edges = self.traces.get(ch, (0, []))
            level, kept = initial, []
            for t, lv in edges:
                ts = math.ceil(t / dt - 1e-9) * dt     # the sample that sees it
                if ts <= t0:
                    level = lv
                elif ts <= t0 + d and lv != (kept[-1][1] if kept else level):
                    kept.append((ts + shift, lv))
            out[ch] = DigitalTrace(level, kept, t0 + shift, t0 + d + shift,
                                   resolution_s=dt)
        self.log("api", "fetch_logic")
        return out

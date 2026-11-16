# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""RIGOL DS1000Z oscilloscopes: the example of a Python driver over a
model file (tools/bench/models/rigol-ds1000z.yaml).

Everything a table can say stays in the table; the code adds what it
cannot: choosing volts/div and s/div from the range and duration asked
for, waiting for a single acquisition, and reading the waveform, a TMC
block of bytes scaled by :WAVeform:PREamble? (RIGOL DS1000Z Programming
Guide PGA19110-1110, May 2019, :WAVeform commands, 2-221 to 2-230):

    volts = (byte - YORigin - YREFerence) * YINCrement
    time  = XORigin + k * XINCrement      (XREFerence is always 0)

So a sample's code goes into AnalogTrace.codes unchanged, with scale =
YINCrement and offset = -(YORigin + YREFerence) * YINCrement.

NORMal mode reads the 1200 points on screen; options {"waveform_mode":
"raw"} reads the internal memory instead, in batches of at most 250 000
points (BYTE format), with the scope stopped.

Other RIGOL scopes with the same :WAVeform commands (MSO5000, DHO800/900)
run on this driver through their own model files, which set what differs
in their "scpi:" table: divisions_x (the record's horizontal divisions)
and raw_batch (points per :WAVeform:DATA? in RAW mode).
"""

from __future__ import annotations

import math
import time

from .. import vocabulary as v
from ..capabilities import InstrumentError, Scope, Unsupported
from ..results import AnalogTrace
from .scpi import ScpiInstrument, channel_number, parse_block

DIVISIONS_X = 12        # the record is 12 horizontal divisions (2-7)
# Vertical divisions: the guide does not say; YINCrement = scale / 25 in
# NORMal mode (2-221) puts 25 codes in a division, so the 8-bit range spans
# about 10. The range asked for is fitted into 8, leaving headroom.
DIVISIONS_Y = 8
RAW_BATCH = 250_000     # BYTE points per :WAV:DATA? in RAW mode (2-224)
STEPS = (1, 2, 5)


def step_125(x: float, *, up: bool = True) -> float:
    """The 1-2-5 value at or above (or below) @x."""
    if x <= 0:
        raise ValueError("scale must be positive")
    e = math.floor(math.log10(x))
    cands = sorted(m * 10 ** k for k in (e - 1, e, e + 1) for m in STEPS)
    if up:
        return next(c for c in cands if c >= x * (1 - 1e-9))
    return next(c for c in reversed(cands) if c <= x * (1 + 1e-9))


class RigolDs1000z(ScpiInstrument, Scope):
    driver = "rigol-ds1000z"
    description = "RIGOL DS1000Z oscilloscopes (model file rigol-ds1000z)"

    def __init__(self, id, **kw):
        super().__init__(id, **kw)
        self._armed: dict[str, v.ChannelSetup] = {}

    def start_analog(self, channels, *, duration_s, sample_rate_hz=None,
                     trigger=None):
        if not channels:
            raise InstrumentError("no channels to capture")
        for ch, setup in channels.items():
            n = channel_number(ch)
            if ch not in self.channels(v.SCOPE):
                raise Unsupported(f"{self.id}: no channel {ch}")
            self.write(self.cmd("channel_on", n=n))
            self.write(self.cmd("channel_probe", n=n, probe=setup.probe))
            if setup.range_v:
                self.write(self.cmd("channel_scale", n=n, volts_per_div=step_125(
                    setup.range_v / DIVISIONS_Y)))
            self.write(self.cmd("channel_offset", n=n,
                                offset_v=0.0 - setup.offset_v + 0.0))
            self.write(self.cmd("channel_coupling", n=n,
                                coupling=setup.coupling.upper()))
            self.write(self.cmd("channel_bwlimit", n=n, bwl="20M" if (
                setup.bandwidth_limit_hz and setup.bandwidth_limit_hz <= 20e6)
                else "OFF"))
        divisions = float(self.scpi.get("divisions_x", DIVISIONS_X))
        self.write(self.cmd("timebase_scale",
                            seconds_per_div=step_125(duration_s / divisions)))
        if trigger is not None:
            self.write(self.cmd("trigger_source", n=channel_number(
                trigger.source)))
            self.write(self.cmd("trigger_slope", slope={
                "rising": "POSitive", "falling": "NEGative",
                "either": "RFALl"}[trigger.edge]))
            if trigger.level_v is not None:
                self.write(self.cmd("trigger_level", level_v=trigger.level_v))
        self.write(self.cmd("single"))
        self.check_errors(after="capture setup")
        self._armed = dict(channels)

    def _wait_stopped(self, timeout_s: float) -> None:
        deadline = time.monotonic() + timeout_s
        while True:
            status = self.query(self.cmd("trigger_status")).upper()
            if status.startswith("STOP"):
                return
            if time.monotonic() > deadline:
                raise InstrumentError(f"{self.id}: no trigger in {timeout_s} s "
                                      f"(status {status})")
            time.sleep(0.05)

    def preamble(self) -> dict:
        p = [float(x) for x in self.query(self.cmd("waveform_preamble")).split(",")]
        keys = ("format", "type", "points", "count", "xincrement", "xorigin",
                "xreference", "yincrement", "yorigin", "yreference")
        if len(p) != len(keys):
            raise InstrumentError(f"{self.id}: preamble has {len(p)} fields")
        return dict(zip(keys, p))

    def _read_channel(self, n: int) -> tuple[dict, bytes]:
        raw_mode = self.options.get("waveform_mode", "normal").lower() == "raw"
        self.write(self.cmd("waveform_source", n=n))
        self.write(self.cmd("waveform_mode", mode="RAW" if raw_mode else "NORMal"))
        self.write(self.cmd("waveform_format"))
        pre = self.preamble()
        if not raw_mode:
            return pre, parse_block(self.query_raw(self.cmd("waveform_data")))
        data = bytearray()
        points = int(pre["points"])
        batch = int(self.scpi.get("raw_batch", RAW_BATCH))
        for first in range(1, points + 1, batch):
            last = min(points, first + batch - 1)
            self.write(self.cmd("waveform_start", first=first))
            self.write(self.cmd("waveform_stop", last=last))
            data += parse_block(self.query_raw(self.cmd("waveform_data")))
        return pre, bytes(data)

    def fetch_analog(self, timeout_s=60.0):
        if not self._armed:
            raise InstrumentError(f"{self.id}: no capture armed")
        self._wait_stopped(timeout_s)
        out = {}
        for ch in self._armed:
            pre, data = self._read_channel(channel_number(ch))
            yinc = pre["yincrement"]
            bw = self.model.limit(v.SCOPE, ch, "bandwidth_hz")
            out[ch] = AnalogTrace(
                t0_s=pre["xorigin"], dt_s=pre["xincrement"], codes=list(data),
                scale=yinc, offset=-(pre["yorigin"] + pre["yreference"]) * yinc,
                unit="V", bandwidth_hz=bw)
        self.check_errors(after="waveform read")
        self._armed = {}
        return out

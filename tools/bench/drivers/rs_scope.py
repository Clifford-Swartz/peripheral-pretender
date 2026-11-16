# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Rohde & Schwarz oscilloscopes: RTB2000, RTM3000 and MXO 4, over their
model files (tools/bench/models/rs-*.yaml).

All three export a channel the same way (R&S RTB2000 User Manual
1333.1611.02 version 09, 15.9.1 "Transfer of Waveform Data" and the
example in 15.2.1; RTM3000 1335.9090.02 version 06, the same chapter; MXO 4
1335.5337.02 version 03, 17.8.4 "Waveform data export"):

    FORMat REAL,32              4-byte IEEE 754 floats, volts at the probe tip
    CHANnel<n>:DATA:HEADer?     XStart, XStop, record length, values per sample
    CHANnel<n>:DATA?            an IEEE 488.2 block of the floats

The RTB2000 example ("SING;*OPC?" then a header -4.998E-07,5.0000E-07,5000
with CHAN:DATA:XINC? 2.0E-10) shows XStart and XStop are the first and
last sample, so the sample interval is (XStop - XStart) / (length - 1).

A single acquisition is "SINGle" with *OPC: the operation-complete bit
of the event status register (*ESR?, bit 0) says it is done (IEEE 488.2;
SINGle is an overlapped command in all three manuals), so fetch polls
*ESR? instead of blocking one query for the whole timeout.

Measurements (RTB2000 and RTM3000): MEASurement<m>:SOURce, :MAIN and
:RESult:ACTual? on one measurement place the model file names; a result
that is NaN ("If no measurement was executed, no value (NAN) is
returned") is NotMeasurable, so the bench computes it from a capture.
"""

from __future__ import annotations

import math
import struct
import time

from .. import vocabulary as v
from ..capabilities import (InstrumentError, NotMeasurable, Scope,
                            Unsupported)
from ..results import AnalogTrace, Measurement
from .rigol_ds1000z import step_125
from .scpi import ScpiInstrument, channel_number, parse_block

RESOLUTION_V = 1e-6     # the floats are stored as integer microvolts


class RsScope(ScpiInstrument, Scope):
    driver = "rs-scope"
    description = ("Rohde & Schwarz RTB2000, RTM3000, MXO 4 oscilloscopes "
                   "(model files rs-rtb2000, rs-rtm3000, rs-mxo4)")

    def __init__(self, id, **kw):
        super().__init__(id, **kw)
        self._armed: dict[str, v.ChannelSetup] = {}

    def _opt(self, key: str, **values) -> None:
        if self.model.command(key) is not None:
            self.write(self.cmd(key, **values))

    def start_analog(self, channels, *, duration_s, sample_rate_hz=None,
                     trigger=None):
        if not channels:
            raise InstrumentError("no channels to capture")
        couplings = self.scpi.get("couplings") or {}
        fit = float((self.scpi.get("divisions") or {})["fit_y"])
        for ch, setup in channels.items():
            if ch not in self.channels(v.SCOPE):
                raise Unsupported(f"{self.id}: no channel {ch}")
            n = channel_number(ch)
            coupling = setup.coupling.lower()
            if coupling not in couplings:
                raise Unsupported(f"{self.id}: no {coupling} coupling")
            self.write(self.cmd("channel_on", n=n))
            self.write(self.cmd("channel_probe", n=n, probe=setup.probe))
            if setup.range_v:
                self.write(self.cmd("channel_scale", n=n, volts_per_div=step_125(
                    setup.range_v / fit)))
            self._opt("channel_position", n=n)
            self.write(self.cmd("channel_offset", n=n, offset_v=setup.offset_v))
            self.write(self.cmd("channel_coupling", n=n,
                                coupling=couplings[coupling]))
            bw = "B20" if (setup.bandwidth_limit_hz and
                           setup.bandwidth_limit_hz <= 20e6) else "FULL"
            self.write(self.cmd("channel_bandwidth", n=n, bandwidth=bw))
        self.write(self.cmd("timebase_range", seconds=duration_s))
        if trigger is not None:
            slopes = self.scpi.get("slopes") or {}
            if trigger.edge not in slopes:
                raise Unsupported(f"{self.id}: no {trigger.edge} trigger")
            n = channel_number(trigger.source)
            self.write(self.cmd("trigger_source", n=n))
            self.write(self.cmd("trigger_slope", slope=slopes[trigger.edge]))
            if trigger.level_v is not None:
                self.write(self.cmd("trigger_level", n=n,
                                    level_v=trigger.level_v))
        self._opt("trigger_mode", mode="AUTO" if trigger is None else "NORMal")
        self.write(self.cmd("data_format"))
        self.check_errors(after="capture setup")
        self.query("*ESR?")                     # clear the OPC bit
        self.write(self.cmd("single"))
        self._armed = dict(channels)

    def _wait_done(self, timeout_s: float) -> None:
        deadline = time.monotonic() + timeout_s
        while True:
            if int(self._number(self.query("*ESR?"))) & 1:
                return
            if time.monotonic() > deadline:
                raise InstrumentError(f"{self.id}: the single acquisition did "
                                      f"not complete in {timeout_s} s")
            time.sleep(0.05)

    def header(self, n: int) -> dict:
        p = [float(x) for x in self.query(self.cmd("data_header", n=n))
             .split(",")]
        if len(p) != 4:
            raise InstrumentError(f"{self.id}: header has {len(p)} fields")
        return {"xstart": p[0], "xstop": p[1], "points": int(p[2]),
                "values_per_sample": int(p[3])}

    def fetch_analog(self, timeout_s=60.0):
        if not self._armed:
            raise InstrumentError(f"{self.id}: no capture armed")
        self._wait_done(timeout_s)
        self._opt("data_points")                # after the stop (RTB2000)
        order = "<" if self.scpi.get("byte_order", "lsb") == "lsb" else ">"
        out = {}
        for ch in self._armed:
            n = channel_number(ch)
            h = self.header(n)
            if h["values_per_sample"] != 1:
                raise Unsupported(f"{self.id}: {ch} holds an envelope "
                                  "(2 values per sample); use sample mode")
            raw = parse_block(self.query_raw(self.cmd("data_values", n=n)))
            values = struct.unpack(f"{order}{len(raw) // 4}f",
                                   raw[:len(raw) // 4 * 4])
            if len(values) != h["points"]:
                raise InstrumentError(f"{self.id}: {len(values)} samples, the "
                                      f"header says {h['points']}")
            dt = ((h["xstop"] - h["xstart"]) / (h["points"] - 1)
                  if h["points"] > 1 else 0.0)
            out[ch] = AnalogTrace.from_values(
                h["xstart"], dt, list(values), resolution=RESOLUTION_V,
                bandwidth_hz=self.model.limit(v.SCOPE, ch, "bandwidth_hz"))
        self.check_errors(after="waveform read")
        self._armed = {}
        return out

    # -- the scope's own measurements -----------------------------------------

    @property
    def quantities(self):
        return tuple((self.scpi.get("measure_types") or {}).keys())

    def measure(self, channel, quantity, **settings):
        types = self.scpi.get("measure_types") or {}
        if quantity not in types:
            raise Unsupported(f"{self.id}: cannot measure {quantity}")
        n = channel_number(channel)
        self.write(self.cmd("measure_setup", n=n, type=types[quantity]))
        reply = self.query(self.cmd("measure_result", type=types[quantity]))
        try:
            value = float(reply.split(",")[0])
        except ValueError:
            raise InstrumentError(f"{self.id}: not a number: {reply!r}") \
                from None
        invalid = self.scpi.get("invalid_value")
        if math.isnan(value) or (invalid is not None and
                                 abs(value) >= float(invalid) * 0.99):
            raise NotMeasurable(f"{self.id}: {quantity} on {channel} could "
                                f"not be measured (instrument says {reply})")
        value *= float((self.scpi.get("measure_scale") or {}).get(quantity, 1))
        return Measurement(quantity, value, v.unit_of(quantity),
                           source=self.id, method="instrument")

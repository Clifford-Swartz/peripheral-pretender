# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Tektronix oscilloscopes: the 2/4/5/6 Series MSO and the TBS1000C and
TBS2000B, over their model files (tools/bench/models/tek-*.yaml).

The families share the waveform transfer of Tektronix programmer manuals
(e.g. 5 Series MSO / 6 Series MSO Programmer Manual 077-1305-05,
"Transferring waveform data from the instrument"): DATa:SOUrce, the
binary format, DATa:STARt/STOP, the WFMOutpre? fields, then CURVe? as an
IEEE 488.2 block. One-byte signed codes scale as

    volts = (code - YOFf) * YMUlt + YZEro
    time  = XZEro + (k - PT_Off) * XINcr

(YMUlt includes the probe attenuation the scope is told). On the TBS
manuals XZEro is the time of the first point and there is no PT_Off (0);
on the MSO manuals PT_Off is the trigger sample and XZEro the sub-sample
time to the trigger.

What differs between the families (the commands that turn a channel on,
set the probe, name the trigger, the binary format) is in the model file;
so is the set of commands this code sends. Tektronix scopes report errors
through the event queue, which reads only after *ESR? ("*ESR?;:ALLEv?" in
the model file), not SYSTem:ERRor?.
"""

from __future__ import annotations

import re
import struct
import time

from .. import vocabulary as v
from ..capabilities import InstrumentError, Scope, Unsupported
from ..results import AnalogTrace
from .rigol_ds1000z import step_125
from .scpi import ScpiInstrument, channel_number, parse_block


class TekScope(ScpiInstrument, Scope):
    driver = "tek-scope"
    description = ("Tektronix 2/4/5/6 Series MSO, TBS1000C, TBS2000B "
                   "oscilloscopes (model files tek-*)")

    def __init__(self, id, **kw):
        super().__init__(id, **kw)
        self._armed: dict[str, v.ChannelSetup] = {}

    def _opt(self, key: str, **values) -> None:
        """Send the table's @key if the model file has it."""
        if self.model.command(key) is not None:
            self.write(self.cmd(key, **values))

    def _probe(self, ch: str, n: int, probe: float) -> None:
        """Tell the scope the probe's attenuation. A scope that identifies
        its probes (the 4/5/6 Series MSO: CH<x>:PRObe:GAIN? is query only)
        is checked instead: the bench file must agree with the probe it
        found. With no probe found (gain 1) the bench file's attenuation
        goes in as an external one (CH<x>:PROBEFunc:EXTAtten), else that is
        reset to 1 so nothing is counted twice."""
        q = self.model.command("probe_gain_query")
        if q is None:
            self.write(self.cmd("channel_probe", n=n, probe=probe,
                                gain=1.0 / probe))
            return
        found = 1.0 / self._number(self.query(q.format(n=n)))
        if abs(found - probe) <= 0.01 * probe:
            external = 1.0
        elif abs(found - 1.0) <= 0.01:
            external = probe
        else:
            raise InstrumentError(
                f"{self.id}: {ch} has a {found:g}x probe, the bench file "
                f"says {probe:g}x")
        self.write(self.cmd("channel_probe", n=n, probe=external,
                            gain=1.0 / external))

    def _divisions(self, axis: str) -> float:
        """Divisions across the record (x) or to fit a range in (fit_y):
        the model file's, or the scope's own answer for x when the table
        has a horizontal_divisions query (TBS: HORizontal:DIVisions?)."""
        if axis == "x" and self.model.command("horizontal_divisions"):
            return self._number(self.query(self.cmd("horizontal_divisions")))
        return float((self.scpi.get("divisions") or {})[axis])

    def start_analog(self, channels, *, duration_s, sample_rate_hz=None,
                     trigger=None):
        if not channels:
            raise InstrumentError("no channels to capture")
        for ch, setup in channels.items():
            if ch not in self.channels(v.SCOPE):
                raise Unsupported(f"{self.id}: no channel {ch}")
            n = channel_number(ch)
            self.write(self.cmd("channel_on", n=n))
            self._probe(ch, n, setup.probe)
            if setup.range_v:
                self.write(self.cmd("channel_scale", n=n, volts_per_div=step_125(
                    setup.range_v / self._divisions("fit_y"))))
            self._opt("channel_position", n=n)
            self.write(self.cmd("channel_offset", n=n, offset_v=setup.offset_v))
            coupling = setup.coupling.lower()
            if coupling not in ("dc", "ac"):
                raise Unsupported(f"{self.id}: no {coupling} coupling")
            self.write(self.cmd("channel_coupling", n=n,
                                coupling=coupling.upper()))
            bw = (f"{setup.bandwidth_limit_hz:g}" if setup.bandwidth_limit_hz
                  else "FULl")
            self.write(self.cmd("channel_bandwidth", n=n, bandwidth=bw))
        self.write(self.cmd("horizontal_scale", seconds_per_div=step_125(
            duration_s / self._divisions("x"))))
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
        # Without a trigger the capture is taken now (AUTO); with one, the
        # scope waits for it (NORMal).
        self._opt("trigger_mode", mode="AUTO" if trigger is None else "NORMal")
        self.check_errors(after="capture setup")
        self.write(self.cmd("single"))
        self._armed = dict(channels)

    def _wait_done(self, timeout_s: float) -> None:
        done = re.compile(self.scpi.get("acquire_done", r"^\s*0\s*$"))
        deadline = time.monotonic() + timeout_s
        while True:
            state = self.query(self.cmd("acquire_state"))
            if done.search(state):
                return
            if time.monotonic() > deadline:
                raise InstrumentError(f"{self.id}: the single acquisition did "
                                      f"not complete in {timeout_s} s")
            time.sleep(0.05)

    def _preamble(self) -> dict:
        out = {}
        for key in ("xincr", "xzero", "pt_off", "ymult", "yoff", "yzero"):
            q = self.model.command(f"wfm_{key}")
            out[key] = self._number(self.query(q)) if q else 0.0
        return out

    def _read_channel(self, n: int) -> tuple[dict, list[int]]:
        self.write(self.cmd("data_source", n=n))
        self.write(self.cmd("data_format"))
        points = int(self._number(self.query(self.cmd("record_length"))))
        self.write(self.cmd("data_range", first=1, last=points))
        pre = self._preamble()
        raw = parse_block(self.query_raw(self.cmd("curve")))
        return pre, list(struct.unpack(f"{len(raw)}b", raw))

    def fetch_analog(self, timeout_s=60.0):
        if not self._armed:
            raise InstrumentError(f"{self.id}: no capture armed")
        self._wait_done(timeout_s)
        out = {}
        for ch in self._armed:
            pre, codes = self._read_channel(channel_number(ch))
            out[ch] = AnalogTrace(
                t0_s=pre["xzero"] - pre["pt_off"] * pre["xincr"],
                dt_s=pre["xincr"], codes=codes, scale=pre["ymult"],
                offset=pre["yzero"] - pre["yoff"] * pre["ymult"], unit="V",
                bandwidth_hz=self.model.limit(v.SCOPE, ch, "bandwidth_hz"))
        self.check_errors(after="waveform read")
        self._armed = {}
        return out

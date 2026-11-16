# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Keysight InfiniiVision X-Series oscilloscopes (2000X, 3000T, 4000X; DSO
and MSO) over the model file tools/bench/models/keysight-infiniivision.yaml.

The table holds the commands; this adds what a table cannot:
- choosing the front end and time base from the range and duration asked
  for (:CHANnel<n>:RANGe is 8 divisions, :TIMebase:RANGe 10);
- one :SINGle acquisition, waited for with the Arm Event Register (:AER?)
  and the run bit of :OPERegister:CONDition? (bit 3);
- reading the waveform: an IEEE 488.2 block of BYTE or WORD codes scaled by
  :WAVeform:PREamble? (format, type, points, count, xincrement, xorigin,
  xreference, yincrement, yorigin, yreference):

      volts = (code - yreference) * yincrement + yorigin
      time  = (k - xreference) * xincrement + xorigin

  so AnalogTrace keeps the codes with scale = yincrement and offset =
  yorigin - yreference * yincrement;
- the MSO's digital channels: :WAVeform:SOURce POD1 (D7..D0) or POD2
  (D15..D8) gives one byte per point, one bit per channel, turned into
  edges here;
- measurements on digital channels (the time ones only), and the duty
  cycle, which the scope gives in percent.

The facts are from the 3000T X-Series Programmer's Guide (version
04.05.0000, January 2015), checked against the 2000X and 4000X guides;
the model file cites the pages.

Analog and digital channels share one acquisition: start_analog() and
start_logic() each send :SINGle, so calling both before fetching re-arms
the scope with both sets of channels on, and both fetches read that one
acquisition.

Options (the bench file's entry): waveform_mode "raw" (default: the whole
acquisition record) or "normal" (the 1000-point measurement record);
waveform_format "byte" (default) or "word"; arm_timeout_s (default 10).
"""

from __future__ import annotations

import array
import re
import sys
import time

from .. import vocabulary as v
from ..capabilities import (InstrumentError, LogicAnalyzer, Scope,
                            Unsupported)
from ..results import AnalogTrace, DigitalTrace
from .scpi import ScpiInstrument, parse_block

RUN_BIT = 8             # :OPERegister:CONDition? bit 3: running
NORMAL_POINTS = 1000    # the measurement record a NORMal read asks for
HEADROOM = 1.25         # screen span / the span asked for (codes 1 and 255
                        # are clipped samples, so leave room around it)
SLOPES = {"rising": "POSitive", "falling": "NEGative", "either": "EITHer"}
PREAMBLE = ("format", "type", "points", "count", "xincrement", "xorigin",
            "xreference", "yincrement", "yorigin", "yreference")


def analog_number(channel: str) -> int:
    m = re.fullmatch(r"CH([1-4])", channel, re.I)
    if not m:
        raise Unsupported(f"{channel} is not an analog channel (CH1-CH4)")
    return int(m.group(1))


def digital_number(channel: str) -> int:
    m = re.fullmatch(r"D(\d{1,2})", channel, re.I)
    if not m or int(m.group(1)) > 15:
        raise Unsupported(f"{channel} is not a digital channel (D0-D15)")
    return int(m.group(1))


def edges_from_bits(levels: list[int], t0: float, dt: float
                    ) -> tuple[int, list[tuple[float, int]]]:
    """(initial level, [(time, level)...]) of a sampled line: an edge is
    placed at the first sample with the new level."""
    if not levels:
        return 0, []
    out, last = [], levels[0]
    for k, lv in enumerate(levels):
        if lv != last:
            out.append((t0 + k * dt, lv))
            last = lv
    return levels[0], out


class KeysightInfiniiVision(ScpiInstrument, Scope, LogicAnalyzer):
    driver = "keysight-infiniivision"
    description = ("Keysight InfiniiVision 2000X/3000T/4000X oscilloscopes, "
                   "MSO digital channels too (model file "
                   "keysight-infiniivision)")

    def __init__(self, id, **kw):
        super().__init__(id, **kw)
        self._analog: dict[str, v.ChannelSetup] = {}
        self._logic: list[str] = []
        self._rate_asked: float | None = None

    # -- what it has ------------------------------------------------------------------

    def capabilities(self):
        caps = super().capabilities()
        if not self.channels(v.LOGIC):          # a DSO: no digital channels
            caps = [c for c in caps if c != v.LOGIC]
        return caps

    def _fill(self, channel, **values):
        d = super()._fill(channel, **values)
        if re.fullmatch(r"CH\d", channel, re.I):
            d["source"] = f"CHANnel{analog_number(channel)}"
        elif re.fullmatch(r"D\d{1,2}", channel, re.I):
            d["source"] = f"DIGital{digital_number(channel)}"
        return d

    # -- measurements -------------------------------------------------------------------

    def measure(self, channel, quantity, **settings):
        if channel.upper().startswith("D") and quantity not in (
                self.scpi.get("digital_measure") or ()):
            raise Unsupported(f"{self.id}: the scope measures only time "
                              f"items on a digital channel, not {quantity}")
        m = super().measure(channel, quantity, **settings)
        scale = (self.scpi.get("measure_scale") or {}).get(quantity)
        if scale is not None:
            m.value *= scale
        return m

    # -- one acquisition ----------------------------------------------------------------

    def _acquire(self, duration_s: float, trigger: v.Trigger | None) -> None:
        """Time base for @duration_s, the trigger, then :SINGle; returns once
        the scope is armed (or already done)."""
        if duration_s <= 0:
            raise InstrumentError("duration_s must be above 0")
        before = trigger.position if trigger is not None else 0.0
        self.write(self.cmd("timebase_main"))
        self.write(self.cmd("timebase_range", seconds=duration_s))
        self.write(self.cmd("timebase_reference"))
        # The record spans -before*D .. (1-before)*D around the trigger; the
        # center of the screen is (0.5 - before) * D after it.
        self.write(self.cmd("timebase_position",
                            seconds=(0.5 - before) * duration_s))
        if trigger is not None:
            src = self._fill(trigger.source).get("source")
            if src is None:
                raise Unsupported(f"{self.id}: cannot trigger on "
                                  f"{trigger.source}")
            self.write(self.cmd("trigger_edge"))
            self.write(self.cmd("trigger_source", source=src))
            self.write(self.cmd("trigger_slope", slope=SLOPES[trigger.edge]))
            if trigger.level_v is not None and src.startswith("CHAN"):
                self.write(self.cmd("trigger_level", level_v=trigger.level_v))
            self.write(self.cmd("trigger_sweep", sweep="NORMal"))
        else:
            self.write(self.cmd("trigger_sweep", sweep="AUTO"))
        self.query(self.cmd("armed"))           # reading clears a stale 1
        self.write(self.cmd("single"))
        self.check_errors(after="capture setup")
        self._wait_armed(float(self.options.get("arm_timeout_s", 10.0)))

    def _running(self) -> bool:
        return bool(int(float(self.query(self.cmd("condition")))) & RUN_BIT)

    def _wait_armed(self, timeout_s: float) -> None:
        deadline = time.monotonic() + timeout_s
        while True:
            if self.query(self.cmd("armed")).strip().startswith("1") or \
                    not self._running():
                return
            if time.monotonic() > deadline:
                raise InstrumentError(f"{self.id}: not armed after "
                                      f"{timeout_s} s")
            time.sleep(0.02)

    def _wait_stopped(self, timeout_s: float) -> None:
        deadline = time.monotonic() + timeout_s
        while self._running():
            if time.monotonic() > deadline:
                self.write(self.cmd("stop"))
                raise InstrumentError(f"{self.id}: no trigger in {timeout_s} s"
                                      " (stopped)")
            time.sleep(0.05)

    # -- analog --------------------------------------------------------------------------

    def start_analog(self, channels, *, duration_s, sample_rate_hz=None,
                     trigger=None):
        if not channels:
            raise InstrumentError("no channels to capture")
        for ch, setup in channels.items():
            if ch not in self.channels(v.SCOPE):
                raise Unsupported(f"{self.id}: no channel {ch}")
            n = analog_number(ch)
            self.write(self.cmd("channel_on", n=n))
            self.write(self.cmd("channel_probe", n=n, probe=setup.probe))
            if setup.range_v:
                self.write(self.cmd("channel_range", n=n,
                                    range_v=setup.range_v * HEADROOM))
            self.write(self.cmd("channel_offset", n=n,
                                offset_v=setup.offset_v))
            if setup.coupling.lower() not in ("dc", "ac"):
                raise Unsupported(f"{self.id}: coupling {setup.coupling} "
                                  "(AC or DC)")
            self.write(self.cmd("channel_coupling", n=n,
                                coupling=setup.coupling.upper()))
            self.write(self.cmd("channel_bwlimit", n=n, on=1 if (
                setup.bandwidth_limit_hz and setup.bandwidth_limit_hz <= 25e6)
                else 0))
        self._rate_asked = sample_rate_hz
        self._acquire(duration_s, trigger)
        self._analog = dict(channels)

    def fetch_analog(self, timeout_s=60.0):
        if not self._analog:
            raise InstrumentError(f"{self.id}: no capture armed")
        self._wait_stopped(timeout_s)
        word = self.options.get("waveform_format", "byte").lower() == "word"
        out = {}
        for ch in self._analog:
            pre, codes = self._read(f"CHANnel{analog_number(ch)}", word)
            yinc, xinc = pre["yincrement"], pre["xincrement"]
            notes = []
            top = 0xFFFF if word else 0xFF
            low = 0x0001 if word else 0x01
            clipped = sum(1 for c in codes if c in (low, top))
            holes = sum(1 for c in codes if c == 0)
            if clipped:
                notes.append(f"{clipped} samples clipped at the screen's edge")
            if holes:
                notes.append(f"{holes} samples not acquired (holes, code 0)")
            if self._rate_asked and xinc > 0 and \
                    1 / xinc < self._rate_asked * 0.99:
                notes.append(f"{1 / xinc:g} Sa/s, below the "
                             f"{self._rate_asked:g} asked for")
            out[ch] = AnalogTrace(
                t0_s=pre["xorigin"] - pre["xreference"] * xinc, dt_s=xinc,
                codes=codes, scale=yinc,
                offset=pre["yorigin"] - pre["yreference"] * yinc, unit="V",
                bandwidth_hz=self.model.limit(v.SCOPE, ch, "bandwidth_hz"),
                note="; ".join(notes))
        self.check_errors(after="waveform read")
        self._analog = {}
        return out

    # -- digital (MSO) ---------------------------------------------------------------------

    def start_logic(self, channels, *, duration_s, sample_rate_hz=None,
                    threshold_v=None, trigger=None):
        if not channels:
            raise InstrumentError("no channels to capture")
        have = self.channels(v.LOGIC)
        pods = set()
        for ch in channels:
            if ch not in have:
                raise Unsupported(f"{self.id}: no digital channel {ch}")
            d = digital_number(ch)
            pods.add(1 + d // 8)
            self.write(self.cmd("digital_on", d=d))
        if threshold_v is not None:
            if not -8.0 <= threshold_v <= 8.0:
                raise Unsupported(f"{self.id}: threshold {threshold_v} V is "
                                  "outside -8..+8 V")
            for pod in sorted(pods):
                self.write(self.cmd("pod_threshold", pod=pod, volts=threshold_v))
        self._acquire(duration_s, trigger)
        self._logic = list(channels)

    def fetch_logic(self, timeout_s=60.0):
        if not self._logic:
            raise InstrumentError(f"{self.id}: no logic capture armed")
        self._wait_stopped(timeout_s)
        out = {}
        for pod in sorted({1 + digital_number(c) // 8 for c in self._logic}):
            pre, data = self._read(f"POD{pod}", False)
            xinc = pre["xincrement"]
            t0 = pre["xorigin"] - pre["xreference"] * xinc
            t_end = t0 + xinc * len(data)
            for ch in self._logic:
                d = digital_number(ch)
                if 1 + d // 8 != pod:
                    continue
                bit = 1 << (d % 8)
                initial, edges = edges_from_bits(
                    [1 if b & bit else 0 for b in data], t0, xinc)
                out[ch] = DigitalTrace(initial, edges, t0, t_end,
                                       resolution_s=xinc)
        self.check_errors(after="digital read")
        self._logic = []
        return out

    # -- reading a waveform -------------------------------------------------------------------

    def preamble(self) -> dict:
        reply = self.query(self.cmd("waveform_preamble"))
        try:
            p = [float(x) for x in reply.split(",")]
        except ValueError:
            raise InstrumentError(f"{self.id}: bad preamble {reply!r}") \
                from None
        if len(p) != len(PREAMBLE):
            raise InstrumentError(f"{self.id}: preamble has {len(p)} fields")
        return dict(zip(PREAMBLE, p))

    def _read(self, source: str, word: bool) -> tuple[dict, list[int]]:
        raw_mode = self.options.get("waveform_mode", "raw").lower() == "raw"
        pod = source.startswith("POD")
        word = word and not pod                 # pods: one byte per point
        self.write(self.cmd("waveform_source", source=source))
        self.write(self.cmd("waveform_points_mode",
                            mode="RAW" if raw_mode else "NORMal"))
        if not raw_mode:
            self.write(self.cmd("waveform_points", points=NORMAL_POINTS))
        self.write(self.cmd("waveform_format", format="WORD" if word
                            else "BYTE"))
        self.write(self.cmd("waveform_unsigned"))
        if word:
            self.write(self.cmd("waveform_byteorder"))
        pre = self.preamble()
        data = parse_block(self.query_raw(self.cmd("waveform_data")))
        if not word:
            return pre, list(data)
        if len(data) % 2:
            raise InstrumentError(f"{self.id}: odd WORD block of {len(data)} "
                                  "bytes")
        codes = array.array("H")
        codes.frombytes(data)
        if sys.byteorder != "little":           # sent LSBFirst
            codes.byteswap()
        return pre, list(codes)

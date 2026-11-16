# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Siglent instruments whose protocol a command table cannot carry. Each
class keeps everything else in its model file (tools/bench/models/
siglent-*.yaml), as the DS1000Z driver does.

- SiglentSds: the SDS2000X Plus / SDS2000X HD / SDS800X HD generation
  (SDS Series Programming Guide EN11D). The waveform comes as a binary
  block scaled by a binary descriptor (:WAVeform:PREamble?, "WAVEDESC").
- SiglentSds1000xe: the SDS1000X-E (Digital Oscilloscope Series
  Programming Guide PG01-E02B). Older commands: C1:WF? DAT2, scaled by
  C1:VDIV?, C1:OFST?, TDIV? and SARA?.
- SiglentSpd3303x: the SPD3303X/X-E supplies report their outputs only as
  bits of SYSTem:STATus?.
- SiglentSdg: SDG1000X/SDG2000X generators. They have no error queue
  (the SDG guide marks CMR as absent on both), so every waveform is read
  back (C<n>:BSWV?, C<n>:OUTP?) and a setting that did not take, or a load
  that is not HighZ, raises.
"""

from __future__ import annotations

import re
import struct
import time

from .. import vocabulary as v
from ..capabilities import (InstrumentError, NotMeasurable, Scope,
                            Unsupported)
from ..results import AnalogTrace
from .rigol_ds1000z import step_125
from .scpi import ScpiInstrument, channel_number, parse_block

NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
DIVISIONS_Y = 8         # the range asked for is fitted into 8 divisions


def number_in(text: str) -> float:
    """The first number in a Siglent reply that may carry a header and a
    unit ("C1:VDIV 5.00E-01V", "1.00E+09Sa/s", "C1:PAVA FREQ,1.00E+03Hz":
    the last comma field)."""
    field = text.strip().split(",")[-1]
    m = NUMBER.search(field.split(" ")[-1]) or NUMBER.search(field)
    if not m:
        raise InstrumentError(f"not a number: {text!r}")
    return float(m.group(0))


class _SiglentScope(ScpiInstrument, Scope):
    """What both Siglent scope generations share: choosing volts/div and
    s/div from the range and duration asked for."""

    def __init__(self, id, **kw):
        super().__init__(id, **kw)
        self._armed: dict[str, v.ChannelSetup] = {}

    def _divisions_x(self) -> float:
        return float(self.scpi.get("divisions_x", 10))

    def _check_channels(self, channels):
        if not channels:
            raise InstrumentError("no channels to capture")
        for ch in channels:
            if ch not in self.channels(v.SCOPE):
                raise Unsupported(f"{self.id}: no channel {ch}")

    def _setup(self, channels, duration_s, trigger):
        for ch, s in channels.items():
            n = channel_number(ch)
            self.send("channel_on", n=n)
            self.send("channel_probe", n=n, probe=s.probe)
            if s.range_v:
                self.send("channel_scale", n=n, volts_per_div=step_125(
                    s.range_v / DIVISIONS_Y))
            self.send("channel_offset", n=n, offset_v=-s.offset_v + 0.0)
            couplings = self.scpi.get("couplings") or {}
            if s.coupling not in couplings:
                raise Unsupported(f"{self.id}: no {s.coupling} coupling")
            self.send("channel_coupling", n=n, coupling=couplings[s.coupling])
            bwl = bool(s.bandwidth_limit_hz and s.bandwidth_limit_hz <= 20e6)
            self.send("channel_bwlimit", n=n,
                      bwl=self.scpi["bwlimit"]["on" if bwl else "off"])
        self.send("timebase_scale", seconds_per_div=step_125(
            duration_s / self._divisions_x()))
        if trigger is not None:
            slopes = self.scpi.get("slopes") or {}
            if trigger.edge not in slopes:
                raise Unsupported(f"{self.id}: no {trigger.edge} edge trigger")
            n = channel_number(trigger.source)
            self.send("trigger_source", n=n)
            self.send("trigger_slope", n=n, slope=slopes[trigger.edge])
            if trigger.level_v is not None:
                self.send("trigger_level", n=n, level_v=trigger.level_v)


class SiglentSds(_SiglentScope):
    """SDS2000X Plus / SDS2000X HD / SDS800X HD (SDS Series Programming
    Guide EN11D, :WAVeform commands and "Read Waveform Data Example").

    The descriptor (:WAVeform:PREamble?, 346 bytes, little-endian) gives,
    at the byte offsets of the guide's example code:
        0x9c float vdiv (without the probe), 0xa0 float voffset (without
        the probe), 0xa4 float code_per_div, 0xac short adc_bit, 0xb0 float
        interval (1 / sample rate), 0xb4 double delay (trigger offset),
        0x148 float probe attenuation.
    volts = code * vdiv / code_per_div - voffset (times the probe), and
    t = -delay - tdiv * grid / 2 + k * interval, as the guide's worked
    example computes it (its example code adds the delay instead; which is
    right has to be seen on an instrument). tdiv is read with
    :TIMebase:SCALe? rather than from the descriptor's enumeration, which
    the guide says differs between models.

    Codes: BYTE is a signed 8-bit code. Models above 8 bits must use WORD:
    16 bits, LSB first, the code left-aligned (low bits zero), so the code
    is the signed word shifted right by 16 - adc_bit.
    """

    driver = "siglent-sds"
    description = ("Siglent SDS2000X Plus / SDS2000X HD / SDS800X HD "
                   "oscilloscopes (model file siglent-sds)")

    def start_analog(self, channels, *, duration_s, sample_rate_hz=None,
                     trigger=None):
        self._check_channels(channels)
        self._setup(channels, duration_s, trigger)
        self.send("single")
        self._armed = dict(channels)

    def _wait_stopped(self, timeout_s: float) -> None:
        deadline = time.monotonic() + timeout_s
        while True:
            status = self.query(self.cmd("trigger_status")).strip()
            if status.upper().startswith("STOP"):
                return
            if time.monotonic() > deadline:
                raise InstrumentError(f"{self.id}: no trigger in {timeout_s} s "
                                      f"(status {status})")
            time.sleep(0.05)

    @staticmethod
    def descriptor(desc: bytes) -> dict:
        if len(desc) < 0x14c or not desc.startswith(b"WAVEDESC"):
            raise InstrumentError(f"not a WAVEDESC block ({len(desc)} bytes)")
        f = lambda off: struct.unpack_from("<f", desc, off)[0]  # noqa: E731
        return {"vdiv": f(0x9c), "voffset": f(0xa0), "code_per_div": f(0xa4),
                "adc_bit": struct.unpack_from("<h", desc, 0xac)[0],
                "interval": f(0xb0),
                "delay": struct.unpack_from("<d", desc, 0xb4)[0],
                "probe": f(0x148)}

    @staticmethod
    def codes(data: bytes, adc_bit: int) -> list[int]:
        if adc_bit <= 8:
            return list(struct.unpack(f"<{len(data)}b", data))
        words = struct.unpack(f"<{len(data) // 2}h", data[:len(data) // 2 * 2])
        return [w >> (16 - adc_bit) for w in words]

    def _read_channel(self, n: int) -> tuple[dict, list[int]]:
        self.send("waveform_source", n=n)
        self.send("waveform_start", first=0)
        d = self.descriptor(parse_block(self.query_raw(
            self.cmd("waveform_preamble"))))
        self.send("waveform_width", width="WORD" if d["adc_bit"] > 8
                  else "BYTE")
        points = int(self._number(self.query(self.cmd("points"))))
        piece = int(self._number(self.query(self.cmd("max_point"))))
        out: list[int] = []
        if points > piece:
            self.send("waveform_points", points=piece)
        for first in range(0, points, max(piece, 1)):
            self.send("waveform_start", first=first)
            out += self.codes(parse_block(self.query_raw(
                self.cmd("waveform_data"))), d["adc_bit"])
        return d, out[:points] if points else out

    def fetch_analog(self, timeout_s=60.0):
        if not self._armed:
            raise InstrumentError(f"{self.id}: no capture armed")
        self._wait_stopped(timeout_s)
        tdiv = self._number(self.query(self.cmd("timebase_query")))
        out = {}
        for ch in self._armed:
            d, codes = self._read_channel(channel_number(ch))
            if not d["code_per_div"]:
                raise InstrumentError(f"{self.id}: code_per_div is 0")
            probe = d["probe"] or 1.0
            out[ch] = AnalogTrace(
                t0_s=-d["delay"] - tdiv * self._divisions_x() / 2,
                dt_s=d["interval"], codes=codes,
                scale=d["vdiv"] * probe / d["code_per_div"],
                offset=-d["voffset"] * probe, unit="V",
                bandwidth_hz=self.model.limit(v.SCOPE, ch, "bandwidth_hz"))
        self._armed = {}
        return out


class SiglentSds1000xe(_SiglentScope):
    """SDS1000X-E (Digital Oscilloscope Series Programming Guide
    PG01-E02B, WAVEFORM commands, pp. 243-248).

    C<n>:WF? DAT2 returns "C1:WF DAT2,#9<length><codes>\\n\\n". The guide:
        volts = code * (vdiv / 25) - voffset
        t     = -(tdiv * 14 / 2) + k / sample_rate
    with a code above 127 taken as code - 255 (its own example: FC -> 252
    - 255 = -3). That is the guide's rule, followed here; a two's
    complement byte would give -4, so check it on an instrument.
    vdiv, voffset, tdiv and the sample rate are read back (C1:VDIV?,
    C1:OFST?, TDIV?, SARA?), so the scale is the instrument's, whatever it
    made of the settings sent. With COMM_HEADER OFF (init) the replies
    are numbers with units.
    """

    driver = "siglent-sds1000x-e"
    description = "Siglent SDS1000X-E oscilloscopes (model file siglent-sds1000x-e)"

    def _number(self, reply: str) -> float:
        if "*" in reply:
            raise NotMeasurable(f"{self.id}: the instrument says {reply!r}")
        try:
            return number_in(reply)
        except InstrumentError:
            raise InstrumentError(f"{self.id}: not a number: {reply!r}") \
                from None

    def start_analog(self, channels, *, duration_s, sample_rate_hz=None,
                     trigger=None):
        self._check_channels(channels)
        self._setup(channels, duration_s, trigger)
        self.query(self.cmd("acquired"))         # INR? reads and clears
        self.send("single")
        self._armed = dict(channels)

    def _wait_acquired(self, timeout_s: float) -> None:
        # INR bit 0 (1): a new signal was acquired (INR?, p. 160)
        deadline = time.monotonic() + timeout_s
        while True:
            inr = int(self._number(self.query(self.cmd("acquired"))))
            if inr & 1:
                return
            if time.monotonic() > deadline:
                raise InstrumentError(f"{self.id}: no trigger in {timeout_s} s "
                                      f"(INR {inr})")
            time.sleep(0.05)

    @staticmethod
    def codes(data: bytes) -> list[int]:
        return [c - 255 if c > 127 else c for c in data]

    def fetch_analog(self, timeout_s=60.0):
        if not self._armed:
            raise InstrumentError(f"{self.id}: no capture armed")
        self._wait_acquired(timeout_s)
        tdiv = self._number(self.query(self.cmd("timebase_query")))
        rate = self._number(self.query(self.cmd("sample_rate")))
        if rate <= 0:
            raise InstrumentError(f"{self.id}: sample rate {rate}")
        out = {}
        for ch in self._armed:
            n = channel_number(ch)
            vdiv = self._number(self.query(self.cmd("vdiv_query", n=n)))
            voff = self._number(self.query(self.cmd("offset_query", n=n)))
            codes = self.codes(parse_block(self.query_raw(
                self.cmd("waveform_data", n=n))))
            out[ch] = AnalogTrace(
                t0_s=-(tdiv * self._divisions_x() / 2), dt_s=1.0 / rate,
                codes=codes, scale=vdiv / 25.0, offset=-voff, unit="V",
                bandwidth_hz=self.model.limit(v.SCOPE, ch, "bandwidth_hz"))
        self._armed = {}
        return out


class SiglentSpd3303x(ScpiInstrument):
    """SPD3303X / SPD3303X-E: the output state is a bit of SYSTem:STATus?,
    a hexadecimal word ("0x0224"); the model file's output_bits names the
    bit of each channel."""

    driver = "siglent-spd3303x"
    description = "Siglent SPD3303X/X-E supplies (model file siglent-spd3303x)"

    def supply_output(self, channel):
        bits = self.scpi.get("output_bits") or {}
        if channel not in bits:
            raise Unsupported(f"{self.id}: no output state for {channel}")
        reply = self.query(self.cmd("output_query", **self._fill(channel)))
        try:
            word = int(reply.strip(), 16)
        except ValueError:
            raise InstrumentError(f"{self.id}: status {reply!r} is not "
                                  "hexadecimal") from None
        return bool(word >> int(bits[channel]) & 1)


class SiglentSdg(ScpiInstrument):
    """SDG1000X / SDG2000X: the generic table sends the waveform; this
    reads it back, since the instrument keeps no error queue."""

    driver = "siglent-sdg"
    description = "Siglent SDG1000X/SDG2000X generators (model file siglent-sdg)"

    @staticmethod
    def basic_wave(reply: str) -> dict:
        """C1:BSWV WVTP,SINE,FRQ,100HZ,AMP,2V,... -> {"WVTP": "SINE",
        "FRQ": "100HZ", ...}"""
        body = reply.strip()
        m = re.search(r"BSWV\s*(.*)$", body, re.I)
        body = m.group(1) if m else body
        parts = [p.strip() for p in body.split(",")]
        return {parts[i].upper(): parts[i + 1]
                for i in range(0, len(parts) - 1, 2)}

    def set_waveform(self, channel, waveform):
        super().set_waveform(channel, waveform)
        fill = self._fill(channel)
        got = self.basic_wave(self.query(self.cmd("waveform_query", **fill)))
        want = {"WVTP": (self.scpi.get("shapes") or {}).get(
                    waveform.shape, waveform.shape).upper(),
                "FRQ": waveform.frequency_hz, "AMP": waveform.amplitude_vpp,
                "OFST": waveform.offset_v}
        if waveform.shape in ("square", "pulse"):
            want["DUTY"] = waveform.duty * 100
        for key, value in want.items():
            if key not in got:
                raise InstrumentError(f"{self.id}: {key} missing from the "
                                      f"read-back {got}")
            if key == "WVTP":
                ok = got[key].upper() == value
            else:
                g = number_in(got[key])
                ok = abs(g - value) <= max(abs(value) * 1e-4, 1e-6)
            if not ok:
                raise InstrumentError(f"{self.id} did not apply {key} "
                                      f"{value} on {channel}: reads {got[key]}")
        state = self.query(self.cmd("source_query", **fill))
        if not re.search(self.scpi.get("highz_reply", r"LOAD,\s*HZ"), state,
                         re.I):
            raise InstrumentError(f"{self.id}: {channel} load is not HighZ "
                                  f"({state!r}): amplitudes would be wrong")

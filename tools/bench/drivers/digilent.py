# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Digilent Analog Discovery 2/3 and Digital Discovery through the
WaveForms SDK (the dwf library that the WaveForms install provides:
dwf.dll, libdwf.so, dwf.framework).

Capabilities: scope (AnalogIn), logic (DigitalIn), source (AnalogOut
"W1"/"W2" waveforms, and DigitalOut on the DIO pins: a square wave or a
logic pattern), supply (AnalogIO: V+/V- on the Analog Discoverys, VIO on
the Digital Discovery). Channel names: scope "CH1", "CH2"; logic and
pattern channels the DIO numbers ("0".."15"; Digital Discovery DIN
"0".."23" and DIO "24".."39"), so one wired pin captures and drives.

The functions and constants are dwf.h's (WaveForms SDK), as the MIT
dwfpy 1.2.0 bindings declare them; the model files cite the manual. The
driver asks the device itself for what it can do (channel counts,
ranges, buffer sizes, the supplies' nodes), so it holds no table of
ratings: a request outside what the device reports is refused before it
is sent.

Safety:
- open() enumerates, opens and reads the device's capabilities; it sets
  the device to shut its instruments down on close (DwfParamOnClose = 2),
  so a closed (or crashed) session does not leave a supply on. It sends
  nothing that drives a pin; the bench then turns every output off.
- Supply limits: the device's own range (FDwfAnalogIOChannelNodeSetInfo)
  is checked as well as the bench's. A supply without a Current node
  cannot limit current; set_current_limit then refuses unless the bench
  file says no_current_limit_ok (drivers/sdk.py).
- Waveforms are checked against FDwfAnalogOutNodeAmplitudeInfo and
  OffsetInfo. A source turned off has its carrier disabled and its idle
  output set to "disable", so no offset voltage stays on the pin.
- A pattern channel turned off is disabled with its idle state Z.

Captures use single acquisitions (the device's buffer): a capture longer
than the buffer at the asked rate is taken at the highest rate that fits,
and the trace's note says so. Analog trigger position: dwf's horizontal
position is seconds from the middle of the buffer, so a Trigger.position
p (the fraction before the trigger) is sent as (0.5 - p) * duration.

Not verified with a device attached (no Digilent hardware here): the
whole driver runs against a fake dwf library in tests/bench/test_sdk_drivers.py.
"""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import byref, c_double, c_int, c_ubyte, c_uint, create_string_buffer

from .. import vocabulary as v
from ..capabilities import (Instrument, InstrumentError, LogicAnalyzer,
                            PowerSupply, Scope, SignalSource, Unsupported)
from ..results import AnalogTrace, DigitalTrace, Measurement
from .sdk import no_current_limit

# dwf.h constants (dwfpy constants.py)
ENUMFILTER_ALL = 0
STATE_DONE = 2
TRIGSRC_NONE, TRIGSRC_DETECTOR_ANALOG_IN, TRIGSRC_DETECTOR_DIGITAL_IN = 0, 2, 3
TRIGTYPE_EDGE = 0
SLOPE = {"rising": 0, "falling": 1, "either": 2}
ACQMODE_SINGLE = 0
FUNC = {"dc": 0, "sine": 1, "square": 2, "ramp": 4, "pulse": 7}
NODE_CARRIER = 0
IDLE_DISABLE = 0
DOUT_PULSE, DOUT_CUSTOM = 0, 1
DOUT_IDLE_Z = 3
NODE_ENABLE, NODE_VOLTAGE, NODE_CURRENT = 1, 2, 3
PARAM_ON_CLOSE = 4                  # 0 continue, 1 stop, 2 shutdown
ON_CLOSE_SHUTDOWN = 2


def load_library():
    try:
        if sys.platform.startswith("win"):
            return ctypes.cdll.LoadLibrary("dwf")
        if sys.platform.startswith("darwin"):
            return ctypes.cdll.LoadLibrary("/Library/Frameworks/dwf.framework/dwf")
        return ctypes.cdll.LoadLibrary("libdwf.so")
    except OSError as e:
        raise InstrumentError(
            f"the WaveForms runtime (dwf) is not installed: {e}; install "
            "Digilent WaveForms (it provides the SDK library)") from None


class Dwf:
    """The dwf library, every call checked: a call that returns false
    raises InstrumentError with FDwfGetLastErrorMsg."""

    def __init__(self, lib, log):
        self.lib = lib
        self.log = log

    def __call__(self, name: str, *args, quiet: bool = False):
        ok = getattr(self.lib, name)(*args)
        if not ok:
            msg = create_string_buffer(512)
            try:
                self.lib.FDwfGetLastErrorMsg(msg)
                text = msg.value.decode(errors="replace").strip()
            except Exception:
                text = ""
            self.log("api", name, error=text or "failed")
            raise InstrumentError(f"{name}: {text or 'failed'}")
        if not quiet:
            self.log("api", name + _args(args))
        return ok


def _args(args) -> str:
    out = []
    for a in args[1:] if args else ():   # not the handle
        if isinstance(a, (c_int, c_double, c_uint, c_ubyte)):
            out.append(f"{a.value:g}" if isinstance(a.value, float)
                       else str(a.value))
    return f"({', '.join(out)})" if out else ""


def _enum(lib) -> list[dict]:
    n = c_int()
    if not lib.FDwfEnum(c_int(ENUMFILTER_ALL), byref(n)):
        raise InstrumentError("FDwfEnum failed")
    found = []
    for i in range(n.value):
        name, sn = create_string_buffer(64), create_string_buffer(32)
        devid, devver = c_int(), c_int()
        lib.FDwfEnumDeviceName(c_int(i), name)
        lib.FDwfEnumSN(c_int(i), sn)
        lib.FDwfEnumDeviceType(c_int(i), byref(devid), byref(devver))
        found.append({"index": i, "name": name.value.decode(errors="replace"),
                      "serial": sn.value.decode(errors="replace"),
                      "devid": devid.value})
    return found


def discover() -> list[dict]:
    from ..model import models
    out = []
    for d in _enum(load_library()):
        m = next((m for m in models().values()
                  if m.driver == DigilentWaveforms.driver
                  and m.matches({"manufacturer": "Digilent",
                                 "model": d["name"]})), None)
        out.append({"kind": "digilent", **d,
                    "model": m.id if m else None,
                    "driver": DigilentWaveforms.driver})
    return out


class DigilentWaveforms(Instrument, Scope, LogicAnalyzer, SignalSource,
                        PowerSupply):
    driver = "digilent-waveforms"
    description = ("Digilent Analog Discovery 2/3, Digital Discovery "
                   "(WaveForms SDK)")

    @staticmethod
    def discover() -> list[dict]:
        """What is connected (listing only; registry.discover_drivers)."""
        return discover()

    def __init__(self, id, *, lib=None, **kw):
        super().__init__(id, **kw)
        self._lib = lib
        self.dwf: Dwf | None = None
        self.h = c_int(0)
        self.info: dict = {}
        self.facts: dict = {}
        self._analog_req = None
        self._logic_req = None
        self._wave: dict[str, v.Waveform] = {}
        self._source_on: dict[str, bool] = {}
        self._volts: dict[str, float] = {}
        self._held: set[str] = set()

    # -- life cycle ---------------------------------------------------------------

    def open(self):
        lib = self._lib if self._lib is not None else load_library()
        self._lib = lib
        self.dwf = Dwf(lib, self.log)
        devices = _enum(lib)
        want = str(self.options.get("serial") or "")
        pick = [d for d in devices if not want or d["serial"].upper()
                in (want.upper(), "SN:" + want.upper())]
        if len(pick) != 1:
            raise InstrumentError(
                f"{self.id}: want {'device ' + want if want else 'one device'}"
                f"; found {', '.join(d['name'] + ' ' + d['serial'] for d in devices) or 'none'}")
        self.info = pick[0]
        if self.model is not None and self.model.idn and not \
                self.model.matches(self.identify()):
            raise InstrumentError(f"{self.id}: {self.info['name']} is not a "
                                  f"{self.model.name} ({self.model.id})")
        self.dwf("FDwfDeviceOpen", c_int(self.info["index"]), byref(self.h))
        if not self.h.value:
            raise InstrumentError(f"{self.id}: FDwfDeviceOpen gave no handle")
        self.is_open = True
        self.dwf("FDwfDeviceParamSet", self.h, c_int(PARAM_ON_CLOSE),
                 c_int(ON_CLOSE_SHUTDOWN))
        self._read_facts()

    def close(self):
        if self.dwf is not None and self.h.value:
            try:
                self.dwf("FDwfDeviceClose", self.h)
            finally:
                self.h = c_int(0)
        self.is_open = False

    def identify(self):
        return {"manufacturer": "Digilent", "model": self.info.get("name", ""),
                "serial": self.info.get("serial", ""), "firmware": ""}

    def _get(self, name, *ctypes_out, args=()):
        self.dwf(name, self.h, *args, *(byref(x) for x in ctypes_out),
                 quiet=True)
        vals = [x.value for x in ctypes_out]
        return vals[0] if len(vals) == 1 else vals

    def _read_facts(self):
        f = {}
        f["scope_n"] = self._get("FDwfAnalogInChannelCount", c_int())
        f["scope_bits"] = self._get("FDwfAnalogInBitsInfo", c_int())
        f["scope_hz"] = self._get("FDwfAnalogInFrequencyInfo", c_double(),
                                  c_double())
        f["scope_buf"] = self._get("FDwfAnalogInBufferSizeInfo", c_int(),
                                   c_int())
        f["scope_range"] = self._get("FDwfAnalogInChannelRangeInfo",
                                     c_double(), c_double(), c_double())
        f["din_bits"] = self._get("FDwfDigitalInBitsInfo", c_int())
        f["din_hz"] = self._get("FDwfDigitalInInternalClockInfo", c_double())
        f["din_buf"] = self._get("FDwfDigitalInBufferSizeInfo", c_int())
        f["aout_n"] = self._get("FDwfAnalogOutCount", c_int())
        f["dout_n"] = self._get("FDwfDigitalOutCount", c_int())
        f["dout_hz"] = self._get("FDwfDigitalOutInternalClockInfo", c_double())
        supplies = {}
        for ch in range(self._get("FDwfAnalogIOChannelCount", c_int())):
            name, label = create_string_buffer(32), create_string_buffer(16)
            self.dwf("FDwfAnalogIOChannelName", self.h, c_int(ch), name,
                     label, quiet=True)
            nodes = {}
            for nd in range(self._get("FDwfAnalogIOChannelInfo", c_int(),
                                      args=(c_int(ch),))):
                kind = self._get("FDwfAnalogIOChannelNodeInfo", c_int(),
                                 args=(c_int(ch), c_int(nd)))
                lo, hi, steps = self._get("FDwfAnalogIOChannelNodeSetInfo",
                                          c_double(), c_double(), c_int(),
                                          args=(c_int(ch), c_int(nd)))
                slo, shi, _ = self._get("FDwfAnalogIOChannelNodeStatusInfo",
                                        c_double(), c_double(), c_int(),
                                        args=(c_int(ch), c_int(nd)))
                nodes[kind] = {"index": nd, "set": (lo, hi) if steps else None,
                               "status": (slo, shi) if shi > slo else None}
            if NODE_ENABLE in nodes and NODE_VOLTAGE in nodes and \
                    nodes[NODE_VOLTAGE]["set"]:
                key = label.value.decode().strip() or name.value.decode()
                supplies[key] = {"index": ch, "nodes": nodes}
        f["supplies"] = supplies
        self.facts = f
        self.log("api", "capabilities", response=str({
            k: val for k, val in f.items() if k != "supplies"})
            + f" supplies {sorted(supplies)}")

    # -- channels ---------------------------------------------------------------------

    def _pattern_first(self) -> int:
        return int((self.model.raw if self.model else {}).get("pattern_first",
                                                              0))

    def channels(self, capability):
        model = super().channels(capability)
        if not self.facts:
            return model
        f = self.facts
        if capability == v.SCOPE:
            got = [f"CH{i + 1}" for i in range(f["scope_n"])]
        elif capability == v.LOGIC:
            got = [str(i) for i in range(f["din_bits"])]
        elif capability == v.SOURCE:
            first = self._pattern_first()
            got = [f"W{i + 1}" for i in range(f["aout_n"])] + \
                [str(first + i) for i in range(f["dout_n"])]
        elif capability == v.SUPPLY:      # the device's own labels
            return list(f["supplies"])
        else:
            return model
        return [c for c in got if not model or c in model]

    def _need_open(self):
        if not self.is_open:
            raise InstrumentError(f"{self.id} is not open")

    # -- scope -----------------------------------------------------------------------

    def start_analog(self, channels, *, duration_s, sample_rate_hz=None,
                     trigger=None):
        self._need_open()
        f = self.facts
        idx = {}
        for ch in channels:
            if ch not in self.channels(v.SCOPE):
                raise Unsupported(f"{self.id}: no scope channel {ch}")
            idx[ch] = int(ch[2:]) - 1
        hz_max = f["scope_hz"][1]
        buf_max = f["scope_buf"][1]
        rate = min(sample_rate_hz or hz_max, hz_max)
        note = ""
        if rate * duration_s > buf_max:
            fit = buf_max / duration_s
            note = (f"{rate:g} S/s for {duration_s:g} s does not fit the "
                    f"{buf_max}-sample buffer: taken at {fit:g} S/s")
            rate = fit
        n = max(2, int(round(rate * duration_s)))
        d = self.dwf
        d("FDwfAnalogInAcquisitionModeSet", self.h, c_int(ACQMODE_SINGLE))
        d("FDwfAnalogInFrequencySet", self.h, c_double(rate))
        d("FDwfAnalogInBufferSizeSet", self.h, c_int(n))
        rng_lo, rng_hi, _ = f["scope_range"]
        setups = {}
        for i in range(f["scope_n"]):
            ch = f"CH{i + 1}"
            on = ch in idx
            d("FDwfAnalogInChannelEnableSet", self.h, c_int(i), c_int(on))
            if not on:
                continue
            s = channels[ch]
            probe = s.probe or 1.0
            span = (s.range_v or rng_hi * probe) / probe   # at the input
            span = min(max(span, rng_lo), rng_hi)
            d("FDwfAnalogInChannelRangeSet", self.h, c_int(i), c_double(span))
            d("FDwfAnalogInChannelOffsetSet", self.h, c_int(i),
              c_double(s.offset_v / probe))
            setups[ch] = (probe, span)
        if trigger is None:
            d("FDwfAnalogInTriggerSourceSet", self.h, c_int(TRIGSRC_NONE))
        else:
            if trigger.source not in idx:
                raise Unsupported(f"{self.id}: trigger on a captured channel")
            probe = setups[trigger.source][0]
            d("FDwfAnalogInTriggerSourceSet", self.h,
              c_int(TRIGSRC_DETECTOR_ANALOG_IN))
            d("FDwfAnalogInTriggerAutoTimeoutSet", self.h, c_double(0))
            d("FDwfAnalogInTriggerChannelSet", self.h,
              c_int(idx[trigger.source]))
            d("FDwfAnalogInTriggerTypeSet", self.h, c_int(TRIGTYPE_EDGE))
            d("FDwfAnalogInTriggerLevelSet", self.h,
              c_double((trigger.level_v or 0.0) / probe))
            d("FDwfAnalogInTriggerConditionSet", self.h,
              c_int(SLOPE[trigger.edge]))
            d("FDwfAnalogInTriggerPositionSet", self.h,
              c_double((0.5 - trigger.position) * n / rate))
        d("FDwfAnalogInConfigure", self.h, c_int(1), c_int(1))
        self._analog_req = {"idx": idx, "n": n, "rate": rate,
                            "setups": setups, "trigger": trigger,
                            "note": note}

    def fetch_analog(self, timeout_s=60.0):
        req = self._analog_req
        if req is None:
            raise InstrumentError(f"{self.id}: no analog capture armed")
        self._wait("FDwfAnalogInStatus", timeout_s)
        n, rate = req["n"], req["rate"]
        bits = self.facts["scope_bits"] or 14
        t0 = -req["trigger"].position * n / rate if req["trigger"] else 0.0
        out = {}
        for ch, i in req["idx"].items():
            buf = (c_double * n)()
            self.dwf("FDwfAnalogInStatusData", self.h, c_int(i), buf, c_int(n))
            probe, span = req["setups"][ch]
            values = [x * probe for x in buf]
            out[ch] = AnalogTrace.from_values(
                t0, 1.0 / rate, values, resolution=span * probe / 2 ** bits,
                note=req["note"])
        self._analog_req = None
        return out

    def _wait(self, status_fn, timeout_s):
        sts = c_ubyte()
        end = time.monotonic() + timeout_s
        while True:
            self.dwf(status_fn, self.h, c_int(1), byref(sts), quiet=True)
            if sts.value == STATE_DONE:
                self.log("api", f"{status_fn}: done")
                return
            if time.monotonic() > end:
                raise InstrumentError(f"{self.id}: capture not done after "
                                      f"{timeout_s:g} s")
            time.sleep(0.01)

    # -- logic -----------------------------------------------------------------------

    def start_logic(self, channels, *, duration_s, sample_rate_hz=None,
                    threshold_v=None, trigger=None):
        self._need_open()
        if threshold_v is not None:
            raise Unsupported(f"{self.id}: the logic threshold is fixed by "
                              "the hardware (VIO on the Digital Discovery)")
        f = self.facts
        known = self.channels(v.LOGIC)
        for ch in channels:
            if ch not in known:
                raise Unsupported(f"{self.id}: no logic channel {ch}")
        clock = f["din_hz"]
        div = max(1, int(round(clock / sample_rate_hz))) if sample_rate_hz \
            else 1
        note = ""
        while duration_s * clock / div > f["din_buf"]:
            div += max(1, div // 8)
        if sample_rate_hz and clock / div < sample_rate_hz * 0.999:
            note = (f"{duration_s:g} s at {sample_rate_hz:g} S/s does not fit "
                    f"the {f['din_buf']}-sample buffer: taken at "
                    f"{clock / div:g} S/s")
        rate = clock / div
        n = max(2, int(round(duration_s * rate)))
        top = max(int(c) for c in channels)
        fmt = 8 if top < 8 else 16 if top < 16 else 32
        d = self.dwf
        d("FDwfDigitalInAcquisitionModeSet", self.h, c_int(ACQMODE_SINGLE))
        d("FDwfDigitalInDividerSet", self.h, c_uint(div))
        d("FDwfDigitalInSampleFormatSet", self.h, c_int(fmt))
        d("FDwfDigitalInBufferSizeSet", self.h, c_int(n))
        if trigger is None:
            d("FDwfDigitalInTriggerSourceSet", self.h, c_int(TRIGSRC_NONE))
        else:
            bit = 1 << int(trigger.source)
            rise = bit if trigger.edge in ("rising", "either") else 0
            fall = bit if trigger.edge in ("falling", "either") else 0
            d("FDwfDigitalInTriggerSourceSet", self.h,
              c_int(TRIGSRC_DETECTOR_DIGITAL_IN))
            d("FDwfDigitalInTriggerSet", self.h, c_uint(0), c_uint(0),
              c_uint(rise), c_uint(fall))
            d("FDwfDigitalInTriggerPositionSet", self.h,
              c_uint(int(n * (1 - trigger.position))))
        d("FDwfDigitalInConfigure", self.h, c_int(1), c_int(1))
        self._logic_req = {"channels": list(channels), "n": n, "rate": rate,
                           "fmt": fmt, "trigger": trigger, "note": note}

    def fetch_logic(self, timeout_s=60.0):
        req = self._logic_req
        if req is None:
            raise InstrumentError(f"{self.id}: no logic capture armed")
        self._wait("FDwfDigitalInStatus", timeout_s)
        n, rate, width = req["n"], req["rate"], req["fmt"] // 8
        raw = (c_ubyte * (n * width))()
        self.dwf("FDwfDigitalInStatusData", self.h, raw, c_int(n * width))
        data = bytes(raw)
        words = [int.from_bytes(data[k * width:(k + 1) * width], "little")
                 for k in range(n)]
        t0 = -req["trigger"].position * n / rate if req["trigger"] else 0.0
        out = {}
        for ch in req["channels"]:
            bit = int(ch)
            level = (words[0] >> bit) & 1
            initial, edges = level, []
            for k in range(1, n):
                b = (words[k] >> bit) & 1
                if b != level:
                    edges.append((t0 + k / rate, b))
                    level = b
            out[ch] = DigitalTrace(initial, edges, t0, t0 + n / rate,
                                   resolution_s=1.0 / rate)
        self._logic_req = None
        return out

    # -- signal source: AnalogOut W1/W2, DigitalOut on DIO pins -------------------------

    def _source(self, channel):
        if channel not in self.channels(v.SOURCE):
            raise Unsupported(f"{self.id}: no source channel {channel}")
        if channel.startswith("W"):
            return "analog", int(channel[1:]) - 1
        return "digital", int(channel) - self._pattern_first()

    def set_waveform(self, channel, waveform):
        self._need_open()
        kind, i = self._source(channel)
        d = self.dwf
        if kind == "digital":
            if waveform.shape != "square":
                raise Unsupported(f"{self.id}: a DIO pin plays square waves "
                                  "and patterns, not "
                                  f"{waveform.shape}")
            clock = self.facts["dout_hz"]
            total = max(2, int(round(clock / waveform.frequency_hz)))
            div = 1
            while total > 32767:        # the counters are 15-bit or wider
                div *= 2
                total = max(2, int(round(clock / div / waveform.frequency_hz)))
            high = min(total - 1, max(1, int(round(total * waveform.duty))))
            d("FDwfDigitalOutTypeSet", self.h, c_int(i), c_int(DOUT_PULSE))
            d("FDwfDigitalOutIdleSet", self.h, c_int(i), c_int(DOUT_IDLE_Z))
            d("FDwfDigitalOutDividerSet", self.h, c_int(i), c_uint(div))
            d("FDwfDigitalOutCounterSet", self.h, c_int(i),
              c_uint(total - high), c_uint(high))
            self._wave[channel] = waveform
            if self._source_on.get(channel):
                self._dout_apply()
            return
        if waveform.shape not in FUNC:
            raise Unsupported(f"{self.id}: no {waveform.shape} waveform")
        amp = 0.0 if waveform.shape == "dc" else waveform.amplitude_vpp / 2
        lo, hi = self._get("FDwfAnalogOutNodeAmplitudeInfo", c_double(),
                           c_double(), args=(c_int(i), c_int(NODE_CARRIER)))
        olo, ohi = self._get("FDwfAnalogOutNodeOffsetInfo", c_double(),
                             c_double(), args=(c_int(i), c_int(NODE_CARRIER)))
        if not (lo <= amp <= hi) or not (olo <= waveform.offset_v <= ohi) \
                or abs(waveform.offset_v) + amp > max(abs(olo), abs(ohi)):
            raise InstrumentError(
                f"{self.id} {channel}: {waveform.amplitude_vpp:g} Vpp at "
                f"{waveform.offset_v:g} V is outside the device's range "
                f"(amplitude {lo:g}..{hi:g} V, offset {olo:g}..{ohi:g} V)")
        if waveform.shape != "dc":
            flo, fhi = self._get("FDwfAnalogOutNodeFrequencyInfo", c_double(),
                                 c_double(),
                                 args=(c_int(i), c_int(NODE_CARRIER)))
            if not flo <= waveform.frequency_hz <= fhi:
                raise InstrumentError(
                    f"{self.id} {channel}: {waveform.frequency_hz:g} Hz is "
                    f"outside {flo:g}..{fhi:g} Hz")
        node = (self.h, c_int(i), c_int(NODE_CARRIER))
        d("FDwfAnalogOutNodeEnableSet", *node, c_int(1))
        d("FDwfAnalogOutNodeFunctionSet", *node, c_int(FUNC[waveform.shape]))
        if waveform.shape != "dc":
            d("FDwfAnalogOutNodeFrequencySet", *node,
              c_double(waveform.frequency_hz))
        d("FDwfAnalogOutNodeAmplitudeSet", *node, c_double(amp))
        d("FDwfAnalogOutNodeOffsetSet", *node, c_double(waveform.offset_v))
        if waveform.shape in ("square", "pulse"):
            d("FDwfAnalogOutNodeSymmetrySet", *node,
              c_double(waveform.duty * 100))
        self._wave[channel] = waveform
        if self._source_on.get(channel):
            d("FDwfAnalogOutConfigure", self.h, c_int(i), c_int(1))

    def load_pattern(self, channel, pattern, repeat=False):
        self._need_open()
        kind, i = self._source(channel)
        if kind != "digital":
            raise Unsupported(f"{self.id}: patterns play on DIO pins")
        times = [t for t, _ in pattern.edges]
        step = pattern.resolution_s
        if not step:
            gaps = [b - a for a, b in zip([pattern.t_start_s] + times, times)
                    if b > a]
            step = min(gaps) if gaps else (pattern.t_end_s - pattern.t_start_s)
        n = max(1, int(round((pattern.t_end_s - pattern.t_start_s) / step)))
        max_bits = self._get("FDwfDigitalOutDataInfo", c_uint(),
                             args=(c_int(i),))
        if n > max_bits:
            raise InstrumentError(f"{self.id} {channel}: the pattern needs "
                                  f"{n} bits, the device holds {max_bits}")
        clock = self.facts["dout_hz"]
        div = max(1, int(round(clock * step)))
        bits = [pattern.level_at(pattern.t_start_s + (k + 0.5) * step)
                for k in range(n)]
        buf = (c_ubyte * ((n + 7) // 8))()
        for k, b in enumerate(bits):        # LSB first (dwfpy pack_bits)
            if b:
                buf[k // 8] |= 1 << (k % 8)
        d = self.dwf
        d("FDwfDigitalOutTypeSet", self.h, c_int(i), c_int(DOUT_CUSTOM))
        d("FDwfDigitalOutIdleSet", self.h, c_int(i), c_int(DOUT_IDLE_Z))
        d("FDwfDigitalOutDividerSet", self.h, c_int(i), c_uint(div))
        d("FDwfDigitalOutCounterSet", self.h, c_int(i), c_uint(1), c_uint(1))
        d("FDwfDigitalOutDataSet", self.h, c_int(i), buf, c_uint(n))
        d("FDwfDigitalOutRepeatSet", self.h, c_uint(0 if repeat else 1))
        if not repeat:
            d("FDwfDigitalOutRunSet", self.h, c_double(n * div / clock))
        self._wave[channel] = pattern
        if self._source_on.get(channel):
            self._dout_apply()

    def _dout_apply(self):
        """DigitalOut starts and stops as a whole: (re)start it with the
        channels that are on, or stop it when none is."""
        first = self._pattern_first()
        on = False
        for ch in self.channels(v.SOURCE):
            if ch.startswith("W"):
                continue
            want = bool(self._source_on.get(ch)) and ch in self._wave
            self.dwf("FDwfDigitalOutEnableSet", self.h, c_int(int(ch) - first),
                     c_int(want), quiet=not want)
            on = on or want
        self.dwf("FDwfDigitalOutConfigure", self.h, c_int(1 if on else 0))

    def set_source_output(self, channel, on):
        self._need_open()
        kind, i = self._source(channel)
        if on and channel not in self._wave:
            raise InstrumentError(f"{self.id} {channel}: set a waveform or a "
                                  "pattern before turning it on")
        self._source_on[channel] = bool(on)
        if kind == "digital":
            if not on:
                self.dwf("FDwfDigitalOutIdleSet", self.h, c_int(i),
                         c_int(DOUT_IDLE_Z))
            self._dout_apply()
            return
        if on:
            self.dwf("FDwfAnalogOutConfigure", self.h, c_int(i), c_int(1))
        else:
            self.dwf("FDwfAnalogOutConfigure", self.h, c_int(i), c_int(0))
            self.dwf("FDwfAnalogOutIdleSet", self.h, c_int(i),
                     c_int(IDLE_DISABLE))
            self.dwf("FDwfAnalogOutNodeEnableSet", self.h, c_int(i),
                     c_int(NODE_CARRIER), c_int(0))

    def source_output(self, channel):
        self._source(channel)
        return bool(self._source_on.get(channel))

    def all_off(self):
        if not self.is_open:
            return
        problems = []
        for cap, ch in self.output_channels():
            try:
                if cap == v.SUPPLY:
                    self.set_supply_output(ch, False)
                else:
                    self.set_source_output(ch, False)
            except Exception as e:      # keep turning the others off
                problems.append(f"{ch}: {e}")
        if problems:
            raise InstrumentError(f"{self.id}: " + "; ".join(problems))

    # -- supplies: AnalogIO ------------------------------------------------------------

    def _supply(self, channel):
        s = self.facts.get("supplies", {}).get(channel)
        if s is None:
            raise Unsupported(f"{self.id}: no supply {channel} (has "
                              f"{', '.join(self.facts.get('supplies', {}))})")
        return s

    def _node_set(self, s, kind, value):
        self.dwf("FDwfAnalogIOChannelNodeSet", self.h, c_int(s["index"]),
                 c_int(s["nodes"][kind]["index"]), c_double(value))

    def set_voltage(self, channel, volts):
        self._need_open()
        s = self._supply(channel)
        lo, hi = s["nodes"][NODE_VOLTAGE]["set"]
        # 0 V on an output that is off is the bench's ramp start: allowed
        if not (min(lo, hi) <= volts <= max(lo, hi)) and not \
                (volts == 0 and not self.supply_output(channel)):
            raise InstrumentError(f"{self.id} {channel}: {volts:g} V is "
                                  f"outside the device's {lo:g}..{hi:g} V")
        if volts == 0 and not (min(lo, hi) <= 0 <= max(lo, hi)):
            self._volts[channel] = 0.0
            self._held.add(channel)
            self.log("api", f"{channel} voltage 0 V: not a setting this "
                     "supply has; it stays off")
            return
        self._node_set(s, NODE_VOLTAGE, volts)
        self._volts[channel] = volts
        self._held.discard(channel)
        self.dwf("FDwfAnalogIOConfigure", self.h)

    def set_current_limit(self, channel, amps):
        self._need_open()
        s = self._supply(channel)
        node = s["nodes"].get(NODE_CURRENT)
        if node is None or node["set"] is None:
            no_current_limit(self, channel, amps,
                             "this supply has no current-limit setting")
            return
        lo, hi = node["set"]
        if not lo <= amps <= hi:
            raise InstrumentError(f"{self.id} {channel}: current limit "
                                  f"{amps:g} A is outside {lo:g}..{hi:g} A")
        self._node_set(s, NODE_CURRENT, amps)
        self.dwf("FDwfAnalogIOConfigure", self.h)

    def set_supply_output(self, channel, on):
        self._need_open()
        s = self._supply(channel)
        if on and (channel not in self._volts or channel in self._held):
            lo, hi = s["nodes"][NODE_VOLTAGE]["set"]
            raise InstrumentError(
                f"{self.id} {channel}: will not turn on at 0 V: this supply "
                f"sets {lo:g}..{hi:g} V (a ramp policy starts from 0 V; use "
                "none for this supply, or set a voltage first)")
        self._node_set(s, NODE_ENABLE, 1.0 if on else 0.0)
        any_on = on or any(self.supply_output(c) for c in
                           self.facts["supplies"] if c != channel)
        self.dwf("FDwfAnalogIOEnableSet", self.h, c_int(any_on))
        self.dwf("FDwfAnalogIOConfigure", self.h)

    def supply_output(self, channel):
        s = self._supply(channel)
        master = self._get("FDwfAnalogIOEnableGet", c_int())
        node = self._get("FDwfAnalogIOChannelNodeGet", c_double(),
                         args=(c_int(s["index"]),
                               c_int(s["nodes"][NODE_ENABLE]["index"])))
        return bool(master) and node > 0.5

    def _status(self, channel, kind, quantity, unit):
        s = self._supply(channel)
        node = s["nodes"].get(kind)
        if node is None or node["status"] is None:
            raise Unsupported(f"{self.id} {channel}: the device does not "
                              f"measure its {quantity}")
        self.dwf("FDwfAnalogIOStatus", self.h, quiet=True)
        value = self._get("FDwfAnalogIOChannelNodeStatus", c_double(),
                          args=(c_int(s["index"]), c_int(node["index"])))
        return Measurement(quantity, value, unit, source=self.id,
                           method="instrument")

    def measure_voltage(self, channel):
        return self._status(channel, NODE_VOLTAGE, "voltage_dc", "V")

    def measure_current(self, channel):
        return self._status(channel, NODE_CURRENT, "current_dc", "A")

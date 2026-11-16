# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Joulescope JS110 and JS220 through Jetperch's `joulescope` package
(pip install joulescope; Apache-2.0; its v1 API, joulescope 1.7:
scan(config=...), Device.open(mode=...), parameter_set/parameter_get,
start(stop_fn, duration), stop(), stream_buffer.samples_get(), read()).

A Joulescope sits in series with the board's supply and measures the
current through it and the voltage after it. Channels:
- scope and measure: "current" (A), "voltage" (V), "power" (W);
- supply: "OUT", the pass-through switch (its current range "off"
  disconnects the board). It does not make a voltage: set_voltage records
  the voltage the board's own supply gives, for the session's records,
  and sends nothing. Nothing limits the current through it, so
  set_current_limit needs no_current_limit_ok (drivers/sdk.py).

    js:
      driver: joulescope
      serial: "002345"             # the device's serial number
      i_range: auto                # the range when OUT is on (default auto)
      no_current_limit_ok: true
      # power_switch: false        # measure only: never touch i_range

Safety: scan(config="ignore") and open(mode="restore") leave the device
as it is (the package's defaults would set i_range to auto, connecting
the board). The bench then turns OUT off like any supply. With
power_switch: false there is no OUT channel and the driver never changes
i_range; the person at the bench owns the board's power.

Captures are streamed (start, then the samples are taken from the stream
buffer at fetch); triggers are not supported. Limits in the model file
come from the package's parameter tables (current ranges 10 A .. 18 uA,
voltage range 15 V). Not verified with a device attached.
"""

from __future__ import annotations

import threading

from .. import vocabulary as v
from ..capabilities import (Instrument, InstrumentError, Meter, PowerSupply,
                            Scope, Unsupported)
from ..results import AnalogTrace, Measurement
from .sdk import need, no_current_limit

INSTALL = "pip install joulescope (requirements-bench.txt)"
SIGNALS = {"current": ("A", 1e-10), "voltage": ("V", 1e-5),
           "power": ("W", 1e-10)}
QUANTITIES = {"current_dc": "current", "current_rms": "current",
              "voltage_dc": "voltage", "voltage_rms": "voltage"}


def discover() -> list[dict]:
    js = need("joulescope", INSTALL)
    return [{"kind": "joulescope", "serial": str(d.serial_number),
             "model": str(getattr(d, "model", "")), "driver": "joulescope"}
            for d in js.scan(config="ignore")]


class Joulescope(Instrument, Scope, Meter, PowerSupply):
    driver = "joulescope"
    description = "Joulescope JS110/JS220 (current, voltage, power)"
    quantities = tuple(QUANTITIES)

    @staticmethod
    def discover() -> list[dict]:
        """What is connected (listing only; registry.discover_drivers)."""
        return discover()

    def __init__(self, id, *, sdk=None, **kw):
        super().__init__(id, **kw)
        self._sdk = sdk
        self.dev = None
        self.switch = self.options.get("power_switch", True) is not False
        self._on: bool | None = None
        self._declared_v: float | None = None
        self._req = None
        self._done = threading.Event()

    def open(self):
        js = self._sdk or need("joulescope", INSTALL)
        devices = js.scan(config="ignore")
        want = str(self.options.get("serial") or "")
        pick = [d for d in devices if not want
                or str(d.serial_number).lstrip("0") == want.lstrip("0")]
        if len(pick) != 1:
            raise InstrumentError(
                f"{self.id}: want {'serial ' + want if want else 'one Joulescope'}"
                f"; found {', '.join(str(d.serial_number) for d in devices) or 'none'}")
        self.dev = pick[0]
        self.log("api", "scan(config=ignore)",
                 response=", ".join(str(d) for d in devices))
        try:
            self.dev.open(mode="restore")
        except Exception as e:
            self.log("api", "open(mode=restore)", error=str(e))
            raise InstrumentError(f"{self.id}: {e}") from None
        self.log("api", "open(mode=restore)")
        self.is_open = True

    def close(self):
        if self.dev is not None:
            try:
                self.dev.stop()
                self.dev.close()
                self.log("api", "close")
            finally:
                self.dev = None
        self.is_open = False

    def identify(self):
        d = self.dev
        return {"manufacturer": "Jetperch",
                "model": str(getattr(d, "model", "")) if d else "",
                "serial": str(getattr(d, "serial_number", "")) if d else "",
                "firmware": ""}

    def channels(self, capability):
        if capability in (v.SCOPE, v.MEASURE):
            return list(SIGNALS)
        if capability == v.SUPPLY:
            return ["OUT"] if self.switch else []
        return []

    def _need(self):
        if self.dev is None:
            raise InstrumentError(f"{self.id} is not open")
        return self.dev

    def _param(self, name, value):
        try:
            self._need().parameter_set(name, value)
        except Exception as e:
            self.log("api", f"parameter_set {name} {value}", error=str(e))
            raise InstrumentError(f"{self.id}: {name}={value}: {e}") from None
        self.log("api", f"parameter_set {name} {value}")

    # -- the pass-through switch ----------------------------------------------------

    def _out(self, channel):
        if channel not in self.channels(v.SUPPLY):
            raise Unsupported(f"{self.id}: no supply channel {channel}"
                              + ("" if self.switch else
                                 " (power_switch: false)"))

    def set_voltage(self, channel, volts):
        self._out(channel)
        self._declared_v = volts
        self.log("api", f"{channel}: {volts:g} V declared (the board's own "
                 "supply; nothing sent)")

    def set_current_limit(self, channel, amps):
        self._out(channel)
        no_current_limit(self, channel, amps,
                         "a Joulescope passes current through, it limits none")

    def set_supply_output(self, channel, on):
        self._out(channel)
        self._param("i_range", self.options.get("i_range", "auto") if on
                    else "off")
        self._on = bool(on)

    def supply_output(self, channel):
        self._out(channel)
        if self._on is None:
            value = self._need().parameter_get("i_range")
            self._on = str(value).lower() not in ("off", "0")
        return self._on

    def _mean(self, signal, duration_s=0.05):
        dev = self._need()
        try:
            data = dev.read(contiguous_duration=duration_s,
                            out_format="samples_get", fields=[signal])
        except Exception as e:
            self.log("api", f"read {signal}", error=str(e))
            raise InstrumentError(f"{self.id}: {e}") from None
        values = [float(x) for x in data["signals"][signal]["value"]]
        self.log("api", f"read {signal} {duration_s:g} s",
                 response=f"{len(values)} samples")
        if not values:
            raise InstrumentError(f"{self.id}: no {signal} samples")
        return values

    def measure_voltage(self, channel):
        self._out(channel)
        return self.measure("voltage", "voltage_dc")

    def measure_current(self, channel):
        self._out(channel)
        return self.measure("current", "current_dc")

    # -- measure ----------------------------------------------------------------------

    def measure(self, channel, quantity, **settings):
        signal = QUANTITIES.get(quantity)
        if signal is None or signal != channel:
            raise Unsupported(f"{self.id}: no {quantity} on {channel}")
        values = self._mean(signal, float(settings.get("duration_s", 0.05)))
        if quantity.endswith("_rms"):
            value = (sum(x * x for x in values) / len(values)) ** 0.5
        else:
            value = sum(values) / len(values)
        return Measurement(quantity, value, v.unit_of(quantity),
                           source=self.id, method="instrument",
                           note=f"mean of {len(values)} samples")

    # -- capture ----------------------------------------------------------------------

    def start_analog(self, channels, *, duration_s, sample_rate_hz=None,
                     trigger=None):
        dev = self._need()
        if trigger is not None:
            raise Unsupported(f"{self.id}: no triggered capture")
        for ch in channels:
            if ch not in SIGNALS:
                raise Unsupported(f"{self.id}: no channel {ch}")
        if sample_rate_hz:
            self._param("sampling_frequency", int(sample_rate_hz))
        if dev.buffer_duration < duration_s + 1:
            dev.buffer_duration = duration_s + 1
        self._done.clear()

        def stopped(event=0, message=""):
            self._done.set()

        try:
            dev.start(stop_fn=stopped, duration=duration_s)
        except Exception as e:
            self.log("api", "start", error=str(e))
            raise InstrumentError(f"{self.id}: {e}") from None
        self.log("api", f"start duration {duration_s:g} s")
        self._req = {"channels": list(channels), "duration": duration_s}

    def fetch_analog(self, timeout_s=60.0):
        dev = self._need()
        req = self._req
        if req is None:
            raise InstrumentError(f"{self.id}: no capture armed")
        if not self._done.wait(timeout_s):
            dev.stop()
            raise InstrumentError(f"{self.id}: capture not done after "
                                  f"{timeout_s:g} s")
        dev.stop()
        fs = float(dev.output_sampling_frequency)
        start, end = dev.stream_buffer.sample_id_range
        start = max(start, end - int(round(req["duration"] * fs)))
        data = dev.stream_buffer.samples_get(start, end,
                                             fields=req["channels"])
        self.log("api", f"samples_get {start} {end}")
        out = {}
        for ch in req["channels"]:
            unit, res = SIGNALS[ch]
            values = [float(x) for x in data["signals"][ch]["value"]]
            out[ch] = AnalogTrace.from_values(0.0, 1.0 / fs, values,
                                              unit=unit, resolution=res)
        self._req = None
        return out

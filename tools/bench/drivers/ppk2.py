# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Nordic Power Profiler Kit II (PPK2) over its USB serial port
(pip install pyserial).

Sources:
- Nordic, "Power Profiler Kit II User Guide" (docs.nordicsemi.com,
  ug_ppk2; PDF v1.0.1; web revision May 2025): 0.8-5.0 V source
  (VDD_DUT), 100 kS/s, 8 digital inputs (logic port VCC 1.65-5.5 V),
  maximum DUT current 600 mA in source meter mode and 1 A (continuous)
  in ampere meter mode.
- The serial protocol is not published as a document; it is the one
  Nordic's own app speaks (github.com/NordicSemiconductor/pc-nrfconnect-ppk,
  src/constants.ts, src/device/abstractDevice.ts, src/device/serialDevice.ts
  at be0e6b5, 2026-04-21): one-byte commands GetMetadata 0x19 (reply:
  "key: value" lines ending "END"), SetPowerMode 0x11 (1 ampere meter,
  2 source meter), RegulatorSet 0x0d (mV >> 8, mV & 0xff),
  DeviceRunningSet 0x0c (1 on, 0 off), AverageStart 0x06, AverageStop
  0x07. Samples are 4 bytes little-endian: ADC bits 0-13 (times 4), range
  bits 14-16, counter bits 18-23, logic bits 24-31 (D0 = bit 24). Current
  in A = UG*(x*(GS*x + GI) + S*VDD/1000 + I), x = (adc - O)*(1.8/163840)/R,
  each coefficient per range from the metadata (defaults as the app's).
  The app's spike filter (a rolling average after range switches) is not
  applied here: switch transients show as they are.

Channels: supply "VOUT"; scope and measure "current" (A); logic "D0".."D7".

    ppk:
      driver: ppk2
      serial: C4A1B2C3D4E5         # the USB serial number (or port: COM7)
      mode: source                 # source (the PPK2 powers the board) or
                                   # ampere (in series with the board's supply)
      no_current_limit_ok: true

- Source mode: set_voltage sends RegulatorSet (0.8-5.0 V); VOUT on/off is
  DeviceRunningSet. Ampere mode: VOUT on/off connects the board to its own
  supply through the PPK2; set_voltage only records that supply's voltage
  (the current formula uses it) and sends nothing.
- open() sends only GetMetadata. The power mode is sent at the first
  setting, with VOUT off.
- The PPK2 has no current-limit setting: set_current_limit needs
  no_current_limit_ok (drivers/sdk.py).
- measure_voltage reports the setpoint (the PPK2 does not measure its
  output voltage), and says so.

Not verified with a PPK2 attached: tests drive a fake port that speaks
the protocol above.
"""

from __future__ import annotations

import threading
import time

from .. import vocabulary as v
from ..capabilities import (Instrument, InstrumentError, LogicAnalyzer,
                            Meter, PowerSupply, Scope, Unsupported)
from ..results import AnalogTrace, DigitalTrace, Measurement
from .sdk import need, no_current_limit

INSTALL = "pip install pyserial (requirements-bench.txt)"

GET_METADATA, SET_POWER_MODE, REGULATOR_SET = 0x19, 0x11, 0x0D
DEVICE_RUNNING_SET, AVERAGE_START, AVERAGE_STOP = 0x0C, 0x06, 0x07
MODE_AMPERE, MODE_SOURCE = 1, 2
RATE_HZ = 100_000
VDD_MV = (800, 5000)
MAX_A = {"source": 0.6, "ampere": 1.0}
DEFAULTS = {"r": [1031.64, 101.65, 10.15, 0.94, 0.043], "gs": [1.0] * 5,
            "gi": [1.0] * 5, "o": [0.0] * 5, "s": [0.0] * 5, "i": [0.0] * 5,
            "ug": [1.0] * 5}
ADC_MULT = 1.8 / 163840


def parse_metadata(text: str) -> dict:
    """GetMetadata's reply: "key: value" lines before "END"; keys are
    matched lower-case as Nordic's app does (r0..r4, gs0.., ...)."""
    out = {}
    for line in text.split("END")[0].splitlines():
        key, sep, value = line.partition(":")
        if not sep:
            continue
        key, value = key.strip().lower(), value.strip()
        try:
            out[key] = float(value)
        except ValueError:
            out[key] = value
    return out


def modifiers(meta: dict) -> dict:
    mods = {k: list(vals) for k, vals in DEFAULTS.items()}
    for k, vals in mods.items():
        for n in range(5):
            x = meta.get(f"{k}{n}")
            if isinstance(x, float) and (k != "r" or x != 0):
                vals[n] = x
    return mods


def decode(data: bytes, mods: dict, vdd_mv: float):
    """Samples: (current A, logic byte) lists, and the samples lost (from
    the 6-bit counter)."""
    currents, logic, lost, expect = [], [], 0, None
    for k in range(0, len(data) - 3, 4):
        word = int.from_bytes(data[k:k + 4], "little")
        adc = (word & 0x3FFF) * 4
        rng = min((word >> 14) & 0x7, 4)
        counter = (word >> 18) & 0x3F
        if expect is not None and counter != expect:
            lost += (counter - expect) & 0x3F
        expect = (counter + 1) & 0x3F
        x = (adc - mods["o"][rng]) * (ADC_MULT / mods["r"][rng])
        amps = mods["ug"][rng] * (x * (mods["gs"][rng] * x + mods["gi"][rng])
                                  + mods["s"][rng] * (vdd_mv / 1000)
                                  + mods["i"][rng])
        currents.append(amps)
        logic.append(word >> 24)
    return currents, logic, lost


def find_port(serial: str) -> str:
    need("serial", INSTALL)
    from serial.tools import list_ports
    for p in list_ports.comports():
        if serial and (p.serial_number or "").upper() == serial.upper():
            return p.device
    raise InstrumentError(f"no serial port with USB serial {serial}")


def discover() -> list[dict]:
    need("serial", INSTALL)
    from serial.tools import list_ports
    return [{"kind": "ppk2", "port": p.device, "serial": p.serial_number,
             "driver": "ppk2"} for p in list_ports.comports()
            if (p.product or "") == "PPK2" or
            (p.description or "").startswith("nRF Connect USB CDC ACM")]


class Ppk2(Instrument, Scope, Meter, LogicAnalyzer, PowerSupply):
    driver = "ppk2"
    description = "Nordic Power Profiler Kit II (source/ampere meter, 8 logic)"
    quantities = ("current_dc", "current_rms")

    @staticmethod
    def discover() -> list[dict]:
        """What is connected (listing only; registry.discover_drivers)."""
        return discover()

    def __init__(self, id, *, port=None, **kw):
        """@port: an open pyserial-like object (write, read, in_waiting,
        reset_input_buffer, close); tests pass a fake."""
        super().__init__(id, **kw)
        self.port = port
        self.mode = str(self.options.get("mode", "source")).lower()
        if self.mode not in MAX_A:
            raise InstrumentError(f"{id}: mode is source or ampere")
        self.meta: dict = {}
        self.mods = modifiers({})
        self._mode_sent = False
        self._vdd_mv: float | None = None
        self._on = False
        self._stream = None
        self._cache = None
        self._want_logic: list[str] = []

    # -- the port ----------------------------------------------------------------------

    def open(self):
        if self.port is None:
            serial = need("serial", INSTALL)
            name = self.options.get("port") or find_port(
                str(self.options.get("serial") or ""))
            try:
                self.port = serial.Serial(name, timeout=0.1)
            except Exception as e:
                raise InstrumentError(f"{self.id}: {name}: {e}") from None
            self.log("api", f"open {name}")
        self.is_open = True
        self.port.reset_input_buffer()
        self._send(GET_METADATA)
        text, end = b"", time.monotonic() + 3.0
        while b"END" not in text and time.monotonic() < end:
            text += self.port.read(max(1, self.port.in_waiting))
        if b"END" not in text:
            raise InstrumentError(f"{self.id}: no metadata from the PPK2")
        self.meta = parse_metadata(text.decode(errors="replace"))
        self.mods = modifiers(self.meta)
        self.log("api", "metadata", response=str(self.meta))

    def close(self):
        if self._stream is not None:
            self._stop_stream()
        if self.port is not None:
            try:
                self.port.close()
                self.log("api", "close")
            finally:
                self.port = None
        self.is_open = False

    def _send(self, *cmd: int):
        if self.port is None:
            raise InstrumentError(f"{self.id} is not open")
        self.port.write(bytes(cmd))
        self.log("write", " ".join(f"{b:02x}" for b in cmd))

    def identify(self):
        return {"manufacturer": "Nordic Semiconductor", "model": "PPK2",
                "serial": str(self.options.get("serial") or ""),
                "firmware": str(self.meta.get("hw", ""))}

    def channels(self, capability):
        return {v.SUPPLY: ["VOUT"], v.SCOPE: ["current"],
                v.MEASURE: ["current"],
                v.LOGIC: [f"D{i}" for i in range(8)]}.get(capability, [])

    # -- supply -------------------------------------------------------------------------

    def _vout(self, channel):
        if channel != "VOUT":
            raise Unsupported(f"{self.id}: no supply {channel}")

    def _ensure_mode(self):
        if not self._mode_sent:
            if self._on:
                raise InstrumentError(f"{self.id}: power mode is set with "
                                      "VOUT off")
            self._send(SET_POWER_MODE, MODE_SOURCE if self.mode == "source"
                       else MODE_AMPERE)
            self._mode_sent = True

    def set_voltage(self, channel, volts):
        self._vout(channel)
        mv = int(round(volts * 1000))
        if self.mode == "ampere":
            self._vdd_mv = mv
            self.log("api", f"VOUT {volts:g} V declared (ampere mode: the "
                     "board's own supply; nothing sent)")
            return
        if mv == 0 and not self._on:
            self.log("api", "VOUT 0 V: below the 0.8 V minimum; stays off")
            self._vdd_mv = 0
            return
        if not VDD_MV[0] <= mv <= VDD_MV[1]:
            raise InstrumentError(f"{self.id}: {volts:g} V is outside the "
                                  "PPK2's 0.8..5.0 V")
        self._ensure_mode()
        self._send(REGULATOR_SET, mv >> 8, mv & 0xFF)
        self._vdd_mv = mv

    def set_current_limit(self, channel, amps):
        self._vout(channel)
        no_current_limit(self, channel, amps,
                         f"the PPK2 has no current-limit setting (rated "
                         f"{MAX_A[self.mode]:g} A in {self.mode} mode)")

    def set_supply_output(self, channel, on):
        self._vout(channel)
        if on:
            if not self._vdd_mv:
                raise InstrumentError(
                    f"{self.id}: VOUT will not turn on without a voltage "
                    "(0.8..5.0 V; a ramp policy starts from 0 V: use none "
                    "for this supply)")
            self._ensure_mode()
        self._send(DEVICE_RUNNING_SET, 1 if on else 0)
        self._on = bool(on)

    def supply_output(self, channel):
        self._vout(channel)
        return self._on

    def measure_voltage(self, channel):
        self._vout(channel)
        return Measurement("voltage_dc", (self._vdd_mv or 0) / 1000 if
                           self._on else 0.0, "V", source=self.id,
                           method="instrument",
                           note="the setpoint: the PPK2 does not measure "
                           "its output voltage")

    def measure_current(self, channel):
        self._vout(channel)
        return self.measure("current", "current_dc")

    # -- the sample stream ---------------------------------------------------------------

    def _start_stream(self, duration_s):
        if self._stream is not None:
            self._stream["n"] = max(self._stream["n"],
                                    int(duration_s * RATE_HZ))
            return
        self._ensure_mode()
        self.port.reset_input_buffer()
        st = {"n": int(duration_s * RATE_HZ), "buf": bytearray(),
              "done": threading.Event(), "error": None}

        def reader():
            try:
                while len(st["buf"]) < st["n"] * 4 and not st["done"].is_set():
                    chunk = self.port.read(max(4, self.port.in_waiting))
                    st["buf"] += chunk
            except Exception as e:      # the port went away
                st["error"] = str(e)
            st["done"].set()

        self._send(AVERAGE_START)
        st["thread"] = threading.Thread(target=reader, daemon=True)
        st["thread"].start()
        self._stream = st

    def _stop_stream(self):
        st = self._stream
        st["done"].set()
        st["thread"].join(2.0)
        try:
            self._send(AVERAGE_STOP)
        finally:
            self._stream = None
        return st

    def _collect(self, timeout_s):
        st = self._stream
        if st is None:
            raise InstrumentError(f"{self.id}: no capture armed")
        st["thread"].join(timeout_s)
        timed_out = st["thread"].is_alive()
        self._stop_stream()
        if st["error"]:
            raise InstrumentError(f"{self.id}: {st['error']}")
        if timed_out:
            raise InstrumentError(f"{self.id}: capture not done after "
                                  f"{timeout_s:g} s")
        data = bytes(st["buf"][:st["n"] * 4])
        currents, logic, lost = decode(data, self.mods, self._vdd_mv or 0)
        note = f"{lost} samples lost (counter gaps)" if lost else ""
        if not self._vdd_mv and any(self.mods["s"]):
            note = "; ".join(x for x in (note, "VDD unknown: taken as 0 V "
                                         "in the current formula") if x)
        self._cache = (currents, logic, note)
        return self._cache

    def start_analog(self, channels, *, duration_s, sample_rate_hz=None,
                     trigger=None):
        self._check(channels, v.SCOPE, sample_rate_hz, trigger)
        self._cache = None
        self._start_stream(duration_s)
        self._want_analog = list(channels)

    def fetch_analog(self, timeout_s=60.0):
        currents, _, note = self._cache or self._collect(timeout_s)
        return {"current": AnalogTrace.from_values(
            0.0, 1.0 / RATE_HZ, currents, unit="A", resolution=1e-9,
            note=note)}

    def start_logic(self, channels, *, duration_s, sample_rate_hz=None,
                    threshold_v=None, trigger=None):
        self._check(channels, v.LOGIC, sample_rate_hz, trigger)
        if threshold_v is not None:
            raise Unsupported(f"{self.id}: the logic threshold follows the "
                              "logic port's VCC")
        self._cache = None
        self._start_stream(duration_s)
        self._want_logic = list(channels)

    def fetch_logic(self, timeout_s=60.0):
        _, logic, _ = self._cache or self._collect(timeout_s)
        n = len(logic)
        out = {}
        for ch in self._want_logic:
            bit = int(ch[1:])
            level = (logic[0] >> bit) & 1 if logic else 0
            initial, edges = level, []
            for k in range(1, n):
                b = (logic[k] >> bit) & 1
                if b != level:
                    edges.append((k / RATE_HZ, b))
                    level = b
            out[ch] = DigitalTrace(initial, edges, 0.0, n / RATE_HZ,
                                   resolution_s=1.0 / RATE_HZ)
        return out

    def _check(self, channels, capability, rate, trigger):
        if self.port is None:
            raise InstrumentError(f"{self.id} is not open")
        if trigger is not None:
            raise Unsupported(f"{self.id}: no triggered capture")
        if rate and rate > RATE_HZ:
            raise Unsupported(f"{self.id}: samples at {RATE_HZ} S/s only")
        for ch in channels:
            if ch not in self.channels(capability):
                raise Unsupported(f"{self.id}: no {capability} channel {ch}")

    def measure(self, channel, quantity, **settings):
        if channel != "current" or quantity not in self.quantities:
            raise Unsupported(f"{self.id}: no {quantity} on {channel}")
        self._cache = None
        self._start_stream(float(settings.get("duration_s", 0.1)))
        currents, _, note = self._collect(10.0)
        self._cache = None
        if not currents:
            raise InstrumentError(f"{self.id}: no samples")
        value = sum(currents) / len(currents) if quantity == "current_dc" \
            else (sum(x * x for x in currents) / len(currents)) ** 0.5
        return Measurement(quantity, value, "A", source=self.id,
                           method="instrument",
                           note="; ".join(x for x in (
                               f"mean of {len(currents)} samples", note) if x))

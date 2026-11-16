# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""What an instrument can do, as small typed interfaces.

A driver is a class derived from Instrument and from one interface per
capability it has (LogicAnalyzer, Scope, ...). Methods here speak in the
instrument's own channel names ("0", "CH2", "OUT1"): the bench above them
(tools/bench/bench.py) turns board nets into channels, applies the safety
layer and puts the results on the session's timeline. Results are the
formats of tools/bench/results.py, units as in tools/bench/vocabulary.py.

A capability an instrument lacks for one channel or one quantity raises
Unsupported; the bench then falls back (a measurement computed from a
capture, a decode done by tools/bench/decode.py).

Captures are two calls, start then fetch, so a session can start every
instrument, release the target from reset and then collect: start_*()
returns once the instrument is armed and waiting, fetch_*() blocks until
the capture is complete (or @timeout_s of host time passes:
InstrumentError).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import ClassVar

from . import vocabulary as v
from .audit import AuditLog
from .results import AnalogTrace, DigitalTrace, Frame, Measurement


class InstrumentError(RuntimeError):
    """The instrument refused, failed or did not answer."""


class Unsupported(InstrumentError):
    """This instrument (or this channel, quantity or setting) cannot."""


class NotMeasurable(Unsupported):
    """The instrument could not measure that on this signal (a scope's
    "invalid" reading): the bench computes it from a capture instead."""


class Instrument(ABC):
    """One instrument, open or not.

    Subclasses set @driver (the registry's name for the class) and derive
    from the capability interfaces they implement; capabilities() reads
    those. @model is the InstrumentModel of its model file, when it has
    one; @options the bench file's entry for it (resource, device, ...).
    Every command a driver sends goes to self.log(...) (the audit log)."""

    driver: ClassVar[str] = ""
    description: ClassVar[str] = ""

    def __init__(self, id: str, *, model=None, options: dict | None = None,
                 audit: AuditLog | None = None):
        self.id = id
        self.model = model
        self.options = dict(options or {})
        self.audit = audit or AuditLog()
        self.is_open = False

    # -- lifecycle -------------------------------------------------------------

    def open(self) -> None:
        """Connect. Must not change any output (the bench turns them off
        right after)."""
        self.is_open = True

    def close(self) -> None:
        self.is_open = False

    def identify(self) -> dict:
        """{"manufacturer", "model", "serial", "firmware"} as the
        instrument reports them (a SCPI *IDN?, a device list)."""
        return {"manufacturer": "", "model": self.driver, "serial": "",
                "firmware": ""}

    # -- what it has -------------------------------------------------------------

    @classmethod
    def supported(cls) -> list[str]:
        """The capabilities the driver class implements."""
        return [cap for cap, base in _BASES.items() if issubclass(cls, base)]

    def capabilities(self) -> list[str]:
        """What this instrument offers: the driver's, narrowed by its model
        file's list when it has one (a generic driver serves many models)."""
        caps = self.supported()
        if self.model is not None and self.model.capabilities:
            caps = [c for c in caps if c in self.model.capabilities]
        return caps

    def channels(self, capability: str) -> list[str]:
        """The channel names of @capability. From the model file by
        default; drivers without one override this."""
        if self.model is not None:
            return self.model.channel_ids(capability)
        return []

    def output_channels(self) -> list[tuple[str, str]]:
        """(capability, channel) of every output: what all_off() turns off."""
        caps = self.capabilities()
        return [(cap, ch) for cap in (v.SUPPLY, v.SOURCE) if cap in caps
                for ch in self.channels(cap)]

    def all_off(self) -> None:
        """Every output off. Must not raise for an output already off."""
        for cap, ch in self.output_channels():
            if cap == v.SUPPLY:
                self.set_supply_output(ch, False)
            elif cap == v.SOURCE:
                self.set_source_output(ch, False)

    def describe(self) -> dict:
        d = {"id": self.id, "driver": self.driver,
             "capabilities": self.capabilities(),
             "channels": {c: self.channels(c) for c in self.capabilities()}}
        if self.model is not None:
            d["model"] = self.model.id
            d["limits"] = self.model.limits_json()
        return d

    def log(self, kind: str, command: str, **kw) -> dict:
        return self.audit.record(self.id, kind, command, **kw)


class LogicAnalyzer(ABC):
    """Digital capture: edges per channel."""

    @abstractmethod
    def start_logic(self, channels: list[str], *, duration_s: float,
                    sample_rate_hz: float | None = None,
                    threshold_v: float | None = None,
                    trigger: v.Trigger | None = None) -> None:
        """Arm a capture of @channels for @duration_s seconds at
        @sample_rate_hz samples/s (None: the driver's choice, at least 10x
        the fastest edge rate it can guess), logic threshold @threshold_v
        volts (None: the instrument's)."""

    @abstractmethod
    def fetch_logic(self, timeout_s: float = 60.0) -> dict[str, DigitalTrace]:
        """The capture, channel -> trace, times in seconds from the
        capture's start (or its trigger, at 0)."""


class Scope(ABC):
    """Analog capture: samples with a time base and a scale."""

    @abstractmethod
    def start_analog(self, channels: dict[str, v.ChannelSetup], *,
                     duration_s: float, sample_rate_hz: float | None = None,
                     trigger: v.Trigger | None = None) -> None:
        """Arm a capture of @channels (each with its front-end setup) for
        @duration_s seconds; @sample_rate_hz samples/s at least."""

    @abstractmethod
    def fetch_analog(self, timeout_s: float = 60.0) -> dict[str, AnalogTrace]:
        """channel -> samples in volts at the probe tip, times in seconds
        from the capture's start (or its trigger, at 0)."""


class ProtocolDecoder(ABC):
    """Decode in the instrument (its own analyzers). The bench decodes any
    logic capture itself (tools/bench/decode.py), so this is only for a
    second opinion or for buses too fast to capture raw."""

    protocols: ClassVar[tuple[str, ...]] = ()

    @abstractmethod
    def decode(self, protocol: str, lines: dict[str, str],
               settings: dict) -> list[Frame]:
        """Decode the last capture: @lines maps roles ("rx", "sck", "mosi",
        "miso", "cs", "scl", "sda") to channels; @settings as decode.py
        takes them (baud, cpol, cpha, ...)."""


class Meter(ABC):
    """Scalar measurements made by the instrument (a scope's measure
    menu, a DMM)."""

    quantities: ClassVar[tuple[str, ...]] = ()

    @abstractmethod
    def measure(self, channel: str, quantity: str, **settings) -> Measurement:
        """@quantity on @channel now (or on the last capture), in the unit
        vocabulary.QUANTITIES gives. Unsupported for a quantity it lacks."""


class PowerSupply(ABC):
    """A bench supply: per channel a voltage, a current limit, an output
    switch and readbacks. Only the bench's safety layer calls the setters
    (tools/bench/safety.py): never call them on an instrument directly."""

    @abstractmethod
    def set_voltage(self, channel: str, volts: float) -> None:
        """The output voltage setpoint, V."""

    @abstractmethod
    def set_current_limit(self, channel: str, amps: float) -> None:
        """The current limit (constant-current setpoint), A."""

    @abstractmethod
    def set_supply_output(self, channel: str, on: bool) -> None:
        """Output on or off."""

    @abstractmethod
    def supply_output(self, channel: str) -> bool:
        """Is the output on?"""

    @abstractmethod
    def measure_voltage(self, channel: str) -> Measurement:
        """The output voltage the supply senses, V."""

    @abstractmethod
    def measure_current(self, channel: str) -> Measurement:
        """The output current, A."""

    def set_protection(self, channel: str, *, ovp_v: float | None,
                       ocp: bool) -> None:
        """Arm the instrument's own over-voltage trip at @ovp_v volts and
        its over-current trip (at the current limit), if it has them: they
        act even if this process dies. Unsupported if it has neither."""
        raise Unsupported(f"{self.driver}: no protection settings")


class SignalSource(ABC):
    """A function generator (waveforms) or pattern generator (logic
    patterns) channel."""

    @abstractmethod
    def set_waveform(self, channel: str, waveform: v.Waveform) -> None:
        """Program the waveform (output state unchanged)."""

    @abstractmethod
    def set_source_output(self, channel: str, on: bool) -> None:
        """Output on or off."""

    @abstractmethod
    def source_output(self, channel: str) -> bool:
        """Is the output on?"""

    def load_pattern(self, channel: str, pattern: DigitalTrace,
                     repeat: bool = False) -> None:
        """A logic pattern to play from 0 (pattern generators)."""
        raise Unsupported(f"{self.driver}: no pattern output")


class Dmm(ABC):
    """A multimeter: one reading at a time."""

    @abstractmethod
    def read(self, quantity: str, *, range_: float | None = None,
             channel: str = "1") -> Measurement:
        """@quantity (voltage_dc, voltage_rms, current_dc, current_rms,
        resistance, frequency) with @range_ in its unit (None: auto)."""


class Programmer(ABC):
    """Programs and controls the target MCU (a debugger, the twin's
    runner). Changes the board, so the bench treats it as an output."""

    @abstractmethod
    def program(self, image: Path) -> None:
        """Write @image (ELF or HEX) to the target, leaving it halted or in
        reset."""

    @abstractmethod
    def reset(self, halt: bool = False) -> None:
        """Reset the target; with @halt it stays halted after reset."""

    @abstractmethod
    def run(self) -> None:
        """Let the target run (from reset, if it was held there)."""

    @abstractmethod
    def halt(self) -> None:
        """Stop the target's CPU."""

    def erase(self) -> None:
        raise Unsupported(f"{self.driver}: no erase")


_BASES = {v.LOGIC: LogicAnalyzer, v.SCOPE: Scope, v.DECODE: ProtocolDecoder,
          v.MEASURE: Meter, v.SUPPLY: PowerSupply, v.SOURCE: SignalSource,
          v.DMM: Dmm, v.PROGRAMMER: Programmer}
INTERFACES = dict(_BASES)

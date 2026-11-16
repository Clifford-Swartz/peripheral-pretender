# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The words the bench layer speaks: capabilities, quantities and their
units, and the small settings records the capabilities take.

Units are SI throughout and never implied: volts (V), amps (A), seconds
(s), hertz (Hz), ohms (ohm). A ratio (a duty cycle) is a fraction 0..1,
unit "1". Every quantity a measurement can name is in QUANTITIES with its
unit, so a result always says what its number means.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

# -- capabilities -------------------------------------------------------------

LOGIC = "logic"             # digital capture: edges per channel
SCOPE = "scope"             # analog capture: samples with a time base
DECODE = "decode"           # protocol decode in the instrument (UART, SPI, I2C)
MEASURE = "measure"         # scalar measurements in the instrument
SUPPLY = "supply"           # power supply: set and measure, current limit
SOURCE = "source"           # function or pattern generator
DMM = "dmm"                 # digital multimeter
PROGRAMMER = "programmer"   # program, run, halt, reset the target

CAPABILITIES = (LOGIC, SCOPE, DECODE, MEASURE, SUPPLY, SOURCE, DMM,
                PROGRAMMER)
# Capabilities that change the board: off unless the session arms them
OUTPUTS = (SUPPLY, SOURCE, PROGRAMMER)

PROTOCOLS = ("uart", "spi", "i2c")

# -- quantities -----------------------------------------------------------------

# quantity -> unit. A measurement names one of these.
QUANTITIES = {
    "voltage_dc": "V",          # mean voltage
    "voltage_rms": "V",
    "vmax": "V",
    "vmin": "V",
    "vpp": "V",                 # vmax - vmin
    "current_dc": "A",
    "current_rms": "A",
    "resistance": "ohm",
    "frequency": "Hz",          # 1 / period
    "period": "s",              # mean rising-edge to rising-edge time
    "duty": "1",                # high time / period, 0..1
    "pulse_width_high": "s",
    "pulse_width_low": "s",
    "rise_time": "s",           # 10 % to 90 % of vmin..vmax
    "fall_time": "s",           # 90 % to 10 %
    "edges": "1",               # number of edges in the capture
    "baud": "bit/s",            # the bit rate a serial line's edges show
}


def unit_of(quantity: str) -> str:
    try:
        return QUANTITIES[quantity]
    except KeyError:
        raise ValueError(f"unknown quantity {quantity!r}; known: "
                         f"{', '.join(QUANTITIES)}") from None


# -- settings records -------------------------------------------------------------

@dataclass
class Trigger:
    """Start a capture on an edge. @source is a channel (instrument level)
    or a net (bench level); @level_v the threshold for analog sources;
    @position the fraction of the capture before the trigger (0..1)."""
    source: str
    edge: str = "rising"            # rising | falling | either
    level_v: float | None = None
    position: float = 0.0

    def to_json(self) -> dict:
        return asdict(self)


@dataclass
class ChannelSetup:
    """An analog channel's front end. @range_v is the full-scale span the
    samples must cover (the driver picks the nearest volts/div that holds
    it), @offset_v the voltage at the middle of the screen, @probe the
    probe's attenuation (10 for a 10x probe): values are always reported at
    the probe tip."""
    range_v: float | None = None
    offset_v: float = 0.0
    coupling: str = "dc"            # dc | ac
    probe: float = 1.0
    bandwidth_limit_hz: float | None = None

    def to_json(self) -> dict:
        return asdict(self)


@dataclass
class Waveform:
    """What a signal source puts out. Amplitude is peak to peak (V) about
    @offset_v; @duty (0..1) for square and pulse; @frequency_hz is ignored
    for dc."""
    shape: str = "square"           # sine | square | pulse | ramp | dc
    frequency_hz: float = 1000.0
    amplitude_vpp: float = 1.0
    offset_v: float = 0.0
    duty: float = 0.5

    SHAPES = ("sine", "square", "pulse", "ramp", "dc")

    def high_v(self) -> float:
        return self.offset_v + (0 if self.shape == "dc"
                                else self.amplitude_vpp / 2)

    def low_v(self) -> float:
        return self.offset_v - (0 if self.shape == "dc"
                                else self.amplitude_vpp / 2)

    def to_json(self) -> dict:
        return {k: v for k, v in asdict(self).items()}


@dataclass
class UartSettings:
    baud: float
    data_bits: int = 8
    parity: str | None = None       # None | "even" | "odd"
    stop_bits: int = 1
    lsb_first: bool = True


@dataclass
class Change:
    """An output change a person may be asked to approve: what the safety
    layer hands the approval callback."""
    net: str
    instrument: str
    channel: str
    action: str                     # "arm", "set", "on", "program", ...
    values: dict = field(default_factory=dict)
    reason: str = ""

    def text(self) -> str:
        vals = ", ".join(f"{k}={v}" for k, v in self.values.items())
        return (f"{self.action} {self.net} ({self.instrument} "
                f"{self.channel})" + (f": {vals}" if vals else "")
                + (f" - {self.reason}" if self.reason else ""))

    def to_json(self) -> dict:
        return asdict(self)

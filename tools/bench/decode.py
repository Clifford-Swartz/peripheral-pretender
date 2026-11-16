# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Protocol decoders over edges: one decoder for the twin and the bench.

A twin-vs-bench comparison is only fair if both captures are decoded by
the same code, so the bench decodes every logic capture here rather than
trusting each instrument's own analyzer (which a driver may still offer:
capabilities.ProtocolDecoder). The decoders are those of
tools/instruments/wire.py, which work in nanoseconds; this module feeds
them DigitalTraces in seconds and returns Frames.

Lines by role: UART "rx" (the line decoded; a TX pad is an "rx" to the
analyzer); SPI "sck", "mosi", optional "miso"; I2C "scl", "sda".
Settings: UART baud (bit/s), data_bits, parity (None, "even", "odd"),
stop_bits, lsb_first; SPI cpol, cpha, bits, msb_first; I2C none.
"""

from __future__ import annotations

from tools.instruments import wire

from .results import DigitalTrace, Frame, Frames

ROLES = {"uart": ("rx",), "spi": ("sck", "mosi"), "i2c": ("scl", "sda")}
OPTIONAL = {"uart": (), "spi": ("miso",), "i2c": ()}
DEFAULTS = {"uart": {"data_bits": 8, "parity": None, "stop_bits": 1,
                     "lsb_first": True},
            "spi": {"cpol": 0, "cpha": 0, "bits": 8, "msb_first": True},
            "i2c": {}}


class DecodeError(ValueError):
    pass


def check(protocol: str, lines: dict, settings: dict) -> dict:
    """Validate @lines and fill @settings with defaults."""
    if protocol not in ROLES:
        raise DecodeError(f"protocol {protocol!r}: uart, spi or i2c")
    missing = [r for r in ROLES[protocol] if r not in lines]
    if missing:
        raise DecodeError(f"{protocol} needs lines {', '.join(missing)}")
    extra = set(lines) - set(ROLES[protocol]) - set(OPTIONAL[protocol])
    if extra:
        raise DecodeError(f"{protocol} has no line {', '.join(sorted(extra))}")
    out = {**DEFAULTS[protocol], **settings}
    if protocol == "uart" and not out.get("baud"):
        raise DecodeError("uart needs a baud (bit/s)")
    return out


def uart(trace: DigitalTrace, baud: float, *, data_bits: int = 8,
         parity: str | None = None, stop_bits: int = 1,
         lsb_first: bool = True) -> list[Frame]:
    """A UART line as a receiver at @baud samples it (mid-bit)."""
    chars = wire.uart_decode(trace.edges_ns(), trace.initial, baud,
                             data_bits=data_bits, parity=parity,
                             stop_bits=stop_bits, lsb_first=lsb_first,
                             t_end=trace.t_end_s * 1e9)
    nbits = 1 + data_bits + (parity is not None) + stop_bits
    frames = []
    for c in chars:
        flags = ([] if c.framing_ok else ["framing"]) + \
            ([] if c.parity_ok else ["parity"])
        frames.append(Frame(c.t / 1e9, c.value, "data",
                            c.t / 1e9 + nbits / baud, flags))
    return frames


def spi(sck: DigitalTrace, mosi: DigitalTrace, miso: DigitalTrace | None = None,
        *, cpol: int = 0, cpha: int = 0, bits: int = 8,
        msb_first: bool = True) -> list[Frame]:
    out = wire.spi_decode(sck.edges_ns(), sck.initial, mosi.edges_ns(),
                          mosi.initial, cpol=cpol, cpha=cpha, bits=bits,
                          msb_first=msb_first)
    back = []
    if miso is not None:
        back = wire.spi_decode(sck.edges_ns(), sck.initial, miso.edges_ns(),
                               miso.initial, cpol=cpol, cpha=cpha, bits=bits,
                               msb_first=msb_first)
    frames = []
    for i, (t, value) in enumerate(out):
        frames.append(Frame(t / 1e9, value, "data",
                            miso=back[i][1] if i < len(back) else None))
    return frames


def i2c(scl: DigitalTrace, sda: DigitalTrace) -> list[Frame]:
    frames = []
    for ev in wire.i2c_decode(scl.edges_ns(), scl.initial, sda.edges_ns(),
                              sda.initial):
        if ev[0] in ("S", "P"):
            frames.append(Frame(ev[1] / 1e9, None,
                                "start" if ev[0] == "S" else "stop"))
        else:
            value, ack, t = ev
            frames.append(Frame(t / 1e9, value, "data",
                                flags=[] if ack else ["nack"]))
    return frames


def decode(protocol: str, traces: dict[str, DigitalTrace],
           settings: dict | None = None) -> list[Frame]:
    """@traces by role (as check() wants them)."""
    s = check(protocol, traces, dict(settings or {}))
    if protocol == "uart":
        return uart(traces["rx"], s["baud"], data_bits=s["data_bits"],
                    parity=s["parity"], stop_bits=s["stop_bits"],
                    lsb_first=s["lsb_first"])
    if protocol == "spi":
        return spi(traces["sck"], traces["mosi"], traces.get("miso"),
                   cpol=s["cpol"], cpha=s["cpha"], bits=s["bits"],
                   msb_first=s["msb_first"])
    return i2c(traces["scl"], traces["sda"])


def decode_capture(protocol: str, capture, lines: dict[str, str],
                   settings: dict | None = None) -> Frames:
    """Decode a LogicCapture: @lines maps roles to the capture's nets."""
    s = check(protocol, lines, dict(settings or {}))
    missing = [n for n in lines.values() if n not in capture.traces]
    if missing:
        raise DecodeError(f"the capture has no {', '.join(missing)} "
                          f"(it has {', '.join(capture.traces)})")
    frames = decode(protocol, {r: capture.traces[n] for r, n in lines.items()},
                    s)
    return Frames(protocol, dict(lines), s, frames, capture.source)

# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Saleae Logic analyzers through Logic 2's automation API (gRPC).

Needs Logic 2 running with its automation server (Logic.exe --automation,
port 10430; with ELECTRON_RUN_AS_NODE unset: docs/research/
twin-vs-instruments.md) and `pip install logic2-automation`. The driver
connects to that instance and never starts or stops it.

A capture runs as a timed capture (or a digital-trigger capture with a
trigger), and its edges come back through Saleae's documented binary
export (Export Raw Data > Binary), read by
tools/instruments/saleae_export.py: exact transition times, no sampling
of our own. Sample rates must be a (digital, analog) pair the device
allows; the driver asks for the one wanted and, refused, picks the
nearest allowed pair from Logic's error (saleae_export.nearest_sample_rates).

Decoding: the bench decodes the edges itself (tools/bench/decode.py);
decode() adds Logic's own analyzers (Async Serial, SPI, I2C) on the last
capture as a second opinion, read back from its data-table export.

Options: device (a device id; the simulated ones are F4241 Logic Pro 16,
F4243 Logic 8, F4244 Logic Pro 8), port (10430), threshold_v.
"""

from __future__ import annotations

import csv
import shutil
import tempfile
from pathlib import Path

from tools.instruments import saleae_export

from .. import vocabulary as v
from ..capabilities import (Instrument, InstrumentError, LogicAnalyzer,
                            ProtocolDecoder)
from ..results import DigitalTrace, Frame

CHANNELS = {"LOGIC": 8, "LOGIC_4": 4, "LOGIC_8": 8, "LOGIC_16": 16,
            "LOGIC_PRO_8": 8, "LOGIC_PRO_16": 16}
DEFAULT_RATE = 50_000_000


def _automation():
    try:
        from saleae import automation
    except ImportError:
        raise InstrumentError("logic2-automation is not installed: pip "
                              "install logic2-automation") from None
    return automation


def discover(port: int = 10430) -> list[dict]:
    """The devices Logic 2 sees, simulated ones included (marked)."""
    a = _automation()
    try:
        mgr = a.Manager.connect(port=port, connect_timeout_seconds=3.0)
    except Exception as e:
        raise InstrumentError(f"Logic 2 is not reachable on port {port}: {e}") \
            from None
    try:
        info = mgr.get_app_info()
        return [{"kind": "saleae", "device": d.device_id,
                 "type": d.device_type.name, "simulation": d.is_simulation,
                 "logic": info.app_version, "driver": "saleae"}
                for d in mgr.get_devices(include_simulation_devices=True)]
    finally:
        mgr.close()


class SaleaeLogic(Instrument, LogicAnalyzer, ProtocolDecoder):
    driver = "saleae"
    description = "Saleae Logic 8 / Pro 8 / Pro 16 via Logic 2 automation"
    protocols = ("uart", "spi", "i2c")

    def __init__(self, id, **kw):
        super().__init__(id, **kw)
        self.port = int(self.options.get("port", 10430))
        self.device = self.options.get("device")
        self.mgr = None
        self.capture = None
        self.type = None
        self._req: dict | None = None
        self._tmp = Path(tempfile.mkdtemp(prefix="pp-bench-saleae-"))

    def open(self):
        a = _automation()
        try:
            self.mgr = a.Manager.connect(port=self.port,
                                         connect_timeout_seconds=5.0)
        except Exception as e:
            raise InstrumentError(f"{self.id}: Logic 2 is not reachable on "
                                  f"port {self.port}: {e}") from None
        self.log("api", f"connect port {self.port}")
        devices = self.mgr.get_devices(include_simulation_devices=True)
        dev = next((d for d in devices if d.device_id == self.device), None) \
            if self.device else next((d for d in devices
                                      if not d.is_simulation), None)
        if dev is None:
            self.close()
            raise InstrumentError(
                f"{self.id}: no device {self.device or '(real)'}; Logic sees "
                f"{', '.join(d.device_id for d in devices) or 'none'}")
        self.device, self.type = dev.device_id, dev.device_type.name
        self.simulation = dev.is_simulation
        self.is_open = True

    def close(self):
        if self.capture is not None:
            try:
                self.capture.close()
            except Exception:
                pass
            self.capture = None
        if self.mgr is not None:
            self.mgr.close()
            self.log("api", "disconnect")
        self.mgr = None
        self.is_open = False
        shutil.rmtree(self._tmp, ignore_errors=True)

    def identify(self):
        return {"manufacturer": "Saleae", "model": self.type or "",
                "serial": self.device or "",
                "firmware": "simulated" if getattr(self, "simulation", False)
                else ""}

    def channels(self, capability):
        if capability in (v.LOGIC, v.DECODE):
            return [str(i) for i in range(CHANNELS.get(self.type or "", 16))]
        return []

    # -- capture ------------------------------------------------------------------

    def _start(self, a, chans, rate, threshold, mode):
        config = a.LogicDeviceConfiguration(
            enabled_digital_channels=chans, digital_sample_rate=int(rate),
            digital_threshold_volts=threshold)
        return self.mgr.start_capture(
            device_id=self.device, device_configuration=config,
            capture_configuration=a.CaptureConfiguration(capture_mode=mode))

    def start_logic(self, channels, *, duration_s, sample_rate_hz=None,
                    threshold_v=None, trigger=None):
        a = _automation()
        if self.mgr is None:
            raise InstrumentError(f"{self.id} is not open")
        if self.capture is not None:
            self.capture.close()
            self.capture = None
        chans = [int(c) for c in channels]
        if trigger is not None:
            kind = {"rising": a.DigitalTriggerType.RISING,
                    "falling": a.DigitalTriggerType.FALLING}.get(trigger.edge)
            if kind is None:
                raise InstrumentError("Saleae triggers on rising or falling")
            mode = a.DigitalTriggerCaptureMode(
                trigger_type=kind, trigger_channel_index=int(trigger.source),
                after_trigger_seconds=duration_s * (1 - trigger.position))
        else:
            mode = a.TimedCaptureMode(duration_seconds=duration_s)
        rate = sample_rate_hz or DEFAULT_RATE
        threshold = threshold_v or self.options.get("threshold_v")
        what = (f"start_capture {self.device} channels {chans} "
                f"{duration_s:g} s at {rate:g} S/s")
        try:
            self.capture = self._start(a, chans, rate, threshold, mode)
        except a.InvalidRequestError as e:
            # Not an allowed pair: take the nearest the error lists
            d, _ = saleae_export.nearest_sample_rates(rate, 0, str(e))
            self.log("api", what, error=str(e)[:200])
            rate = d
            what = what.rsplit(" at ", 1)[0] + f" at {rate:g} S/s"
            try:
                self.capture = self._start(a, chans, rate, threshold, mode)
            except Exception as e2:
                self.log("api", what, error=str(e2))
                raise InstrumentError(f"{self.id}: {e2}") from None
        except Exception as e:
            self.log("api", what, error=str(e))
            raise InstrumentError(f"{self.id}: {e}") from None
        self.log("api", what)
        self._req = {"channels": list(channels), "rate": rate,
                     "trigger": trigger, "duration": duration_s}

    def fetch_logic(self, timeout_s=60.0):
        if self.capture is None or self._req is None:
            raise InstrumentError(f"{self.id}: no capture armed")
        req = self._req
        try:
            self.capture.wait()
            self.log("api", "wait")
            out_dir = self._tmp / "export"
            shutil.rmtree(out_dir, ignore_errors=True)
            out_dir.mkdir(parents=True)
            chans = [int(c) for c in req["channels"]]
            self.capture.export_raw_data_binary(str(out_dir),
                                                digital_channels=chans)
            self.log("api", f"export_raw_data_binary digital {chans}")
        except Exception as e:
            self.log("api", "fetch", error=str(e))
            raise InstrumentError(f"{self.id}: {e}") from None
        out = {}
        for ch in req["channels"]:
            path = out_dir / f"digital_{ch}.bin"
            if not path.exists():
                raise InstrumentError(f"{self.id}: Logic exported no "
                                      f"{path.name}")
            exp = saleae_export.read_digital(path)
            # Logic's times are from its trigger, or absolute in a timed
            # capture: put the capture's start at 0
            t0 = 0.0 if req["trigger"] is not None else exp.begin_time
            rate = exp.sample_rate or req["rate"]
            out[ch] = DigitalTrace(
                exp.initial_state, [(t - t0, lv) for t, lv in exp.edges()],
                exp.begin_time - t0, exp.end_time - t0,
                resolution_s=1.0 / rate if rate else None,
                gaps=[(a - t0, b - t0) for a, b in exp.gaps()])
        return out

    # -- Logic's analyzers ------------------------------------------------------------

    def decode(self, protocol, lines, settings):
        if self.capture is None:
            raise InstrumentError(f"{self.id}: no capture to decode")
        if protocol == "uart":
            name, s = "Async Serial", {"Input Channel": int(lines["rx"]),
                                       "Bit Rate (Bits/s)": int(settings["baud"])}
        elif protocol == "spi":
            name, s = "SPI", {"Clock": int(lines["sck"]),
                              "MOSI": int(lines["mosi"])}
            if "miso" in lines:
                s["MISO"] = int(lines["miso"])
        elif protocol == "i2c":
            name, s = "I2C", {"SCL": int(lines["scl"]), "SDA": int(lines["sda"])}
        else:
            raise InstrumentError(f"{self.id}: no {protocol} analyzer")
        table = self._tmp / f"{protocol}.csv"
        try:
            an = self.capture.add_analyzer(name, label=protocol, settings=s)
            self.capture.export_data_table(filepath=str(table), analyzers=[an])
            self.log("api", f"add_analyzer {name} {s}; export_data_table")
        except Exception as e:
            self.log("api", f"add_analyzer {name}", error=str(e))
            raise InstrumentError(f"{self.id}: {e}") from None
        return parse_data_table(table)


ESCAPES = {r"\0": 0, r"\t": 9, r"\n": 10, r"\r": 13, "\\\\": 92}


def _value(x: str) -> int | None:
    r"""A data cell: a number ("0x41", "65") or, in Logic's default ASCII
    radix, the character itself or its escape ("\0", "\r")."""
    if not x:
        return None
    if x in ESCAPES:
        return ESCAPES[x]
    if len(x) == 1:
        return ord(x)
    try:
        return int(x, 0)
    except ValueError:
        return None


def parse_data_table(path: Path) -> list[Frame]:
    """Logic 2's data-table CSV: name, type, start_time, duration, then
    each analyzer's columns (data, mosi, miso, address, ack, error...)."""
    frames = []
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            t = float(row.get("start_time") or 0)
            dur = float(row.get("duration") or 0)
            typ = (row.get("type") or "data").lower()
            err = (row.get("error") or "").strip()
            flags = [err.lower()] if err else []

            def num(key):
                return _value(row.get(key) or "")

            if typ in ("start", "stop"):
                frames.append(Frame(t, None, typ, t + dur))
                continue
            value = num("data")
            if value is None:
                value = num("mosi")
            if row.get("ack", "").strip().lower() in ("false", "nak", "nack"):
                flags.append("nack")
            frames.append(Frame(t, value, "data", t + dur, flags, num("miso")))
    return frames

# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Any logic analyzer libsigrok drives, through sigrok-cli.

sigrok-cli ($SIGROK_CLI, ~/tools/sigrok-cli, PATH; tools/instruments/
wire.py finds it) captures to a VCD, which this driver reads back as
edges. Its `demo` driver needs no hardware: eight logic channels D0-D7
with test patterns, which the tests use.

Options: sigrok_driver ("demo", "fx2lafw", "saleae-logic16", ...; with
":conn=..." if it needs one), sample_rate_hz (default 1 MHz).

decode() runs sigrok's own UART decoder over the last capture's VCD (a
second opinion; the bench decodes every capture itself).
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from tools.instruments import wire

from .. import vocabulary as v
from ..capabilities import (Instrument, InstrumentError, LogicAnalyzer,
                            ProtocolDecoder, Unsupported)
from ..results import DigitalTrace, Frame
from .sim import read_vcd

SCAN_S = 60


def _cli() -> Path:
    cli = wire.sigrok_cli()
    if cli is None:
        raise InstrumentError("sigrok-cli not found (set SIGROK_CLI)")
    return cli


def discover(drivers: list[str] | None = None) -> list[dict]:
    """sigrok-cli --scan (each of @drivers, or every driver that needs no
    connection string)."""
    cli = _cli()
    runs = [["-d", d, "--scan"] for d in drivers] if drivers else [["--scan"]]
    out = []
    for args in runs:
        res = subprocess.run([str(cli), *args], capture_output=True,
                             text=True, timeout=SCAN_S)
        for line in res.stdout.splitlines():
            m = re.match(r"^(\S+) - (.*)$", line.strip())
            if m:
                out.append({"kind": "sigrok", "sigrok_driver": m.group(1),
                            "description": m.group(2), "driver": "sigrok"})
    return out


class SigrokInstrument(Instrument, LogicAnalyzer, ProtocolDecoder):
    driver = "sigrok"
    description = "Logic analyzers libsigrok supports (sigrok-cli), demo included"
    protocols = ("uart",)

    def __init__(self, id, **kw):
        super().__init__(id, **kw)
        self.sdriver = self.options.get("sigrok_driver", "demo")
        self.rate = float(self.options.get("sample_rate_hz", 1e6))
        self.proc: subprocess.Popen | None = None
        self._req: dict | None = None
        self._tmp = Path(tempfile.mkdtemp(prefix="pp-bench-sigrok-"))
        self.vcd: Path | None = None

    def open(self):
        self.cli = _cli()
        self.is_open = True

    def close(self):
        if self.proc is not None and self.proc.poll() is None:
            self.proc.kill()
            self.proc.communicate()
        self.proc = None
        shutil.rmtree(self._tmp, ignore_errors=True)
        self.is_open = False

    def identify(self):
        return {"manufacturer": "sigrok", "model": self.sdriver, "serial": "",
                "firmware": ""}

    def channels(self, capability):
        if capability in (v.LOGIC, v.DECODE):
            n = int(self.options.get("channel_count", 8))
            return [f"D{i}" for i in range(n)]
        return []

    def start_logic(self, channels, *, duration_s, sample_rate_hz=None,
                    threshold_v=None, trigger=None):
        if threshold_v is not None:
            raise Unsupported(f"{self.id}: set the threshold in the "
                              "sigrok_driver options")
        rate = sample_rate_hz or self.rate
        samples = max(2, int(round(duration_s * rate)))
        self.vcd = self._tmp / "capture.vcd"
        self.vcd.unlink(missing_ok=True)
        cmd = [str(self.cli), "-d", self.sdriver, "--channels",
               ",".join(channels), "--config", f"samplerate={int(rate)}",
               "--samples", str(samples), "-O", "vcd", "-o", str(self.vcd)]
        if trigger is not None:
            code = {"rising": "r", "falling": "f", "either": "e"}[trigger.edge]
            cmd += ["--triggers", f"{trigger.source}={code}", "--wait-trigger"]
        self.log("exec", " ".join(cmd[1:]))
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True)
        self._req = {"channels": list(channels), "rate": rate,
                     "duration": samples / rate}

    def fetch_logic(self, timeout_s=60.0):
        if self.proc is None or self._req is None:
            raise InstrumentError(f"{self.id}: no capture armed")
        try:
            _, err = self.proc.communicate(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.communicate()
            raise InstrumentError(f"{self.id}: sigrok-cli took over "
                                  f"{timeout_s} s") from None
        rc, self.proc = self.proc.returncode, None
        if rc != 0 or not self.vcd.exists():
            self.log("exec", "result", error=(err or "")[-300:])
            raise InstrumentError(f"{self.id}: sigrok-cli failed: "
                                  f"{(err or '').strip()[-300:]}")
        req = self._req
        out = {}
        for ch in req["channels"]:
            initial, edges = read_vcd(self.vcd, ch)
            out[ch] = DigitalTrace(initial, edges, 0.0, req["duration"],
                                   resolution_s=1.0 / req["rate"])
        return out

    def decode(self, protocol, lines, settings):
        if protocol != "uart":
            raise Unsupported(f"{self.id}: sigrok decode here is uart only")
        if self.vcd is None or not self.vcd.exists():
            raise InstrumentError(f"{self.id}: no capture to decode")
        cmd = [str(self.cli), "-I", "vcd", "-i", str(self.vcd), "-P",
               f"uart:rx={lines['rx']}:baudrate={int(settings['baud'])}",
               "-A", "uart=rx-data", "--protocol-decoder-samplenum"]
        self.log("exec", " ".join(cmd[1:]))
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        rate = self._req["rate"] if self._req else self.rate
        frames = []
        for line in res.stdout.splitlines():
            m = re.match(r"^(\d+)-(\d+)\s+uart\S*:\s*([0-9A-Fa-f]+)", line)
            if m:
                frames.append(Frame(int(m.group(1)) / rate, int(m.group(3), 16),
                                    "data", int(m.group(2)) / rate))
        return frames

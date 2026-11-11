# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The generic SCPI driver: any instrument whose model file has a command
table (tools/bench/models/*.yaml, "scpi:").

Supplies, meters, multimeters and function generators need no Python: the
table's templates are Python format strings filled with the call's
arguments ({volts}, {amps}, {n} the channel's number, {channel} its name).
A capability whose commands the table lacks raises Unsupported. A quirky
instrument subclasses ScpiInstrument (see rigol_ds1000z.py, the example).

Transport is PyVISA (pip install pyvisa, plus pyvisa-py for a pure-Python
backend or pyvisa-sim for simulated instruments). The bench file names
the resource ("USB0::0x2A8D::0x1602::MY0001::0::INSTR",
"TCPIP0::192.168.1.20::INSTR") and optionally the VISA backend ("@py",
"path/devices.yaml@sim"). Every line sent and received goes to the audit
log. With check_errors in the table, the error queue is read after every
write and a non-empty one raises InstrumentError: an instrument that
refused a setting (out of range) is never taken to have applied it.
"""

from __future__ import annotations

import re

from .. import vocabulary as v
from ..capabilities import (Dmm, Instrument, InstrumentError, Meter,
                            NotMeasurable, PowerSupply, SignalSource,
                            Unsupported)
from ..results import Measurement


class Transport:
    """Lines to and from one instrument. Subclass for something that is
    not VISA (a raw socket, a serial port)."""

    def write(self, line: str) -> None:
        raise NotImplementedError

    def query(self, line: str) -> str:
        raise NotImplementedError

    def query_raw(self, line: str) -> bytes:
        """A query whose reply is binary (an IEEE 488.2 block)."""
        raise NotImplementedError

    def close(self) -> None:
        pass


class VisaTransport(Transport):
    def __init__(self, resource: str, backend: str = "", *,
                 write_termination: str = "\n", read_termination: str = "\n",
                 timeout_ms: int = 5000, encoding: str = "ascii"):
        try:
            import pyvisa
        except ImportError:
            raise InstrumentError("PyVISA is not installed: pip install "
                                  "pyvisa pyvisa-py (requirements-bench.txt)"
                                  ) from None
        try:
            self.rm = pyvisa.ResourceManager(backend) if backend else \
                pyvisa.ResourceManager()
            self.inst = self.rm.open_resource(resource)
        except Exception as e:      # PyVISA raises many kinds
            raise InstrumentError(f"cannot open {resource}: {e}") from None
        self.inst.write_termination = write_termination
        self.inst.read_termination = read_termination
        self.inst.timeout = timeout_ms
        try:
            self.inst.encoding = encoding
        except AttributeError:
            pass

    def write(self, line: str) -> None:
        self.inst.write(line)

    def query(self, line: str) -> str:
        return self.inst.query(line).strip()

    def query_raw(self, line: str) -> bytes:
        self.inst.write(line)
        return self.inst.read_raw()

    def close(self) -> None:
        try:
            self.inst.close()
        finally:
            try:
                self.rm.close()
            except Exception:
                pass


def parse_block(raw: bytes) -> bytes:
    """The data of an IEEE 488.2 definite-length block: #<n><len><data>."""
    i = raw.find(b"#")
    if i < 0 or i + 2 > len(raw):
        raise InstrumentError(f"no block header in {raw[:20]!r}")
    n = int(raw[i + 1:i + 2])
    if n == 0:
        raise InstrumentError("indefinite-length blocks are not supported")
    length = int(raw[i + 2:i + 2 + n])
    start = i + 2 + n
    data = raw[start:start + length]
    if len(data) != length:
        raise InstrumentError(f"block says {length} bytes, has {len(data)}")
    return data


def channel_number(channel: str) -> int:
    m = re.search(r"(\d+)$", channel)
    if not m:
        raise InstrumentError(f"channel {channel!r} has no number")
    return int(m.group(1))


class ScpiInstrument(Instrument, PowerSupply, Meter, Dmm, SignalSource):
    """Driven by its model file's command table."""

    driver = "scpi"
    description = "Any SCPI instrument with a model file (PyVISA)"

    def __init__(self, id: str, *, model=None, options=None, audit=None,
                 transport: Transport | None = None):
        if model is None:
            raise InstrumentError(f"{id}: the scpi driver needs a model file")
        super().__init__(id, model=model, options=options, audit=audit)
        self.scpi = model.scpi
        self.transport = transport
        self._idn: dict | None = None

    # -- the line protocol, audited -------------------------------------------

    def open(self) -> None:
        if self.transport is None:
            resource = self.options.get("resource")
            if not resource:
                raise InstrumentError(f"{self.id}: no VISA resource in the "
                                      "bench file")
            self.transport = VisaTransport(
                resource, self.options.get("visa_backend", ""),
                write_termination=self.scpi.get("write_termination", "\n"),
                read_termination=self.scpi.get("read_termination", "\n"),
                timeout_ms=int(self.scpi.get("timeout_ms", 5000)),
                encoding=self.scpi.get("encoding", "ascii"))
            self.log("api", f"open {resource}")
        self.is_open = True
        idn = self.identify()
        if self.model.idn and not self.model.matches(idn):
            raise InstrumentError(
                f"{self.id}: {idn['manufacturer']} {idn['model']} is not a "
                f"{self.model.name} ({self.model.id})")
        self.model = self.model.for_variant(idn["model"])
        for line in self.scpi.get("init", []):
            self.write(line, check=False)
        self.check_required(idn["model"])

    def check_required(self, model_number: str) -> None:
        """The table's "require" list: settings of the instrument that must
        hold before the bench may use it (a supply whose outputs are coupled
        turns several on at once). Each entry is {query, match (a regular
        expression on the reply), why, models (optional regular expression
        on the model number)}. A setting that does not hold closes the
        instrument and raises: nothing is changed to make it hold."""
        for req in self.scpi.get("require") or []:
            models = req.get("models")
            if models and not re.fullmatch(models, model_number.strip(),
                                           re.I):
                continue
            reply = self.query(req["query"])
            if not re.search(req["match"], reply.strip(), re.I):
                self.close()
                raise InstrumentError(
                    f"{self.id}: {req['query']} -> {reply!r}: "
                    f"{req.get('why', 'not a setting the bench can use')}")

    def close(self) -> None:
        if self.transport is not None:
            self.transport.close()
            self.log("api", "close")
        self.transport = None
        self.is_open = False

    def _need(self) -> Transport:
        if self.transport is None:
            raise InstrumentError(f"{self.id} is not open")
        return self.transport

    def write(self, line: str, *, check: bool | None = None) -> None:
        try:
            self._need().write(line)
        except InstrumentError:
            raise
        except Exception as e:
            self.log("write", line, error=str(e))
            raise InstrumentError(f"{self.id}: {line!r}: {e}") from None
        self.log("write", line)
        if check if check is not None else self.scpi.get("check_errors"):
            self.check_errors(after=line)

    def query(self, line: str) -> str:
        try:
            reply = self._need().query(line)
        except InstrumentError:
            raise
        except Exception as e:
            self.log("query", line, error=str(e))
            raise InstrumentError(f"{self.id}: {line!r}: {e}"
                                  + self._queued(line)) from None
        self.log("query", line, response=reply)
        return reply

    def _queued(self, line: str) -> str:
        """After a query failed (no reply: the instrument refused it), the
        error queue's entries, which say why."""
        q = self.scpi.get("error_query")
        if not q or line == q:
            return ""
        try:
            errs = self.errors()
        except InstrumentError:
            return ""
        return f" (error queue: {'; '.join(errs)})" if errs else ""

    def query_raw(self, line: str) -> bytes:
        try:
            raw = self._need().query_raw(line)
        except Exception as e:
            self.log("query", line, error=str(e))
            raise InstrumentError(f"{self.id}: {line!r}: {e}") from None
        self.log("query", line, response=f"<{len(raw)} bytes>")
        return raw

    def errors(self) -> list[str]:
        """Drain the error queue (at most 20 entries)."""
        q = self.scpi.get("error_query")
        if not q:
            return []
        ok = re.compile(self.scpi.get("no_error", r"^\+?0,"))
        out = []
        for _ in range(20):
            reply = self.query(q)
            if ok.search(reply):
                break
            out.append(reply)
        return out

    def check_errors(self, after: str = "") -> None:
        errs = self.errors()
        if errs:
            raise InstrumentError(f"{self.id} refused {after!r}: "
                                  + "; ".join(errs))

    def cmd(self, key: str, **values) -> str:
        """The table's command @key filled with @values."""
        template = self.model.command(key)
        if template is None:
            raise Unsupported(f"{self.id}: the model file has no {key!r} "
                              "command")
        return template.format(**values)

    def identify(self) -> dict:
        from ..model import parse_idn
        if self._idn is None:
            self._idn = parse_idn(self.query("*IDN?"))
        return dict(self._idn)

    def _number(self, reply: str) -> float:
        try:
            return float(reply.split(",")[0])
        except ValueError:
            raise InstrumentError(f"{self.id}: not a number: {reply!r}") \
                from None

    def _fill(self, channel: str, **values) -> dict:
        try:
            n = channel_number(channel)
        except InstrumentError:
            n = channel
        return {"channel": channel, "n": n, **values}

    # -- power supply ---------------------------------------------------------

    def set_voltage(self, channel, volts):
        self.write(self.cmd("set_voltage", **self._fill(channel, volts=volts)))

    def set_current_limit(self, channel, amps):
        self.write(self.cmd("set_current_limit",
                            **self._fill(channel, amps=amps)))

    def set_supply_output(self, channel, on):
        self.write(self.cmd("output_on" if on else "output_off",
                            **self._fill(channel)))

    def supply_output(self, channel):
        return self._number(self.query(self.cmd("output_query",
                                                **self._fill(channel)))) != 0

    def measure_voltage(self, channel):
        value = self._number(self.query(self.cmd("measure_voltage",
                                                 **self._fill(channel))))
        return Measurement("voltage_dc", value, "V", source=self.id,
                           method="instrument", uncertainty=self.model.limit(
                               v.SUPPLY, channel, "readback_uncertainty_v"))

    def measure_current(self, channel):
        value = self._number(self.query(self.cmd("measure_current",
                                                 **self._fill(channel))))
        return Measurement("current_dc", value, "A", source=self.id,
                           method="instrument", uncertainty=self.model.limit(
                               v.SUPPLY, channel, "readback_uncertainty_a"))

    def set_protection(self, channel, *, ovp_v, ocp):
        did = False
        if ovp_v is not None and self.model.command("set_ovp"):
            self.write(self.cmd("set_ovp", **self._fill(channel, volts=ovp_v)))
            if self.model.command("ovp_on"):
                self.write(self.cmd("ovp_on", **self._fill(channel)))
            did = True
        key = "ocp_on" if ocp else "ocp_off"
        if self.model.command(key):
            self.write(self.cmd(key, **self._fill(channel)))
            did = True
        if not did:
            raise Unsupported(f"{self.id}: no protection commands")

    # -- meter (a measure table) ----------------------------------------------------

    @property
    def quantities(self):
        return tuple((self.scpi.get("measure") or {}).keys())

    def measure(self, channel, quantity, **settings):
        table = self.scpi.get("measure") or {}
        if quantity not in table:
            raise Unsupported(f"{self.id}: cannot measure {quantity}")
        value = self._number(self.query(table[quantity].format(
            **self._fill(channel))))
        invalid = self.scpi.get("invalid_value")
        if invalid is not None and abs(value) >= float(invalid) * 0.99:
            raise NotMeasurable(f"{self.id}: {quantity} on {channel} could "
                                f"not be measured (instrument says {value:g})")
        return Measurement(quantity, value, v.unit_of(quantity),
                           source=self.id, method="instrument")

    # -- multimeter (a read table) ---------------------------------------------------

    def read(self, quantity, *, range_=None, channel="1"):
        table = self.scpi.get("read") or {}
        if quantity not in table:
            raise Unsupported(f"{self.id}: cannot read {quantity}")
        rng = "AUTO" if range_ is None else f"{range_:g}"
        value = self._number(self.query(table[quantity].format(
            **self._fill(channel, range=rng))))
        invalid = self.scpi.get("invalid_value")
        if invalid is not None and abs(value) >= float(invalid) * 0.99:
            raise NotMeasurable(f"{self.id}: {quantity} on {channel} is out "
                                f"of range (instrument says {value:g})")
        return Measurement(quantity, value, v.unit_of(quantity),
                           source=self.id, method="instrument")

    # -- signal source -----------------------------------------------------------------

    def set_waveform(self, channel, waveform):
        # A shape's own template (set_waveform_square...) when the
        # instrument programs shapes differently; else the shared one with
        # {shape} from the shapes map.
        shapes = self.scpi.get("shapes") or {}
        key = f"set_waveform_{waveform.shape}"
        if self.model.command(key) is None:
            key = "set_waveform"
            if waveform.shape not in shapes:
                raise Unsupported(f"{self.id}: no {waveform.shape} waveform")
        self.write(self.cmd(key, **self._fill(
            channel, shape=shapes.get(waveform.shape, waveform.shape),
            frequency_hz=waveform.frequency_hz,
            amplitude_vpp=waveform.amplitude_vpp,
            offset_v=waveform.offset_v, duty_pct=waveform.duty * 100,
            high_v=waveform.high_v(), low_v=waveform.low_v())))

    def set_source_output(self, channel, on):
        self.write(self.cmd("source_on" if on else "source_off",
                            **self._fill(channel)))

    def source_output(self, channel):
        return self._number(self.query(self.cmd("source_query",
                                                **self._fill(channel)))) != 0


def discover_visa(backend: str = "", query: str = "?*::INSTR",
                  timeout_ms: int = 2000) -> list[dict]:
    """Every VISA resource: its *IDN? reply and the model file (so the
    driver) that matches it. A resource that does not answer is listed
    with its error."""
    try:
        import pyvisa
    except ImportError:
        raise InstrumentError("PyVISA is not installed") from None
    from ..model import match_idn, parse_idn
    rm = pyvisa.ResourceManager(backend) if backend else pyvisa.ResourceManager()
    out = []
    try:
        for res in rm.list_resources(query):
            item = {"kind": "visa", "resource": res}
            try:
                inst = rm.open_resource(res)
                inst.timeout = timeout_ms
                inst.read_termination = inst.write_termination = "\n"
                item["idn"] = parse_idn(inst.query("*IDN?"))
                inst.close()
                m = match_idn(item["idn"])
                item["model"] = m.id if m else None
                item["driver"] = m.driver if m else None
            except Exception as e:
                item["error"] = str(e)
            out.append(item)
    finally:
        rm.close()
    return out

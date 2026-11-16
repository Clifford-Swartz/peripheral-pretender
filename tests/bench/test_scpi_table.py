# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""What a SCPI model file's table can say beyond one command per key:
lists of lines, a shape's own command, ON/OFF replies, read and measure
entries with setup and ranges, read-back verification, serial settings.
The instrument here is a fake transport: it records lines and answers
from a table."""

import pytest

from tools.bench import InstrumentError
from tools.bench import model as models
from tools.bench import vocabulary as v
from tools.bench.capabilities import NotMeasurable, Unsupported
from tools.bench.drivers.scpi import ScpiInstrument, Transport


class Fake(Transport):
    def __init__(self, answers):
        self.answers = dict(answers)
        self.sent = []

    def write(self, line):
        self.sent.append(line)

    def query(self, line):
        self.sent.append(line)
        a = self.answers[line]
        return a() if callable(a) else a


def instrument(scpi, answers, caps=("supply", "source", "dmm", "measure")):
    m = models.parse({
        "schema": "pp-instrument/1", "id": "t", "driver": "scpi",
        "manual": [{"title": "test"}], "capabilities": list(caps),
        "idn": {"manufacturer": "ACME", "model": "T1"},
        "channels": [{"id": "CH1", "capability": c} for c in caps],
        "scpi": scpi})
    answers = {"*IDN?": "ACME,T1,1,1", **answers}
    t = Fake(answers)
    inst = ScpiInstrument("t", model=m, transport=t)
    inst.open()
    t.sent.clear()
    return inst, t


def test_lines_and_a_shape_of_its_own():
    inst, t = instrument({"commands": {
        "set_waveform": "APPL:{shape} {frequency_hz:g},{amplitude_vpp:g}",
        "set_waveform_square": [":OUTP{n}:LOAD INF",
                                ":APPL:SQU {frequency_hz:g},{amplitude_vpp:g},"
                                "{offset_v:g}", ":SQU:DCYC {duty_pct:g}"],
        "set_waveform_dc": ":APPL:DC 1,1,{offset_v:g} ({high_v:g})"},
        "shapes": {"sine": "SIN"}}, {})
    inst.set_waveform("CH1", v.Waveform("square", 1e3, 3.3, 1.65, 0.25))
    inst.set_waveform("CH1", v.Waveform("sine", 50, 1))
    inst.set_waveform("CH1", v.Waveform("dc", offset_v=1.2))
    assert t.sent == [":OUTP1:LOAD INF", ":APPL:SQU 1000,3.3,1.65",
                      ":SQU:DCYC 25", "APPL:SIN 50,1", ":APPL:DC 1,1,1.2 (1.2)"]
    with pytest.raises(Unsupported, match="ramp"):
        inst.set_waveform("CH1", v.Waveform("ramp"))


def test_on_off_replies():
    inst, _ = instrument({"commands": {"output_query": "OUTP? CH{n}",
                                       "source_query": "C{n}:OUTP?"},
                          "on_reply": r"OUTP (ON|OFF)"},
                         {"OUTP? CH1": "C1:OUTP ON,LOAD,HZ",
                          "C1:OUTP?": "C1:OUTP OFF,LOAD,50"})
    assert inst.supply_output("CH1") is True
    assert inst.source_output("CH1") is False
    inst2, _ = instrument({"commands": {"output_query": "OUTP?"}},
                          {"OUTP?": "OFF"})
    assert inst2.supply_output("CH1") is False


def test_read_entry_with_setup_and_ranges():
    inst, t = instrument({"read": {"voltage_dc": {
        "setup": [":FUNC:VOLT:DC"], "auto": [":MEAS AUTO"],
        "range": ":MEAS:VOLT:DC {index}", "ranges": [0.2, 2, 20, 200, 1000],
        "query": ":MEAS:VOLT:DC?"}},
        "invalid_value": 9.9e37},
        {":MEAS:VOLT:DC?": "3.3e+00"})
    assert inst.read("voltage_dc").value == 3.3
    assert inst.read("voltage_dc", range_=3.3).value == 3.3
    assert inst.read("voltage_dc", range_=2).value == 3.3
    assert t.sent == [":FUNC:VOLT:DC", ":MEAS AUTO", ":MEAS:VOLT:DC?",
                      ":FUNC:VOLT:DC", ":MEAS:VOLT:DC 2", ":MEAS:VOLT:DC?",
                      ":FUNC:VOLT:DC", ":MEAS:VOLT:DC 1", ":MEAS:VOLT:DC?"]
    with pytest.raises(InstrumentError, match="above the largest"):
        inst.read("voltage_dc", range_=2000)
    t.answers[":MEAS:VOLT:DC?"] = "9.9E37"
    with pytest.raises(NotMeasurable, match="overload"):
        inst.read("voltage_dc")


def test_plain_read_rounds_up_through_ranges_too():
    inst, t = instrument({"read": {"voltage_dc": {
        "query": "MEAS:VOLT:DC? {range}", "ranges": [0.2, 2, 20]}}},
        {"MEAS:VOLT:DC? 20": "5", "MEAS:VOLT:DC? AUTO": "5"})
    inst.read("voltage_dc", range_=5)
    inst.read("voltage_dc")
    assert t.sent == ["MEAS:VOLT:DC? 20", "MEAS:VOLT:DC? AUTO"]


def test_measure_entry_with_setup():
    inst, t = instrument({"measure": {"frequency": {
        "setup": [":MEAS:SIMP:SOUR C{n}"], "query": ":MEAS:SIMP:VAL? FREQ"}}},
        {":MEAS:SIMP:VAL? FREQ": "1.000E+04"})
    assert inst.measure("CH1", "frequency").value == 1e4
    assert t.sent == [":MEAS:SIMP:SOUR C1", ":MEAS:SIMP:VAL? FREQ"]


def test_verify_catches_a_setting_not_applied():
    state = {"v": 0.0}
    inst, t = instrument({"commands": {"set_voltage": "VOLT {volts:.3f}"},
                          "verify": {"set_voltage": "VOLT?"}},
                         {"VOLT?": lambda: f"{state['v']:.3f}"})
    state["v"] = 3.3
    inst.set_voltage("CH1", 3.3)
    with pytest.raises(InstrumentError, match="did not apply set_voltage 5"):
        inst.set_voltage("CH1", 5.0)


def test_serial_settings_reach_the_port(monkeypatch):
    from tools.bench.drivers import scpi

    class Inst:
        pass

    class RM:
        def __init__(self, *a):
            pass

        def open_resource(self, res):
            self.inst = Inst()
            return self.inst

    pyvisa = pytest.importorskip("pyvisa")
    monkeypatch.setattr(pyvisa, "ResourceManager", RM)
    tr = scpi.VisaTransport("ASRL3::INSTR", serial={
        "baud_rate": 115200, "stop_bits": 1, "parity": "none"})
    assert tr.inst.baud_rate == 115200
    assert tr.inst.stop_bits == pyvisa.constants.StopBits.one
    assert tr.inst.parity == pyvisa.constants.Parity.none
    tr2 = scpi.VisaTransport("USB0::1::2::3::INSTR", serial={"baud_rate": 1})
    assert not hasattr(tr2.inst, "baud_rate")

# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The generic SCPI driver's table features, against a scripted transport
(no PyVISA): ON/OFF output replies, a dmm read with a separate autorange
command and an overload value, and per-shape waveform commands."""

import pytest

from tools.bench import model
from tools.bench.capabilities import InstrumentError, Unsupported
from tools.bench.drivers.scpi import ScpiInstrument, Transport
from tools.bench.vocabulary import Waveform


class Scripted(Transport):
    def __init__(self, replies):
        self.replies = dict(replies)
        self.sent = []

    def write(self, line):
        self.sent.append(line)

    def query(self, line):
        self.sent.append(line)
        return self.replies[line]


MODEL = {
    "schema": model.SCHEMA, "id": "x-gen", "driver": "scpi",
    "manual": [{"title": "test", "document": "T-1"}],
    "capabilities": ["dmm", "source"],
    "channels": [{"id": "1", "capability": "dmm"},
                 {"id": "1", "capability": "source"}],
    "scpi": {
        "invalid_value": 9.9e37,
        "read": {
            "voltage_dc": {"auto": "VOLT:RANG:AUTO ON;:MEAS:VOLT?",
                           "range": "VOLT:RANG {range};:MEAS:VOLT?"},
            "resistance": "MEAS:RES? {range}"},
        "shapes": {"sine": "SIN", "dc": "DC"},
        "commands": {
            "set_waveform": "FUNC {shape};:FREQ {frequency_hz:g}",
            "set_waveform_dc": "FUNC DC;:VOLT:OFFS {offset_v:g}",
            "source_on": "OUTP ON", "source_off": "OUTP OFF",
            "source_query": "OUTP?"}},
}


def inst(replies):
    t = Scripted({"*IDN?": "X,Y,1,1", **replies})
    i = ScpiInstrument("gen", model=model.parse(MODEL), transport=t)
    i.open()
    return i, t


def test_on_off_replies():
    i, _ = inst({"OUTP?": "OFF"})
    assert i.source_output("1") is False
    i.transport.replies["OUTP?"] = "ON"
    assert i.source_output("1") is True
    i.transport.replies["OUTP?"] = "1"
    assert i.source_output("1") is True


def test_read_with_autorange_command_and_overload():
    i, t = inst({"VOLT:RANG:AUTO ON;:MEAS:VOLT?": "1.5",
                 "VOLT:RANG 10;:MEAS:VOLT?": "9.9E+37",
                 "MEAS:RES? AUTO": "100.0"})
    assert i.read("voltage_dc").value == 1.5
    with pytest.raises(InstrumentError, match="over the range"):
        i.read("voltage_dc", range_=10)
    assert i.read("resistance").value == 100.0
    with pytest.raises(Unsupported):
        i.read("current_dc")


def test_a_variant_can_drop_a_channel():
    m = model.parse({**MODEL, "channels": [
        {"id": "1", "capability": "source", "max_v": 5},
        {"id": "2", "capability": "source", "max_v": 5}],
        "variants": {"Y1": {"channels": {"source:2": None}},
                     "Y2": {"channels": {"source:2": {"max_v": 3}}}}})
    assert m.for_variant("Y1").channel_ids("source") == ["1"]
    assert m.for_variant("Y2").limit("source", "2", "max_v") == 3
    assert m.for_variant("Y9").channel_ids("source") == ["1", "2"]


def test_per_shape_waveform_commands():
    i, t = inst({})
    i.set_waveform("1", Waveform("sine", 1000.0, 1.0, 0.0))
    i.set_waveform("1", Waveform("dc", offset_v=1.2))
    assert t.sent[-2:] == ["FUNC SIN;:FREQ 1000", "FUNC DC;:VOLT:OFFS 1.2"]
    with pytest.raises(Unsupported):
        i.set_waveform("1", Waveform("ramp"))

# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Generic SCPI driver features model files lean on: variants that drop a
channel, per-shape waveform templates, settings required before use, the
DMM overload reading, and the error queue behind a failed query. A fake
transport stands in for VISA, so these need no pyvisa."""

import pytest

from tools.bench import model as models
from tools.bench.capabilities import InstrumentError, NotMeasurable
from tools.bench.drivers.scpi import ScpiInstrument, Transport
from tools.bench.vocabulary import Waveform


class Fake(Transport):
    """Answers queries from a dict; records every line."""

    def __init__(self, replies):
        self.replies = dict(replies)
        self.lines = []
        self.errors = []

    def write(self, line):
        self.lines.append(line)

    def query(self, line):
        self.lines.append(line)
        if line == "SYST:ERR?":
            return self.errors.pop(0) if self.errors else '+0,"No error"'
        if line not in self.replies:
            self.errors.append('-222,"Data out of range"')
            raise TimeoutError("timeout")
        return self.replies[line]


def model(**over):
    data = {
        "schema": "pp-instrument/1", "id": "acme", "name": "ACME",
        "driver": "scpi", "manual": [{"title": "t"}],
        "idn": {"manufacturer": "ACME", "model": "G[12]"},
        "capabilities": ["source", "dmm"],
        "channels": [{"id": "1", "capability": "source", "max_v": 5},
                     {"id": "2", "capability": "source", "max_v": 5},
                     {"id": "1", "capability": "dmm"}],
        "variants": {"G1": {"channels": {"source:2": None}}},
        "scpi": {"error_query": "SYST:ERR?", "check_errors": True,
                 "invalid_value": 9.9e37,
                 "commands": {
                     "set_waveform": "W{n} {shape} {frequency_hz:g}",
                     "set_waveform_dc": "DC{n} {offset_v:g} {high_v:g}",
                     "source_off": "OFF{n}", "source_on": "ON{n}"},
                 "shapes": {"sine": "SIN"},
                 "read": {"voltage_dc": "MEAS? {range}"}}}
    data.update(over)
    return models.parse(data)


def inst(number="G2", replies=None, **over):
    t = Fake({"*IDN?": f"ACME,{number},1,1", **(replies or {})})
    i = ScpiInstrument("g", model=model(**over), transport=t)
    i.open()
    return i, t


def test_a_variant_drops_a_channel():
    i, _ = inst("G1")
    assert i.channels("source") == ["1"]
    i, _ = inst("G2")
    assert i.channels("source") == ["1", "2"]


def test_every_matching_variant_applies():
    m = model(variants={"G.": {"channels": {"source:1": {"max_v": 3}}},
                        "G2": {"channels": {"source:2": {"max_v": 4},
                                            "source:1": {"bw": 1}}},
                        "G1": {"channels": {"source:2": None}}})
    g2 = m.for_variant("G2")
    assert g2.limit("source", "1", "max_v") == 3
    assert g2.limit("source", "1", "bw") == 1
    assert g2.limit("source", "2", "max_v") == 4
    assert m.for_variant("G1").channel_ids("source") == ["1"]
    assert m.for_variant("H9") is m


def test_a_shape_with_its_own_template():
    i, t = inst()
    i.set_waveform("2", Waveform("dc", offset_v=1.5))
    i.set_waveform("1", Waveform("sine", frequency_hz=1e3))
    assert "DC2 1.5 1.5" in t.lines and "W1 SIN 1000" in t.lines
    with pytest.raises(InstrumentError, match="no ramp"):
        i.set_waveform("1", Waveform("ramp"))


def test_required_settings_close_the_instrument():
    req = [{"query": "COUP?", "match": "^NONE$", "why": "coupled"},
           {"query": "PAIR?", "match": "^OFF$", "models": "G1"}]
    sc = dict(model().scpi, require=req)
    i, t = inst(replies={"COUP?": "NONE"}, scpi=sc)
    assert "PAIR?" not in t.lines             # not this model number
    with pytest.raises(InstrumentError, match="coupled"):
        inst(replies={"COUP?": "1,2"}, scpi=sc)


def test_overload_reading_is_not_a_value():
    i, _ = inst(replies={"MEAS? AUTO": "+9.90000000E+37",
                         "MEAS? 10": "+1.25000000E+00"})
    with pytest.raises(NotMeasurable, match="overload"):
        i.read("voltage_dc")
    assert i.read("voltage_dc", range_=10).value == 1.25


def test_a_failed_query_says_what_the_queue_said():
    i, _ = inst()
    with pytest.raises(InstrumentError, match="-222"):
        i.read("voltage_dc", range_=3)

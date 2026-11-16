# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The bench layer without instruments: result formats, model files, the
driver registry, bench files, the safety layer's rules, decoders and
measurements on known waveforms, and the twin-vs-bench diff on synthetic
captures."""

import json
import math
import textwrap
from pathlib import Path

import pytest

from tools.bench import (Bench, DigitalTrace, Frame, Frames, LogicCapture,
                         Measurement, AnalogTrace, AnalogCapture, Limit,
                         SafetyError, result_from_json)
from tools.bench import benchfile, compare, decode, measure, model, registry
from tools.bench import vocabulary as v
from tools.bench.audit import AuditLog
from tools.bench.capabilities import Instrument, LogicAnalyzer
from tools.bench.drivers.sim import read_vcd, square_edges, uart_edges
from tools.bench.safety import ApprovalDenied, Guard

ROOT = Path(__file__).resolve().parents[2]


# -- results ----------------------------------------------------------------------

def test_every_result_round_trips_through_json():
    tr = DigitalTrace(1, [(1e-6, 0), (2e-6, 1)], 0.0, 1e-5, 1e-8,
                      [(3e-6, 4e-6)])
    results = [
        LogicCapture({"pin:PC0": tr}, "la", {"x": 1}),
        AnalogCapture({"pin:PB3": AnalogTrace.from_values(
            0.0, 1e-6, [0.0, 3.3, 1.65], resolution=1e-3)}, "scope"),
        Frames("uart", {"rx": "pin:PC0"}, {"baud": 9600},
               [Frame(1e-3, 0x41, "data", 2e-3, ["parity"]),
                Frame(3e-3, None, "start")], "twin"),
        Measurement("frequency", 1000.0, "Hz", "pin:PB3", 0.5, "scope",
                    "instrument"),
    ]
    for r in results:
        text = json.dumps(r.to_json())
        back = result_from_json(json.loads(text))
        assert back.to_json() == r.to_json()
    a = results[1].traces["pin:PB3"]
    assert a.values == pytest.approx([0.0, 3.3, 1.65])
    assert results[2].data() == b"A" and len(results[2].errors()) == 1


def test_digital_trace_levels_and_shift():
    tr = DigitalTrace(0, [(1.0, 1), (2.0, 0)], 0.0, 3.0)
    assert [tr.level_at(t) for t in (0.5, 1.5, 2.5)] == [0, 1, 0]
    s = tr.shifted(0.5)
    assert s.edges == [(1.5, 1), (2.5, 0)] and s.t_end_s == 3.5
    lv = DigitalTrace.from_levels(1, [1.0, 2.0], 0.0, 3.0)
    assert lv.edges == [(1.0, 0), (2.0, 1)]


def test_measurement_tolerance_counts_uncertainty():
    a = Measurement("voltage_dc", 3.30, "V", uncertainty=0.005)
    b = Measurement("voltage_dc", 3.31, "V", uncertainty=0.005)
    assert a.within(b)                      # 10 mV apart, 10 mV of slack
    assert not a.within(Measurement("voltage_dc", 3.32, "V"))
    assert a.within(Measurement("voltage_dc", 3.4, "V"), rel_tol=0.05)
    assert not a.within(Measurement("current_dc", 3.3, "A"))


def test_quantities_have_units():
    assert v.unit_of("duty") == "1" and v.unit_of("baud") == "bit/s"
    with pytest.raises(ValueError):
        v.unit_of("loudness")


# -- model files and drivers ------------------------------------------------------------

def test_model_files_load_and_cite_their_manuals():
    ms = model.models()
    assert {"keysight-e36100b", "rigol-ds1000z"} <= set(ms)
    for m in ms.values():
        assert m.manual and all(x.get("title") and x.get("document")
                                for x in m.manual), m.id
    psu = ms["keysight-e36100b"]
    assert psu.matches({"manufacturer": "Keysight Technologies",
                        "model": "E36106B"})
    assert not psu.matches({"manufacturer": "RIGOL TECHNOLOGIES",
                            "model": "DS1104Z"})
    # Programming Ranges (p. 20): the variant's ratings replace the family's
    e36106 = psu.for_variant("E36106B")
    assert e36106.limit(v.SUPPLY, "1", "max_v") == 100.0
    assert e36106.limit(v.SUPPLY, "1", "max_a") == 0.4
    scope = model.match_idn(model.parse_idn(
        "RIGOL TECHNOLOGIES,DS1104Z,DS1ZA1,00.04.04"))
    assert scope.id == "rigol-ds1000z"
    assert scope.limit(v.SCOPE, "CH3", "bandwidth_hz") == 1e8


def test_a_model_file_must_cite_a_manual():
    with pytest.raises(model.ModelError, match="manual"):
        model.parse({"schema": model.SCHEMA, "id": "x", "driver": "scpi",
                     "capabilities": ["supply"], "channels": [],
                     "manual": []})


def test_builtin_drivers_and_their_capabilities():
    found = {d["name"]: d for d in registry.list_drivers()}
    assert {"scpi", "rigol-ds1000z", "twin", "saleae", "sigrok",
            "sim"} <= set(found)
    assert set(found["twin"]["capabilities"]) >= {v.LOGIC, v.SCOPE,
                                                  v.SUPPLY, v.PROGRAMMER}
    assert found["rigol-ds1000z"]["capabilities"].count(v.SCOPE) == 1


USER_DRIVER = '''
from tools.bench.capabilities import Instrument, LogicAnalyzer

class Mine(Instrument, LogicAnalyzer):
    driver = "my-la"
    description = "a user's driver"
    def start_logic(self, channels, **kw):
        self.kw = kw
    def fetch_logic(self, timeout_s=60.0):
        return {}
'''

USER_MODEL = '''
schema: pp-instrument/1
id: my-psu
driver: scpi
manual: [{title: "My PSU Programming Guide", document: "MY-1"}]
capabilities: [supply]
channels: [{id: "1", capability: supply, max_v: 5, max_a: 1}]
'''


def test_user_directory_drivers_and_models(tmp_path, monkeypatch):
    (tmp_path / "drivers").mkdir()
    (tmp_path / "models").mkdir()
    (tmp_path / "drivers" / "mine.py").write_text(USER_DRIVER)
    (tmp_path / "models" / "my-psu.yaml").write_text(USER_MODEL)
    monkeypatch.setenv("PP_BENCH_HOME", str(tmp_path))
    info = registry.drivers()["my-la"]
    assert info.where.startswith("user ")
    inst = registry.create("x", {"driver": "my-la"})
    assert inst.capabilities() == [v.LOGIC]
    assert model.find("my-psu").channel_ids(v.SUPPLY) == ["1"]


def test_entry_point_drivers(monkeypatch):
    class EP:
        name, value, dist = "ep-la", "tools.bench.drivers.sim:SimInstrument", None
    monkeypatch.setattr(registry, "entry_points",
                        lambda group: [EP] if group ==
                        registry.ENTRY_POINT_GROUP else [])
    assert registry.drivers()["ep-la"].where.startswith("entry point")
    assert registry.driver_class("ep-la").driver == "sim"


# -- bench files ---------------------------------------------------------------------

def _spec(**over):
    d = {"schema": "pp-bench/1", "board": "ev66e56a",
         "instruments": {"la": {"driver": "sim"}},
         "wiring": {"pin:PC0": "la.0"}}
    d.update(over)
    return d


def test_bench_file_nets_are_the_boards():
    spec = benchfile.parse(_spec())
    assert spec.routes[0].net == "pin:PC0" and spec.routes[0].channel == "0"
    with pytest.raises(benchfile.BenchFileError, match="no pad PZ9"):
        benchfile.parse(_spec(wiring={"pin:PZ9": "la.0"}))
    with pytest.raises(benchfile.BenchFileError, match="not a net"):
        benchfile.parse(_spec(wiring={"PC0": "la.0"}))
    with pytest.raises(benchfile.BenchFileError, match="both"):
        benchfile.parse(_spec(wiring={"pin:PC0": "la.0", "pin:PC1": "la.0"}))
    with pytest.raises(benchfile.BenchFileError, match="not in instruments"):
        benchfile.parse(_spec(wiring={"pin:PC0": "scope.CH1"}))


def test_example_bench_file_parses():
    spec = benchfile.load(ROOT / "playbooks/instruments/examples/sim-desk.yaml")
    lim = spec.limits["rail:VBUS_VIN"]           # the board's, tightened
    assert (lim.min_v, lim.max_v, lim.max_a) == (4.5, 5.25, 0.1)
    assert not spec.limits["rail:3V3"].feed      # the base's regulator
    assert spec.limits["pin:*"].max_v == 3.6
    assert Path(spec.instruments["psu"]["visa_backend"][:-4]).is_file()


BOARD = {"id": "tst", "name": "t", "machine": "avr64ea48-cnano",
         "device": "avr64ea48", "leds": [], "buttons": [],
         "power": {"rails": {"3V3": {"min_v": 1.8, "max_v": 3.6,
                                     "max_a": 0.3, "source": "UG 1.2"}},
                   "pins": {"min_v": -0.3, "max_v": 3.6,
                            "source": "DS 44.1"}}}


def test_limits_come_from_the_board_and_the_tighter_wins(tmp_path, monkeypatch):
    (tmp_path / "tst").mkdir()
    (tmp_path / "tst" / "board.json").write_text(json.dumps(BOARD))
    monkeypatch.setenv("PP_BOARDS", str(tmp_path))
    spec = benchfile.parse(_spec(board="tst", wiring={},
                                 limits={"rail:3V3": {"max_v": 3.4,
                                                      "max_a": 0.5}}))
    lim = spec.limits["rail:3V3"]
    assert (lim.min_v, lim.max_v, lim.max_a) == (1.8, 3.4, 0.3)
    assert any("UG 1.2" in s for s in lim.source)
    assert spec.limits["pin:*"].max_v == 3.6


# -- the safety layer's rules ------------------------------------------------------------

def test_guard_limits_globs_and_refusals():
    audit = AuditLog()
    g = Guard(audit, limits={"pin:*": Limit(-0.3, 3.6, None, ["file"]),
                             "pin:PA05": Limit(0.0, 3.3, None, ["file"])})
    g.check_voltage("pin:PA05", 3.3)
    with pytest.raises(SafetyError, match="outside"):
        g.check_voltage("pin:PA05", 3.5)        # the tighter of both
    with pytest.raises(SafetyError, match="no voltage limit"):
        g.check_voltage("rail:5V", 1.0)
    with pytest.raises(SafetyError, match="no current limit"):
        g.check_current("pin:PA05", 0.01)
    assert sum(e["command"].startswith("refused") for e in audit.entries) == 3


def test_guard_approval_policies():
    ch = v.Change("rail:3V3", "psu", "1", "arm")
    g = Guard(AuditLog(), approval="arm")
    with pytest.raises(ApprovalDenied, match="no one to ask"):
        g.arm(ch)
    g.approver = lambda c: False
    with pytest.raises(ApprovalDenied, match="declined"):
        g.arm(ch)
    asked = []
    g.approver = lambda c: asked.append(c.text()) or True
    g.arm(ch)
    g.change(v.Change("rail:3V3", "psu", "1", "set", {"volts": 1}))
    assert len(asked) == 1                  # "arm": only arming is asked
    g2 = Guard(AuditLog(), approval="every", approver=lambda c: True)
    g2.arm(ch)
    with pytest.raises(SafetyError, match="not armed"):
        g2.change(v.Change("rail:5V", "psu", "2", "set"))


def test_guard_ramps():
    g = Guard(AuditLog(), ramp_v_per_s=10.0, ramp_step_v=0.5)
    steps = g.ramp(0.0, 3.3)
    assert len(steps) == 7 and steps[-1][0] == 3.3
    assert all(abs(d - (3.3 / 7) / 10) < 1e-9 for _, d in steps)
    assert Guard(AuditLog()).ramp(0.0, 3.3) == [(3.3, 0.0)]


# -- decoders and measurements on known waveforms ------------------------------------------

def test_uart_decode_of_a_known_line():
    e = uart_edges(b"Hi\r\n", 115200, start_s=1e-4, parity="even")
    tr = DigitalTrace(1, e, 0.0, 2e-3, 1e-8)
    frames = decode.uart(tr, 115200, parity="even")
    assert bytes(f.value for f in frames) == b"Hi\r\n"
    assert not any(f.flags for f in frames)
    assert frames[0].t_s == pytest.approx(1e-4)
    bad = decode.uart(tr, 115200 * 1.15, parity="even")
    assert bytes(f.value for f in bad) != b"Hi\r\n" or any(f.flags for f in bad)


def test_spi_and_i2c_decode():
    # SPI mode 0, MSB first: 0xA5 then 0x3C, one bit per microsecond
    sck, mosi, t = [], [], 1e-6
    level = 0
    for byte in (0xA5, 0x3C):
        for k in range(8):
            bit = (byte >> (7 - k)) & 1
            if bit != level:
                mosi.append((t, bit))
                level = bit
            sck += [(t + 0.25e-6, 1), (t + 0.75e-6, 0)]
            t += 1e-6
    f = decode.decode("spi", {"sck": DigitalTrace(0, sck, 0, t),
                              "mosi": DigitalTrace(0, mosi, 0, t)})
    assert [x.value for x in f] == [0xA5, 0x3C]
    # I2C: START, 0x42 + ACK, STOP
    scl, sda, t = [], [(1e-6, 0)], 2e-6         # SDA falls with SCL high
    scl.append((t, 0))
    for bit in [0, 1, 0, 0, 0, 0, 1, 0, 0]:     # 0x42 then ACK (low)
        sda.append((t + 1e-6, bit))
        scl += [(t + 2e-6, 1), (t + 3e-6, 0)]
        t += 3e-6
    sda.append((t + 1e-6, 0))
    scl.append((t + 2e-6, 1))
    sda.append((t + 3e-6, 1))                   # STOP
    sda = [e for i, e in enumerate(sda) if i == 0 or e[1] != sda[i - 1][1]]
    f = decode.decode("i2c", {"scl": DigitalTrace(1, scl, 0, t + 4e-6),
                              "sda": DigitalTrace(1, sda, 0, t + 4e-6)})
    kinds = [(x.kind, x.value, x.flags) for x in f]
    assert kinds == [("start", None, []), ("data", 0x42, []),
                     ("stop", None, [])]


def test_measurements_from_edges_and_samples():
    sq = DigitalTrace(0, square_edges(1000.0, 0.25, 0.0105), 0, 0.011, 1e-8)
    assert measure.digital(sq, "frequency").value == pytest.approx(1000)
    assert measure.digital(sq, "duty").value == pytest.approx(0.25)
    assert measure.digital(sq, "pulse_width_high").value == \
        pytest.approx(250e-6)
    f = measure.digital(sq, "frequency")
    assert f.unit == "Hz" and f.uncertainty and f.uncertainty < 0.01
    uart = DigitalTrace(1, uart_edges(b"U\x55hello", 9600), 0, 0.02, 1e-6)
    assert measure.digital(uart, "baud").value == pytest.approx(9600, rel=1e-4)
    # The same square wave as scope samples, 0 to 3.3 V, 1 us apart
    vals = [3.3 if (k % 1000) < 250 else 0.0 for k in range(5000)]
    a = AnalogTrace.from_values(0.0, 1e-6, vals, resolution=1e-3)
    assert measure.analog(a, "vpp").value == pytest.approx(3.3)
    assert measure.analog(a, "voltage_dc").value == pytest.approx(0.825)
    assert measure.analog(a, "duty").value == pytest.approx(0.25, abs=1e-3)
    assert measure.analog(a, "rise_time").value == pytest.approx(0.8e-6)


def test_vcd_reading(tmp_path):
    p = tmp_path / "x.vcd"
    p.write_text("$timescale 1 us $end\n$var wire 1 ! D0 $end\n"
                 "$var wire 1 \" D1 $end\n$enddefinitions $end\n"
                 "#0 1! 0\"\n#5 0!\n#7 1\" 1!\n")
    lv, edges = read_vcd(p, "D0")
    assert lv == 1 and [e[1] for e in edges] == [0, 1]
    assert [e[0] for e in edges] == pytest.approx([5e-6, 7e-6])
    lv, edges = read_vcd(p, "D1")
    assert lv == 0 and edges == [(pytest.approx(7e-6), 1)]


# -- the diff on synthetic captures --------------------------------------------------------

def _uart_cap(baud, start, text=b"PP:EXIT 0\r\n", source="x"):
    tr = DigitalTrace(1, uart_edges(text, baud, start_s=start), 0.0, 0.01, 1e-8)
    return LogicCapture({"pin:PC0": tr}, source)


def test_diff_matches_and_reports_a_baud_error():
    plan = {"rx": "pin:PC0"}
    twin = {"capture": _uart_cap(115200, 0.001, source="twin"),
            "uart": {"pin:PC0": 115200.0}}
    for side in (twin,):
        side["frames"] = [decode.decode_capture("uart", side["capture"], plan,
                                                {"baud": 115200})]
    good = {"capture": _uart_cap(115200, 0.0042)}
    good["frames"] = [decode.decode_capture("uart", good["capture"], plan,
                                            {"baud": 115200})]
    c = compare.compare(twin, good)
    assert c.ok, c.report()
    assert c.align["offset_s"] == pytest.approx(0.0032)
    bad = {"capture": _uart_cap(115200 * 0.94, 0.0042)}
    bad["frames"] = [decode.decode_capture("uart", bad["capture"], plan,
                                           {"baud": 115200})]
    c = compare.compare(twin, bad)
    assert not c.ok
    e = c.edges[0]
    assert e.mismatched_bits and e.max_error_s > e.tolerance_s
    assert c.frames[0].mismatches
    text = c.report()
    assert "DIFFER" in text and "bits differ" in text
    json.dumps(c.to_json())                     # an agent gets the same


# -- a bench of simulated instruments ----------------------------------------------------------

def test_sim_bench_capture_decode_and_outputs_off():
    spec = benchfile.parse(_spec(instruments={"la": {
        "driver": "sim", "sample_rate_hz": 50e6, "channels": {
            "0": {"uart": {"text": "OK\r\n", "baud": 9600, "start_s": 0.001}}}}}))
    with Bench(spec) as b:
        cap = b.capture_logic(["pin:PC0"], 0.01)
        fr = b.decode("uart", {"rx": "pin:PC0"}, {"baud": 9600}, capture=cap)
        assert fr.data() == b"OK\r\n"
        assert cap.traces["pin:PC0"].resolution_s == pytest.approx(2e-8)
        m = b.measure("pin:PC0", "baud", capture=cap)
        assert m.value == pytest.approx(9600, rel=1e-3) and m.net == "pin:PC0"
        with pytest.raises(Exception, match="no supply or source"):
            b.arm("pin:PC0")
    assert any(e["command"] == "all outputs off" for e in b.audit.entries)

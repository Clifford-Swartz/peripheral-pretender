# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Keysight model files against simulated instruments (pyvisa-sim):
Truevolt DMMs, Trueform waveform generators and E36300 supplies. Each is
identified, does what its model file claims, refuses what it must, and
its outputs are off on open, on close and after an error. Nothing here
has met a real instrument."""

from pathlib import Path

import pytest

pytest.importorskip("pyvisa")
pytest.importorskip("pyvisa_sim")

from tools.bench import (Bench, InstrumentError, SafetyError, Waveform,
                         benchfile)
from tools.bench import model as models
from tools.bench.capabilities import NotMeasurable
from tools.bench.drivers.scpi import discover_visa

ROOT = Path(__file__).resolve().parents[2]
SIM = ROOT / "tools" / "bench" / "sim"
DF = str(SIM / "keysight-dmm-fgen.yaml") + "@sim"
PS = str(SIM / "keysight-supplies.yaml") + "@sim"
DMM_65 = "USB0::0x2A8D::0x0101::MY00000001::0::INSTR"
DMM_60 = "USB0::0x2A8D::0x1301::MY00000002::0::INSTR"
GEN_22 = "USB0::0x0957::0x2C07::MY00000003::0::INSTR"
GEN_11 = "USB0::0x0957::0x2807::MY00000004::0::INSTR"
PSU_12 = "USB0::0x2A8D::0x1102::MY00000002::0::INSTR"
PSU_11 = "USB0::0x2A8D::0x1102::MY00000001::0::INSTR"
PSU_13C = "USB0::0x2A8D::0x1102::MY00000003::0::INSTR"


# The bench tests' own board: the AVR64EA48's pads and no power block,
# so the bench file's limits alone apply (tests/bench/conftest.py)
pytestmark = pytest.mark.usefixtures("bench_test_board")


def bench(instruments, wiring, limits=None, approval="none"):
    return Bench(benchfile.parse({
        "schema": "pp-bench/1", "name": "keysight", "board": "bench-test",
        "instruments": instruments, "wiring": wiring,
        "limits": limits or {}, "safety": {"approval": approval}}))


def writes(b, inst):
    return [e["command"] for e in b.audit.entries
            if e["instrument"] == inst and e["kind"] == "write"]


def test_every_model_file_loads_and_cites_its_manual():
    for mid in ("keysight-truevolt", "keysight-trueform", "keysight-e36300"):
        m = models.find(mid)
        assert m.manual and all(x.get("document") for x in m.manual)


# -- Truevolt DMMs ---------------------------------------------------------------


def dmm_bench(resource=DMM_65):
    return bench({"dmm": {"model": "keysight-truevolt", "resource": resource,
                          "visa_backend": DF}},
                 {"pin:PB3": "dmm.1"})


def test_dmm_identifies_and_reads():
    with dmm_bench() as b:
        d = b.describe()["instruments"]["dmm"]
        assert d["identity"]["model"] == "34465A"
        assert d["limits"]["dmm:1"]["max_ohm"] == 1e9     # 34465A variant
        m = b.dmm("pin:PB3", "voltage_dc")
        assert (m.value, m.unit, m.method) == (3.29871, "V", "instrument")
        assert b.dmm("pin:PB3", "voltage_dc", 10).value == 3.298705
        assert b.dmm("pin:PB3", "current_dc", 0.1).unit == "A"
        assert b.dmm("pin:PB3", "voltage_rms").value == 1.166
        assert b.dmm("pin:PB3", "current_rms").value == 1e-4
        assert b.dmm("pin:PB3", "frequency").value == pytest.approx(1000.003)
        assert b.dmm("pin:PB3", "period").unit == "s"
        # The bench's measure() asks the DMM wired to the net
        assert b.measure("pin:PB3", "voltage_dc").value == 3.29871
        q = [e["command"] for e in b.audit.entries if e["kind"] == "query"]
        assert "MEAS:VOLT:DC? AUTO" in q and "MEAS:FREQ?" in q


def test_dmm_overload_and_open_input_are_not_values():
    with dmm_bench() as b:
        with pytest.raises(NotMeasurable, match="overload"):
            b.dmm("pin:PB3", "voltage_dc", 0.1)        # 100 mV range
        with pytest.raises(NotMeasurable):
            b.dmm("pin:PB3", "resistance")             # open: 9.9E37


def test_dmm_refusal_and_what_it_cannot_read():
    with dmm_bench() as b:
        # A refused query has no reply: wait 0.2 s for it, not 15
        b.instruments["dmm"].transport.inst.timeout = 200
        with pytest.raises(InstrumentError, match="-222"):
            b.dmm("pin:PB3", "voltage_dc", 3)          # no 3 V range
        with pytest.raises(InstrumentError, match="cannot read"):
            b.dmm("pin:PB3", "duty")


def test_dmm_variant_34460a():
    with dmm_bench(DMM_60) as b:
        d = b.describe()["instruments"]["dmm"]
        assert d["limits"]["dmm:1"]["max_a"] == 3.0       # no 10 A input
        assert b.dmm("pin:PB3", "voltage_dc").value == 5.0001


# -- Trueform generators -----------------------------------------------------------


SQUARE = Waveform("square", 1e4, 3.3, 1.65, 0.25)


def gen_bench(resource=GEN_22, approval="none", limits=None):
    return bench({"gen": {"model": "keysight-trueform", "resource": resource,
                          "visa_backend": DF}},
                 {"pin:PA4": "gen.1", "pin:PA5": "gen.2"} if resource == GEN_22
                 else {"pin:PA4": "gen.1"},
                 limits if limits is not None else
                 {"pin:*": {"min_v": 0, "max_v": 3.6}}, approval)


def test_generator_off_on_open_and_close():
    with gen_bench() as b:
        d = b.describe()["instruments"]["gen"]
        assert d["identity"]["model"] == "33522B"
        assert d["channels"]["source"] == ["1", "2"]
        assert d["limits"]["source:1"]["max_frequency_hz"] == 3e7
        assert writes(b, "gen") == ["*CLS", "OUTP1 OFF", "OUTP2 OFF"]
    assert writes(b, "gen")[-2:] == ["OUTP1 OFF", "OUTP2 OFF"]


def test_generator_square_in_high_z_then_on():
    with gen_bench() as b:
        with pytest.raises(SafetyError, match="not armed"):
            b.set_source("pin:PA4", SQUARE, on=True)
        b.arm("pin:PA4")
        b.set_source("pin:PA4", SQUARE, on=True)
        w = writes(b, "gen")
        # Termination first (set = actual into a board), amplitude to the
        # minimum before the offset moves, then the amplitude, then on
        assert w[-2:] == [
            "OUTP1:LOAD INF;:SOUR1:VOLT MIN;:SOUR1:FUNC SQU;:SOUR1:FREQ "
            "10000;:SOUR1:VOLT:OFFS 1.65;:SOUR1:VOLT 3.3;:SOUR1:FUNC:SQU:DCYC "
            "25", "OUTP1 ON"]
        b.arm("pin:PA5")
        b.set_source("pin:PA5", Waveform("dc", offset_v=1.2))
        assert writes(b, "gen")[-1] == ("OUTP2:LOAD INF;:SOUR2:VOLT MIN;"
                                        ":SOUR2:FUNC DC;:SOUR2:VOLT:OFFS 1.2")


def test_generator_limits_refuse_before_sending():
    with gen_bench() as b:
        b.arm("pin:PA4")
        n = len(writes(b, "gen"))
        with pytest.raises(SafetyError, match="outside"):
            b.set_source("pin:PA4", Waveform("square", 1e3, 5.0, 2.5))
        with pytest.raises(SafetyError, match="outside"):
            b.set_source("pin:PA4", Waveform("sine", 1e3, 3.3, 0.0))  # -1.65 V
        assert len(writes(b, "gen")) == n


def test_generator_refusal_raises_and_turns_off():
    b = gen_bench()
    with pytest.raises(InstrumentError, match="-222"):
        with b:
            b.arm("pin:PA4")
            # 50 MHz: within the board's levels, beyond the 33522B (the sim
            # refuses any line it does not know, as the generator would)
            b.set_source("pin:PA4", Waveform("square", 5e7, 3.3, 1.65))
    assert writes(b, "gen")[-2:] == ["OUTP1 OFF", "OUTP2 OFF"]
    assert not b.is_open


def test_one_channel_generator_has_one_channel():
    with gen_bench(GEN_11) as b:
        d = b.describe()["instruments"]["gen"]
        assert d["channels"]["source"] == ["1"]
        assert "OUTP2 OFF" not in writes(b, "gen")


def test_generator_shapes_it_cannot_make():
    with gen_bench() as b:
        b.arm("pin:PA4")
        with pytest.raises(SafetyError, match="unknown waveform"):
            b.set_source("pin:PA4", Waveform("noise", 1e3, 1.0, 1.0))


# -- E36300 supplies -------------------------------------------------------------------


def psu_bench(resource=PSU_12, limits=None, approval="none"):
    return bench({"psu": {"model": "keysight-e36300", "resource": resource,
                          "visa_backend": PS}},
                 {"rail:3V3": "psu.1", "rail:VTG": "psu.2"},
                 limits if limits is not None else
                 {"rail:3V3": {"min_v": 0, "max_v": 3.6, "max_a": 0.1},
                  "rail:VTG": {"min_v": 0, "max_v": 5.5, "max_a": 0.05}},
                 approval)


def test_e36300_off_on_open_and_close():
    with psu_bench() as b:
        d = b.describe()["instruments"]["psu"]
        assert d["identity"]["model"] == "E36312A"
        assert d["limits"]["supply:3"]["max_v"] == 25.0
        w = writes(b, "psu")
        assert w == ["*CLS", "OUTP 0,(@1)", "OUTP 0,(@2)", "OUTP 0,(@3)"]
    assert writes(b, "psu")[-3:] == ["OUTP 0,(@1)", "OUTP 0,(@2)",
                                     "OUTP 0,(@3)"]


def test_e36300_arm_set_read_per_channel():
    with psu_bench() as b:
        b.arm("rail:3V3")
        assert writes(b, "psu")[-2:] == ["VOLT:PROT 3.600,(@1)",
                                         "CURR:PROT:STAT ON,(@1)"]
        b.set_supply("rail:3V3", 3.3, 0.05, on=True)
        assert writes(b, "psu")[-4:] == ["CURR 0.050,(@1)", "VOLT 3.300,(@1)",
                                         "OUTP 1,(@1)", "VOLT 3.300,(@1)"]
        r = b.read_supply("rail:3V3")
        assert r["on"] and r["voltage"]["value"] == 3.2995
        assert r["current"]["value"] == 0.0215
        b.arm("rail:VTG")
        b.set_supply("rail:VTG", 5.0, 0.01)
        assert "VOLT 5.000,(@2)" in writes(b, "psu")
        assert b.read_supply("rail:VTG")["on"] is False   # not turned on


def test_e36300_limits_and_refusals():
    with psu_bench() as b:
        b.arm("rail:3V3")
        n = len(writes(b, "psu"))
        with pytest.raises(SafetyError, match="outside"):
            b.set_supply("rail:3V3", 5.0, 0.05)
        with pytest.raises(SafetyError, match="above 0.1 A"):
            b.set_supply("rail:3V3", 3.3, 0.5)
        assert len(writes(b, "psu")) == n
    # A bench limit wider than output 1 takes: the supply's -222 is raised
    lim = {"rail:3V3": {"max_v": 7, "max_a": 0.1},
           "rail:VTG": {"max_v": 5.5, "max_a": 0.05}}
    with psu_bench(limits=lim) as b:
        with pytest.raises(InstrumentError, match="VOLT:PROT 7.000"):
            b.arm("rail:3V3")                  # its OVP stops at 6.6 V
        assert "rail:3V3" not in b.guard.armed


def test_e36311a_offers_no_negative_output():
    with bench({"psu": {"model": "keysight-e36300", "resource": PSU_11,
                        "visa_backend": PS}}, {"rail:3V3": "psu.1"},
               {"rail:3V3": {"max_v": 3.6, "max_a": 0.1}}) as b:
        assert b.describe()["instruments"]["psu"]["channels"]["supply"] == \
            ["1", "2"]
        assert "OUTP 0,(@3)" not in writes(b, "psu")


def test_e36300_coupled_outputs_are_refused():
    b = bench({"psu": {"model": "keysight-e36300", "resource": PSU_13C,
                       "visa_backend": PS}}, {"rail:3V3": "psu.1"},
              {"rail:3V3": {"max_v": 3.6, "max_a": 0.1}})
    with pytest.raises(InstrumentError, match="coupled"):
        b.open()
    assert not b.is_open


def test_discovery_finds_the_model_files():
    found = {d["resource"]: d for d in discover_visa(DF)}
    assert found[DMM_65]["model"] == "keysight-truevolt"
    assert found[GEN_11]["model"] == "keysight-trueform"
    found = {d["resource"]: d for d in discover_visa(PS)}
    assert found[PSU_12]["model"] == "keysight-e36300"

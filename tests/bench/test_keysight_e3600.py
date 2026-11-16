# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Keysight (Agilent, HP) E3600-series supplies against pyvisa-sim
(tools/bench/sim/keysight-supplies.yaml): the E3632A (one output), and the
E3631A and E3646A, whose one OUTPut switch turns every output on together
(drivers/ganged_supply.py). Nothing here has met a real supply."""

from pathlib import Path

import pytest

pytest.importorskip("pyvisa")
pytest.importorskip("pyvisa_sim")

from tools.bench import Bench, InstrumentError, SafetyError, benchfile
from tools.bench import model as models

ROOT = Path(__file__).resolve().parents[2]
PS = str(ROOT / "tools" / "bench" / "sim" / "keysight-supplies.yaml") + "@sim"
LIM = {"rail:3V3": {"min_v": 0, "max_v": 3.6, "max_a": 0.1},
       "rail:VTG": {"min_v": 0, "max_v": 5.5, "max_a": 0.05}}


# The bench tests' own board: the AVR64EA48's pads and no power block,
# so the bench file's limits alone apply (tests/bench/conftest.py)
pytestmark = pytest.mark.usefixtures("bench_test_board")


def bench(model, resource, wiring=None):
    return Bench(benchfile.parse({
        "schema": "pp-bench/1", "name": "e36xx", "board": "bench-test",
        "instruments": {"psu": {"model": model, "resource": resource,
                                "visa_backend": PS}},
        "wiring": wiring or {"rail:3V3": "psu.1"}, "limits": LIM,
        "safety": {"approval": "none"}}))


def writes(b):
    return [e["command"] for e in b.audit.entries
            if e["instrument"] == "psu" and e["kind"] == "write"]


def test_model_files_ratings_and_serial_settings():
    m = models.find("keysight-e3640a")
    assert m.for_variant("E3645A").limit("supply", "1", "max_a") == 2.2
    assert m.scpi["serial"]["stop_bits"] == 2
    m = models.find("keysight-e3646a").for_variant("E3649A")
    assert m.limit("supply", "2", "max_v") == 35.0
    m = models.find("keysight-e3632a")
    assert m.for_variant("E3633A").limit("supply", "1", "max_a") == 20.0
    assert m.matches({"manufacturer": "HEWLETT-PACKARD", "model": "E3634A"})
    e3631 = models.find("keysight-e3631a")
    assert e3631.channel_ids("supply") == ["1", "2"]      # no -25 V output
    # The E36300 in E3631A persona is an E3631A, not an E36300
    assert e3631.matches({"manufacturer": "Keysight Technologies",
                          "model": "E3631A"})
    assert not models.find("keysight-e36300").matches(
        {"manufacturer": "Keysight Technologies", "model": "E3631A"})


def test_e3632a_remote_mode_off_ovp_and_set():
    with bench("keysight-e3632a", "GPIB0::9::INSTR") as b:
        assert writes(b) == ["SYST:REM", "*CLS", "OUTP OFF"]
        b.arm("rail:3V3")
        assert writes(b)[-2:] == ["VOLT:PROT 3.600", "VOLT:PROT:STAT ON"]
        b.set_supply("rail:3V3", 3.3, 0.05, on=True)
        assert writes(b)[-3:] == ["VOLT 0.000", "OUTP ON", "VOLT 3.300"] or \
            writes(b)[-3:] == ["VOLT 3.300", "OUTP ON", "VOLT 3.300"]
        assert b.read_supply("rail:3V3")["voltage"]["value"] == 3.3001
        with pytest.raises(SafetyError, match="outside"):
            b.set_supply("rail:3V3", 5.0, 0.05)
    assert writes(b)[-1] == "OUTP OFF"


def test_e3631a_turns_on_when_the_others_are_at_zero():
    with bench("keysight-e3631a", "GPIB0::5::INSTR",
               {"rail:3V3": "psu.1", "rail:VTG": "psu.2"}) as b:
        d = b.describe()["instruments"]["psu"]
        assert d["channels"]["supply"] == ["1", "2"]
        b.arm("rail:3V3")                 # no protection of its own
        b.set_supply("rail:3V3", 3.3, 0.1, on=True)
        w = writes(b)
        assert w[-4:] == ["INST:NSEL 1;:CURR 0.100", "INST:NSEL 1;:VOLT 3.300",
                          "OUTP ON", "INST:NSEL 1;:VOLT 3.300"]
        q = [e["command"] for e in b.audit.entries if e["kind"] == "query"]
        assert "INST:NSEL 2;:VOLT?" in q and "INST:NSEL 3;:VOLT?" in q
        assert b.read_supply("rail:3V3")["voltage"]["value"] == 3.2996
    assert writes(b)[-1] == "OUTP OFF"


def test_e3631a_a_second_rail_set_by_the_session_comes_on_too():
    with bench("keysight-e3631a", "GPIB0::5::INSTR",
               {"rail:3V3": "psu.1", "rail:VTG": "psu.2"}) as b:
        b.arm("rail:VTG")
        b.set_supply("rail:VTG", 5.0, 0.05)        # set, not on
        b.arm("rail:3V3")
        b.set_supply("rail:3V3", 3.3, 0.1, on=True)
        notes = [e["command"] for e in b.audit.entries if e["kind"] == "note"]
        assert notes and "and with it 2" in notes[-1]


def test_e3631a_refuses_to_turn_on_an_output_left_set():
    b = bench("keysight-e3631a", "GPIB0::6::INSTR")
    with pytest.raises(InstrumentError, match="output 2, which is set to 12"):
        with b:
            b.arm("rail:3V3")
            b.set_supply("rail:3V3", 3.3, 0.1, on=True)
    assert "OUTP ON" not in writes(b) and writes(b)[-1] == "OUTP OFF"


def test_e3631a_in_track_mode_is_refused():
    b = bench("keysight-e3631a", "GPIB0::7::INSTR")
    with pytest.raises(InstrumentError, match="track mode"):
        b.open()
    assert not b.is_open


def test_e3646a_ovp_per_output_and_ganged_on():
    with bench("keysight-e3646a", "GPIB0::8::INSTR") as b:
        assert writes(b) == ["SYST:REM", "*CLS", "OUTP OFF", "OUTP OFF"]
        b.arm("rail:3V3")
        assert writes(b)[-2:] == ["INST:NSEL 1;:VOLT:PROT 3.600",
                                  "INST:NSEL 1;:VOLT:PROT:STAT ON"]
        b.set_supply("rail:3V3", 3.3, 0.1, on=True)
        assert writes(b)[-2:] == ["OUTP ON", "INST:NSEL 1;:VOLT 3.300"]

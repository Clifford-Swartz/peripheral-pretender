# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The generic SCPI driver and the safety layer against simulated
instruments (pyvisa-sim, tools/bench/sim/scpi-pair.yaml): a Keysight
E36103B supply and a RIGOL DS1104Z scope, answering the commands their
model files send, with their errors and limits."""

from pathlib import Path

import pytest

pytest.importorskip("pyvisa")
pytest.importorskip("pyvisa_sim")

from tools.bench import (ApprovalDenied, Bench, ChannelSetup, InstrumentError,
                         SafetyError)
from tools.bench import benchfile
from tools.bench.drivers.scpi import discover_visa

ROOT = Path(__file__).resolve().parents[2]
SIM = str(ROOT / "tools" / "bench" / "sim" / "scpi-pair.yaml") + "@sim"
PSU = "USB0::0x2A8D::0x1602::MY00000001::0::INSTR"
SCOPE = "USB0::0x1AB1::0x04CE::DS1ZA000000001::0::INSTR"


# rail:VDD: a rail the board's power block does not name, so the bench
# file's limits alone apply (these tests are about the instrument)
def spec(approval="none", limits=None, ramp=None, **over):
    d = {"schema": "pp-bench/1", "name": "sim", "board": "ev66e56a",
         "instruments": {
             "psu": {"model": "keysight-e36100b", "resource": PSU,
                     "visa_backend": SIM},
             "scope": {"model": "rigol-ds1000z", "resource": SCOPE,
                       "visa_backend": SIM}},
         "wiring": {"rail:VDD": "psu.1",
                    "pin:PB3": {"to": "scope.CH1", "probe": 10}},
         "limits": limits if limits is not None else
         {"rail:VDD": {"min_v": 0, "max_v": 3.6, "max_a": 0.1}},
         "safety": {"approval": approval,
                    **({"ramp_v_per_s": ramp, "ramp_step_v": 1.0}
                       if ramp else {})}}
    d.update(over)
    return benchfile.parse(d)


def writes(b, inst="psu"):
    return [e["command"] for e in b.audit.entries
            if e["instrument"] == inst and e["kind"] == "write"]


def test_open_identifies_and_turns_outputs_off():
    with Bench(spec()) as b:
        d = b.describe()
        assert d["instruments"]["psu"]["identity"]["model"] == "E36103B"
        assert d["instruments"]["scope"]["identity"]["model"] == "DS1104Z"
        # The E36103B variant's ratings (guide p. 20)
        assert d["instruments"]["psu"]["limits"]["supply:1"]["max_v"] == 20.0
        assert writes(b)[:2] == ["*CLS", "OUTP 0"]
    assert writes(b)[-1] == "OUTP 0"          # and off again on close


def test_supply_arm_ramp_readback():
    sleeps = []
    with Bench(spec(ramp=100.0)) as b:
        b.guard.sleep = sleeps.append
        with pytest.raises(SafetyError, match="not armed"):
            b.set_supply("rail:VDD", 3.3, 0.05, on=True)
        assert "VOLT 3.300" not in writes(b)
        b.arm("rail:VDD")
        # Arming sets the instrument's own trips from the limits
        assert writes(b)[-3:] == ["VOLT:PROT 3.600", "VOLT:PROT:STAT ON",
                                  "CURR:PROT:STAT ON"]
        b.set_supply("rail:VDD", 3.3, 0.05, on=True)
        w = writes(b)
        i = w.index("OUTP 1")
        assert w[i - 2:i] == ["CURR 0.050", "VOLT 0.000"]
        # Equal steps of at most 1 V, each 0.825 V / 100 V/s apart
        assert w[i + 1:] == ["VOLT 0.825", "VOLT 1.650", "VOLT 2.475",
                             "VOLT 3.300"]
        assert sleeps == [pytest.approx(0.00825)] * 4
        r = b.read_supply("rail:VDD")
        assert r["on"] and r["voltage"]["value"] == 3.3
        assert r["voltage"]["uncertainty"] == 0.005 and \
            r["current"]["unit"] == "A"
        assert b.measure("rail:VDD", "voltage_dc").value == 3.3


def test_safety_refuses_an_over_limit_request_before_sending_it():
    with Bench(spec()) as b:
        b.arm("rail:VDD")
        before = len(b.audit.entries)
        with pytest.raises(SafetyError, match="outside 0..3.6 V"):
            b.set_supply("rail:VDD", 5.0, 0.05, on=True)
        with pytest.raises(SafetyError, match="above 0.1 A"):
            b.set_supply("rail:VDD", 3.3, 0.5)
        sent = [e for e in b.audit.entries[before:] if e["kind"] == "write"]
        assert sent == []
        assert "VOLT 5.000" not in writes(b)


def test_no_limits_no_arming():
    with Bench(spec(limits={})) as b:
        with pytest.raises(SafetyError, match="no limits known"):
            b.arm("rail:VDD")


def test_the_instrument_refusing_is_an_error_too():
    # A bench limit wider than the E36103B takes (20.6 V, OVP 22 V in the
    # sim): the instrument's error queue says -222 and the driver raises
    with Bench(spec(limits={"rail:VDD": {"max_v": 21, "max_a": 0.1}})) as b:
        b.arm("rail:VDD")
        with pytest.raises(InstrumentError, match="-222"):
            b.set_supply("rail:VDD", 21.0, 0.05)
    with Bench(spec(limits={"rail:VDD": {"max_v": 30, "max_a": 0.1}})) as b:
        with pytest.raises(InstrumentError, match="VOLT:PROT 30"):
            b.arm("rail:VDD")                   # its OVP stops at 22 V
        assert "rail:VDD" not in b.guard.armed


def test_approval_policy():
    with Bench(spec(approval="arm")) as b:
        with pytest.raises(ApprovalDenied, match="no one to ask"):
            b.arm("rail:VDD")
        b.guard.approver = lambda change: False
        with pytest.raises(ApprovalDenied, match="declined"):
            b.arm("rail:VDD")
        seen = []
        b.guard.approver = lambda change: seen.append(change.text()) or True
        b.arm("rail:VDD")
        assert "arm rail:VDD" in seen[0] and "max_v=3.6" in seen[0]
        assert any(e["command"].startswith("approved: arm")
                   for e in b.audit.entries)


def test_an_exception_turns_outputs_off():
    b = Bench(spec())
    with pytest.raises(RuntimeError):
        with b:
            b.arm("rail:VDD")
            b.set_supply("rail:VDD", 3.3, 0.05, on=True)
            raise RuntimeError("the session failed")
    assert writes(b)[-1] == "OUTP 0" and not b.is_open
    assert "all outputs off" in [e["command"] for e in b.audit.entries[-4:]]


def test_dry_run_sends_nothing():
    with Bench(spec(approval="arm")) as b:
        b.dry_run = True
        n = len(writes(b))
        b.arm("rail:VDD")                       # nobody asked in a dry run
        b.set_supply("rail:VDD", 3.3, 0.05, on=True)
        assert len(writes(b)) == n
        would = [e["command"] for e in b.audit.entries
                 if e["kind"] == "dry-run"]
        assert "output on" in would and "voltage 3.3 V" in would
        with pytest.raises(SafetyError):
            b.set_supply("rail:VDD", 9.0, 0.05)


def test_scope_capture_scaled_by_the_preamble():
    with Bench(spec()) as b:
        cap = b.capture_analog(["pin:PB3"], 1e-3,
                               setups={"pin:PB3": ChannelSetup(range_v=4.0)})
        tr = cap.traces["pin:PB3"]
        assert len(tr.codes) == 1200 and tr.dt_s == 1e-6
        # (code - YORigin - YREFerence) * YINCrement: codes 40 and 122
        assert set(round(x, 2) for x in tr.values) == {0.0, 3.28}
        w = writes(b, "scope")
        assert ":CHANnel1:PROBe 10" in w          # the bench file's 10x probe
        assert ":CHANnel1:SCALe 0.5" in w         # 4 V over 8 divisions
        assert ":TIMebase:MAIN:SCALe 0.0001" in w  # 1 ms over 12 divisions
        assert w[-3:] == [":WAVeform:SOURce CHANnel1", ":WAVeform:MODE NORMal",
                          ":WAVeform:FORMat BYTE"]
        # The instrument's measurements, and the same computed
        assert b.measure("pin:PB3", "frequency").value == 1e4
        assert b.measure("pin:PB3", "duty").method == "instrument"
        computed = b.measure("pin:PB3", "duty", capture=cap)
        assert computed.method == "computed" and \
            computed.value == pytest.approx(0.25, abs=0.01)
        # 9.9E37 (invalid): computed from a capture instead, and said so
        rt = b.measure("pin:PB3", "rise_time", duration_s=1e-3)
        assert rt.method == "computed" and "9.9e+37" in rt.note


def test_scope_refuses_a_bad_setting():
    with Bench(spec()) as b:
        with pytest.raises(InstrumentError, match="-113"):
            b.capture_analog(["pin:PB3"], 1e-3, setups={
                "pin:PB3": ChannelSetup(coupling="lf-reject")})


def test_a_model_that_does_not_match_the_instrument():
    s = spec()
    s.instruments["psu"]["resource"] = SCOPE
    with pytest.raises(InstrumentError, match="is not a Keysight"):
        Bench(s).open()


def test_visa_discovery_matches_model_files():
    found = {d["resource"]: d for d in discover_visa(SIM)}
    assert found[PSU]["model"] == "keysight-e36100b"
    assert found[SCOPE]["driver"] == "rigol-ds1000z"

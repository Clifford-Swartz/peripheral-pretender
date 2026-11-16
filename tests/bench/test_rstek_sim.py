# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The Rohde & Schwarz and Tektronix model files and their two scope
drivers against simulated instruments (pyvisa-sim,
tools/bench/sim/rstek.yaml): identify and discover, every capability each
model file claims, the instrument's own refusals, the bench's limits, and
outputs off on open, close and error. Nothing here has met a real
instrument."""

from pathlib import Path

import pytest

pytest.importorskip("pyvisa")
pytest.importorskip("pyvisa_sim")

from tools.bench import (Bench, ChannelSetup, InstrumentError, SafetyError,
                         benchfile)
from tools.bench import vocabulary as v
from tools.bench.capabilities import Unsupported
from tools.bench.drivers.scpi import discover_visa

ROOT = Path(__file__).resolve().parents[2]
SIM = str(ROOT / "tools" / "bench" / "sim" / "rstek.yaml") + "@sim"

R = {
    "nge": ("rs-nge100", "USB0::0x0AAD::0x0197::100001::0::INSTR"),
    "ngl": ("rs-ngl200", "USB0::0x0AAD::0x01A4::100002::0::INSTR"),
    "ngp": ("rs-ngp800", "USB0::0x0AAD::0x0198::100003::0::INSTR"),
    "pws": ("tek-pws4000", "USB0::0x0699::0x0391::000004::0::INSTR"),
    "hmc": ("rs-hmc8012", "USB0::0x0AAD::0x0118::12345::0::INSTR"),
    "dmm6500": ("keithley-dmm6500", "USB0::0x05E6::0x6500::04089762::0::INSTR"),
    "hmf": ("rs-hmf2500", "USB0::0x0AAD::0x0119::011299686::0::INSTR"),
    "afg": ("tek-afg31000", "USB0::0x0699::0x0358::C100101::0::INSTR"),
    "rtb": ("rs-rtb2000", "USB0::0x0AAD::0x01D6::101489::0::INSTR"),
    "rtm": ("rs-rtm3000", "USB0::0x0AAD::0x01D7::101490::0::INSTR"),
    "mxo": ("rs-mxo4", "TCPIP0::192.168.1.44::inst0::INSTR"),
    "mso5": ("tek-mso456", "USB0::0x0699::0x0522::C100123::0::INSTR"),
    "mso2": ("tek-mso2", "USB0::0x0699::0x0105::C100124::0::INSTR"),
    "tbs2": ("tek-tbs2000", "USB0::0x0699::0x03C7::CU10100::0::INSTR"),
    "tbs1": ("tek-tbs1000c", "USB0::0x0699::0x03C4::CU10101::0::INSTR"),
}


# The bench tests' own board: the AVR64EA48's pads and no power block,
# so the bench file's limits alone apply (tests/bench/conftest.py)
pytestmark = pytest.mark.usefixtures("bench_test_board")


def bench(*names, wiring=None, limits=None, **over):
    d = {"schema": "pp-bench/1", "name": "rstek-sim", "board": "bench-test",
         "instruments": {n: {"model": R[n][0], "resource": R[n][1],
                             "visa_backend": SIM} for n in names},
         "wiring": wiring or {}, "limits": limits or {},
         "safety": {"approval": "none"}}
    d.update(over)
    return Bench(benchfile.parse(d))


def writes(b, inst):
    return [e["command"] for e in b.audit.entries
            if e["instrument"] == inst and e["kind"] == "write"]


LIM = {"min_v": 0, "max_v": 3.6, "max_a": 0.1}


# -- identify and discover ----------------------------------------------------

def test_discovery_matches_every_model_file():
    found = {d["resource"]: d for d in discover_visa(SIM)}
    for key, (model_id, res) in R.items():
        assert found[res].get("model") == model_id, (key, found[res])
    assert found[R["rtb"][1]]["driver"] == "rs-scope"
    assert found[R["tbs2"][1]]["driver"] == "tek-scope"


def test_open_identifies_each_and_narrows_to_the_variant():
    with bench(*R) as b:
        d = b.describe()["instruments"]
        ident = {k: d[k]["identity"]["model"] for k in R}
        assert ident["nge"] == "NGE102" and ident["pws"] == "PWS4323"
        # Variants: the NGE102 has two outputs, the NGP814's Ch 3-4 are
        # 64 V / 10 A, the RTM3002 two channels, the MSO54 four
        assert d["nge"]["channels"]["supply"] == ["1", "2"]
        assert d["ngp"]["limits"]["supply:3"]["max_v"] == 64.0
        assert d["ngp"]["limits"]["supply:1"]["max_a"] == 20.0
        assert d["rtm"]["channels"]["scope"] == ["CH1", "CH2"]
        assert d["mso5"]["channels"]["scope"] == ["CH1", "CH2", "CH3", "CH4"]
        assert d["afg"]["channels"]["source"] == ["1", "2"]
        assert d["pws"]["limits"]["supply:1"] == pytest.approx(
            {"max_v": 32.0, "max_a": 3.0, "resolution_v": 0.0001,
             "resolution_a": 0.0001})


# -- supplies -------------------------------------------------------------------

SUPPLIES = {
    # name: (channel, its writes when armed and set to 3.3 V, 0.05 A, on)
    "nge": ("2", ["INST:NSEL 2;:VOLT:PROT:LEV 3.600", "INST:NSEL 2;:VOLT:PROT 1",
                  "INST:NSEL 2;:FUSE 1", "INST:NSEL 2;:CURR 0.050",
                  "INST:NSEL 2;:VOLT 3.300", "INST:NSEL 2;:OUTP 1"]),
    "ngl": ("1", ["INST:NSEL 1;:VOLT:PROT:LEV 3.600", "INST:NSEL 1;:VOLT:PROT 1",
                  "INST:NSEL 1;:CURR:PROT 1", "INST:NSEL 1;:CURR 0.050",
                  "INST:NSEL 1;:VOLT 3.300", "INST:NSEL 1;:OUTP 1"]),
    "ngp": ("3", ["VOLT:PROT:LEV 3.600,(@3)", "VOLT:PROT 1,(@3)", "FUSE 1,(@3)",
                  "CURR 0.0500,(@3)", "VOLT 3.300,(@3)", "OUTP 1,(@3)"]),
    # No over-current trip on the PWS4000: OVP only
    "pws": ("1", ["VOLT:PROT 3.600", "VOLT:PROT:STAT 1", "CURR 0.0500",
                  "VOLT 3.3000", "OUTP 1"]),
}
OFF = {"nge": "INST:NSEL {ch};:OUTP:SEL 0", "ngl": "INST:NSEL {ch};:OUTP 0",
       "ngp": "OUTP 0,(@{ch})", "pws": "OUTP 0"}


@pytest.mark.parametrize("name", list(SUPPLIES))
def test_supply_outputs_off_arm_set_read(name):
    ch, expected = SUPPLIES[name]
    b = bench(name, wiring={"rail:3V3": f"{name}.{ch}"},
              limits={"rail:3V3": LIM})
    with b:
        w = writes(b, name)
        # Opening turns every output of the model off, once each
        chans = b.describe()["instruments"][name]["channels"]["supply"]
        assert [x for x in w if x in {OFF[name].format(ch=c) for c in chans}] \
            == [OFF[name].format(ch=c) for c in chans]
        n = len(w)
        b.arm("rail:3V3")
        b.set_supply("rail:3V3", 3.3, 0.05, on=True)
        # Protection, current, voltage, on (then the setpoint again: no ramp)
        assert writes(b, name)[n:n + len(expected)] == expected
        r = b.read_supply("rail:3V3")
        assert r["voltage"]["value"] == pytest.approx(3.3, abs=0.01)
        assert r["current"]["unit"] == "A"
        assert b.measure("rail:3V3", "voltage_dc").method == "instrument"
    assert writes(b, name)[-1] == OFF[name].format(ch=chans[-1])
    assert OFF[name].format(ch=ch) in writes(b, name)[-len(chans):]


@pytest.mark.parametrize("name", list(SUPPLIES))
def test_supply_limits_refused_before_sending(name):
    ch, _ = SUPPLIES[name]
    with bench(name, wiring={"rail:3V3": f"{name}.{ch}"},
               limits={"rail:3V3": LIM}) as b:
        with pytest.raises(SafetyError, match="not armed"):
            b.set_supply("rail:3V3", 3.3, 0.05, on=True)
        b.arm("rail:3V3")
        before = len(b.audit.entries)
        with pytest.raises(SafetyError, match="outside 0..3.6 V"):
            b.set_supply("rail:3V3", 5.0, 0.05)
        with pytest.raises(SafetyError, match="above 0.1 A"):
            b.set_supply("rail:3V3", 3.3, 1.0)
        assert [e for e in b.audit.entries[before:]
                if e["kind"] == "write"] == []


@pytest.mark.parametrize("name,volts", [("nge", 33.0), ("ngl", 21.0),
                                        ("ngp", 33.0), ("pws", 33.0)])
def test_supply_refusal_by_the_instrument_is_an_error(name, volts):
    # A bench limit beyond the instrument's range: the instrument's error
    # queue refuses, the driver raises, and the session's end turns it off
    ch = {"ngp": "1"}.get(name, SUPPLIES[name][0])
    b = bench(name, wiring={"rail:X": f"{name}.{ch}"},
              limits={"rail:X": {"max_v": 40, "max_a": 0.1}})
    with pytest.raises(InstrumentError, match="-222"):
        with b:
            b.guard.arm(v.Change("rail:X", name, ch, "arm"))  # skip the OVP
            b.set_supply("rail:X", volts, 0.05)
    assert OFF[name].format(ch=ch) in writes(b, name)[-4:]
    assert not b.is_open
    assert "all outputs off" in [e["command"] for e in b.audit.entries[-6:]]


def test_ngp800_channel_ratings_follow_the_variant():
    # Ch 3 of an NGP814 takes 40 V (64 V output), Ch 1 does not (32 V)
    lim = {"max_v": 45, "max_a": 0.1}
    with bench("ngp", wiring={"rail:A": "ngp.1", "rail:B": "ngp.3"},
               limits={"rail:A": lim, "rail:B": lim}) as b:
        for net in ("rail:A", "rail:B"):
            b.guard.arm(v.Change(net, "ngp", "", "arm"))
        b.set_supply("rail:B", 40.0, 0.05)
        assert "VOLT 40.000,(@3)" in writes(b, "ngp")
        with pytest.raises(InstrumentError, match="-222"):
            b.set_supply("rail:A", 40.0, 0.05)


# -- multimeters ------------------------------------------------------------------

@pytest.mark.parametrize("name,fixed,over", [
    ("hmc", 4, ("voltage_dc", 0.4)),
    # The DMM6500 sim answers one fixed reading per query: its overload is
    # on AC current
    ("dmm6500", 10, ("current_rms", None))])
def test_dmm_reads_ranges_and_overload(name, fixed, over):
    with bench(name, wiring={"pin:PA0": f"{name}.1"}) as b:
        m = b.dmm("pin:PA0", "voltage_dc")
        assert m.value == pytest.approx(3.3012, abs=1e-4) and m.unit == "V"
        assert b.dmm("pin:PA0", "voltage_dc", range_=fixed).value > 3.3
        with pytest.raises(InstrumentError, match="overload"):
            b.dmm("pin:PA0", over[0], range_=over[1])
        assert b.dmm("pin:PA0", "current_dc").unit == "A"
        assert b.dmm("pin:PA0", "resistance").value > 1e4
        assert b.dmm("pin:PA0", "frequency").value == 1e4
        # The bench's measure() falls back to the meter
        assert b.measure("pin:PA0", "voltage_dc").source == name
        with pytest.raises(Unsupported):
            b.dmm("pin:PA0", "vpp")
    if name == "dmm6500":
        # Autorange and a fixed range are commands of their own, then the
        # MEASure query
        w = writes(b, name)
        assert ":SENS:VOLT:DC:RANG:AUTO ON" in w
        assert ":SENS:VOLT:DC:RANG 10" in w


# -- generators ---------------------------------------------------------------------

SRC_LIM = {"pin:PA1": {"min_v": 0, "max_v": 3.6}}


@pytest.mark.parametrize("name,ch", [("hmf", "1"), ("afg", "2")])
def test_source_outputs_off_waveforms_and_limits(name, ch):
    b = bench(name, wiring={"pin:PA1": f"{name}.{ch}"}, limits=SRC_LIM)
    off = "OUTP OFF" if name == "hmf" else f"OUTP{ch}:STAT OFF"
    with b:
        assert off in writes(b, name)
        b.arm("pin:PA1")
        b.set_source("pin:PA1", v.Waveform("sine", 1000.0, 3.3, 1.65), on=True)
        b.set_source("pin:PA1", v.Waveform("square", 1e4, 3.3, 1.65,
                                           duty=0.25))
        w = writes(b, name)
        if name == "hmf":
            assert w[-3:] == [
                "FUNC SIN;:FREQ 1000;:VOLT:UNIT VOLT;:VOLT 3.3;:OUTP:OFFS ON;"
                ":VOLT:OFFS 1.65", "OUTP ON",
                "FUNC SQU;:FREQ 10000;:VOLT:UNIT VOLT;:VOLT 3.3;:OUTP:OFFS ON;"
                ":VOLT:OFFS 1.65;:FUNC:SQU:DCYC 25"]
        else:
            # A square wave at a duty is the pulse function at that duty
            assert w[-1].startswith("SOUR2:FUNC:SHAP PULS;") and \
                w[-1].endswith(":SOUR2:PULS:DCYC 25")
            b.set_source("pin:PA1", v.Waveform("dc", offset_v=1.2))
            assert writes(b, name)[-1] == "SOUR2:FUNC:SHAP DC;:SOUR2:VOLT:LEV:IMM:OFFS 1.2"
        inst = b.instruments[name]
        assert inst.source_output(ch) is True       # ON read back
        # Over the bench limit: refused before sending
        n = len(writes(b, name))
        with pytest.raises(SafetyError):
            b.set_source("pin:PA1", v.Waveform("sine", 1000.0, 5.0, 2.5))
        assert len(writes(b, name)) == n
        # A setting the instrument refuses (not in the simulation's list)
        with pytest.raises(InstrumentError, match="-222"):
            b.set_source("pin:PA1", v.Waveform("sine", 6e7, 3.3, 1.65))
        if name == "hmf":
            with pytest.raises(Unsupported):
                b.set_source("pin:PA1", v.Waveform("dc", offset_v=1.0))
    assert writes(b, name)[-1] == off           # off again on close


# -- scopes -------------------------------------------------------------------------

SCOPES = {
    # name: (the channel's setup writes it must send, horizontal write)
    "rtb": ["CHAN1:STAT ON", "PROB1:SET:ATT:MAN 10", "CHAN1:SCAL 0.5",
            "CHAN1:POS 0", "CHAN1:OFFS 0", "CHAN1:COUP DCLimit",
            "CHAN1:BAND FULL", "TIM:RANG 0.001", "TRIG:A:MODE AUTO",
            "FORM REAL,32;:FORM:BORD LSBF", "SING;*OPC"],
    "rtm": ["CHAN1:STAT ON", "PROB1:SET:ATT:MAN 10", "CHAN1:SCAL 0.5",
            "TIM:RANG 0.001", "SING;*OPC"],
    "mxo": ["CHAN1:STAT ON", "PROB1:SET:ATT:MAN 10", "CHAN1:COUP DCLimit",
            "TIM:RANG 0.001", "TRIG:MODE AUTO", "FORM REAL,32", "SING;*OPC"],
    # The MSO54 found a 10x probe on CH1 itself: no external attenuation
    "mso5": ["DISplay:WAVEView1:CH1:STATE ON", "CH1:PROBEFunc:EXTAtten 1",
             "CH1:SCAle 0.5", "CH1:POSition 0", "CH1:OFFSet 0",
             "CH1:COUPling DC", "CH1:BANdwidth FULl",
             "HORizontal:SCAle 0.0001", "TRIGger:A:MODe AUTO",
             "ACQuire:STOPAfter SEQuence;:ACQuire:STATE ON"],
    "mso2": ["DISplay:WAVEView1:CH1:STATE ON", "CH1:PROBEFunc:EXTAtten 10",
             "CH1:SCAle 0.5", "HORizontal:SCAle 0.0001"],
    # 15 horizontal divisions (HORizontal:DIVisions?): 1 ms -> 100 us/div
    "tbs2": ["SELect:CH1 ON", "CH1:PRObe:GAIN 0.1", "CH1:SCAle 0.5",
             "HORizontal:MAIn:SCAle 0.0001",
             "ACQuire:STOPAfter SEQuence;:ACQuire:STATE ON"],
    # 20 divisions: 1 ms -> 50 us/div
    "tbs1": ["SELect:CH1 ON", "CH1:PRObe:GAIN 0.1",
             "HORizontal:MAIn:SCAle 5e-05"],
}


def scope_bench(name):
    return bench(name, wiring={"pin:PB3": {"to": f"{name}.CH1", "probe": 10}})


@pytest.mark.parametrize("name", list(SCOPES))
def test_scope_capture(name):
    with scope_bench(name) as b:
        cap = b.capture_analog(["pin:PB3"], 1e-3, setups={
            "pin:PB3": ChannelSetup(range_v=4.0)})
        tr = cap.traces["pin:PB3"]
        assert len(tr.codes) == 1000
        assert tr.dt_s == pytest.approx(1e-6)
        assert sorted({round(x, 2) for x in tr.values}) == [0.0, 3.3]
        # 25 % high, the first rising edge at sample 75
        assert sum(1 for x in tr.values if x > 1.6) == 250
        assert tr.values[74] < 1.6 < tr.values[75]
        assert tr.t0_s == pytest.approx(-5e-4, abs=1e-8)
        w = writes(b, name)
        assert all(x in w for x in SCOPES[name]), \
            [x for x in SCOPES[name] if x not in w]
        # The bench computes from the capture what the scope does not
        m = b.measure("pin:PB3", "duty", capture=cap)
        assert m.method == "computed" and m.value == pytest.approx(0.25,
                                                                   abs=0.01)


@pytest.mark.parametrize("name,setup", [
    ("rtb", ["TRIG:A:SOUR CH1", "TRIG:A:EDGE:SLOP POSitive",
             "TRIG:A:LEV1:VAL 1.65", "TRIG:A:MODE NORMal"]),
    ("mxo", ["TRIG:EVEN1:SOUR C1", "TRIG:EVEN1:EDGE:SLOP POSitive",
             "TRIG:EVEN1:LEV1:VAL 1.65", "TRIG:MODE NORMal"]),
    ("mso5", ["TRIGger:A:EDGE:SOUrce CH1", "TRIGger:A:EDGE:SLOpe RISe",
              "TRIGger:A:LEVel:CH1 1.65", "TRIGger:A:MODe NORMal"]),
    ("tbs2", ["TRIGger:A:EDGE:SOUrce CH1", "TRIGger:A:EDGE:SLOpe RISe",
              "TRIGger:A:LEVel:CH1 1.65", "TRIGger:A:MODe NORMal"]),
])
def test_scope_edge_trigger(name, setup):
    with scope_bench(name) as b:
        cap = b.capture_analog(["pin:PB3"], 1e-3, setups={
            "pin:PB3": ChannelSetup(range_v=4.0)},
            trigger=v.Trigger("pin:PB3", "rising", 1.65))
        assert cap.meta["instruments"][name]["timeline_offset_s"] == 0.0
        w = writes(b, name)
        assert all(x in w for x in setup), [x for x in setup if x not in w]


def test_scope_settings_it_cannot_make():
    with scope_bench("tbs2") as b:
        with pytest.raises(Unsupported, match="either"):    # RISe|FALL only
            b.capture_analog(["pin:PB3"], 1e-3,
                             trigger=v.Trigger("pin:PB3", "either", 1.65))
        with pytest.raises(Unsupported, match="coupling"):
            b.capture_analog(["pin:PB3"], 1e-3, setups={
                "pin:PB3": ChannelSetup(coupling="lf-reject")})
    with scope_bench("rtb") as b:
        # A volts/div the instrument refuses: its error queue says -113
        with pytest.raises(InstrumentError, match="-113"):
            b.capture_analog(["pin:PB3"], 1e-3, setups={
                "pin:PB3": ChannelSetup(range_v=0.16)})
    with scope_bench("mso5") as b:
        with pytest.raises(InstrumentError, match="-113"):
            b.capture_analog(["pin:PB3"], 1e-3, setups={
                "pin:PB3": ChannelSetup(range_v=0.16)})


def test_mso_probe_found_by_the_scope_must_agree():
    # CH2 of the simulated MSO54 identifies no probe: the bench file's 10x
    # goes in as external attenuation. CH1 has a 10x probe: a bench file
    # saying 1x is refused.
    with bench("mso5", wiring={"pin:PB3": {"to": "mso5.CH1", "probe": 1},
                               "pin:PB4": {"to": "mso5.CH2", "probe": 10}}) as b:
        with pytest.raises(InstrumentError, match="10x probe, the bench "
                                                  "file says 1x"):
            b.start_analog(["pin:PB3"], 1e-3)
        b.instruments["mso5"].start_analog(
            {"CH2": ChannelSetup(probe=10)}, duration_s=1e-3)
        w = writes(b, "mso5")
        assert w[w.index("DISplay:WAVEView1:CH2:STATE ON") + 1] == \
            "CH2:PROBEFunc:EXTAtten 10"


def test_scope_measurements():
    with scope_bench("rtb") as b:
        f = b.measure("pin:PB3", "frequency")
        assert f.value == 1e4 and f.method == "instrument" and f.unit == "Hz"
        assert b.measure("pin:PB3", "duty").value == pytest.approx(0.25)
        # NAN from the scope: computed from a capture instead, and said so
        rt = b.measure("pin:PB3", "rise_time", duration_s=1e-3)
        assert rt.method == "computed" and "NAN" in rt.note
    with scope_bench("tbs2") as b:
        assert b.measure("pin:PB3", "frequency").value == 1e4
        assert b.measure("pin:PB3", "vmax").value == 3.3
        rt = b.measure("pin:PB3", "rise_time", duration_s=1e-3)
        assert rt.method == "computed" and "9.9e+37" in rt.note
    # No instrument measurements on the MSO and MXO model files
    with scope_bench("mso5") as b:
        assert v.MEASURE not in b.instruments["mso5"].capabilities()
        m = b.measure("pin:PB3", "frequency", duration_s=1e-3)
        assert m.method == "computed" and m.value == pytest.approx(1e4,
                                                                   rel=0.01)


def test_scope_errors_after_the_read_are_checked():
    # The Tektronix event queue is read with *ESR?;:ALLEv? after the setup
    # and after the waveform read; the R&S one with SYST:ERR?
    with scope_bench("tbs1") as b:
        b.capture_analog(["pin:PB3"], 1e-3)
        qs = [e["command"] for e in b.audit.entries if e["kind"] == "query"]
        assert qs.count("*ESR?;:ALLEv?") >= 2

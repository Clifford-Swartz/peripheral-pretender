# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The value brands' model files and drivers against simulated instruments
(pyvisa-sim, tools/bench/sim/value-*.yaml): RIGOL MSO5000, DHO800/900,
DP800, DP700, DM3058, DG800; Siglent SDS2000X Plus generation, SDS1000X-E,
SPD3303X, SDM3055, SDG2000X; OWON SPE. Each: identify and discover, every
capability its model claims, limits and refusals, and outputs off on
open, close and error. None of this has met a real instrument."""

import struct
from pathlib import Path

import pytest

pytest.importorskip("pyvisa")
pytest.importorskip("pyvisa_sim")

from tools.bench import (Bench, ChannelSetup, InstrumentError, SafetyError,
                         Waveform)
from tools.bench import benchfile
from tools.bench.capabilities import NotMeasurable, Unsupported
from tools.bench.drivers.scpi import discover_visa
from tools.bench.drivers.siglent import SiglentSds, SiglentSds1000xe, number_in

ROOT = Path(__file__).resolve().parents[2]


def sim(brand):
    return str(ROOT / "tools" / "bench" / "sim" / f"value-{brand}.yaml") + "@sim"


MSO = "USB0::0x1AB1::0x0515::MS5A000000001::0::INSTR"
DHO = "USB0::0x1AB1::0x044C::DHO9A000000001::0::INSTR"
DP832 = "USB0::0x1AB1::0x0E11::DP8C000000001::0::INSTR"
DP711 = "ASRL7::INSTR"
DM3058 = "USB0::0x1AB1::0x0C94::DM3A000000001::0::INSTR"
DG832 = "USB0::0x1AB1::0x0643::DG80000000001::0::INSTR"
SDS = "USB0::0xF4EC::0x1011::SDS2PCBX000001::0::INSTR"
SDSE = "USB0::0xF4EC::0xEE38::SDS1EDEX000001::0::INSTR"
SPD = "USB0::0x0483::0x7540::SPD3XAAA000001::0::INSTR"
SDM = "USB0::0xF4EC::0xEE3A::SDM35XXX000001::0::INSTR"
SDG = "USB0::0xF4EC::0x1102::SDG2XCAX000001::0::INSTR"
SPE = "ASRL4::INSTR"


# The bench tests' own board: the AVR64EA48's pads and no power block,
# so the bench file's limits alone apply (tests/bench/conftest.py)
pytestmark = pytest.mark.usefixtures("bench_test_board")


def spec(inst, wiring, limits=None, **over):
    d = {"schema": "pp-bench/1", "name": "sim", "board": "bench-test",
         "instruments": inst, "wiring": wiring, "limits": limits or {},
         "safety": {"approval": "none"}}
    d.update(over)
    return benchfile.parse(d)


def one(iid, model, resource, brand, **opts):
    return {iid: {"model": model, "resource": resource,
                  "visa_backend": sim(brand), **opts}}


def sent(b, inst, kind="write"):
    return [e["command"] for e in b.audit.entries
            if e["instrument"] == inst and e["kind"] == kind]


# -- discovery ------------------------------------------------------------------

@pytest.mark.parametrize("brand,expect", [
    ("rigol", {MSO: "rigol-mso5000", DHO: "rigol-dho800", DP832: "rigol-dp800",
               DP711: "rigol-dp700", DM3058: "rigol-dm3058",
               DG832: "rigol-dg800"}),
    ("siglent", {SDS: "siglent-sds", SDSE: "siglent-sds1000x-e",
                 SPD: "siglent-spd3303x", SDM: "siglent-sdm3055",
                 SDG: "siglent-sdg"}),
    ("owon", {SPE: "owon-spe"})])
def test_discovery_picks_each_model_file(brand, expect):
    found = {d["resource"]: d.get("model") for d in discover_visa(sim(brand))}
    assert found == expect


# -- RIGOL scopes: MSO5000 and DHO800/900 on the DS1000Z driver ------------------

@pytest.mark.parametrize("model,res,bw", [("rigol-mso5000", MSO, 1e8),
                                          ("rigol-dho800", DHO, 2.5e8)])
def test_rigol_scope_capture_and_measure(model, res, bw):
    s = spec(one("scope", model, res, "rigol"),
             {"pin:PB3": {"to": "scope.CH1", "probe": 10}})
    with Bench(s) as b:
        d = b.describe()["instruments"]["scope"]
        assert d["limits"]["scope:CH1"]["bandwidth_hz"] == bw
        cap = b.capture_analog(["pin:PB3"], 1.1e-3,
                               setups={"pin:PB3": ChannelSetup(range_v=4.0)})
        tr = cap.traces["pin:PB3"]
        assert len(tr.codes) == 1000 and tr.dt_s == 1e-6
        assert set(round(x, 2) for x in tr.values) == {0.0, 3.28}
        assert tr.bandwidth_hz == bw
        w = sent(b, "scope")
        # 10 horizontal divisions (the DS1000Z has 12: 1e-4 there)
        assert ":TIMebase:MAIN:SCALe 0.0002" in w
        assert ":CHANnel1:PROBe 10" in w and ":CHANnel1:SCALe 0.5" in w
        assert b.measure("pin:PB3", "frequency").value == 1e4
        rt = b.measure("pin:PB3", "rise_time", duration_s=1e-3)
        assert rt.method == "computed" and "9.9e+37" in rt.note
        # duty is not in these tables (unit not stated): computed
        assert b.measure("pin:PB3", "duty", capture=cap).value == \
            pytest.approx(0.25, abs=0.01)


def test_rigol_scope_raw_batches_and_a_refused_setting():
    s = spec(one("scope", "rigol-dho800", DHO, "rigol", waveform_mode="raw"),
             {"pin:PB3": "scope.CH1"})
    with Bench(s) as b:
        b.capture_analog(["pin:PB3"], 1e-3)
        # RAW: one batch of the 1000 points (raw_batch 100 000)
        assert sent(b, "scope")[-3:] == [":WAVeform:FORMat BYTE",
                                         ":WAVeform:STARt 1",
                                         ":WAVeform:STOP 1000"]
        with pytest.raises(InstrumentError, match="-113"):
            b.capture_analog(["pin:PB3"], 1e-3, setups={
                "pin:PB3": ChannelSetup(coupling="lf-reject")})


# -- RIGOL DP800: three channels ---------------------------------------------------------

def dp832(limits=None):
    return spec(one("psu", "rigol-dp800", DP832, "rigol"),
                {"rail:3V3": "psu.CH1", "rail:5V": "psu.CH3"},
                limits if limits is not None else
                {"rail:3V3": {"min_v": 0, "max_v": 3.6, "max_a": 0.1},
                 "rail:5V": {"min_v": 0, "max_v": 5.5, "max_a": 0.5}})


def test_dp832_open_arm_set_read_close():
    with Bench(dp832()) as b:
        d = b.describe()["instruments"]["psu"]
        assert d["identity"]["model"] == "DP832"
        assert d["limits"]["supply:CH3"]["max_v"] == 5.0
        assert sent(b, "psu")[:4] == ["*CLS", ":OUTPut CH1,OFF",
                                      ":OUTPut CH2,OFF", ":OUTPut CH3,OFF"]
        b.arm("rail:3V3")
        assert sent(b, "psu")[-2:] == [":OUTPut:OVP:VALue CH1,3.600",
                                       ":OUTPut:OVP CH1,ON"]
        b.set_supply("rail:3V3", 3.3, 0.05, on=True)
        w = sent(b, "psu")
        i = w.index(":OUTPut CH1,ON")
        assert w[i - 2:i] == [":SOURce1:CURRent 0.0500", ":SOURce1:VOLTage 3.300"]
        r = b.read_supply("rail:3V3")         # :OUTPut? CH1 -> ON
        assert r["on"] is True and r["voltage"]["value"] == 3.3
        assert r["current"]["value"] == 0.012
    assert sent(b, "psu")[-3:] == [":OUTPut CH1,OFF", ":OUTPut CH2,OFF",
                                   ":OUTPut CH3,OFF"]


def test_dp832_limits_first_then_the_instrument():
    with Bench(dp832()) as b:
        b.arm("rail:5V")
        n = len(sent(b, "psu"))
        with pytest.raises(SafetyError, match="outside 0..5.5 V"):
            b.set_supply("rail:5V", 6.0, 0.1)
        assert len(sent(b, "psu")) == n
        # Within the bench's 5.5 V but above what CH3 takes (5.3 V, :APPLy
        # range): the DP832 itself refuses (-222)
        with pytest.raises(InstrumentError, match="-222"):
            b.set_supply("rail:5V", 5.4, 0.1)
    # A limit far above CH3's range: arming fails on the instrument's own
    # OVP, and the output stays disarmed
    with Bench(dp832({"rail:5V": {"max_v": 8, "max_a": 0.5},
                      "rail:3V3": {"max_v": 3.6, "max_a": 0.1}})) as b:
        with pytest.raises(InstrumentError, match="OVP:VALue CH3,8.000"):
            b.arm("rail:5V")
        assert "rail:5V" not in b.guard.armed


def test_dp832_error_turns_outputs_off():
    b = Bench(dp832())
    with pytest.raises(RuntimeError):
        with b:
            b.arm("rail:3V3")
            b.set_supply("rail:3V3", 3.3, 0.05, on=True)
            raise RuntimeError("the session failed")
    assert ":OUTPut CH1,OFF" in sent(b, "psu")[-3:] and not b.is_open


# -- RIGOL DP700 on a serial port ---------------------------------------------------------

def test_dp711_on_a_serial_port():
    s = spec(one("psu", "rigol-dp700", DP711, "rigol", baud_rate=19200),
             {"rail:5V": "psu.CH1"},
             {"rail:5V": {"min_v": 0, "max_v": 5.5, "max_a": 0.2}})
    with Bench(s) as b:
        inst = b.instruments["psu"]
        assert inst.transport.inst.baud_rate == 19200     # the bench file's
        assert sent(b, "psu")[:2] == ["*CLS", ":OUTPut:STATe CH1,OFF"]
        b.arm("rail:5V")
        b.set_supply("rail:5V", 5.0, 0.1, on=True)
        assert b.read_supply("rail:5V")["voltage"]["value"] == 5.0
        assert inst.model.limit("supply", "CH1", "max_v") == 30.0
    assert sent(b, "psu")[-1] == ":OUTPut:STATe CH1,OFF"


# -- RIGOL DM3058 ---------------------------------------------------------------------------

def dm():
    return spec(one("dmm", "rigol-dm3058", DM3058, "rigol"),
                {"rail:3V3": "dmm.1"})


def test_dm3058_readings_and_ranges():
    with Bench(dm()) as b:
        assert sent(b, "dmm")[:2] == ["CMDSET RIGOL", "*CLS"]
        m = b.dmm("rail:3V3", "voltage_dc")
        assert m.value == pytest.approx(3.300012) and m.unit == "V"
        assert sent(b, "dmm")[-2:] == [":FUNCtion:VOLTage:DC", ":MEASure AUTO"]
        b.dmm("rail:3V3", "voltage_dc", 3.3)        # 20 V range, index 2
        assert sent(b, "dmm")[-1] == ":MEASure:VOLTage:DC 2"
        assert b.measure("rail:3V3", "voltage_dc").method == "instrument"
        assert b.dmm("rail:3V3", "frequency").value == 1e4
        with pytest.raises(Unsupported, match="no range"):
            b.dmm("rail:3V3", "frequency", 100)
        with pytest.raises(InstrumentError, match="above the largest"):
            b.dmm("rail:3V3", "voltage_dc", 1500)
        assert ":MEASure:VOLTage:DC 4" not in sent(b, "dmm")
        b.dmm("rail:3V3", "resistance", 1500)       # 2 kohm, index 1
        assert sent(b, "dmm")[-2:] == [":FUNCtion:RESistance",
                                       ":MEASure:RESistance 1"]
        # The simulated meter has no AC current function: it refuses (-113)
        with pytest.raises(InstrumentError, match="-113"):
            b.dmm("rail:3V3", "current_rms")


# -- RIGOL DG800 ---------------------------------------------------------------------------

def dg(limits=None):
    return spec(one("gen", "rigol-dg800", DG832, "rigol"), {"pin:PB3": "gen.CH1"},
                limits or {"pin:PB3": {"min_v": 0, "max_v": 3.6}})


def test_dg832_waveforms_highz_and_output():
    with Bench(dg()) as b:
        assert sent(b, "gen")[:3] == ["*CLS", ":OUTPut1:STATe OFF",
                                      ":OUTPut2:STATe OFF"]
        b.arm("pin:PB3")
        b.set_source("pin:PB3", Waveform("square", 1000, 3.3, 1.65, 0.25),
                     on=True)
        assert sent(b, "gen")[-4:] == [
            ":OUTPut1:LOAD INFinity", ":SOURce1:APPLy:SQUare 1000,3.3,1.65,0",
            ":SOURce1:FUNCtion:SQUare:DCYCle 25", ":OUTPut1:STATe ON"]
        assert b.instruments["gen"].source_output("CH1") is True   # "ON"
        b.set_source("pin:PB3", Waveform("dc", offset_v=1.2))
        assert sent(b, "gen")[-1] == ":SOURce1:APPLy:DC 1,1,1.2"
        n = len(sent(b, "gen"))
        with pytest.raises(SafetyError):
            b.set_source("pin:PB3", Waveform("square", 1000, 5.0, 2.5))
        assert len(sent(b, "gen")) == n
        # 20 MHz is above the DG832's square range: the instrument refuses
        with pytest.raises(InstrumentError, match="-222"):
            b.set_source("pin:PB3", Waveform("square", 2e7, 3.3, 1.65))
    assert sent(b, "gen")[-2:] == [":OUTPut1:STATe OFF", ":OUTPut2:STATe OFF"]


# -- Siglent SDS2000X Plus generation ----------------------------------------------------------

def test_sds_plus_capture_scaled_by_the_descriptor():
    s = spec(one("scope", "siglent-sds", SDS, "siglent"),
             {"pin:PB3": {"to": "scope.CH1", "probe": 10}})
    with Bench(s) as b:
        assert b.describe()["instruments"]["scope"]["identity"]["model"] == \
            "SDS2104X Plus"
        cap = b.capture_analog(["pin:PB3"], 1.1e-3,
                               setups={"pin:PB3": ChannelSetup(range_v=4.0)})
        tr = cap.traces["pin:PB3"]
        # code * vdiv * probe / code_per_div - voffset: 21 * 0.5 * 10 / 32
        assert len(tr.codes) == 1000 and set(tr.codes) == {0, 21}
        assert set(round(x, 5) for x in tr.values) == {0.0, 3.28125}
        assert tr.dt_s == 2.0 ** -19
        assert tr.t0_s == pytest.approx(-1e-3)      # -tdiv * 10 / 2
        w = sent(b, "scope")
        for line in (":CHANnel1:PROBe VALue,1.00E+01", ":CHANnel1:SCALe 5.00E-01",
                     ":CHANnel1:COUPling DC", ":CHANnel1:BWLimit FULL",
                     ":TIMebase:SCALe 2.00E-04", ":TRIGger:MODE SINGle",
                     ":WAVeform:WIDTh BYTE"):
            assert line in w
        m = b.measure("pin:PB3", "frequency")
        assert m.value == 1e4 and m.method == "instrument"
        assert sent(b, "scope")[-4:] == [
            ":MEASure ON", ":MEASure:MODE SIMPle", ":MEASure:SIMPle:SOURce C1",
            ":MEASure:SIMPle:ITEM FREQ,ON"]
        with pytest.raises(Unsupported, match="lf-reject"):
            b.capture_analog(["pin:PB3"], 1e-3, setups={
                "pin:PB3": ChannelSetup(coupling="lf-reject")})


def wavedesc(**v):
    d = bytearray(346)
    d[0:8] = b"WAVEDESC"
    struct.pack_into("<f", d, 0x9c, v.get("vdiv", 1.0))
    struct.pack_into("<f", d, 0xa0, v.get("voffset", 0.0))
    struct.pack_into("<f", d, 0xa4, v.get("code_per_div", 30.0))
    struct.pack_into("<h", d, 0xac, v.get("adc_bit", 8))
    struct.pack_into("<f", d, 0xb0, v.get("interval", 2e-10))
    struct.pack_into("<d", d, 0xb4, v.get("delay", 1.72e-8))
    struct.pack_into("<f", d, 0x148, v.get("probe", 1.0))
    return bytes(d)


def test_sds_descriptor_and_codes_as_the_guide_gives_them():
    # The guide's worked example: 10 V/div, offset 14.5 V, code "F5"
    d = SiglentSds.descriptor(wavedesc(vdiv=10.0, voffset=14.5))
    assert d["code_per_div"] == 30.0 and d["adc_bit"] == 8
    assert d["delay"] == pytest.approx(1.72e-8)
    code = SiglentSds.codes(b"\xf5", 8)[0]
    assert code == -11
    assert code * d["vdiv"] / d["code_per_div"] - d["voffset"] == \
        pytest.approx(-18.167, abs=1e-3)
    # 12-bit words, LSB first, left-aligned: "0x90 0x35" -> 0x359 -> 857
    assert SiglentSds.codes(b"\x90\x35", 12) == [857]
    assert SiglentSds.codes(b"\xf0\xff", 12) == [-1]
    with pytest.raises(InstrumentError, match="WAVEDESC"):
        SiglentSds.descriptor(b"#garbage")


# -- Siglent SDS1000X-E -------------------------------------------------------------------------

def test_sds1000xe_capture_and_measure():
    s = spec(one("scope", "siglent-sds1000x-e", SDSE, "siglent"),
             {"pin:PB3": "scope.CH1"})
    with Bench(s) as b:
        assert sent(b, "scope")[0] == "CHDR OFF"
        cap = b.capture_analog(["pin:PB3"], 1.1e-3,
                               setups={"pin:PB3": ChannelSetup(range_v=8.0)})
        tr = cap.traces["pin:PB3"]
        # code * vdiv / 25 - voffset at 1 V/div: codes 0 and 82
        assert len(tr.codes) == 1400
        assert set(round(x, 2) for x in tr.values) == {0.0, 3.28}
        assert tr.dt_s == 1e-6 and tr.t0_s == pytest.approx(-7e-4)
        w = sent(b, "scope")
        for line in ("C1:TRA ON", "C1:ATTN 1", "C1:VDIV 1.00E+00V",
                     "C1:CPL D1M", "BWL C1,OFF", "TDIV 1.00E-04S"):
            assert line in w
        assert w[-2:] == ["TRMD SINGLE", "ARM"]
        assert b.measure("pin:PB3", "frequency").value == 1e4
        rt = b.measure("pin:PB3", "rise_time", duration_s=1e-3)
        assert rt.method == "computed" and "****" in rt.note
    # The guide's rule for codes above 127 (its example: FC -> -3)
    assert SiglentSds1000xe.codes(bytes([0xFC, 0x02])) == [-3, 2]
    assert number_in("C1:VDIV 5.00E-01V") == 0.5
    assert number_in("1.00E+09Sa/s") == 1e9
    assert number_in("C1:PAVA FREQ,1.00E+03Hz") == 1e3


# -- Siglent SPD3303X -----------------------------------------------------------------------------

def spd(limits=None):
    return spec(one("psu", "siglent-spd3303x", SPD, "siglent"),
                {"rail:3V3": "psu.CH1"},
                limits or {"rail:3V3": {"min_v": 0, "max_v": 3.6, "max_a": 0.1}})


def test_spd3303x_status_bits_set_and_verify():
    with Bench(spd()) as b:
        assert sent(b, "psu")[:2] == ["OUTPut CH1,OFF", "OUTPut CH2,OFF"]
        inst = b.instruments["psu"]
        # SYSTem:STATus? 0x0224: bit 4 (CH1) clear, bit 5 (CH2) set
        assert inst.supply_output("CH1") is False
        assert inst.supply_output("CH2") is True
        n = len(sent(b, "psu"))
        b.arm("rail:3V3")                     # no OVP/OCP commands: none sent
        assert len(sent(b, "psu")) == n
        b.set_supply("rail:3V3", 3.3, 0.05, on=True)
        w = sent(b, "psu")
        i = w.index("OUTPut CH1,ON")
        assert w[i - 2:i] == ["CH1:CURRent 0.050", "CH1:VOLTage 3.300"]
        q = sent(b, "psu", "query")
        assert "CH1:VOLTage?" in q and "CH1:CURRent?" in q   # read back
        assert b.read_supply("rail:3V3")["voltage"]["value"] == 3.3
    assert sent(b, "psu")[-2:] == ["OUTPut CH1,OFF", "OUTPut CH2,OFF"]


def test_spd3303x_refuses_above_its_range():
    with Bench(spd({"rail:3V3": {"max_v": 40, "max_a": 0.1}})) as b:
        b.arm("rail:3V3")
        with pytest.raises(InstrumentError, match="-222"):
            b.set_supply("rail:3V3", 33.0, 0.05)


# -- Siglent SDM3055 -------------------------------------------------------------------------------

def test_sdm3055_ranges_round_up_and_overload():
    s = spec(one("dmm", "siglent-sdm3055", SDM, "siglent"), {"rail:3V3": "dmm.1"})
    with Bench(s) as b:
        assert b.dmm("rail:3V3", "voltage_dc").value == pytest.approx(3.300012)
        assert b.dmm("rail:3V3", "voltage_dc", 3.3).value == pytest.approx(3.300012)
        assert sent(b, "dmm", "query")[-2:] == ["MEAS:VOLT:DC? AUTO",
                                                "MEAS:VOLT:DC? 20"]
        assert b.dmm("rail:3V3", "current_dc", 0.015).value == 0.012
        assert sent(b, "dmm", "query")[-1] == "MEAS:CURR:DC? 0.02"
        with pytest.raises(NotMeasurable, match="overload"):
            b.dmm("rail:3V3", "voltage_dc", 0.1)
        with pytest.raises(InstrumentError, match="above the largest"):
            b.dmm("rail:3V3", "voltage_dc", 2000)


# -- Siglent SDG ------------------------------------------------------------------------------------

def sdg(limits=None):
    return spec(one("gen", "siglent-sdg", SDG, "siglent"),
                {"pin:PB3": "gen.CH1", "pin:PB4": "gen.CH2"},
                limits or {"pin:*": {"min_v": -20, "max_v": 20}})


def test_sdg_waveform_read_back_and_output():
    with Bench(sdg()) as b:
        assert sent(b, "gen")[:2] == ["C1:OUTP OFF", "C2:OUTP OFF"]
        b.arm("pin:PB3")
        b.set_source("pin:PB3", Waveform("square", 1000, 3.3, 1.65, 0.25),
                     on=True)
        assert sent(b, "gen")[-3:] == [
            "C1:OUTP LOAD,HZ",
            "C1:BSWV WVTP,SQUARE,FRQ,1000,AMP,3.3,OFST,1.65,DUTY,25",
            "C1:OUTP ON"]
        assert "C1:BSWV?" in sent(b, "gen", "query")
        assert b.instruments["gen"].source_output("CH1") is True
        # The SDG drops an amplitude it cannot make; the read-back sees it
        with pytest.raises(InstrumentError, match="did not apply AMP"):
            b.set_source("pin:PB3", Waveform("square", 1000, 30, 0, 0.5))
        with pytest.raises(Unsupported, match="dc"):
            b.set_source("pin:PB3", Waveform("dc", offset_v=1))
        # CH2 is at 50 ohm: amplitudes would not be what the bench checked
        b.arm("pin:PB4")
        with pytest.raises(InstrumentError, match="not HighZ"):
            b.set_source("pin:PB4", Waveform("sine", 1000, 1))
    assert sent(b, "gen")[-2:] == ["C1:OUTP OFF", "C2:OUTP OFF"]


# -- OWON SPE -----------------------------------------------------------------------------------------

def spe(limits=None):
    return spec(one("psu", "owon-spe", SPE, "owon", baud_rate=115200),
                {"rail:5V": "psu.1"},
                limits or {"rail:5V": {"min_v": 0, "max_v": 5.5, "max_a": 1.0}})


def test_owon_spe_without_an_error_queue_reads_back():
    with Bench(spe()) as b:
        d = b.describe()["instruments"]["psu"]
        assert d["limits"]["supply:1"]["max_v"] == 60.0
        assert d["limits"]["supply:1"]["max_a"] == 10.0
        assert b.instruments["psu"].transport.inst.baud_rate == 115200
        assert sent(b, "psu") == ["OUTP 0"]
        b.arm("rail:5V")
        assert sent(b, "psu")[-1] == "VOLT:LIM 5.500"
        assert "VOLT:LIM?" in sent(b, "psu", "query")
        b.set_supply("rail:5V", 5.0, 0.5, on=True)
        assert b.read_supply("rail:5V")["on"] is True        # OUTP? -> 1
    assert sent(b, "psu")[-1] == "OUTP 0"
    with Bench(spe({"rail:5V": {"max_v": 70, "max_a": 1.0}})) as b:
        with pytest.raises(InstrumentError, match="did not apply set_ovp"):
            b.arm("rail:5V")                  # VOLT:LIM 70 is not taken
        assert "rail:5V" not in b.guard.armed


def test_owon_spe_refused_voltage_is_caught():
    with Bench(spe({"rail:5V": {"max_v": 61, "max_a": 1.0}})) as b:
        b.arm("rail:5V")
        with pytest.raises(InstrumentError, match="did not apply set_voltage"):
            b.set_supply("rail:5V", 60.5, 0.5)

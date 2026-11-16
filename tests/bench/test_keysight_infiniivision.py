# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The Keysight InfiniiVision driver against simulated scopes (pyvisa-sim,
tools/bench/sim/keysight-infiniivision.yaml): an MSO-X 3024T and a
DSO-X 2012A. Identification and variants, the front end and time base the
driver picks, preamble scaling, MSO pod bytes to edges, measurements (and
their fallbacks), and refusals. Nothing here has met a real scope."""

from pathlib import Path

import pytest

pytest.importorskip("pyvisa")
pytest.importorskip("pyvisa_sim")

from tools.bench import (Bench, BenchError, ChannelSetup, InstrumentError,
                         Trigger, benchfile)
from tools.bench import model as models
from tools.bench.drivers.keysight_infiniivision import edges_from_bits
from tools.bench.drivers.scpi import discover_visa

ROOT = Path(__file__).resolve().parents[2]
SIM = str(ROOT / "tools" / "bench" / "sim" / "keysight-infiniivision.yaml") \
    + "@sim"
MSO = "USB0::0x2A8D::0x1766::MY00000001::0::INSTR"
DSO = "USB0::0x0957::0x1797::MY00000002::0::INSTR"


def bench(resource=MSO, wiring=None, **opts):
    return Bench(benchfile.parse({
        "schema": "pp-bench/1", "name": "ivx", "board": "ev66e56a",
        "instruments": {"scope": {"model": "keysight-infiniivision",
                                  "resource": resource, "visa_backend": SIM,
                                  **opts}},
        "wiring": wiring or {"pin:PB3": {"to": "scope.CH1", "probe": 10},
                             "pin:PC0": "scope.D1", "pin:PC1": "scope.D3"},
        "limits": {}, "safety": {"approval": "none"}}))


def writes(b):
    return [e["command"] for e in b.audit.entries
            if e["instrument"] == "scope" and e["kind"] == "write"]


def test_model_file_and_variants():
    m = models.find("keysight-infiniivision")
    assert len(m.manual) == 3
    mso = m.for_variant("MSO-X 3024T")
    assert mso.channel_ids("scope") == ["CH1", "CH2", "CH3", "CH4"]
    assert len(mso.channel_ids("logic")) == 16
    assert mso.limit("scope", "CH1", "bandwidth_hz") == 2e8
    assert mso.limit("scope", "CH1", "max_sample_rate_hz") == 5e9
    dso = m.for_variant("DSOX2012A")              # no hyphen, no space
    assert dso.channel_ids("scope") == ["CH1", "CH2"]
    assert dso.channel_ids("logic") == [] and "measure:D0" not in \
        dso.limits_json()
    assert dso.limit("scope", "CH1", "bandwidth_hz") == 1e8
    assert len(m.for_variant("MSO-X 2024A").channel_ids("logic")) == 8
    assert m.for_variant("MSO-X 4154A").limit("scope", "CH4",
                                              "bandwidth_hz") == 1.5e9
    for idn, ok in (("DSO-X 3104T", True), ("MSOX4022A", True),
                    ("DSO-X 2004A", True), ("EDUX1002G", False),
                    ("DSOX1204G", False), ("DSO-X 3024A", False)):
        assert m.matches({"manufacturer": "KEYSIGHT TECHNOLOGIES",
                          "model": idn}) is ok, idn


def test_open_identifies_and_describes():
    with bench() as b:
        d = b.describe()["instruments"]["scope"]
        assert d["identity"]["model"] == "MSO-X 3024T"
        assert set(d["capabilities"]) == {"logic", "scope", "measure"}
        assert writes(b) == ["*CLS"]                # a scope has no outputs


def test_dso_has_no_logic():
    with bench(DSO, {"pin:PB3": "scope.CH2"}) as b:
        d = b.describe()["instruments"]["scope"]
        assert "logic" not in d["capabilities"]
        assert d["channels"]["scope"] == ["CH1", "CH2"]


def test_analog_capture_scaled_by_the_preamble():
    with bench() as b:
        cap = b.capture_analog(["pin:PB3"], 1e-3,
                               setups={"pin:PB3": ChannelSetup(range_v=4.0)})
        tr = cap.traces["pin:PB3"]
        assert len(tr.codes) == 1000 and tr.dt_s == 1e-6
        # (code - yreference) * yincrement + yorigin: codes 40 and 122
        assert sorted(set(round(x, 3) for x in tr.values)) == [0.0, 3.28]
        assert tr.bandwidth_hz == 2e8 and tr.note == ""
        w = writes(b)
        assert w[1:7] == [":CHANnel1:DISPlay ON", ":CHANnel1:PROBe 10",
                          ":CHANnel1:RANGe 5", ":CHANnel1:OFFSet 0",
                          ":CHANnel1:COUPling DC", ":CHANnel1:BWLimit 0"]
        # 1 ms over 10 divisions, starting at the (forced) trigger
        assert w[7:12] == [":TIMebase:MODE MAIN", ":TIMebase:RANGe 0.001",
                           ":TIMebase:REFerence CENTer",
                           ":TIMebase:POSition 0.0005",
                           ":TRIGger:SWEep AUTO"]
        assert ":SINGle" in w
        assert w[-4:] == [":WAVeform:SOURce CHANnel1",
                          ":WAVeform:POINts:MODE RAW",
                          ":WAVeform:FORMat BYTE", ":WAVeform:UNSigned ON"]


def test_triggered_capture_and_normal_mode():
    with bench(waveform_mode="normal") as b:
        cap = b.capture_analog(
            ["pin:PB3"], 1e-3, sample_rate_hz=1e7,
            trigger=Trigger("pin:PB3", "rising", 1.65, position=0.2))
        w = writes(b)
        assert [":TIMebase:POSition 0.0003", ":TRIGger:MODE EDGE",
                ":TRIGger:EDGE:SOURce CHANnel1",
                ":TRIGger:EDGE:SLOPe POSitive", ":TRIGger:EDGE:LEVel 1.65",
                ":TRIGger:SWEep NORMal"] == w[w.index(
                    ":TIMebase:POSition 0.0003"):w.index(":SINGle")]
        assert ":WAVeform:POINts 1000" in w
        assert cap.meta["instruments"]["scope"]["timeline_offset_s"] == 0
        # 1 MSa/s came back, 10 MSa/s was asked for: said, not hidden
        assert "below the 1e+07 asked for" in cap.traces["pin:PB3"].note


def test_mso_digital_channels_to_edges():
    with bench() as b:
        cap = b.capture_logic(["pin:PC0", "pin:PC1"], 1e-3, threshold_v=1.65)
        d1, d3 = cap.traces["pin:PC0"], cap.traces["pin:PC1"]
        # POD1 bytes: 0x7A (D1 high) for 125 points, 0x28 (D1 low) for 375
        assert d1.initial == 1 and d1.resolution_s == 1e-6
        assert [(round(t * 1e6), lv) for t, lv in d1.edges] == \
            [(-375, 0), (0, 1), (125, 0)]
        assert d3.initial == 1 and d3.edges == []      # D3 high throughout
        w = writes(b)
        assert ":DIGital1:DISPlay ON" in w and ":DIGital3:DISPlay ON" in w
        assert ":POD1:THReshold 1.65" in w and ":POD2:THReshold 1.65" not in w
        assert ":WAVeform:SOURce POD1" in w
        assert d1.level_at(50e-6) == 1 and d1.level_at(200e-6) == 0
        assert d1.t_start_s == -500e-6 and d1.t_end_s == pytest.approx(500e-6)


def test_logic_refusals():
    with bench() as b:
        with pytest.raises(InstrumentError, match="-8..\\+8"):
            b.capture_logic(["pin:PC0"], 1e-3, threshold_v=9.0)
    with bench(wiring={"pin:PC0": "scope.D16"}) as b:
        with pytest.raises(Exception, match="no logic instrument|D16"):
            b.capture_logic(["pin:PC0"], 1e-3)


def test_measurements_and_fallbacks():
    with bench() as b:
        assert b.measure("pin:PB3", "frequency").value == 2000.0
        duty = b.measure("pin:PB3", "duty")
        assert duty.method == "instrument" and duty.value == 0.25  # was 25 %
        assert b.measure("pin:PB3", "voltage_dc").value == 0.82
        assert b.measure("pin:PC0", "duty").value == 0.25          # DIGital1
        # 9.9E+37: computed from a capture instead, and said so
        rt = b.measure("pin:PB3", "rise_time", duration_s=1e-3)
        assert rt.method == "computed" and "9.9e+37" in rt.note
        q = [e["command"] for e in b.audit.entries if e["kind"] == "query"]
        assert ":MEASure:DUTYcycle? DIGital1" in q
        # A voltage on a digital channel: not the scope's to measure (never
        # asked), and edges have no volts
        n = len(b.audit.entries)
        with pytest.raises(BenchError, match="can measure vmax"):
            b.measure("pin:PC0", "vmax")
        assert not any("VMAX? DIG" in e["command"]
                       for e in b.audit.entries[n:])


def test_a_setting_the_scope_refuses():
    with bench() as b:
        with pytest.raises(InstrumentError, match="-113"):
            b.capture_analog(["pin:PB3"], 1e-3, setups={
                "pin:PB3": ChannelSetup(range_v=1e6)})     # beyond any range


def test_word_format_reads_two_bytes_a_point():
    # The sim's block is 1000 bytes: as WORD, 500 little-endian points
    with bench(waveform_format="word") as b:
        cap = b.capture_analog(["pin:PB3"], 1e-3)
        tr = cap.traces["pin:PB3"]
        assert len(tr.codes) == 500
        assert tr.codes[0] == 0x7A7A
        assert ":WAVeform:BYTeorder LSBFirst" in writes(b)


def test_edges_from_bits():
    assert edges_from_bits([0, 0, 1, 1, 0], 1.0, 0.5) == \
        (0, [(2.0, 1), (3.0, 0)])
    assert edges_from_bits([], 0.0, 1.0) == (0, [])


def test_discovery():
    found = {d["resource"]: d for d in discover_visa(SIM)}
    assert found[MSO]["driver"] == "keysight-infiniivision"
    assert found[DSO]["model"] == "keysight-infiniivision"

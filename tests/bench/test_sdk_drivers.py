# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The vendor-SDK drivers against fake SDKs (tests/bench/fakes_sdk.py):
Digilent WaveForms, Joulescope, Nordic PPK2, and the programmers (pyOCD,
pymcuprog, MPLAB IPECMD/MDB, J-Link). No SDK and no hardware is needed;
nothing here touches a real instrument or board.

Each driver is checked for: identify and discovery, every capability its
model claims, refusals (the device's own ranges, the bench's limits), and
safety (outputs off on open, close and error; a programmer touches only
the board its bench entry names, only as allowed, only in program flash;
a missing SDK is a clean InstrumentError)."""

import struct
import sys

import pytest

from fakes_sdk import (FakeBackend, FakeDwf, FakeJLinkModule,
                       FakeJoulescope, FakeJsDevice, FakePpk2Port, FakePyocd,
                       FakeRunner, fake_pymcuprog, ppk2_word)
from tools.bench import (Bench, ChannelSetup, DigitalTrace, InstrumentError,
                         SafetyError, Unsupported, Waveform)
from tools.bench import benchfile, model, registry
from tools.bench import vocabulary as v
from tools.bench.drivers import ppk2 as ppk2_mod
from tools.bench.drivers.digilent import DigilentWaveforms
from tools.bench.drivers.jlink import JLinkProbe
from tools.bench.drivers.joulescope import Joulescope
from tools.bench.drivers.mplab_cli import MplabCli
from tools.bench.drivers.ppk2 import Ppk2
from tools.bench.drivers.programmer import image_ranges, outside
from tools.bench.drivers.pymcuprog_nedbg import PymcuprogNedbg
from tools.bench.drivers.pyocd_probe import PyocdProbe

BOARD = "bench-test"
# The bench tests' own board: the AVR64EA48's pads and no power block,
# so the bench file's limits alone apply (tests/bench/conftest.py)
pytestmark = pytest.mark.usefixtures("bench_test_board")


def bench(instruments, wiring, limits=None, built=None, approval="none"):
    spec = benchfile.parse({
        "schema": "pp-bench/1", "name": "sdk", "board": BOARD,
        "instruments": instruments, "wiring": wiring,
        "limits": limits or {}, "safety": {"approval": approval}})
    return Bench(spec, instruments=built)


def api_names(b, inst):
    return [e["command"] for e in b.audit.entries if e["instrument"] == inst]


# -- Digilent WaveForms -----------------------------------------------------------------

def ad(lib=None, **options):
    lib = lib or FakeDwf()
    m = model.find("digilent-analog-discovery")
    return lib, DigilentWaveforms("ad", model=m, lib=lib,
                                  options={"serial": "210321ABCDEF",
                                           **options})


AD_ENTRY = {"model": "digilent-analog-discovery", "serial": "210321ABCDEF"}
AD_LIMITS = {"rail:3V3": {"min_v": 0, "max_v": 3.6, "max_a": 0.2},
             "pin:*": {"min_v": -0.3, "max_v": 3.6}}


def test_digilent_identifies_and_turns_everything_off_on_open_and_close():
    lib, inst = ad()
    b = bench({"ad": AD_ENTRY}, {"pin:PA0": "ad.CH1", "rail:3V3": "ad.V+"},
              AD_LIMITS, {"ad": inst})
    with b:
        d = b.describe()["instruments"]["ad"]
        assert d["identity"] == {"manufacturer": "Digilent",
                                 "model": "Analog Discovery 2",
                                 "serial": "SN:210321ABCDEF", "firmware": ""}
        assert d["channels"]["scope"] == ["CH1", "CH2"]
        assert d["channels"]["supply"] == ["V+", "V-"]   # not the USB monitor
        assert "W1" in d["channels"]["source"] and "15" in d["channels"]["source"]
        # shut the instruments down if the process dies with it open
        assert ("FDwfDeviceParamSet", 7, 4, 2) in lib.calls
        assert lib.master == 0 and not lib.aout[0]["on"]
        assert ("FDwfAnalogOutIdleSet", 7, 0, 0) in lib.calls
    assert lib.names()[-1] == "FDwfDeviceClose"


def test_digilent_wrong_model_and_missing_sdk_are_clean_errors(monkeypatch):
    lib = FakeDwf(name="Digital Discovery", devid=4)
    _, inst = ad(lib)
    with pytest.raises(InstrumentError, match="is not a"):
        inst.open()
    _, inst = ad(FakeDwf(), serial="NOPE")
    with pytest.raises(InstrumentError, match="found Analog Discovery 2"):
        inst.open()

    def no_lib(name):
        raise OSError(f"could not find {name}")
    monkeypatch.setattr("ctypes.cdll.LoadLibrary", no_lib)
    inst = DigilentWaveforms("ad", options={})
    with pytest.raises(InstrumentError, match="WaveForms runtime"):
        inst.open()


def test_digilent_wavegen_into_the_scope():
    lib, inst = ad()
    b = bench({"ad": AD_ENTRY}, {"pin:PA0": "ad.W1", "pin:PA1": "ad.CH1"},
              AD_LIMITS, {"ad": inst})
    with b:
        b.arm("pin:PA0")
        b.set_source("pin:PA0", Waveform("sine", 1000.0, 3.0, 1.6), on=True)
        assert lib.aout[0] == dict(on=True, func=1, freq=1000.0, amp=1.5,
                                   offset=1.6, sym=50.0)
        cap = b.capture_analog(["pin:PA1"], 0.002, sample_rate_hz=1e6)
        tr = cap.traces["pin:PA1"]
        assert tr.dt_s == pytest.approx(1e-6) and len(tr.codes) == 2000
        assert max(tr.values) == pytest.approx(3.1, abs=0.01)
        assert min(tr.values) == pytest.approx(0.1, abs=0.01)
        vpp = b.measure("pin:PA1", "vpp", capture=cap)
        assert vpp.value == pytest.approx(3.0, abs=0.02)
        # a 10x probe: the range is set at the input, values at the tip
        inst.start_analog({"CH1": ChannelSetup(range_v=20.0, probe=10)},
                          duration_s=0.001)
        assert lib.args("FDwfAnalogInChannelRangeSet")[-1] == (7, 0, 2.0)
        tip = inst.fetch_analog()["CH1"]
        assert max(tip.values) == pytest.approx(31.0, abs=0.1)
        # the device's own ranges: 6 V peak is beyond the 5 V it reports
        with pytest.raises(InstrumentError, match="outside the device"):
            inst.set_waveform("W1", Waveform("sine", 1e3, 12.0, 0.0))
        with pytest.raises(SafetyError, match="outside"):  # the bench's limit
            b.set_source("pin:PA0", Waveform("square", 1e3, 5.0, 2.5))
        b.disarm("pin:PA0")
        assert not lib.aout[0]["on"]


def test_digilent_scope_buffer_and_trigger():
    lib, inst = ad()
    with bench({"ad": AD_ENTRY}, {"pin:PA1": "ad.CH1"}, AD_LIMITS,
               {"ad": inst}) as b:
        cap = b.capture_analog(["pin:PA1"], 0.01, sample_rate_hz=10e6)
        tr = cap.traces["pin:PA1"]
        assert len(tr.codes) == 8192 and "does not fit" in tr.note
        b.capture_analog(["pin:PA1"], 0.001, sample_rate_hz=1e6,
                         trigger=v.Trigger("pin:PA1", "falling", 1.0, 0.25))
        assert ("FDwfAnalogInTriggerSourceSet", 7, 2) in lib.calls
        assert ("FDwfAnalogInTriggerConditionSet", 7, 1) in lib.calls
        pos = lib.args("FDwfAnalogInTriggerPositionSet")[-1][1]
        assert pos == pytest.approx(0.25 * 0.001)     # from the middle


def test_digilent_logic_capture_and_pattern_loopback():
    lib, inst = ad(logic_high_v=3.3)
    entry = {**AD_ENTRY, "logic_high_v": 3.3}
    with bench({"ad": entry}, {"pin:PA0": "ad.0", "pin:PA3": "ad.3"},
               AD_LIMITS, {"ad": inst}) as b:
        cap = b.capture_logic(["pin:PA0"], 0.004, sample_rate_hz=1e6)
        f = b.measure("pin:PA0", "frequency", capture=cap)
        assert f.value == pytest.approx(1000.0, rel=1e-3)
        assert cap.traces["pin:PA0"].resolution_s == pytest.approx(1e-6)
        # DIO 3 drives a 2 kHz square; DigitalIn sees it on the same pin
        b.arm("pin:PA3")
        b.set_source("pin:PA3", Waveform("square", 2000.0, 3.3, 1.65),
                     on=True)
        assert lib.dout[3]["enabled"] and lib.dout_running
        cap = b.capture_logic(["pin:PA3"], 0.004, sample_rate_hz=1e6)
        f = b.measure("pin:PA3", "frequency", capture=cap)
        assert f.value == pytest.approx(2000.0, rel=1e-3)
        with pytest.raises(Unsupported, match="square"):
            inst.set_waveform("3", Waveform("sine", 1e3, 3.3, 1.65))
        # a pattern: bits LSB first, one per resolution step
        pat = DigitalTrace(0, [(1e-6, 1), (3e-6, 0), (4e-6, 1)], 0.0, 8e-6,
                           resolution_s=1e-6)
        b.set_pattern("pin:PA3", pat, repeat=True, on=True)
        d3 = lib.dout[3]
        assert d3["type"] == 1 and d3["count"] == 8 and d3["div"] == 100
        assert d3["data"] == bytes([0b11110110])
        b.disarm("pin:PA3")
        assert not lib.dout[3]["enabled"] and not lib.dout_running
        assert ("FDwfDigitalOutIdleSet", 7, 3, 3) in lib.calls   # Z


def test_digilent_pattern_needs_a_known_logic_level():
    lib, inst = ad()
    with bench({"ad": AD_ENTRY}, {"pin:PA3": "ad.3"}, AD_LIMITS,
               {"ad": inst}) as b:
        b.arm("pin:PA3")
        with pytest.raises(SafetyError, match="logic-high"):
            b.set_pattern("pin:PA3", DigitalTrace(0, [], 0.0, 1e-3))


def test_digilent_supply_limits_and_current():
    lib, inst = ad()
    with bench({"ad": AD_ENTRY}, {"rail:3V3": "ad.V+"}, AD_LIMITS,
               {"ad": inst}) as b:
        b.arm("rail:3V3")
        # V+ has no current-limit setting: refused unless the file says so
        with pytest.raises(InstrumentError, match="no_current_limit_ok"):
            b.set_supply("rail:3V3", 3.3, 0.1, on=True)
        assert lib.supply("V+") == (False, None)
    lib, inst = ad(no_current_limit_ok=True)
    with bench({"ad": AD_ENTRY}, {"rail:3V3": "ad.V+"},
               {"rail:3V3": {"min_v": 0, "max_v": 6, "max_a": 0.2}},
               {"ad": inst}) as b:
        b.arm("rail:3V3")
        b.set_supply("rail:3V3", 3.3, 0.1, on=True)
        assert lib.supply("V+") == (True, 3.3)
        r = b.read_supply("rail:3V3")
        assert r["on"] and r["voltage"]["value"] == pytest.approx(3.3)
        with pytest.raises(Unsupported, match="current"):
            inst.measure_current("V+")
        # inside the bench's 6 V, outside the device's 5 V: refused
        with pytest.raises(InstrumentError, match="outside the device"):
            b.set_supply("rail:3V3", 5.5, 0.1)
        assert lib.supply("V+") == (True, 3.3)
        assert any("not enforced" in c for c in api_names(b, "ad"))
    assert lib.supply("V+")[0] is False       # off at close


def test_digilent_supply_with_a_current_node_sets_it():
    lib, inst = ad(FakeDwf(current_node=True))
    with bench({"ad": AD_ENTRY}, {"rail:3V3": "ad.V+"}, AD_LIMITS,
               {"ad": inst}) as b:
        b.arm("rail:3V3")
        b.set_supply("rail:3V3", 3.0, 0.15, on=True)
        assert lib.aio_values[(0, 2)] == pytest.approx(0.15)


def test_digilent_ramp_from_zero_is_refused_not_jumped():
    lib, inst = ad(no_current_limit_ok=True)
    spec = benchfile.parse({
        "schema": "pp-bench/1", "board": BOARD, "instruments": {"ad": AD_ENTRY},
        "wiring": {"rail:3V3": "ad.V+"}, "limits": AD_LIMITS,
        "safety": {"approval": "none", "ramp_v_per_s": 100}})
    with Bench(spec, instruments={"ad": inst}) as b:
        b.guard.sleep = lambda s: None
        b.arm("rail:3V3")
        with pytest.raises(InstrumentError, match="0 V"):
            b.set_supply("rail:3V3", 3.3, 0.1, on=True)
        assert lib.supply("V+")[0] is False


def test_digilent_sdk_error_message_surfaces_and_all_off_goes_on():
    lib, inst = ad()
    with bench({"ad": AD_ENTRY}, {"pin:PA1": "ad.CH1"}, AD_LIMITS,
               {"ad": inst}) as b:
        lib.fail["FDwfAnalogInConfigure"] = "device busy"
        with pytest.raises(InstrumentError, match="device busy"):
            b.capture_analog(["pin:PA1"], 0.001)
        lib.fail = {"FDwfAnalogOutConfigure": "gone"}
        problems = b.all_off()
        assert problems and "gone" in problems[0]
        assert ("FDwfDigitalOutConfigure", 7, 0) in lib.calls  # others still off


def test_digital_discovery_model():
    m = model.find("digilent-digital-discovery")
    assert m.raw["pattern_first"] == 24 and v.SCOPE not in m.capabilities
    assert m.matches({"manufacturer": "Digilent", "model": "Digital Discovery"})
    lib = FakeDwf(name="Digital Discovery", devid=4)
    inst = DigilentWaveforms("dd", model=m, lib=lib, options={})
    inst.open()
    assert inst.channels(v.SOURCE)[0] == "24"     # DigitalOut 0 is DIO 24
    assert inst.channels(v.LOGIC) == [str(i) for i in range(16)]  # as reported
    inst.close()


# -- Joulescope ---------------------------------------------------------------------------

JS_ENTRY = {"model": "joulescope", "serial": "2345"}


def js(dev=None, **options):
    dev = dev or FakeJsDevice()
    sdk = FakeJoulescope([dev])
    return dev, sdk, Joulescope("js", model=model.find("joulescope"), sdk=sdk,
                                options={"serial": "2345", **options})


def test_joulescope_opens_without_changing_the_device_then_switches_off():
    dev, sdk, inst = js()
    with bench({"js": JS_ENTRY}, {"rail:3V3": ["js.OUT", "js.current"]},
               AD_LIMITS, {"js": inst}) as b:
        assert sdk.scans == ["ignore"] and ("open", "restore") in dev.calls
        # the bench turned the pass-through off: the board is disconnected
        assert dev.params["i_range"] == "off"
        assert b.describe()["instruments"]["js"]["identity"]["model"] == "js220"
    assert dev.calls[-1] == ("close",)


def test_joulescope_supply_measure_and_capture():
    dev, sdk, inst = js(no_current_limit_ok=True)
    with bench({"js": JS_ENTRY},
               {"rail:3V3": ["js.OUT", "js.current", "js.voltage"]},
               AD_LIMITS, {"js": inst}) as b:
        b.arm("rail:3V3")
        b.set_supply("rail:3V3", 3.3, 0.1, on=True)
        assert dev.params["i_range"] == "auto"
        i = b.measure("rail:3V3", "current_dc")
        assert i.value == pytest.approx(0.0125, rel=1e-3) and i.unit == "A"
        u = b.measure("rail:3V3", "voltage_dc")
        assert u.value == pytest.approx(3.3, rel=1e-3)
        rms = inst.measure("current", "current_rms")
        assert rms.value > i.value
        cap = b.capture_analog(["rail:3V3"], 0.5)
        tr = cap.traces["rail:3V3"]
        assert tr.unit == "A" and len(tr.codes) == 500
        assert ("start", 0.5) in dev.calls
        with pytest.raises(Unsupported):
            inst.start_analog({"current": ChannelSetup()}, duration_s=0.1,
                              trigger=v.Trigger("current"))
        with pytest.raises(Unsupported):
            inst.measure("voltage", "current_dc")


def test_joulescope_current_limit_refused_and_measure_only_mode(monkeypatch):
    dev, sdk, inst = js()
    with bench({"js": JS_ENTRY}, {"rail:3V3": "js.OUT"}, AD_LIMITS,
               {"js": inst}) as b:
        b.arm("rail:3V3")
        with pytest.raises(InstrumentError, match="limits none"):
            b.set_supply("rail:3V3", 3.3, 0.1, on=True)
        assert dev.params["i_range"] == "off"
    dev, sdk, inst = js(power_switch=False)
    with bench({"js": JS_ENTRY}, {"rail:3V3": "js.current"}, AD_LIMITS,
               {"js": inst}) as b:
        assert dev.params["i_range"] == "auto"      # never touched
        assert inst.channels(v.SUPPLY) == []
    monkeypatch.setitem(sys.modules, "joulescope", None)
    with pytest.raises(InstrumentError, match="pip install joulescope"):
        Joulescope("js", options={}).open()


# -- Nordic PPK2 --------------------------------------------------------------------------

PPK_ENTRY = {"model": "nordic-ppk2", "serial": "C4A1B2C3D4E5"}
PPK_LIMITS = {"rail:VDD": {"min_v": 0, "max_v": 6.0, "max_a": 0.5}}


def ppk(port=None, **options):
    port = port or FakePpk2Port()
    return port, Ppk2("ppk", model=model.find("nordic-ppk2"), port=port,
                      options=options)


def test_ppk2_open_reads_metadata_only_then_turns_off():
    port, inst = ppk()
    with bench({"ppk": PPK_ENTRY}, {"rail:VDD": "ppk.VOUT"}, PPK_LIMITS,
               {"ppk": inst}) as b:
        assert port.commands() == ["19", "0c 00"]
        assert inst.mods["r"][0] == 1000.0 and inst.meta["hw"] == 9173.0
        assert b.describe()["instruments"]["ppk"]["identity"]["model"] == "PPK2"
    assert port.commands()[-1] == "0c 00" and port.closed


def test_ppk2_source_mode_supply():
    port, inst = ppk(no_current_limit_ok=True)
    with bench({"ppk": PPK_ENTRY}, {"rail:VDD": "ppk.VOUT"}, PPK_LIMITS,
               {"ppk": inst}) as b:
        b.arm("rail:VDD")
        b.set_supply("rail:VDD", 3.3, 0.1, on=True)
        # source mode, 3300 mV big-endian, DUT power on (the bench sets the
        # voltage again after turning on: its ramp, here one step)
        assert port.commands()[2:] == ["11 02", "0d 0c e4", "0c 01",
                                       "0d 0c e4"]
        assert b.read_supply("rail:VDD")["voltage"]["value"] == 3.3
        with pytest.raises(InstrumentError, match="0.8..5.0"):
            b.set_supply("rail:VDD", 5.5, 0.1)
        assert "0d 15 7c" not in port.commands()     # 5500 mV never sent
        assert inst.supply_output("VOUT")
    port, inst = ppk()
    with bench({"ppk": PPK_ENTRY}, {"rail:VDD": "ppk.VOUT"}, PPK_LIMITS,
               {"ppk": inst}) as b:
        b.arm("rail:VDD")
        with pytest.raises(InstrumentError, match="no current-limit"):
            b.set_supply("rail:VDD", 3.3, 0.1, on=True)
        assert "0c 01" not in port.commands()


def test_ppk2_ampere_mode_sends_no_voltage():
    port, inst = ppk(mode="ampere", no_current_limit_ok=True)
    with bench({"ppk": PPK_ENTRY}, {"rail:VDD": "ppk.VOUT"}, PPK_LIMITS,
               {"ppk": inst}) as b:
        b.arm("rail:VDD")
        b.set_supply("rail:VDD", 3.0, 0.1, on=True)
        assert port.commands()[2:] == ["11 01", "0c 01"]


def test_ppk2_current_and_logic_from_one_stream():
    port, inst = ppk()
    with bench({"ppk": PPK_ENTRY}, {"rail:VDD": "ppk.current",
                                    "pin:PA0": "ppk.D0"}, PPK_LIMITS,
               {"ppk": inst}) as b:
        x = 1000 * 4 * (1.8 / 163840) / 1000.0
        expect = x * (x + 1)                    # UG*(x*(GS*x+GI)+S*V+I)
        m = b.measure("rail:VDD", "current_dc")
        assert m.value == pytest.approx(expect) and m.unit == "A"
        b.start_logic(["pin:PA0"], 0.01)
        b.start_analog(["rail:VDD"], 0.01)
        logic = b.fetch_logic()
        analog = b.fetch_analog()
        assert port.commands().count("06") == 2     # one stream per capture
        tr = analog.traces["rail:VDD"]
        assert len(tr.codes) == 1000 and tr.unit == "A"
        f = b.measure("pin:PA0", "frequency", capture=logic)
        assert f.value == pytest.approx(1000.0, rel=1e-3)
        with pytest.raises(Unsupported):
            inst.start_logic(["D0"], duration_s=0.01, sample_rate_hz=1e6)


def test_ppk2_decode_reports_lost_samples():
    port, inst = ppk(FakePpk2Port(drop_after=100))
    with bench({"ppk": PPK_ENTRY}, {"rail:VDD": "ppk.current"}, PPK_LIMITS,
               {"ppk": inst}) as b:
        tr = b.capture_analog(["rail:VDD"], 0.005).traces["rail:VDD"]
        assert "5 samples lost" in tr.note
    data = b"".join(ppk2_word(4000, 2, k, 0).to_bytes(4, "little")
                    for k in range(3))
    cur, logic, lost = ppk2_mod.decode(data, ppk2_mod.modifiers({}), 3300)
    x = 16000 * (1.8 / 163840) / 10.15
    assert cur[0] == pytest.approx(x * (x + 1)) and lost == 0


def test_ppk2_without_pyserial_is_a_clean_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "serial", None)
    with pytest.raises(InstrumentError, match="pip install pyserial"):
        Ppk2("ppk", options={"port": "COM99"}).open()


# -- programmers: the image check ----------------------------------------------------------

def hexfile(path, records):
    """Intel hex with data records [(address, bytes)] (type 04 for >64 K)."""
    lines, base = [], None
    for addr, data in records:
        if addr >> 16 != base:
            base = addr >> 16
            body = bytes([2, 0, 0, 4, base >> 8, base & 0xFF])
            lines.append(":" + (body + bytes([-sum(body) & 0xFF])).hex().upper())
        body = bytes([len(data), (addr >> 8) & 0xFF, addr & 0xFF, 0]) + data
        lines.append(":" + (body + bytes([-sum(body) & 0xFF])).hex().upper())
    lines.append(":00000001FF")
    path.write_text("\n".join(lines) + "\n", encoding="ascii")
    return path


def arm_elf(path, segments):
    """A minimal 32-bit little-endian Arm ELF with PT_LOAD segments."""
    phoff, n = 52, len(segments)
    data_off = phoff + 32 * n
    head = b"\x7fELF\x01\x01\x01" + bytes(9) + struct.pack(
        "<HHIIIIIHHHHHH", 2, 40, 1, segments[0][0] | 1, phoff, 0, 0, 52, 32,
        n, 0, 0, 0)
    ph, blob = b"", b""
    for addr, data in segments:
        ph += struct.pack("<8I", 1, data_off + len(blob), addr, addr,
                          len(data), len(data), 5, 4)
        blob += data
    path.write_bytes(head + ph + blob)
    return path


def test_image_ranges_from_hex_and_elf(tmp_path):
    h = hexfile(tmp_path / "a.hex", [(0x1000, b"\x01" * 16),
                                     (0x1010, b"\x02" * 16),
                                     (0x820000, b"\xff")])
    assert image_ranges(h) == [(0x1000, 0x1020), (0x820000, 0x820001)]
    e = arm_elf(tmp_path / "a.elf", [(0x1000, b"\x00" * 64)])
    assert image_ranges(e) == [(0x1000, 0x1040)]
    assert outside([(0, 0x20), (0x30, 0x40)], [(0x10, 0x35)]) == \
        [(0, 0x10), (0x35, 0x40)]


# -- pyOCD ---------------------------------------------------------------------------------

def pyocd_probe(fake=None, preflight=None, **options):
    fake = fake or FakePyocd()
    opts = {"serial": "ATML3203081800001234", "target": "pic32cm5164jh01100",
            "allow": ["program", "reset", "run", "halt"], **options}
    return fake, PyocdProbe("prog", options=opts,
                            session_factory=fake.factory,
                            probe_lister=fake.lister,
                            file_programmer=fake.file_programmer,
                            preflight=preflight)


def jh01_preflight(user_row0=0xB15088FB, secured=False):
    from harness.silicon import NvmProtection, Preflight

    def pf(sess):
        return Preflight("ATML3203081800001234", did=0x11070006,
                         protection=NvmProtection((user_row0, 0xFFFFF8BB),
                                                  secured))
    return pf


PROG_ENTRY = {"driver": "pyocd", "serial": "ATML3203081800001234"}


def test_pyocd_programs_only_as_allowed(tmp_path):
    fake, prog = pyocd_probe(preflight=jh01_preflight())
    img = arm_elf(tmp_path / "hello.elf", [(0x1000, b"\x00" * 256)])
    with bench({"prog": PROG_ENTRY}, {"target": "prog"}, built={"prog": prog},
               approval="arm") as b:
        d = b.describe()["instruments"]["prog"]
        assert d["identity"]["serial"] == "ATML3203081800001234"
        with pytest.raises(SafetyError, match="not armed"):
            b.program(img)
        assert fake.sessions == []                  # nothing was touched
        with b.guard.approving(lambda c: True):
            b.arm("target")
        b.program(img)
        serial, opts = fake.sessions[0]
        assert serial == "ATML3203081800001234"
        assert opts["auto_unlock"] is False and opts["connect_mode"] == "attach"
        assert fake.programmed == [(str(img), "elf", {
            "chip_erase": "sector", "smart_flash": True})]
        assert fake.target.calls == ["reset_and_halt", "reset_and_halt"]
        b.run()
        b.halt()
        b.reset(halt=True)
        assert fake.target.calls[2:] == ["resume", "halt", "reset_and_halt"]
        with pytest.raises(Unsupported, match="never erases"):
            prog.erase()
    assert fake.closed == 1


def test_pyocd_refuses_bootprot_user_row_and_secured(tmp_path):
    # BOOTPROT 0xB protects 0x0-0xFFF: an image at 0 is refused
    fake, prog = pyocd_probe(preflight=jh01_preflight())
    prog.open()
    img0 = arm_elf(tmp_path / "zero.elf", [(0x0, b"\x00" * 64)])
    with pytest.raises(SafetyError, match="BOOTPROT"):
        prog.program(img0)
    assert fake.programmed == []
    # the user row (0x804000) is outside the boot flash: refused
    userrow = hexfile(tmp_path / "ur.hex", [(0x1000, b"\x00" * 4),
                                            (0x804000, b"\xff" * 8)])
    with pytest.raises(SafetyError, match="outside the program flash"):
        prog.program(userrow)
    fake, prog = pyocd_probe(preflight=jh01_preflight(secured=True))
    prog.open()
    with pytest.raises(SafetyError, match="secured"):
        prog.program(arm_elf(tmp_path / "a.elf", [(0x1000, b"\x00" * 64)]))
    assert fake.programmed == []


def test_pyocd_needs_serial_allow_and_a_known_family(tmp_path):
    img = arm_elf(tmp_path / "a.elf", [(0x1000, b"\x00" * 64)])
    fake, prog = pyocd_probe(serial="")
    prog.open()
    with pytest.raises(SafetyError, match="names no serial"):
        prog.program(img)
    fake, prog = pyocd_probe(allow=["reset"])
    prog.open()
    with pytest.raises(SafetyError, match="does not allow program"):
        prog.program(img)
    fake, prog = pyocd_probe(serial="OTHER")
    with pytest.raises(InstrumentError, match="no tool with serial OTHER"):
        prog.open()
    fake, prog = pyocd_probe(target="atsame51j20a")
    prog.open()
    with pytest.raises(SafetyError, match="protection_check"):
        prog.program(img)
    fake, prog = pyocd_probe(target="atsame51j20a", protection_check="none")
    prog.open()
    prog.program(img)
    assert len(fake.programmed) == 1
    with pytest.raises(InstrumentError, match="erase is never allowed"):
        pyocd_probe(allow=["program", "erase"])


# -- pymcuprog ------------------------------------------------------------------------------

def nano(**options):
    FakeBackend.instances.clear()
    opts = {"serial": "MCHP3290021800001234", "device": "avr64ea48",
            "allow": ["program", "reset", "run"], **options}
    return PymcuprogNedbg("nano", options=opts, sdk=fake_pymcuprog())


def test_pymcuprog_programs_flash_only_and_signs_off(tmp_path):
    prog = nano()
    img = hexfile(tmp_path / "hello.hex", [(0x0, b"\x0c\x94" * 8)])
    prog.open()
    prog.program(img)
    be = FakeBackend.instances[0]
    assert [c[0] for c in be.calls] == ["connect_to_tool", "start_session",
                                        "erase", "write_hex_to_target",
                                        "verify_hex"]
    assert be.calls[2] == ("erase", "flash", None)      # never a chip erase
    prog.run()
    assert be.calls[-1] == ("release_from_reset",)
    with pytest.raises(Unsupported, match="cannot halt"):
        prog.halt()
    prog.close()
    assert be.calls[-1] == ("disconnect_from_tool",)


def test_pymcuprog_refuses_fuses_and_lockbits_before_connecting(tmp_path):
    prog = nano()
    prog.open()
    fuses = hexfile(tmp_path / "fuses.hex", [(0x0, b"\x00" * 4),
                                             (0x820000, b"\x00" * 9)])
    with pytest.raises(SafetyError, match="outside the program flash"):
        prog.program(fuses)
    assert FakeBackend.instances == []                  # no tool contact
    with pytest.raises(InstrumentError, match="Intel hex"):
        prog.program(tmp_path / "x.elf")


def test_pymcuprog_verify_failure_and_close_after_error(tmp_path):
    prog = nano()
    prog.open()
    prog.backend = FakeBackend()
    prog.backend.verify_ok = False
    with pytest.raises(InstrumentError, match="did not verify"):
        prog.program(hexfile(tmp_path / "a.hex", [(0x0, b"\x00" * 4)]))
    prog.close()
    names = [c[0] for c in prog.backend.calls]
    assert names[-2:] == ["end_session", "disconnect_from_tool"]


def test_pymcuprog_missing_sdk_is_clean(monkeypatch):
    monkeypatch.setitem(sys.modules, "pymcuprog", None)
    monkeypatch.setitem(sys.modules, "pymcuprog.backend", None)
    with pytest.raises(InstrumentError, match="pip install pymcuprog"):
        PymcuprogNedbg("n", options={"serial": "X"}).open()


# -- MPLAB IPECMD / MDB --------------------------------------------------------------------

def mplab(runner=None, **options):
    runner = runner or FakeRunner()
    opts = {"serial": "BUR123456789", "tool": "PK5", "part": "16F18446",
            "flash": [[0, 0x8000]], "allow": ["program", "run", "reset"],
            "ipecmd": "ipecmd.exe", "mdb": "mdb.bat", **options}
    return runner, MplabCli("pk", options=opts, runner=runner)


def test_ipecmd_program_memory_only_never_erase(tmp_path):
    runner, prog = mplab()
    prog.open()
    assert runner.cmds[0] == ["ipecmd.exe", "-T"]
    img = hexfile(tmp_path / "app.hex", [(0x0, b"\x00" * 32)])
    prog.program(img)
    cmd = runner.cmds[-1]
    assert cmd == ["ipecmd.exe", "-P16F18446", "-TPPK5", "-TSBUR123456789",
                   f"-F{img}", "-MP"]
    assert "-E" not in cmd and "-OL" not in cmd     # held in reset
    prog.run()
    assert runner.cmds[-1][-1] == "-OL"
    with pytest.raises(Unsupported):
        prog.halt()


def test_ipecmd_refuses_config_words_and_reports_failure(tmp_path):
    runner, prog = mplab()
    prog.open()
    cfg = hexfile(tmp_path / "cfg.hex", [(0x0, b"\x00" * 4),
                                         (0x1000E, b"\xff\x3f")])
    with pytest.raises(SafetyError, match="outside"):
        prog.program(cfg)
    assert len(runner.cmds) == 1                    # only the tool list
    runner.code = 7
    with pytest.raises(InstrumentError, match="exit 7"):
        prog.program(hexfile(tmp_path / "a.hex", [(0x0, b"\x00" * 4)]))
    runner2, prog2 = mplab(FakeRunner(tools="1) PICkit 5 S.No: BUR999\n"))
    with pytest.raises(InstrumentError, match="no tool with serial"):
        prog2.open()


def test_mdb_program_script(tmp_path):
    runner, prog = mplab(via="mdb", mdb_tool="PICkit5", device="PIC16F18446")
    prog.open()
    img = hexfile(tmp_path / "app.hex", [(0x0, b"\x00" * 4)])
    prog.program(img)
    script = runner.scripts[0]
    assert "hwtool PICkit5 -p <sn>BUR123456789" in script
    assert script.startswith("device PIC16F18446\n") and "quit" in script
    runner.mdb_out = "Program failed.\n"
    with pytest.raises(InstrumentError, match="did not report success"):
        prog.program(img)
    with pytest.raises(Unsupported):
        prog.run()


# -- J-Link ---------------------------------------------------------------------------------

def test_jlink_programs_inside_flash_and_never_erases(tmp_path):
    sdk = FakeJLinkModule()
    prog = JLinkProbe("jl", sdk=sdk, options={
        "serial": "123456789", "device": "ATSAME51J20A",
        "flash": [[0, 0x100000]], "allow": ["program", "run", "halt"]})
    prog.open()
    img = arm_elf(tmp_path / "a.elf", [(0x4000, b"\x00" * 64)])
    prog.program(img)
    assert sdk.names() == ["open", "set_tif", "connect", "flash_file",
                           "reset"]
    assert sdk.calls[0] == ("open", ("serial_no", 123456789))
    prog.run()
    prog.halt()
    assert sdk.names()[-2:] == ["restart", "halt"]
    with pytest.raises(SafetyError, match="does not allow reset"):
        prog.reset()
    bad = arm_elf(tmp_path / "b.elf", [(0x00804000, b"\x00" * 4)])
    with pytest.raises(SafetyError, match="outside"):
        prog.program(bad)
    prog.close()
    nof = JLinkProbe("jl", sdk=sdk, options={"serial": "123456789",
                                             "allow": ["program"]})
    nof.open()
    with pytest.raises(SafetyError, match="give the flash ranges"):
        nof.program(img)


# -- registry and discovery ------------------------------------------------------------------

def test_registry_lists_the_sdk_drivers():
    found = {d["name"]: d for d in registry.list_drivers()}
    for name, caps in {"digilent-waveforms": {"scope", "logic", "source",
                                              "supply"},
                       "joulescope": {"scope", "measure", "supply"},
                       "ppk2": {"scope", "measure", "logic", "supply"},
                       "pyocd": {"programmer"}, "pymcuprog": {"programmer"},
                       "mplab": {"programmer"}, "jlink": {"programmer"}
                       }.items():
        assert set(found[name]["capabilities"]) == caps, name
        assert "error" not in found[name]


def test_sdk_discovery_reports_each_driver_alone(monkeypatch):
    from tools.bench.drivers import (digilent, jlink, ppk2, pymcuprog_nedbg,
                                     pyocd_probe)
    monkeypatch.setattr(digilent, "load_library", lambda: FakeDwf())
    monkeypatch.setattr(pyocd_probe, "list_probes",
                        lambda: [("ATML1", "EDBG")])
    monkeypatch.setitem(sys.modules, "joulescope", None)
    # the rest list nothing here (no real USB enumeration in tests)
    for mod in (jlink, ppk2, pymcuprog_nedbg):
        monkeypatch.setattr(mod, "discover", lambda: [])
    errors = {}
    found = registry.discover_drivers(errors)
    kinds = {d["kind"]: d for d in found}
    assert kinds["digilent"]["model"] == "digilent-analog-discovery"
    assert kinds["pyocd"]["serial"] == "ATML1"
    assert "pip install joulescope" in errors["joulescope"]
    out = registry.discover(visa=False, saleae=False, sigrok=False, sdk=True)
    assert "sdk" in out and "joulescope" in out["errors"]
    assert "sdk" not in registry.discover(visa=False, saleae=False,
                                          sigrok=False)


# -- the real SDKs' API, where installed (no device is opened) ----------------------------

def test_pyocd_api_the_driver_calls():
    pytest.importorskip("pyocd")
    import inspect
    from pyocd.core.helpers import ConnectHelper
    from pyocd.core.memory_map import MemoryMap
    from pyocd.core.target import Target
    from pyocd.flash.file_programmer import FileProgrammer
    params = inspect.signature(ConnectHelper.session_with_chosen_probe).parameters
    assert {"blocking", "unique_id", "options"} <= set(params)
    fp = inspect.signature(FileProgrammer.__init__).parameters
    assert {"chip_erase", "smart_flash"} <= set(fp)
    assert "file_format" in inspect.signature(FileProgrammer.program).parameters
    for name in ("reset_and_halt", "reset", "resume", "halt"):
        assert callable(getattr(Target, name))
    assert callable(MemoryMap.get_boot_memory)


def test_pylink_api_the_driver_calls():
    pylink = pytest.importorskip("pylink")
    if not hasattr(pylink, "JLink"):
        pytest.skip("not pylink-square")
    import inspect
    for name, args in {"open": {"serial_no"}, "set_tif": {"interface"},
                       "connect": {"chip_name", "speed"},
                       "flash_file": {"path", "addr"},
                       "reset": {"ms", "halt"}, "restart": set(),
                       "halt": set(), "close": set(),
                       "connected_emulators": set()}.items():
        params = set(inspect.signature(getattr(pylink.JLink, name)).parameters)
        assert args <= params, name
    assert hasattr(pylink.enums.JLinkInterfaces, "SWD")


def test_pymcuprog_api_the_driver_calls():
    pytest.importorskip("pymcuprog")
    from pymcuprog.backend import Backend, SessionConfig
    from pymcuprog.toolconnection import ToolUsbHidConnection  # noqa: F401
    for name in ("get_available_hid_tools", "connect_to_tool",
                 "start_session", "erase", "write_hex_to_target",
                 "verify_hex", "hold_in_reset", "release_from_reset",
                 "end_session", "disconnect_from_tool"):
        assert callable(getattr(Backend, name)), name
    assert SessionConfig("avr64ea48").device == "avr64ea48"


def test_joulescope_api_the_driver_calls():
    joulescope = pytest.importorskip("joulescope")
    assert callable(joulescope.scan)

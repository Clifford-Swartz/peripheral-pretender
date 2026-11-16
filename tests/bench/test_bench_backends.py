# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The backends that run something: the twin on a real board image (the
AVR64EA48 Curiosity Nano's hello), twin-vs-bench sessions where the bench
is a simulated analyzer fed a known waveform, Saleae Logic 2's simulated
device (skipped when Logic is not reachable), sigrok's demo driver
(skipped without sigrok-cli), and the command line."""

import json
import socket
from pathlib import Path

import pytest

from tools.bench import (Bench, DecodeStep, MeasureStep, Plan, SafetyError,
                         Session, Trigger)
from tools.bench import benchfile
from tools.bench.cli import main as cli
from tools.bench.drivers.sim import uart_edges

ROOT = Path(__file__).resolve().parents[2]
HELLO = ROOT / "firmware" / "avr-hello" / "build" / "hello.elf"
MACHINE = "avr64ea48-cnano"
# USART1 on PC0 at BAUD 116, CLK_PER 20 MHz / 6 (avr-hello; DS40002324):
# a bit is 16 * 116 / (64 * 3.333 MHz) = 8.7 us, 114942.5 baud
BIT_S = 16 * 116 / (64 * 20e6 / 6)
TEXT = b"\r\nPP avr-hello: AVR64EA48 on AVR64EA48 Curiosity Nano\r\n"


def test_auto_prefers_renode_and_reports_an_unavailable_engine(monkeypatch):
    from types import SimpleNamespace
    from tools.bench.drivers import twin_engines as engines
    from tools.bench.capabilities import InstrumentError
    monkeypatch.delenv("PP_TWIN_ENGINE", raising=False)
    monkeypatch.setattr(engines.RenodeEngine, "available", lambda self: (True, ""))
    twin = SimpleNamespace(options={}, board={})
    assert engines.choose(twin)[0].name == "renode"
    twin.board = {"engine": "qemu"}
    assert engines.choose(twin)[0].name == "qemu"
    monkeypatch.setenv("PP_TWIN_ENGINE", "renode")
    assert engines.choose(twin)[0].name == "renode"
    monkeypatch.setattr(engines.RenodeEngine, "available", lambda self: (False, "not installed"))
    monkeypatch.setattr(engines.QemuEngine, "available", lambda self: (True, ""))
    engine, reason = engines.choose(twin)
    assert engine.name == "qemu" and reason == "qemu (fallback: not installed)"
    twin.options = {"engine": "renode"}
    with pytest.raises(InstrumentError, match="the twin cannot run on renode: not installed"):
        engines.choose(twin)


@pytest.fixture(scope="module")
def console(twin):
    """The twin's console text, as the board would send it."""
    res = Session(twin=twin).run(plan())
    assert res.ok, res.report()
    return res.twin["frames"][0].data()


@pytest.fixture(scope="module")
def twin(kit_qemu):
    if not HELLO.is_file():
        pytest.skip("firmware/avr-hello/build/hello.elf not built")
    _, machines = kit_qemu(MACHINE)
    if MACHINE not in machines:
        pytest.skip(f"QEMU has no {MACHINE}")
    # These assertions measure QEMU's icount resolution and event recorder,
    # rather than the separately tested default-engine selection.
    return Bench.twin("ev66e56a", engine="qemu")


def plan(**kw):
    return Plan(capture=["pin:PC0"], duration_s=0.008, firmware=str(HELLO),
                decode=[DecodeStep("uart", {"rx": "pin:PC0"},
                                   {"baud": 115200})],
                measure=[MeasureStep("pin:PC0", "baud", rel_tol=0.005)], **kw)


def test_twin_captures_decodes_and_measures(twin):
    with twin:
        twin.arm("target")
        twin.program(HELLO)
        twin.reset(halt=True)
        twin.start_logic(["pin:PC0", "pin:PB3"], 0.008)
        twin.run()
        cap = twin.fetch_logic()
        tr = cap.traces["pin:PC0"]
        assert tr.resolution_s == pytest.approx(16e-9)     # -icount shift=4
        assert tr.t_end_s == pytest.approx(0.008)
        fr = twin.decode("uart", {"rx": "pin:PC0"}, {"baud": 115200},
                         capture=cap)
        assert fr.data().startswith(TEXT) and not fr.errors()
        baud = twin.measure("pin:PC0", "baud", capture=cap)
        assert baud.value == pytest.approx(1 / BIT_S, rel=1e-4)
        assert baud.uncertainty < 50
        # A pad as a scope sees it: ideal levels at the board's VDD
        twin.start_analog(["pin:PC0", "rail:3V3"], 0.001, sample_rate_hz=1e7)
        twin.run()
        an = twin.fetch_analog()
        assert set(round(x, 3) for x in an.traces["pin:PC0"].values) <= \
            {0.0, 3.3}
        assert "ideal" in an.traces["pin:PC0"].note
        assert an.traces["rail:3V3"].values[0] == pytest.approx(3.3)
        # A trigger on the first falling edge puts it at 0
        twin.start_logic(["pin:PC0"], 0.001, trigger=Trigger(
            "pin:PC0", "falling", position=0.1))
        twin.run()
        trig = twin.fetch_logic().traces["pin:PC0"]
        assert trig.t_start_s == pytest.approx(-1e-4)
        assert (0.0, 0) in [(round(t, 12), lv) for t, lv in trig.edges]


def test_twin_supply_is_virtual_but_guarded(twin):
    with twin:
        # The Nano Base's 3V3 is its regulator's output (board.json power)
        with pytest.raises(SafetyError, match="must not be driven"):
            twin.arm("rail:3V3")
    t = Bench.twin("ev66e56a", limits={"rail:VBUS_VIN": benchfile.Limit(
        None, None, 0.1, ["test"])})
    with t:
        t.arm("rail:VBUS_VIN")
        with pytest.raises(SafetyError, match="outside"):
            t.set_supply("rail:VBUS_VIN", 6.0, 0.05, on=True)
        with pytest.raises(SafetyError, match="above 0.1 A"):
            t.set_supply("rail:VBUS_VIN", 5.0, 0.2, on=True)
        t.set_supply("rail:VBUS_VIN", 5.0, 0.05, on=True)
        r = t.read_supply("rail:VBUS_VIN")
        assert r["on"] and r["voltage"]["method"] == "model"


def sim_bench(baud_factor: float, text: bytes) -> Bench:
    """A "bench" whose analyzer plays @text (what the twin's console said)
    at the bit time the registers give, times @baud_factor, starting at an
    arbitrary 2.3 ms after its capture starts."""
    spec = benchfile.parse({
        "schema": "pp-bench/1", "board": "ev66e56a",
        "instruments": {"la": {"driver": "sim", "sample_rate_hz": 100e6}},
        "wiring": {"pin:PC0": "la.0"}})
    b = Bench(spec)
    edges = uart_edges(text, baud_factor / BIT_S, start_s=0.0023)
    b.instruments["la"].traces["0"] = (1, edges)
    return b


def test_session_twin_vs_bench_matches(twin, console):
    res = Session(sim_bench(1.0, console), twin=twin).run(plan())
    report = res.report()
    assert res.ok, report
    e = res.comparison.edges[0]
    assert e.paired > 100 and e.max_error_s < 40e-9     # icount + sampling
    assert not e.mismatched_bits and e.bits > 500
    assert res.bench["notes"]                           # no programmer there
    assert "MATCH" in report
    json.dumps(res.to_json())


def test_session_reports_an_injected_baud_error(twin, console):
    res = Session(sim_bench(1.06, console), twin=twin).run(plan())
    assert not res.ok
    c = res.comparison
    e = c.edges[0]
    assert e.mismatched_bits and e.max_error_s > e.tolerance_s
    assert c.frames[0].mismatches                       # 6 %: garbled text
    m = c.measurements[0]
    assert not m.ok and m.bench.value == pytest.approx(1.06 / BIT_S, rel=1e-3)
    text = res.report()
    assert "DIFFER" in text and "FAIL baud pin:PC0" in text


def test_dry_run_touches_nothing_on_the_bench(twin, console):
    b = sim_bench(1.0, console)
    res = Session(b, twin=twin, dry_run=True).run(plan())
    assert res.ok and res.bench["capture"] is None and res.comparison is None
    assert not [e for e in b.audit.entries if e["kind"] == "api" and
                e["command"].startswith("start_logic")]


def test_cli_session_on_the_twin(twin, tmp_path, capsys):
    p = tmp_path / "plan.json"
    p.write_text(json.dumps(plan().to_json()))
    assert cli(["--json", "session", "twin:ev66e56a@qemu", str(p)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] and out["twin"]["frames"][0]["protocol"] == "uart"


# -- Saleae Logic 2 ------------------------------------------------------------------

def _logic_up() -> bool:
    try:
        import saleae.automation  # noqa: F401
    except ImportError:
        return False
    try:
        with socket.create_connection(("127.0.0.1", 10430), timeout=1):
            return True
    except OSError:
        return False


@pytest.mark.skipif(not _logic_up(), reason="Logic 2 automation not reachable "
                    "on 127.0.0.1:10430")
def test_saleae_simulated_device():
    """The API path end to end on a simulated Logic Pro 16 (its data is
    noise: this proves capture, export and the analyzers, not a decode)."""
    spec = benchfile.parse({
        "schema": "pp-bench/1", "board": "ev66e56a",
        "instruments": {"la": {"driver": "saleae", "device": "F4241"}},
        "wiring": {"pin:PC0": "la.0", "pin:PC1": "la.1"}})
    with Bench(spec) as b:
        assert b.describe()["instruments"]["la"]["identity"]["model"] == \
            "LOGIC_PRO_16"
        # 3 MHz is not a rate the device takes: the nearest allowed one is
        cap = b.capture_logic(["pin:PC0", "pin:PC1"], 0.01,
                              sample_rate_hz=3e6)
        tr = cap.traces["pin:PC0"]
        assert tr.edges and tr.resolution_s and tr.t_end_s > tr.t_start_s
        assert any("InvalidRequest" in str(e.get("error", "")) or
                   e["command"].startswith("start_capture")
                   for e in b.audit.entries)
        ours = b.decode("uart", {"rx": "pin:PC0"}, {"baud": 115200},
                        capture=cap)
        theirs = b.decode("uart", {"rx": "pin:PC0"}, {"baud": 115200},
                          using="instrument")
        assert theirs.decoder == "saleae" and theirs.frames and ours.frames


# -- sigrok -------------------------------------------------------------------------

def test_sigrok_demo_driver():
    from tools.instruments.wire import sigrok_cli
    if sigrok_cli() is None:
        pytest.skip("sigrok-cli not found")
    spec = benchfile.parse({
        "schema": "pp-bench/1", "board": "ev66e56a",
        "instruments": {"sr": {"driver": "sigrok", "sigrok_driver": "demo",
                               "sample_rate_hz": 1e6}},
        "wiring": {"pin:PA0": "sr.D0", "pin:PA1": "sr.D1"}})
    with Bench(spec) as b:
        cap = b.capture_logic(["pin:PA0", "pin:PA1"], 0.002)
        tr = cap.traces["pin:PA0"]
        assert tr.resolution_s == 1e-6 and len(tr.edges) > 10
        f = b.measure("pin:PA0", "frequency", capture=cap)
        assert f.value > 0 and f.unit == "Hz" and f.uncertainty
        assert any(e["kind"] == "exec" and "-d demo" in e["command"]
                   for e in b.audit.entries)
    found = __import__("tools.bench.registry", fromlist=["x"]).discover(
        visa=False, saleae=False, sigrok_drivers=["demo"])
    assert found["sigrok"][0]["sigrok_driver"] == "demo"


# -- the command line ---------------------------------------------------------------

def test_cli_lists_and_refuses(capsys):
    assert cli(["--json", "drivers"]) == 0
    names = {d["name"] for d in json.loads(capsys.readouterr().out)}
    assert {"twin", "scpi", "saleae", "sigrok"} <= names
    assert cli(["models"]) == 0
    assert "keysight-e36100b" in capsys.readouterr().out
    pytest.importorskip("pyvisa_sim")
    desk = str(ROOT / "playbooks/instruments/examples/sim-desk.yaml")
    assert cli(["supply", desk, "rail:VBUS_VIN", "--volts", "9", "--amps", "0.05",
                "--yes"]) == 2
    assert "outside" in capsys.readouterr().err
    assert cli(["--json", "supply", desk, "rail:VBUS_VIN", "--volts", "5",
                "--amps", "0.05", "--on", "--yes"]) == 0
    out = json.loads(capsys.readouterr().out)
    # The simulated supply measures 3.3 V whatever is set (scpi-pair.yaml)
    assert out["on"] and out["readback"]["voltage"]["value"] == 3.3


# -- the twin's analog co-simulation ------------------------------------------------

def test_twin_analog_from_the_cosimulation(kit_qemu):
    """rcstep on the MC00 Curiosity Pro: PB09 steps through 10 k into 1 uF
    on PB08 (firmware/hello/circuits/rcstep.cir); the twin's analog
    capture of PB08 comes from ngspice and climbs toward VDD."""
    from tools.pp_analog import ngspice
    if not ngspice.available():
        pytest.skip("ngspice not found")
    elf = ROOT / "firmware/hello/build/pic32cm_mc00_cpro/rcstep.elf"
    if not elf.is_file():
        pytest.skip(f"{elf.name} not built")
    _, machines = kit_qemu("pic32cm-mc00-cpro")
    if "pic32cm-mc00-cpro" not in machines:
        pytest.skip("QEMU has no pic32cm-mc00-cpro")
    t = Bench.twin("ev15n46a", engine="qemu", icount_shift=5,
                   circuit=str(ROOT / "firmware/hello/circuits/rcstep.cir"))
    with t:
        t.arm("target")
        t.program(elf)
        t.reset(halt=True)
        t.start_analog(["pin:PB08"], 0.5, sample_rate_hz=1000)
        t.run()
        tr = t.fetch_analog(timeout_s=120).traces["pin:PB08"]
        assert "co-simulation" in tr.note
        assert tr.values[0] < 0.1 and max(tr.values) > 1.0
        m = t.measure("pin:PB08", "voltage_dc")
        assert m.method == "model" and 0 < m.value < 3.4


# -- the twin on Renode -------------------------------------------------------------

def test_twin_on_renode_against_the_twin_on_qemu(kit_qemu):
    """The engine-neutral twin: the MC00 Curiosity Pro's blinky on Renode
    (pads sampled each 10 ms step, the console's bytes) against the same
    on QEMU as the "bench". Renode draws no frames on pads, so the console
    pad is compared as bytes and refused as a capture; LED0 is compared
    edge by edge within Renode's step."""
    from tools.bench.drivers.twin_engines import RenodeEngine
    from tools.bench.capabilities import Unsupported
    elf = ROOT / "firmware/hello/build/pic32cm_mc00_cpro/blinky.elf"
    if not elf.is_file():
        pytest.skip(f"{elf.name} not built")
    _, machines = kit_qemu("pic32cm-mc00-cpro")
    if "pic32cm-mc00-cpro" not in machines:
        pytest.skip("QEMU has no pic32cm-mc00-cpro")
    rn = Bench.twin("ev15n46a", engine="auto", renode_step_s=0.01)
    if not RenodeEngine(rn.instruments["twin"]).available()[0]:
        pytest.skip("Renode not available")
    rn = Bench.twin("ev15n46a", engine="renode", renode_step_s=0.01)
    tw = rn.instruments["twin"]
    assert tw.features["pad_waveforms"] is False
    assert tw.describe()["console_pad"] == "PA06"
    with rn:
        with pytest.raises(Unsupported, match="QEMU only"):
            rn.start_logic(["pin:PA06"], 0.1)
    q = Bench.twin("ev15n46a", engine="qemu")
    plan = Plan(capture=["pin:PA24", "pin:PA06"], duration_s=0.6,
                firmware=str(elf), align="none",
                decode=[DecodeStep("uart", {"rx": "pin:PA06"},
                                   {"baud": 115200})])
    res = Session(q, twin=rn).run(plan)
    assert res.ok, res.report()
    tf, qf = res.twin["frames"][0], res.bench["frames"][0]
    assert tf.decoder == "console" and qf.decoder == "pp"
    assert tf.text().startswith("PP blinky") and tf.data() == qf.data()
    led = res.comparison.edges[0]
    assert led.net == "pin:PA24" and led.paired >= 2
    assert res.twin["capture"].traces["pin:PA24"].resolution_s == 0.01
    assert any("console bytes" in n for n in res.twin["notes"])

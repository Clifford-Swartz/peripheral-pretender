# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""A circuit simulated alongside the twin on Renode (docs/design/analog.md
section 7): Renode's end of the co-simulation port (PP_Cosim on the PORT),
the same analog host, the same firmware and netlists as on pp-qemu.

- The PORT's side without a host: pad states, the circuit's levels.
- PP_Cosim against a host played by the test (no ngspice): what it says,
  in what order, and that its answers reach the ADC and the pads.
- firmware/hello APP=rcstep with its RC in ngspice: the analytic step
  response, and the same readings and node waveform as on pp-qemu.
- The PWM into an RC into the ADC (pwm_rc_adc on the MC00 Nano): the same
  on both engines within what their timing differs by.

Tolerances between the engines, and where they come from:

- rcstep: every reading the same millivolt (measured: all 80 equal, the
  sampled voltages within 0.13 mV); the RC's node within 1 mV on a 20 us
  grid after the step (measured 0.36 mV, at the falling edge: the two
  firmwares clear the pad 1.1 us apart, on a 0.33 mV/us slope).
- pwm_rc_adc: readings within 2 codes (measured 1: the sampled voltages
  are within 0.62 mV, an LSB is 0.81 mV), the filter's node within 2 mV
  (measured 1.2 mV). The firmware times its stages and samples with
  SysTick, whose 1 ms period is 19 ns shorter on Renode (its NVIC's, not
  ours): 24 us by the second stage, 47 us by the third, so the PWM
  restarts and the samples come that much earlier against a 33 V/s slope.
- pwm_rc (the TCC's PWM alone, no firmware in its timing): the filter's
  node within 50 uV (measured 1.1 uV over 1.4 s): where the pads move at
  the same instants, the circuit is the same.
"""

import math
import re
import socket
import struct
import threading
from pathlib import Path

import pytest

from tools.pp_analog import ngspice

ROOT = Path(__file__).resolve().parents[2]
HELLO = ROOT / "firmware" / "hello"
RCSTEP = HELLO / "build" / "pic32cm_mc00_cpro" / "rcstep.elf"
RCSTEP_CIR = HELLO / "circuits" / "rcstep.cir"
BLINKY = HELLO / "build" / "pic32cm_mc00_cpro" / "blinky.elf"
PWM = HELLO / "build" / "pic32cm_mc00_cnano" / "pwm_rc_adc.elf"
PWM_CIR = HELLO / "circuits" / "pwm_rc_adc.cir"
PWM_ONLY = HELLO / "build" / "pic32cm_mc00_cnano" / "pwm_rc.elf"
MC00, MC00_MACHINE = "ev15n46a", "pic32cm-mc00-cpro"
NANO, NANO_MACHINE = "ev10n93a", "pic32cm-mc00-cnano"
PORT_B = 0x41000080                 # PORT group 1 on the PIC32CM MC00
PB08, PB09 = 40, 41
TAU_US = (10e3 + 40) * 1e-6 * 1e6   # 10 k plus the pad's 40 ohms
SAMPLE_US = 12.8                    # tests/e2e/test_analog_twin.py

needs_ngspice = pytest.mark.skipif(not ngspice.available(),
                                   reason="ngspice not installed")


@pytest.fixture(scope="module", autouse=True)
def _renode():
    from tools.pp_renode.run import RenodeNotFound, find_renode
    try:
        find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))


def _built(elf):
    if not elf.is_file():
        pytest.skip(f"{elf} not built")
    return elf


# -- the PORT's side ---------------------------------------------------------

def test_port_states_and_the_circuits_levels():
    """PadChar names a pad's state as pp-qemu's pad observer does; Bench
    puts the circuit's levels on pads the MCU does not drive, over the
    other external drivers; with no host connected an analog input is not
    answered."""
    from tools.pp_renode.session import monitor
    out = monitor(MC00, [
        'machine LoadPlatformDescriptionFromString '
        '"cosim: Miscellaneous.PP_Cosim @ port"',
        "sysbus.port.cosim Up",                                 # 1
        f"sysbus.port PadChar {PB09}",                          # 2: z
        f"sysbus WriteDoubleWord {PORT_B + 0x08:#x} 0x200",     # DIRSET
        f"sysbus.port PadChar {PB09}",                          # 4: l
        f"sysbus WriteDoubleWord {PORT_B + 0x18:#x} 0x200",     # OUTSET
        f"sysbus.port PadChar {PB09}",                          # 6: h
        f"sysbus WriteByte {PORT_B + 0x48:#x} 0x06",    # PB08 INEN, PULLEN
        f"sysbus.port PadChar {PB08}",                          # 8: d
        f"sysbus WriteDoubleWord {PORT_B + 0x18:#x} 0x100",     # OUT: up
        f"sysbus.port PadChar {PB08}",                          # 10: u
        f"sysbus ReadDoubleWord {PORT_B + 0x20:#x}",            # 11: IN
        "sysbus.port Bench 1 0x100 0",          # the circuit holds it low
        f"sysbus ReadDoubleWord {PORT_B + 0x20:#x}",            # 13
        f"sysbus.port Drive {PB08} 1",          # a button under the bench
        f"sysbus ReadDoubleWord {PORT_B + 0x20:#x}",            # 15
        "sysbus.port Bench 1 0 0",              # the circuit lets go
        f"sysbus ReadDoubleWord {PORT_B + 0x20:#x}",            # 17
        f"sysbus.port PadChar {PB08}",                          # 18
        'sysbus.port.cosim Connect 1 "m" "c" 3300',             # 19
        "sysbus.port.cosim Stats",                              # 20
    ])
    assert out[1] == "False"
    assert [out[i] for i in (2, 4, 6, 8, 10)] == ["z", "l", "h", "d", "u"]
    # IN shows PB08 (PB09's input buffer is off): pulled up, held low by
    # the circuit, still low with the button under it, then the button's 1
    assert [int(out[i], 16) for i in (11, 13, 15, 17)] == \
        [0x100, 0, 0, 0x100]
    assert out[18] == "u"           # the state is the MCU's side of the pad
    assert "no circuit host" in out[19]
    assert out[20] == "0 0 0 0 0"


# -- PP_Cosim against a host played here ---------------------------------------

class FakeHost:
    """The analog host's side of the port, answering by rule: every sample
    reads @volts, every tick puts @inputs on the pads."""

    def __init__(self, config, volts=1.65, inputs=()):
        self.config, self.volts, self.inputs = config, volts, list(inputs)
        self.said: list[str] = []
        self.srv = socket.create_server(("127.0.0.1", 0))
        self.port = self.srv.getsockname()[1]
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _exact(self, sock, n):
        buf = b""
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError
            buf += chunk
        return buf

    def _serve(self):
        self.srv.settimeout(120)
        try:
            sock, _ = self.srv.accept()
        except OSError:
            return
        with sock:
            try:
                while True:
                    n = struct.unpack("<I", self._exact(sock, 4))[0]
                    lines = self._exact(sock, n).decode().splitlines()
                    self.said += lines
                    w = lines[-1].split()
                    if w[0] == "hello":
                        reply = self.config
                    elif w[0] == "s":
                        reply = [f"v {round(self.volts * 1e6)}"]
                    elif w[0] == "t":
                        reply = [*self.inputs, "ok"]
                    else:
                        reply = ["ok"]
                    data = "".join(f"{ln}\n" for ln in reply).encode()
                    sock.sendall(struct.pack("<I", len(data)) + data)
            except (ConnectionError, OSError):
                pass

    def finish(self, timeout=10):
        self.thread.join(timeout)
        self.srv.close()
        return {"errors": [], "said": self.said}

    def kill(self):
        self.srv.close()


def test_the_twin_speaks_pp_qemus_protocol(monkeypatch):
    """rcstep with the host played here: the hello, the watched pads'
    states at 0, every pad change with its time before the request that
    follows it, a sample per conversion at its sampling instant, a tick
    each millisecond; the answers reach the ADC's result and the PORT's
    IN."""
    from tools.pp_renode import run as rr
    fake = FakeHost(["watch PB08", "watch PB09",
                     "probe 0 /machine/soc/adc0 2", "pad 1 PB08",
                     "pad 2 PB09", "tick 1000000", "ok"], volts=1.65)
    monkeypatch.setattr(rr, "_analog_host", lambda *a, **k: fake)
    res = rr.run(_built(RCSTEP), MC00, 2.0, circuit=RCSTEP_CIR)
    assert res.firmware_exit == 1, res.uart     # a flat 1.65 V is no RC
    said = res.analog["said"]
    assert said[0] == f"hello 1 {MC00_MACHINE} 3300 pic32cm1216mc00048"
    assert said[1:4] == ["e 0 PB08 z", "e 0 PB09 z", "init 0"]
    # PB09: low, the step, low again; nothing of PB08 (an input)
    events = [ln.split() for ln in said[4:] if ln.startswith("e ")]
    assert [(e[2], e[3]) for e in events] == \
        [("PB09", "l"), ("PB09", "h"), ("PB09", "l")]
    t_low, t_step, t_end = (int(e[1]) for e in events)
    assert 199e6 < t_step - t_low < 201e6       # delay_ms(200): 200 ticks
    assert 40e6 < t_end - t_step < 40.1e6       # 80 samples, 500 us apart
    # Requests in the order of their times (a sample's instant lies a
    # conversion before the request, never before the last one sent)
    times = [int(ln.split()[1]) for ln in said[4:]]
    ticks = [int(ln.split()[1]) for ln in said if ln.startswith("t ")]
    assert ticks == [(k + 1) * 1_000_000 for k in range(len(ticks))]
    samples = [(int(ln.split()[1]), ln.split()[2]) for ln in said
               if ln.startswith("s ")]
    assert len(samples) == 83 and {pid for _, pid in samples} == {"1"}
    assert [t for t, _ in samples] == sorted(t for t, _ in samples)
    after = [t for t, _ in samples if t > t_step]
    assert len(after) == 80
    # 500 us after the step, the start and SAMPLEN + 1 CLK_ADC later
    assert abs(after[0] - t_step - (500 + SAMPLE_US) * 1000) < 2000
    assert times[-1] >= max(ticks[-1], t_end)
    twin = res.analog["twin"]
    assert twin == {"samples": 83, "ticks": len(ticks), "events": 3,
                    "late": 0, "late_ns": 0}
    # 1.65 V of VDDANA = 3.3 V: half scale, through the firmware's sums
    assert set(re.findall(r"rc t_us=\d+ mv=(\d+)", res.uart)) <= \
        {"1649", "1650"}


def test_the_circuits_levels_reach_the_port(monkeypatch):
    """A tick's "in" line is the level of a pad the MCU does not drive:
    the host holds SW0's pad (PA25, pulled up by the firmware) low, and
    blinky sees its button pressed: it says so, and LED0 (PA24) toggles
    every 62 ms instead of every 250."""
    from tools.pp_renode import run as rr
    fake = FakeHost(["watch PA24", "watch PA25", "tick 1000000", "ok"],
                    inputs=["in a 2000000 0"])
    monkeypatch.setattr(rr, "_analog_host", lambda *a, **k: fake)
    res = rr.run(_built(BLINKY), MC00, 0.6, circuit=RCSTEP_CIR)
    assert "SW0 pressed count=0x0001" in res.uart
    said = res.analog["said"]
    events = [ln.split() for ln in said if ln.startswith("e ")]
    assert ["PA25", "u"] in [e[2:] for e in events]     # SW0_INIT's pull-up
    # LED0's toggles, after LED0_INIT's own two changes at the start
    led = [int(e[1]) for e in events
           if e[2] == "PA24" and e[3] in "hl" and int(e[1]) > 1e6]
    gaps = {round((b - a) / 1e6) for a, b in zip(led, led[1:])}
    assert gaps == {62} and len(led) >= 9, led
    assert res.analog["twin"]["late"] == 0


def test_a_timers_edges_come_at_its_instants(monkeypatch):
    """The PWM of pwm_rc_adc (TCC0 WO[4] on PA14: 100 Hz, 25 %) as the
    circuit is told of it. PP_RegBlock.VTimer serves a timer set from a
    register write at its instant (the first edge, one TCC tick after the
    enable: it used to wait for the end of the CPU's quantum, 21 us here)
    and stamps what its handler does to the pads with that instant (the
    CPU's own time moves in steps of 125 ns at 32 MIPS: a third of the
    edges were that far off). pp-qemu: 32 ns, then 10,000,000 ns a period."""
    from tools.pp_renode import run as rr
    fake = FakeHost(["watch PA14", "tick 1000000", "ok"])
    monkeypatch.setattr(rr, "_analog_host", lambda *a, **k: fake)
    res = rr.run(_built(PWM), NANO, 0.3, circuit=PWM_CIR)
    events = [ln.split() for ln in res.analog["said"] if ln.startswith("e ")]
    states = [(int(e[1]), e[3]) for e in events if e[2] == "PA14"]
    assert [s for _, s in states[:4]] == ["z", "l", "h", "l"]
    enabled, first = states[1][0], states[2][0]
    assert 0 < first - enabled <= 32            # one CLK_TCC0 cycle: 20.8 ns
    rises = [t for t, s in states if s == "h"]
    falls = [t for t, s in states if s == "l"][1:]
    assert len(rises) >= 29
    assert {b - a for a, b in zip(rises, rises[1:])} == {10_000_000}
    assert {f - r for r, f in zip(rises, falls)} == {2_500_000}
    assert res.analog["twin"]["late"] == 0


# -- with ngspice ----------------------------------------------------------------

def _rc(uart):
    return [(int(t), int(mv)) for t, mv in
            re.findall(r"rc t_us=(\d+) mv=(\d+)", uart)]


@needs_ngspice
def test_rcstep_matches_the_rc_on_renode():
    """As tests/e2e/test_analog_twin.py on pp-qemu: the RC's analytic step
    response at each sample's instant."""
    from tools.pp_renode.run import run
    res = run(_built(RCSTEP), MC00, 2.0, circuit=RCSTEP_CIR)
    assert res.firmware_exit == 0, res.uart
    assert res.analog["errors"] == []
    vdd = int(re.search(r"vddana mv=0x([0-9A-F]+)", res.uart)[1], 16)
    samples = _rc(res.uart)
    assert len(samples) == 80
    for t_us, mv in samples:
        want = vdd * (1 - math.exp(-(t_us + SAMPLE_US) / TAU_US))
        assert abs(mv - want) <= 2.0, (t_us, mv, want)
    # The lockstep's own account: what the twin asked is what the host
    # answered, and nothing was sent with a time before one already sent
    twin = res.analog["twin"]
    assert twin["late"] == 0
    assert {k: res.analog[k] for k in ("samples", "ticks", "events")} == \
        {k: twin[k] for k in ("samples", "ticks", "events")}
    assert res.analog["samples"] == 83
    assert res.seconds < 0.5            # ended at PP:EXIT, not at 2 s


def _both(elf, machine, circuit, tmp_path, qemu_path):
    """The run on each engine through the runner: (result, waveform)."""
    from tools.pp import RunOptions, run
    from tools.pp_analog import wave
    out = {}
    for engine in ("qemu", "renode"):
        path = tmp_path / f"{engine}.wave"
        res = run(RunOptions(elf=elf, machine=machine, timeout_s=300,
                             circuit=circuit, circuit_wave=path,
                             engine=engine,
                             qemu=qemu_path if engine == "qemu" else None))
        assert res.exit_code == 0, (engine, res.uart, res.warnings)
        assert res.analog["errors"] == []
        out[engine] = (res, wave.load(path))
    assert out["renode"][0].analog["twin"]["late"] == 0
    return out


@needs_ngspice
@pytest.mark.qemu
def test_rcstep_the_same_on_both_engines(qemu_path, qemu_machines, tmp_path):
    from tools.pp_analog import wave
    if MC00_MACHINE not in qemu_machines:
        pytest.skip(f"no {MC00_MACHINE} machine")
    got = _both(_built(RCSTEP), MC00_MACHINE, RCSTEP_CIR, tmp_path, qemu_path)
    (q, qw), (r, rw) = got["qemu"], got["renode"]
    qs, rs = _rc(q.uart), _rc(r.uart)
    assert len(qs) == len(rs) == 80
    for (qt, qmv), (rt, rmv) in zip(qs, rs):
        assert abs(qt - rt) <= 1 and qmv == rmv, (qt, qmv, rt, rmv)
    # The RC's node, from 1 ms before the step to 20 ms after the pad is
    # cleared again, each run from its own step
    q0, r0 = (w.crossing("pb09", 1.65, after=0.1) for w in (qw, rw))
    assert q0 and r0 and abs(q0 - r0) < 50e-6
    worst, when = wave.worst(qw, rw, "pb08", -1e-3, 60e-3, 20e-6, q0, r0)
    assert worst < 1e-3, (worst, when)
    assert qw.at("pb08", q0 + 10.04e-3) == pytest.approx(
        3.3 * (1 - math.exp(-1)), abs=2e-3)


@needs_ngspice
@pytest.mark.qemu
def test_pwm_rc_adc_the_same_on_both_engines(qemu_path, qemu_machines,
                                              tmp_path):
    from tools.pp_analog import wave
    from tools.validate_pwm_rc_adc import analyze
    if NANO_MACHINE not in qemu_machines:
        pytest.skip(f"no {NANO_MACHINE} machine")
    got = _both(_built(PWM), NANO_MACHINE, PWM_CIR, tmp_path, qemu_path)
    (q, qw), (r, rw) = got["qemu"], got["renode"]
    # Each engine against the analytic envelope of the filter's ripple
    assert len(analyze(q.uart)) == len(analyze(r.uart)) == 3
    code = re.compile(r"pwm_adc duty=(\d+) sample=(\d+) code=(\d+)")
    qc, rc = code.findall(q.uart), code.findall(r.uart)
    assert len(qc) == len(rc) == 120
    assert [c[:2] for c in qc] == [c[:2] for c in rc]
    assert max(abs(int(a[2]) - int(b[2])) for a, b in zip(qc, rc)) <= 2
    # The same PWM: both twins' pad rises 376 times, 10 ms apart
    q0, r0 = (w.crossing("pa14", 1.65) for w in (qw, rw))
    assert q0 is not None and r0 is not None and abs(q0 - r0) < 50e-6
    end = min(qw.t[-1] - q0, rw.t[-1] - r0)
    assert end > 3.7
    worst, when = wave.worst(qw, rw, "pa02", -50e-6, end, 20e-6, q0, r0)
    assert worst < 2e-3, (worst, when)


@needs_ngspice
@pytest.mark.qemu
def test_pwm_rc_the_same_on_both_engines(qemu_path, qemu_machines, tmp_path):
    """The PWM demo (100 Hz, 75 %, running for ever) into the same RC: no
    firmware in the timing, so the two engines' pads move at the same
    instants after the enable and the filter's node is the same."""
    from tools.pp import RunOptions, run
    from tools.pp_analog import wave
    from tools.pp_renode.run import run as renode_run
    if NANO_MACHINE not in qemu_machines:
        pytest.skip(f"no {NANO_MACHINE} machine")
    q = run(RunOptions(elf=_built(PWM_ONLY), machine=NANO_MACHINE,
                       qemu=qemu_path, timeout_s=5, circuit=PWM_CIR,
                       circuit_wave=tmp_path / "qemu.wave"))
    assert q.status == "timeout" and q.analog["errors"] == []
    r = renode_run(PWM_ONLY, NANO, 1.0, circuit=PWM_CIR,
                   wave=tmp_path / "renode.wave")
    assert r.firmware_exit is None and r.analog["errors"] == []
    assert r.analog["twin"]["late"] == 0
    qw, rw = (wave.load(tmp_path / f"{e}.wave") for e in ("qemu", "renode"))
    q0, r0 = (w.crossing("pa14", 1.65) for w in (qw, rw))
    assert q0 is not None and r0 is not None and abs(q0 - r0) < 5e-6
    end = min(qw.t[-1] - q0, rw.t[-1] - r0)
    assert end > 0.3, end
    worst, when = wave.worst(qw, rw, "pa02", -20e-6, end, 20e-6, q0, r0)
    assert worst < 50e-6, (worst, when)
    # and it is the RC's: the envelope's rise towards 75 % of VDD
    tau = (10e3 + 40) * 10e-6
    mid = rw.at("pa02", r0 + 0.3)
    assert 0.75 * 3.3 * (1 - math.exp(-0.3 / tau)) == pytest.approx(mid,
                                                                    abs=0.05)

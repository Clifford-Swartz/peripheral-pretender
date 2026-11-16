# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The parts bench: the DC solver, and a bench wired to a running twin."""

import asyncio
import json
import time
from pathlib import Path

import pytest

from tools.pp_web.bench import Bench, Pad, clean, new_part, pad_drives
from tools.pp_web.server import App, device_pads

ROOT = Path(__file__).resolve().parents[2]
BLINKY = ROOT / "firmware" / "hello" / "build" / "pic32cm_mc00_cpro" / \
    "blinky.elf"


def part(ptype, pid, **props):
    return {**new_part(ptype, pid), **props}


def test_divider_and_meter():
    b = Bench({"parts": [part("resistor", "r1", ohms=1000),
                         part("resistor", "r2", ohms=2000),
                         part("voltmeter", "vm")],
               "wires": [["rail:3V3", "r1.a"], ["r1.b", "r2.a"],
                         ["r2.b", "rail:GND"], ["vm.p", "r2.a"],
                         ["vm.n", "rail:GND"]]})
    assert b.solve({}).parts["vm"]["volts"] == pytest.approx(2.2, abs=0.005)


def test_analog_meter_only_supply_has_a_source():
    from tools.pp_web.bench import Analog
    from tools.pp_analog import circuit
    b = Bench({"parts": [part("resistor", "r1", ohms=10000),
                         part("capacitor", "c1", farads=10e-6),
                         part("voltmeter", "vm")],
               "wires": [["pin:PA14", "r1.a"], ["r1.b", "c1.a"],
                         ["c1.b", "rail:GND"],
                         ["vm.p", "rail:3V3"], ["vm.n", "rail:GND"]]})
    analog = Analog(b)
    netlist, _ = analog.netlist()
    assert circuit.parse(netlist).uses_vdd
    result = analog.result({"vdd": 3.3}, {})
    assert result.parts["vm"]["volts"] == pytest.approx(3.3)
    assert not any("shorted" in w for w in result.warnings)


def test_led_current_follows_drive_and_duty():
    b = Bench({"parts": [part("resistor", "r1", ohms=330),
                         part("led", "d1", color="red")],
               "wires": [["pin:PA05", "r1.a"], ["r1.b", "d1.a"],
                         ["d1.k", "rail:GND"]]})
    on = b.solve({"PA05": Pad(high=1)})
    # (3.3 V - 1.9 V - the pad's drop) / 330 ohm: about 4 mA
    assert 3.5e-3 < on.parts["d1"]["amps"] < 4.5e-3
    assert on.pads["PA05"]["amps"] == pytest.approx(on.parts["d1"]["amps"],
                                                    rel=0.01)
    half = b.solve({"PA05": Pad(high=0.5, low=0.5)})
    assert half.parts["d1"]["amps"] == pytest.approx(
        on.parts["d1"]["amps"] / 2, rel=0.02)
    assert b.solve({"PA05": Pad(low=1)}).parts["d1"]["amps"] < 1e-6
    assert not on.warnings


def test_led_without_resistor_warns():
    b = Bench({"parts": [part("led", "d1")],
               "wires": [["pin:PA05", "d1.a"], ["d1.k", "rail:GND"]]})
    res = b.solve({"PA05": Pad(high=1)})
    assert "warn" in res.parts["d1"] and "warn" in res.pads["PA05"]


def test_button_reads_through_the_pads_pull():
    b = Bench({"parts": [part("button", "sw")],
               "wires": [["pin:PA25", "sw.a"], ["sw.b", "rail:GND"]]})
    assert b.solve({"PA25": Pad(pull=1)}).inputs == {"PA25": 1}
    b.data["parts"][0]["pressed"] = True
    res = b.solve({"PA25": Pad(pull=1)})
    assert res.inputs == {"PA25": 0}
    assert pad_drives(res.inputs, "ab") == {"a": (1 << 25, 0), "b": (0, 0)}
    # A pad the MCU drives is not driven by the bench
    assert b.solve({"PA25": Pad(high=1)}).inputs == {}


def test_pot_motor_transistor_and_servo():
    b = Bench({"parts": [part("pot", "p", position=0.25),
                         part("motor", "m"), part("nmos", "q"),
                         part("diode", "d"), part("servo", "s")],
               "wires": [["rail:3V3", "p.a"], ["p.b", "rail:GND"],
                         ["p.w", "pin:PB08"],
                         ["rail:5V", "m.a"], ["m.b", "q.d"],
                         ["q.s", "rail:GND"], ["q.g", "pin:PA10"],
                         ["d.a", "m.b"], ["d.k", "rail:5V"],
                         ["rail:5V", "s.vcc"], ["s.gnd", "rail:GND"],
                         ["s.sig", "pin:PA11"]]})
    res = b.solve({"PA10": Pad(high=1), "PA11": Pad(high=0.075, low=0.925)})
    assert res.volts["PB08"] == pytest.approx(2.475, abs=0.01)
    assert res.parts["m"]["rpm"] > 4500 and "warn" not in res.parts["m"]
    assert res.parts["s"]["angle"] == pytest.approx(90, abs=0.5)
    off = b.solve({"PA10": Pad(low=1), "PA11": Pad(low=1)})
    assert abs(off.parts["m"]["rpm"]) < 5


def test_clean_drops_bad_input():
    data = clean({"parts": [{"id": "r1", "type": "resistor", "ohms": "x"},
                            {"id": "r1", "type": "led"},
                            {"id": "z", "type": "flux-capacitor"}],
                  "wires": [["r1.a", "pin:PA05"], ["r1.q", "rail:GND"],
                            ["r1.b", "rail:12V"], ["r1.a", "r1.a"]],
                  "anchors": {"pin:PA05": [1, 2], "rail:9V": [0, 0]}})
    assert [p["id"] for p in data["parts"]] == ["r1"]
    assert data["parts"][0]["ohms"] == 330.0
    assert data["wires"] == [["r1.a", "pin:PA05"]]
    assert data["anchors"] == {"pin:PA05": [1.0, 2.0]}


def test_device_pads_and_adc_channels():
    pads, ain = device_pads("atsame51j20a")
    assert "PB08" in pads and "RESET_N" not in pads
    assert ("/machine/soc/adc0", 2) in ain["PB08"]
    # The MC00's SDADC: AIN1 is INN1 (PB08, "ain" 2) and INP1 (PB09, 3)
    _, ain = device_pads("pic32cm1216mc00048")
    assert ("/machine/soc/sdadc", 2) in ain["PB08"]
    assert ("/machine/soc/sdadc", 3) in ain["PB09"]


@pytest.mark.qemu
def test_bench_button_and_led_on_the_mc00(qemu_path, qemu_machines,
                                          tmp_path, monkeypatch):
    """blinky reads SW0 (PA25, the PORT's pull-up) and blinks LED0 (PA24,
    active low): a bench button from PA25 to GND speeds it up, and a bench
    LED from 3V3 through 330 ohm into PA24 blinks with it."""
    if "pic32cm-mc00-cpro" not in qemu_machines:
        pytest.skip("QEMU build has no pic32cm-mc00-cpro machine")
    if not BLINKY.is_file():
        pytest.skip("blinky.elf not built")
    monkeypatch.setenv("PP_WEB_BENCH_DIR", str(tmp_path))

    async def scenario():
        app = App("ev15n46a", BLINKY)
        states, uart = [], []
        app.emit = lambda m: (states.append((time.monotonic(), m))
                              if m["type"] == "benchstate" else
                              uart.append(m.get("data", ""))
                              if m["type"] == "uart" else None)
        # deterministic: a fixed CPU rate paced to the host, so a loaded host
        # cannot jolt the twin's time past the bench's frames (3 flips of 8)
        await app.primary.run(BLINKY, deterministic=True)
        try:
            await app.set_bench({
                "parts": [part("button", "sw1"), part("resistor", "r1"),
                          part("led", "d1")],
                "wires": [["pin:PA25", "sw1.a"], ["sw1.b", "rail:GND"],
                          ["rail:3V3", "r1.a"], ["r1.b", "d1.a"],
                          ["d1.k", "pin:PA24"]]})
            # blinks counted in the twin's time: a loaded host stretches
            # it, and a host-time window saw 3 flips
            await app.session.sleep(2.0)
            slow = len(states)
            pull = str(await app.session.qmp.execute(
                "qom-get", path="/machine/soc/port", property="pa-pull"))
            await app.bench_prop("sw1", "pressed", True)
            await app.session.sleep(2.0)
            bench = str(await app.session.qmp.execute(
                "qom-get", path="/machine/soc/port", property="pa-bench"))
            await app.bench_prop("sw1", "pressed", False)
            await asyncio.sleep(0.3)
            released = str(await app.session.qmp.execute(
                "qom-get", path="/machine/soc/port", property="pa-bench"))
        finally:
            await app.session.stop()
        return states, slow, pull, bench, released, "".join(uart)

    states, slow, pull, bench, released, uart = asyncio.run(scenario())
    mask, up = (int(x, 16) for x in pull.split())
    assert mask >> 25 & 1 and up >> 25 & 1         # SW0's pull-up, on
    assert bench == f"{1 << 25:x} 0"                # pressed: PA25 held low
    # Released, the net settles at the pull-up's level, which the bench keeps
    assert released == f"{1 << 25:x} {1 << 25:x}"
    assert "SW0 pressed" in uart

    def lit(m):
        return m["parts"]["d1"]["brightness"] > 0.05

    def flips(seq):
        return sum(1 for a, b in zip(seq, seq[1:]) if lit(a[1]) != lit(b[1]))
    # 2 Hz then 8 Hz: the bench LED follows LED0's pad both ways
    assert flips(states[:slow]) >= 4, [lit(m) for _, m in states[:slow]]
    assert flips(states[slow:]) > 2 * flips(states[:slow])
    assert json.dumps(states[-1][1])                # serialisable


def _board(name):
    return json.loads((ROOT / "tools" / "pp_web" / "boards" / name /
                       "board.json").read_text(encoding="utf-8"))


def test_header_holes_mc00_nano():
    """The Nano's edge rows, by the silkscreen: holes at the drills' pitch.

    The edge connector is J200, pins 1-34 (DS70005445A Figure 4-2): 1-17
    along the bottom edge from the USB end, 18-34 back along the top. Each
    pin is a drill, staggered 0.2032 mm about its row, and a castellated
    hole on the board edge (R2 drill file, RoundHoles.TXT)."""
    from tools.pp_web.bench import header_holes
    holes = header_holes(_board("ev10n93a"))
    # DS70005445A Figure 4-1: the top row's first target pin is PA11, the
    # bottom row ends with PA25, GND sits between PA02 and PA28
    assert holes["hole:J200.28.1"]["net"] == "pin:PA11"
    assert holes["hole:J200.17.1"]["net"] == "pin:PA25"
    assert holes["hole:J200.20.1"]["net"] == "rail:GND"
    assert holes["hole:J200.15.1"]["net"] == "rail:GND"
    assert holes["hole:J200.7.1"]["net"] == "pin:PA14"
    for n in range(1, 35):
        bottom = n <= 17
        x = 7.62 + 2.54 * ((n - 1) if bottom else (34 - n))
        y = (2.3368 if n % 2 else 2.7432) if bottom else \
            (17.5768 if n % 2 else 17.9832)
        assert holes[f"hole:J200.{n}.1"]["at_mm"] == \
            pytest.approx([x, y], abs=1e-3)
        assert holes[f"hole:J200.{n}.1a"]["at_mm"] == \
            pytest.approx([x, 0.0 if bottom else 20.32], abs=1e-3)
        assert holes[f"hole:J200.{n}.1a"]["net"] == \
            holes[f"hole:J200.{n}.1"]["net"]


def test_header_holes_mc00_and_pykit():
    from tools.pp_web.bench import header_holes
    mc00 = header_holes(_board("ev15n46a"))
    # Arduino D13 is PA19 (user guide Table 4-6); EXT1 pin 9 is IRQ, PB02
    assert mc00["hole:J801.6"]["net"] == "pin:PA19"
    assert mc00["hole:EXT1.9"]["net"] == "pin:PB02"
    assert mc00["hole:EXT1.20"]["net"] == "rail:3V3"
    assert mc00["hole:EXT1.1"]["net"] is None           # ID: no wire
    # EXT1's holes are centred on the header's position
    xs = [h["at_mm"][0] for k, h in mc00.items() if k.startswith("hole:EXT1")]
    ys = [h["at_mm"][1] for k, h in mc00.items() if k.startswith("hole:EXT1")]
    ext1 = next(h for h in _board("ev15n46a")["headers"] if h["id"] == "EXT1")
    assert (min(xs) + max(xs)) / 2 == pytest.approx(ext1["at_mm"][0], abs=0.2)
    assert (min(ys) + max(ys)) / 2 == pytest.approx(ext1["at_mm"][1], abs=0.2)
    pykit = header_holes(_board("pykit"))
    assert pykit["hole:J9B.17"]["label"] == "D0"
    assert pykit["hole:J9B.17"]["net"] == pykit["hole:J9B.17a"]["net"] == \
        "pin:PA15"
    assert len(pykit) == 2 * (25 + 23)


def test_wire_into_a_header_hole():
    from tools.pp_web.bench import header_holes
    holes = header_holes(_board("ev15n46a"))
    b = Bench({"parts": [part("button", "sw", pressed=True)],
               "wires": [["sw.a", "hole:J804.3"], ["sw.b", "hole:J801.7"],
                         ["sw.a", "hole:EXT1.1"]]},        # ID: dropped
              holes=holes)
    assert b.data["wires"] == [["sw.a", "hole:J804.3"],
                               ["sw.b", "hole:J801.7"]]
    # D2 (PA20) through the button to J801's GND pin, against the pull-up
    assert b.solve({"PA20": Pad(pull=1)}).inputs == {"PA20": 0}


def test_clean_keeps_plugged_legs_and_rotation():
    data = clean({"parts": [{"id": "d1", "type": "led", "plug": ["a", "zz"],
                             "rot": 270},
                            {"id": "sw", "type": "button", "plug": True,
                             "rot": "x"}]})
    led, sw = data["parts"]
    assert led["plug"] == ["a"] and led["rot"] == 270
    assert sw["plug"] == [] and sw["rot"] == 0


def test_led_plugged_into_d13_and_gnd():
    """The Arduino trick: an LED straight into D13 and the GND beside it
    (J801 pins 6 and 7); with no resistor it is overdriven."""
    from tools.pp_web.bench import header_holes
    b = Bench({"parts": [part("led", "d1", plug=["a", "k"])],
               "wires": [["d1.a", "hole:J801.6"], ["d1.k", "hole:J801.7"]]},
              holes=header_holes(_board("ev15n46a")))
    res = b.solve({"PA19": Pad(high=1)})
    assert res.parts["d1"]["brightness"] == 1.0 and "warn" in res.parts["d1"]


ADC_ELF = ROOT / "firmware" / "hello" / "build" / "pic32cm_mc00_cpro" / \
    "adc.elf"


@pytest.mark.qemu
def test_pot_on_a0_reaches_the_mc00_adc(qemu_path, qemu_machines):
    """A pot from the J802 3V3 and GND holes, wiper in J803 A0 (PB08,
    ADC0 AIN2): adc.elf's A0 readings follow the knob."""
    from tools.pp_web.bench import header_holes
    if "pic32cm-mc00-cpro" not in qemu_machines:
        pytest.skip("QEMU build has no pic32cm-mc00-cpro machine")
    if not ADC_ELF.is_file():
        pytest.skip("adc.elf not built")
    assert "hole:J803.1" in header_holes(_board("ev15n46a"))

    async def scenario():
        app = App("ev15n46a", ADC_ELF)
        uart = []
        app.emit = lambda m: uart.append(m.get("data", "")) \
            if m["type"] == "uart" else None

        async def a0_mv():
            mark = len("".join(uart))
            for _ in range(50):
                await asyncio.sleep(0.1)
                # Complete lines only: the UART arrives in chunks
                done = "".join(uart)[mark:].rpartition("\n")[0]
                lines = [ln for ln in done.splitlines()
                         if ln.startswith("a0 ") and "mv=" in ln]
                if len(lines) >= 2:
                    return int(lines[-1].split("mv=")[1], 16)
            return None
        await app.run(ADC_ELF)
        try:
            await app.set_bench({
                "parts": [part("pot", "p1", position=0.25)],
                "wires": [["p1.a", "hole:J802.4"], ["p1.b", "hole:J802.6"],
                          ["p1.w", "hole:J803.1"]]})
            quarter = await a0_mv()
            await app.bench_prop("p1", "position", 0.9)
            ninety = await a0_mv()
        finally:
            await app.session.stop()
        return quarter, ninety, "".join(uart)

    quarter, ninety, uart = asyncio.run(scenario())
    assert "PP:EXIT 0" in uart, uart
    # The wiper from the a end: 75 % of 3.3 V, then 10 %
    assert quarter == pytest.approx(2475, abs=20), uart[-300:]
    assert ninety == pytest.approx(330, abs=20), uart[-300:]


def test_analog_pad_drives_its_net():
    """A pad a DAC drives is a voltage source behind its output resistance:
    a 10k load barely moves it, an input on its net reads no digital level
    from the bench."""
    b = Bench({"parts": [part("resistor", "r", ohms=10e3),
                         part("voltmeter", "vm")],
               "wires": [["pin:PA02", "r.a"], ["r.b", "rail:GND"],
                         ["vm.p", "pin:PA02"], ["vm.n", "rail:GND"]]})
    res = b.solve({"PA02": Pad(analog_mv=1650, analog_ohms=100)})
    assert res.parts["vm"]["volts"] == pytest.approx(1.6337, abs=0.002)
    assert "PA02" not in res.inputs and res.pads["PA02"]["analog"] == 1.65


DAC_ELF = ROOT / "firmware" / "hello" / "build" / "pic32cm_mc00_cpro" / \
    "dac.elf"


@pytest.mark.qemu
def test_voltmeter_on_the_mc00_dac_out(qemu_path, qemu_machines):
    """dac.elf ramps the DAC after its checks: a voltmeter plugged into
    J700 (DAC OUT, GND) follows the triangle between 0 and 3.3 V."""
    if "pic32cm-mc00-cpro" not in qemu_machines:
        pytest.skip("QEMU build has no pic32cm-mc00-cpro machine")
    if not DAC_ELF.is_file():
        pytest.skip("dac.elf not built")

    async def scenario():
        app = App("ev15n46a", DAC_ELF)
        readings, uart = [], []

        def emit(m):
            if m["type"] == "benchstate":
                v = m["parts"].get("vm", {}).get("volts")
                if v is not None:
                    readings.append(v)
            elif m["type"] == "uart":
                uart.append(m["data"])
        app.emit = emit
        await app.run(DAC_ELF)
        try:
            await app.set_bench({
                "parts": [part("voltmeter", "vm", plug=["p", "n"])],
                "wires": [["vm.p", "hole:J700.1"], ["vm.n", "hole:J700.2"]]})
            await asyncio.sleep(3.0)
        finally:
            await app.session.stop()
        return readings, "".join(uart)

    readings, uart = asyncio.run(scenario())
    assert "PP:EXIT 0" in uart, uart
    assert len(set(readings)) > 10, readings[:20]
    assert min(readings) < 0.8 and max(readings) > 2.5, (min(readings),
                                                         max(readings))
    assert max(readings) <= 3.31


# -- a bench that changes in time: ngspice alongside the twin ----------


def test_netlist_of_every_part():
    from tools.pp_web.bench import Analog
    b = Bench({"parts": [part("resistor", "r1"), part("capacitor", "c1"),
                         part("inductor", "l1"), part("led", "led1"),
                         part("button", "sw1"), part("pot", "pot1"),
                         part("nmos", "q1"), part("motor", "m1")],
               "wires": [["pin:PB09", "r1.a"], ["r1.b", "pin:PB08"],
                         ["pin:PB08", "c1.a"], ["c1.b", "rail:GND"],
                         ["pin:PA05", "l1.a"], ["l1.b", "led1.a"],
                         ["led1.k", "sw1.a"], ["sw1.b", "rail:GND"],
                         ["pot1.a", "rail:3V3"], ["pot1.b", "rail:GND"],
                         ["pot1.w", "pin:PA04"], ["q1.g", "pin:PA06"],
                         ["q1.s", "rail:GND"], ["q1.d", "m1.b"],
                         ["m1.a", "rail:5V"], ["pin:PA07", "pin:PA04"]]})
    assert b.dynamic
    text, controls = Analog(b).netlist()
    lines = text.splitlines()
    assert "r_r1 PB09 PB08 330" in lines
    assert "c_c1 PB08 0 1e-06" in lines
    # The inductor (and its winding resistance) into the LED's anode,
    # whose current a 0 V source senses
    assert "l_l1 PA05 i_l1 0.001" in lines
    mid = next(ln.split()[2] for ln in lines if ln.startswith("r_l1 "))
    assert f"r_l1 i_l1 {mid} 1" in lines
    assert f"vs_led1 {mid} i_led1 0" in lines
    assert any(ln.startswith("d_led1 i_led1 ") and ln.endswith(" dvf190")
               for ln in lines)
    assert "vx_pot1 x_pot1 0 dc 0 external" in lines
    assert "v_rail_5v v5 0 dc 5" in lines
    assert "r_tie_PA07 PA07 PA04 1m" in lines        # one net, two pads
    assert controls == {"pot1": 0.5, "sw1": 1e-9}
    assert "*pp control pot1 0.5" in lines
    # The host reads the pads, the controls and the LED model from it
    from tools.pp_analog import circuit
    c = circuit.parse(text)
    assert c.pads == ["PA04", "PA05", "PA06", "PA07", "PB08", "PB09"]
    assert c.controls == controls and c.uses_vdd


def test_analog_result_from_averages():
    from tools.pp_web.bench import Analog
    b = Bench({"parts": [part("resistor", "r1", ohms=100.0),
                         part("led", "led1"), part("capacitor", "c1"),
                         part("voltmeter", "vm1")],
               "wires": [["pin:PA05", "r1.a"], ["r1.b", "led1.a"],
                         ["led1.k", "rail:GND"], ["r1.b", "c1.a"],
                         ["c1.b", "rail:GND"], ["vm1.p", "r1.b"],
                         ["vm1.n", "rail:GND"]]})
    a = Analog(b)
    a.netlist()
    node = a.node[b.ends.find("r1.b")]
    avg = {"pa05": 3.0, node.lower(): 1.9, "vs_led1#branch": 0.011,
           "t_pa05": 3.3, "g_pa05": 1 / 40}
    res = a.result(avg, {"PA05": Pad(high=1.0)})
    assert res.parts["led1"]["brightness"] == pytest.approx(0.55)
    assert res.parts["vm1"]["volts"] == pytest.approx(1.9)
    assert res.pads["PA05"]["volts"] == pytest.approx(3.0)
    assert res.pads["PA05"]["amps"] == pytest.approx(0.3 / 40, rel=1e-3)


POT_ELF = ROOT / "firmware" / "hello" / "build" / "pic32cm_mc00_cpro" / \
    "pot.elf"


def test_dynamic_bench_runs_in_ngspice_on_the_mc00(qemu_path, qemu_machines):
    """A pot's wiper into J803 A0 (PB08, ADC0 AIN2) with 10 uF to ground:
    the twin restarts with the circuit in ngspice, pot.elf reads the
    wiper through the RC, and turning the knob reaches ngspice live."""
    from tools.pp_analog import ngspice
    if not ngspice.available():
        pytest.skip("ngspice not installed")
    if "pic32cm-mc00-cpro" not in qemu_machines:
        pytest.skip("QEMU build has no pic32cm-mc00-cpro machine")
    if not POT_ELF.is_file():
        pytest.skip("pot.elf not built (py -m tools.periph build mc00 pot)")

    async def scenario():
        app = App("ev15n46a", POT_ELF)
        msgs = []
        app.emit = msgs.append

        def uart():
            return "".join(m.get("data", "") for m in msgs
                           if m["type"] == "uart")

        async def settled_mv():
            last, same = None, 0
            for _ in range(60):
                await asyncio.sleep(0.1)
                done = uart().rpartition("\n")[0].splitlines()
                vals = [int(ln.split()[1]) for ln in done
                        if ln.startswith("pot ")]
                if vals and vals[-1] == last:
                    same += 1
                    if same >= 5:
                        return last
                else:
                    same = 0
                last = vals[-1] if vals else None
            return last
        await app.run(POT_ELF)
        try:
            await app.set_bench({
                "parts": [part("pot", "p1", position=0.25),
                          part("capacitor", "c1", farads=10e-6)],
                "wires": [["p1.a", "hole:J802.4"], ["p1.b", "hole:J802.6"],
                          ["p1.w", "hole:J803.1"], ["c1.a", "hole:J803.1"],
                          ["c1.b", "hole:J802.6"]]})
            assert app.analog is not None
            quarter = await settled_mv()
            host = app.analog
            await app.bench_prop("p1", "position", 0.9)
            assert app.analog is host           # live: no restart
            ninety = await settled_mv()
            solvers = {m.get("solver") for m in msgs
                       if m["type"] == "benchstate"}
        finally:
            await app.session.stop()
            app._stop_analog()
        return quarter, ninety, solvers, uart()

    quarter, ninety, solvers, text = asyncio.run(scenario())
    assert "ngspice" in solvers
    assert quarter == pytest.approx(2475, abs=20), text[-300:]
    assert ninety == pytest.approx(330, abs=20), text[-300:]

# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Package pinouts, independent terminals and chip configuration."""
import asyncio
import json
from pathlib import Path

import pytest

from scripts.build_chip_packages import generate, package_view
from tools.pp.qemu import machine_target
from tools.pp_web.bench import Pad, header_holes
from tools import store
from tools.pp_web.server import App, board_list

ROOT = Path(__file__).resolve().parents[2]
CHIPS = [b for b in board_list() if b.get("kind") == "chip"]


def test_all_reviewed_packages_are_present():
    assert {b["id"] for b in CHIPS} == {
        f"chip-{dev}-{pkg}" for dev, packages in {
            "pic32cm1216mc00048": ("tqfp48", "vqfn48"),
            "pic32cm5164jh01100": ("tqfp100",),
            "pic32cm5164jh01048": ("qfn48",),
            "avr64ea48": ("tqfp48", "vqfn48"),
            "atsame51j20a": ("tqfp64", "vqfn64"),
        }.items() for pkg in packages}


def test_generated_views_are_current(tmp_path):
    catalog = tmp_path / "tools/pp_web/chips/catalog.json"
    catalog.parent.mkdir(parents=True)
    catalog.write_bytes((ROOT / "tools/pp_web/chips/catalog.json").read_bytes())
    for path in generate(tmp_path):
        # line endings are the checkout's (core.autocrlf), not the content
        made = path.read_bytes().replace(b"\r\n", b"\n")
        kept = (ROOT / path.relative_to(tmp_path)).read_bytes()
        assert made == kept.replace(b"\r\n", b"\n")


@pytest.mark.parametrize("entry", CHIPS, ids=lambda b: b["id"])
def test_package_terminals_have_no_board_wiring(entry):
    app = App(entry["id"], None)
    t = app.primary
    b = t.board
    assert not b["leds"] and not b["buttons"] and not b["headers"]
    assert not b.get("demo_elf") and not b.get("circuitpython")
    pins = b["package"]["pins"]
    exposed = b['package'].get('exposed_terminal', {}).get('number', 'EP')
    numbered = [p for p in pins if p["number"] != exposed]
    count = int("".join(c for c in b["package"]["name"] if c.isdigit()))
    assert [p["number"] for p in numbered] == list(map(str, range(1, count+1)))
    holes = t.holes()
    assert len(holes) == len(pins)
    assert all(not h["net"].startswith("rail:") for h in holes.values())
    assert {p["pad"] for p in pins if p["gpio"]} == set(t.pads)
    assert all(h["radius_mm"] < b["package"]["pitch_mm"]/2 for h in holes.values())
    assert "xosc-hz=0" in t.machine()
    assert "cpro" not in t.machine() and "cnano" not in t.machine()
    assert machine_target(t.machine()) == ("avr" if b["device"] == "avr64ea48" else "arm")


def test_known_physical_pin_numbers():
    def pin(device, package, n):
        b = json.loads((store.board(f"chip-{device}-{package}") / "board.json").read_text())
        return next(p["pad"] for p in b["package"]["pins"] if p["number"] == str(n))
    assert pin("pic32cm1216mc00048", "tqfp48", 1) == "PA00"
    assert pin("pic32cm1216mc00048", "vqfn48", 5) == "GNDANA"
    assert pin("pic32cm5164jh01100", "tqfp100", 3) == "PC00"
    assert pin("pic32cm5164jh01048", "qfn48", 28) == "PA19"
    assert pin("pic32cm5164jh01048", "qfn48", 39) == "PA27"
    assert pin("pic32cm5164jh01048", "qfn48", 49) == "EP"
    assert pin("avr64ea48", "tqfp48", 1) == "PA5"
    assert pin("avr64ea48", "vqfn48", 41) == "PF7"
    assert pin("atsame51j20a", "tqfp64", 5) == "PB04"


def test_jh01_qfn48_uses_exact_reviewed_pinout_and_isolated_exposed_terminal(tmp_path):
    from tools.pp import kits
    from tools.pp_renode.platform import generate as platform
    board_id = 'chip-pic32cm5164jh01048-qfn48'
    app = App(board_id, None)
    board = app.primary.board
    facts = json.loads((ROOT/'tools/pp_web/boards/ev29g58a/qualification.json').read_text())
    pins = board['package']['pins']
    assert [(int(p['number']), p['pad']) for p in pins[:-1]] == [(p['number'], p['pad']) for p in facts['package']['pins']]
    assert len(pins) == 49 and len(app.primary.pads) == 38
    assert pins[-1]['pad'] == 'EP' and pins[-1]['number'] == '49' and not pins[-1]['gpio']
    holes = app.primary.holes()
    assert holes['hole:b1/U.49']['net'] == 'terminal:b1/49'
    assert holes['hole:b1/U.18']['net'] == 'terminal:b1/18'
    assert kits.renode_only(board) and 'qemu' not in app.primary.engines
    made = platform(board_id, tmp_path, revision=2)
    assert made.console == 'sercom1'
    assert 'PP_Port.cs' in {p.name for p in made.models}
    assert 'cortex-m0+' in made.repl.read_text()


@pytest.mark.parametrize('terminal', [
    {'number': '1', 'pad': 'EP'}, {'number': '49', 'pad': 'GND'},
    {'number': 49, 'pad': 'EP'}, {'number': '', 'pad': 'EP'},
])
def test_exposed_terminal_cannot_alias_a_signal_or_hidden_supply(terminal):
    chips = json.loads((ROOT/'tools/pp_web/chips/catalog.json').read_text())
    chip = next(c for c in chips if c['device'] == 'pic32cm5164jh01048')
    package = {**chip['packages'][0], 'exposed_terminal': terminal}
    with pytest.raises(ValueError, match='Exposed terminal'):
        package_view(chip, package)


def test_package_gpio_reaches_bench_and_special_pins_stay_separate():
    app = App("chip-avr64ea48-vqfn48", None)
    t = app.primary
    # Physical pin 1 is PA5; supply pin 14 is not a hidden rail source.
    app.load_bench({"parts": [{"id": "sw", "type": "button", "pressed": True}],
                    "wires": [["sw.a", "hole:U.1"], ["sw.b", "rail:GND"],
                              ["hole:U.14", "rail:3V3"]]})
    pad = f"{t.key}/PA5"
    result = app.bench.solve({pad: Pad(pull=1)})
    assert result.inputs[pad] == 0
    assert "VDD" not in " ".join(app.bench.pads)
    assert app._qualify(f"pin:{t.key}/PA99") is None
    assert app._qualify("pin:PA99") is None
    assert f"terminal:{t.key}/14" in app.bench.ends.up


def test_setup_validation_and_persistence(tmp_path):
    workspace = tmp_path / "workspace.json"
    app = App("chip-atsame51j20a-vqfn64", None, workspace=workspace)
    t = app.primary
    for bad in ({"vcc_mv": 5000}, {"xosc_hz": -1}, {"xosc_hz": 1.5},
                {"xosc_hz": float("nan")}, {"xosc_hz": True}, {"wired": "x"}):
        with pytest.raises(ValueError):
            t.checked_chip_setup(bad)
    t.chip_setup = t.checked_chip_setup({"xosc32k_hz": 32768, "vcc_mv": 3000})
    app.save_workspace()
    restored = App(None, None, workspace=workspace).primary
    assert restored.chip_setup == t.chip_setup
    assert "xosc32k-hz=32768" in restored.machine()
    assert "vcc=3000" in restored.machine()


@pytest.mark.qemu
@pytest.mark.parametrize("device", ["pic32cm1216mc00048", "pic32cm5164jh01100", "atsame51j20a", "avr64ea48"])
def test_bare_machine_has_no_devboard_devices(device):
    """Inspect the live QOM tree, not just the view hiding board parts."""
    from tools.pp.qemu import QemuNotFound, find_qemu, qemu_env
    from tools.pp_web.session import Qmp, free_port
    import subprocess

    target = "avr" if device == "avr64ea48" else "arm"
    try:
        qemu = find_qemu(target=target)
    except QemuNotFound as exc:
        pytest.skip(str(exc))
    port = free_port()
    proc = subprocess.Popen([str(qemu), "-M", device+"-chip", "-S",
                             "-display", "none", "-serial", "null", "-monitor", "none",
                             "-qmp", f"tcp:127.0.0.1:{port},server=on,wait=off"],
                            env=qemu_env(), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    async def scenario():
        qmp = await Qmp.connect(port, timeout=5)
        try:
            return await qmp.execute("qom-list", path="/machine")
        finally:
            qmp.close()
    try:
        children = asyncio.run(scenario())
        names = {c["name"] for c in children}
        assert "soc" in names
        assert not names & {"LED0", "led0", "led", "edbg-dgi", "lcd", "imu", "neopixels", "flash", "user-pressed", "sw0-pressed"}
    finally:
        proc.kill()
        proc.wait(timeout=5)

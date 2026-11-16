# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Every board's "power" block: the rails a bench may drive, their limits,
and where each number comes from (playbooks/onboard-board.md, Phase 2
step 6). The bench layer must accept each block; a Curiosity Nano and a
Curiosity Pro are armed, driven and refused on the twin."""

import json
from pathlib import Path

import pytest
import yaml

from tools.bench import Bench, SafetyError
from tools.bench import benchfile
from tools.bench.audit import AuditLog
from tools.bench.safety import Guard, Limit
from tools.pp import new_board

ROOT = Path(__file__).resolve().parents[2]
BOARDS = ROOT / "tools" / "pp_web" / "boards"
# Every kit: the chip-* folders are bare packages, not boards
KITS = sorted(p.parent.name for p in BOARDS.glob("*/board.json")
              if not p.parent.name.startswith("chip-"))
PAGES = sorted((ROOT / "playbooks" / "kits").glob("*.yaml"))
MANIFESTS = sorted((ROOT / "board_support").glob("*/manifest.json"))


def board(bid):
    return json.loads((BOARDS / bid / "board.json").read_text("utf-8"))


@pytest.mark.parametrize("bid", KITS)
def test_the_bench_accepts_every_boards_power_block(bid):
    b = board(bid)
    power = b.get("power")
    assert power, f"{bid}: no power block"
    assert benchfile.check_power(power) == []
    limits = benchfile.board_limits(b, bid)
    guard = Guard(AuditLog(), limits=limits)
    rails = power["rails"]
    assert rails, bid
    for name, r in rails.items():
        for key in [name, *r.get("aliases", [])]:
            net = f"rail:{key}"
            assert key in benchfile.board_rails(b)
            lim = guard.limit_for(net)
            if r.get("feed") is False:
                assert not lim.feed
                with pytest.raises(SafetyError, match="must not be driven"):
                    guard.check_voltage(net, 1.0)
                continue
            if lim.feed is False:       # an alias shared with an output
                continue
            if r.get("max_v") is None:
                with pytest.raises(SafetyError, match="no voltage limit"):
                    guard.check_voltage(net, 1.0)
                continue
            guard.check_voltage(net, r["max_v"])
            with pytest.raises(SafetyError, match="outside"):
                guard.check_voltage(net, r["max_v"] + 0.01)
            if r.get("min_v") is not None and r["min_v"] > 0:
                with pytest.raises(SafetyError, match="outside"):
                    guard.check_voltage(net, r["min_v"] - 0.01)
            if r.get("max_a") is not None:
                guard.check_current(net, r["max_a"])
                with pytest.raises(SafetyError, match="above"):
                    guard.check_current(net, r["max_a"] * 1.01)
    pins = power.get("pins") or {}
    if pins.get("max_v") is not None:
        guard.check_voltage("pin:PA00", pins["max_v"])
        with pytest.raises(SafetyError, match="outside"):
            guard.check_voltage("pin:PA00", pins["max_v"] + 0.01)


@pytest.mark.parametrize("path", PAGES, ids=lambda p: p.stem)
def test_kit_pages_are_where_the_power_block_comes_from(path):
    """board.json's power is generated from the kit page, never edited."""
    kit = new_board.load(path)
    assert kit.get("power"), f"{path.name}: no power block"
    assert board(kit["id"]).get("power") == kit["power"], \
        f"run py -m tools.pp.new_board --power {path.as_posix()}"


@pytest.mark.parametrize("path", MANIFESTS, ids=lambda p: p.parent.name)
def test_manifests_carry_the_power_block_of_their_boards(path):
    m = json.loads(path.read_text("utf-8"))
    assert m.get("power") and board(m["id"])["power"] == m["power"]


def test_every_number_has_a_source():
    for bid in KITS:
        power = board(bid)["power"]
        assert power.get("documents"), bid
        for name, r in power["rails"].items():
            assert r.get("source"), (bid, name)
        assert power["pins"].get("source") and power["mcu"].get("source"), bid


def test_a_bench_file_cannot_lift_a_no_feed_rail():
    out = Limit(source=["board"], feed=False)
    lim = out.tighter(Limit(0, 5.0, 0.1, ["bench file"]))
    assert not lim.feed and lim.to_json()["feed"] is False
    assert Limit(0, 1, 1).tighter(Limit(0, 2, 2)).feed


def test_check_power_finds_what_the_bench_cannot_use():
    bad = {"rails": {"V-IN": {"feed": "J1", "min_v": 5, "max_v": 4,
                              "source": "UG"},
                     "VBUS": {"feed": False, "max_v": 5.25, "source": "UG"},
                     "VTG": {"feed": True, "max_a": 0},
                     "X": {"feed": "J2", "max_v": "5", "source": "UG",
                           "aliases": ["VTG"]}},
           "pins": {"min_v": -0.3, "max_v": 4.0, "vdd_rail": "VDD"},
           "mcu": {"vdd_abs_max_v": 3.8, "source": "DS"}, "extra": 1}
    found = "\n".join(benchfile.check_power(bad))
    for what in ("unknown keys", "'V-IN' is not a rail name",
                 "min_v 5 above max_v 4", "feed false, yet limits",
                 "VTG: feed must say", "VTG: no source", "max_a 0 not above",
                 "not a number", "VTG is also", "pins: no source",
                 "vdd_rail VDD is not a rail", "above the MCU's absolute"):
        assert what in found, what


def test_aliases_name_the_same_rail():
    b = board("ev10n93a")                   # the Nano's VTG, "3V3" on the page
    lim = benchfile.board_limits(b, "ev10n93a")
    assert lim["rail:3V3"] == lim["rail:VTG"]
    assert benchfile.board_rail(b, "3V3") is b["power"]["rails"]["VTG"]


def test_set_power_changes_only_that_key(tmp_path):
    path = tmp_path / "board.json"
    text = '{\n  "id": "x",\n  "kit": {"qemu": "mchp-kit", "vcom": 4},\n  "headers": []\n}\n'
    path.write_text(text, "utf-8", newline="\n")
    power = {"rails": {"VTG": {"feed": False, "source": "UG"}}}
    assert new_board.set_power(path, power)
    new = path.read_text("utf-8")
    assert new.startswith(text[:-3]) and json.loads(new)["power"] == power
    assert not new_board.set_power(path, power)
    power2 = {"rails": {"VTG": {"feed": "J1", "max_v": 3.6, "source": "UG"}}}
    assert new_board.set_power(path, power2)
    assert json.loads(path.read_text("utf-8"))["power"] == power2
    assert new_board.set_power(path, None)
    assert path.read_text("utf-8") == text


# -- one Curiosity Nano, one Curiosity Pro, on the twin ------------------------------

def test_curiosity_nano_vtg_on_the_twin():
    """SAM D21 Curiosity Nano (DS70005409D 3.3): VTG 1.7-3.6 V, 500 mA,
    with VOFF to GND; VBUS is an output."""
    with Bench.twin("dm320119") as t:
        t.arm("rail:VTG")
        with pytest.raises(SafetyError, match="outside 1.7..3.6 V"):
            t.set_supply("rail:VTG", 5.0, 0.1, on=True)
        with pytest.raises(SafetyError, match="above 0.5 A"):
            t.set_supply("rail:VTG", 3.3, 0.6, on=True)
        t.set_supply("rail:VTG", 3.3, 0.1, on=True)
        assert t.read_supply("rail:VTG")["voltage"]["value"] == 3.3
        with pytest.raises(SafetyError, match="must not be driven"):
            t.arm("rail:VBUS")
        with pytest.raises(SafetyError, match="DS70005409D"):
            t.arm("rail:VBUS")
        assert "rail:VBUS" not in t.guard.armed


def test_curiosity_pro_external_5v_on_the_twin():
    """PIC32CM MC00 Curiosity Pro (DS70005440A Table 3-3): the external 5 V
    input takes 4.3-5.5 V, 2 A; its 3.3 V and 5 V header rails are
    outputs, also under the web bench's names."""
    with Bench.twin("ev15n46a") as t:
        t.arm("rail:VCC_EXT_P5V0")
        with pytest.raises(SafetyError, match="outside 4.3..5.5 V"):
            t.set_supply("rail:VCC_EXT_P5V0", 3.3, 0.5, on=True)
        with pytest.raises(SafetyError, match="above 2 A"):
            t.set_supply("rail:VCC_EXT_P5V0", 5.0, 2.5, on=True)
        t.set_supply("rail:VCC_EXT_P5V0", 5.0, 0.5, on=True)
        for net in ("rail:VCC_P3V3", "rail:VCC_P5V0", "rail:3V3", "rail:5V"):
            with pytest.raises(SafetyError, match="must not be driven"):
                t.arm(net)
        # The twin reads a rail at its nominal voltage
        assert t.measure("rail:VCC_EXT_P5V0", "voltage_dc").value == 5.0
    with pytest.raises(SafetyError, match="outside"):    # a pin, any pin
        with Bench.twin("ev15n46a") as t:
            t.guard.check_voltage("pin:PA05", 3.7)


def test_a_bench_file_tightens_the_boards_limits():
    spec = benchfile.parse({
        "schema": "pp-bench/1", "board": "dm320119",
        "instruments": {"psu": {"driver": "sim"}},
        "wiring": {"rail:VTG": "psu.1"},
        "limits": {"rail:VTG": {"max_v": 3.4, "max_a": 0.05},
                   "rail:VBUS": {"min_v": 0, "max_v": 5.5, "max_a": 1}}})
    vtg = spec.limits["rail:VTG"]
    assert (vtg.min_v, vtg.max_v, vtg.max_a) == (1.7, 3.4, 0.05)
    assert not spec.limits["rail:VBUS"].feed

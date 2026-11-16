# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""A product board starts from the chip (docs/design/product-board.md): a
chip's support-circuit record, and the PIC32CM1216MC00048's as a design in
the graph, the same in Circuit and PCB, running on the twin."""
import asyncio
import json
from pathlib import Path

import pytest

from tools.pp_web import bench, pcb, product, server
from tools.pp_web.server import App

ROOT = Path(__file__).resolve().parents[2]
DEVICE = "pic32cm1216mc00048"
NANO_BLINKY = ROOT / "firmware/hello/build/pic32cm_mc00_cnano/blinky.elf"


def load(tmp_path, monkeypatch, tid="mc00-product-board"):
    async def start(twin, elf=None):
        twin.elf = elf
    monkeypatch.setattr(server.Twin, "start", start)
    app = App(None, None, workspace=tmp_path / "workspace.json")
    asyncio.run(app.apply_template(tid))
    return app


def test_every_record_says_where_each_value_comes_from():
    assert DEVICE in product.devices()
    for device, record in product.records().items():
        assert product.check(record) == [], device
        for part in record["parts"]:
            assert part["role"] and part["source"]
        for option in record["options"]:
            # Left out, with the reason: nothing here is a guess
            assert option["why_not_here"] and option["source"]


def test_a_record_with_a_value_from_nowhere_is_refused():
    record = json.loads(json.dumps(product.records()[DEVICE]))
    record["parts"][0]["source"] = "a rule of thumb"
    record["parts"][1]["pins"]["a"] = "VBAT"
    record["parts"][2]["value"] = {"ohms": 1.0}
    problems = product.check(record)
    assert any("names no document" in p for p in problems)
    assert any("unknown net VBAT" in p for p in problems)
    assert any("has no ohms" in p for p in problems)


def test_the_mc00_record_is_the_data_sheets_checklist():
    """DS60001638E chapter 46: the values of Figure 46-1, Table 46-1,
    Figure 46-5 and Table 46-7, on the 48-pin package's pins."""
    made = product.design(DEVICE, "TQFP48")
    assert made["board"] == "chip-pic32cm1216mc00048-tqfp48"
    parts = {p["id"]: p for p in made["bench"]["parts"]}
    notes = made["design"]["parts"]
    wires = {frozenset(w) for w in made["bench"]["wires"]}

    def wired(a, b):
        return frozenset((a, b)) in wires

    def at(pin, farads):
        """The capacitor of @farads with a leg on package pin @pin"""
        return [r for r, p in parts.items() if p.get("farads") == farads and
                wired(f"{r}.a", f"hole:U.{pin}")]

    # 100 nF on every supply pin: VDDIN 44, VDDIO 17 and 36, VDDANA 6,
    # VDDCORE 43, each to ground
    for pin in ("44", "17", "36", "6", "43"):
        (cap,) = at(pin, 1e-07)
        assert wired(f"{cap}.b", "rail:GND")
        assert "DS60001638E Figure 46-1" in notes[cap]["source"]
    # 10 uF bulk on the supply and on VDDANA, 1 uF on VDDCORE
    assert len([p for p in parts.values() if p.get("farads") == 1e-05]) == 2
    (core,) = [r for r, p in parts.items() if p.get("farads") == 1e-06]
    assert wired(f"{core}.a", "hole:U.43") and wired(f"{core}.b", "rail:GND")
    # The supply pins on the supply, the grounds on ground; VDDCORE and
    # VDDANA on neither (the regulator's pin; fed through the bead)
    for pin in ("44", "17", "36"):
        assert wired(f"hole:U.{pin}", "rail:3V3")
    for pin in ("5", "18", "35", "42"):
        assert wired(f"hole:U.{pin}", "rail:GND")
    assert not any({"hole:U.43", "hole:U.6"} & w and
                   {"rail:3V3", "rail:5V"} & w for w in wires)
    # SWCLK (PA30, pin 45): 1 kohm to VDD. RESET (pin 40): 100 kohm to
    # VDD, 4.7 nF to ground, 39 ohm to the switch, the switch to ground
    ohms = {p["ohms"]: r for r, p in parts.items() if "ohms" in p}
    assert set(ohms) == {1000.0, 100000.0, 39.0}
    assert wired(f"{ohms[1000.0]}.b", "hole:U.45")
    assert wired(f"{ohms[1000.0]}.a", "rail:3V3")
    assert wired(f"{ohms[100000.0]}.b", "hole:U.40")
    (filt,) = [r for r, p in parts.items() if p.get("farads") == 4.7e-09]
    assert wired(f"{filt}.a", "hole:U.40") and wired(f"{filt}.b", "rail:GND")
    (switch,) = [r for r, p in parts.items() if p["type"] == "button"]
    assert wired(f"{ohms[39.0]}.a", "hole:U.40")
    assert wired(f"{ohms[39.0]}.b", f"{switch}.a")
    assert wired(f"{switch}.b", "rail:GND")
    # The ferrite bead feeds VDDANA from the supply, and the debug header
    # is on the pins Figure 46-12 gives it: the bench has both part types
    # now, so nothing is left pending
    assert made["design"]["pending"] == []
    assert parts["FB1"]["type"] == "ferrite_bead"
    assert wired("FB1.a", "rail:3V3") and wired("FB1.b", "hole:U.6")
    assert notes["FB1"]["spec"]["ohms_at_100_mhz"] == 220
    assert parts["J1"]["type"] == "cortex_debug_10"
    assert bench.PARTS["cortex_debug_10"]["terminals"] == \
        [str(n) for n in range(1, 11)]
    for pin, end in (("1", "rail:3V3"), ("2", "hole:U.46"),
                     ("3", "rail:GND"), ("4", "hole:U.45"),
                     ("5", "rail:GND"), ("10", "hole:U.40")):
        assert wired(f"J1.{pin}", end)
    assert not [w for w in wires if {"J1.6", "J1.7", "J1.8", "J1.9"} & w]
    for part in parts.values():
        assert part["type"] in bench.PARTS
    assert made["design"]["orderable"]["orderable"][0] == \
        "PIC32CM1216MC00048-I/Y8X"


def test_the_design_is_the_same_in_circuit_and_pcb(tmp_path, monkeypatch):
    app = load(tmp_path, monkeypatch)
    doc = app.project_document()
    by_ref = {c["ref"]: c for c in doc["components"]}
    chip = by_ref["b1"]
    assert chip["kind"] == "mcu" and chip["package"]["name"] == "TQFP48"
    # Circuit: the nets carry the data sheet's names, on the chip's pins
    nets = {n["name"]: n for n in doc["nets"]}
    assert {"3V3", "GND", "VDDANA", "VDDCORE", "RESET", "SWCLK",
            "RESET_SW"} <= set(nets)
    pin = {p["number"]: p["id"] for p in chip["pins"]}
    assert pin["43"] in nets["VDDCORE"]["pins"]
    assert pin["40"] in nets["RESET"]["pins"]
    assert pin["45"] in nets["SWCLK"]["pins"]
    assert {pin["44"], pin["17"], pin["36"]} <= set(nets["3V3"]["pins"])
    assert len(nets["VDDCORE"]["pins"]) == 3       # the pin, 1 uF, 100 nF
    # Each part says its role and where its value is from
    for ref, c in by_ref.items():
        if c["kind"] == "part":
            assert c["design"]["role"]
            assert "DS60001638E" in c["design"]["source"], ref
    # PCB: a real footprint for all the library has one for, placed on a
    # board; the same pins on the same nets (pads map to Circuit's pins)
    states = doc["pcb_states"]
    assert chip["footprint"] == "TQFP-48_7x7mm_P0.5mm"
    assert states[chip["id"]]["state"] == "placed"
    for ref, c in by_ref.items():
        if ref[0] in "CR":
            assert c["footprint"] in ("C_0805_2012Metric",
                                      "R_0805_2012Metric")
            assert c["footprint"] in pcb.LIBRARY
            assert states[c["id"]]["state"] == "placed"
            assert set(doc["pcb_pin_maps"][c["id"]].values()) == \
                {p["id"] for p in c["pins"]}
    assert states[by_ref["SW1"]["id"]]["state"] == "no-footprint"
    assert doc["pcb_pin_maps"][chip["id"]]["43"] == pin["43"]
    assert doc["views"]["pcb"]["outline"]
    # ... and nothing a product board has is a prototype
    assert not [s for s in states.values() if s["state"] == "prototype"]
    assert doc["design"]["pending"] == []
    # The bead joins VDDANA's side to the supply's; the debug header's
    # pins carry the names Figure 46-12 gives them
    assert by_ref["FB1"]["pins"][1]["id"] in nets["VDDANA"]["pins"]
    assert by_ref["FB1"]["pins"][0]["id"] in nets["3V3"]["pins"]
    assert [p["name"] for p in by_ref["J1"]["pins"]][:5] == \
        ["VTref", "SWDIO", "GND", "SWCLK", "GND"]
    assert by_ref["J1"]["pins"][3]["id"] in nets["SWCLK"]["pins"]


def test_the_design_survives_a_save_and_goes_with_its_chip(tmp_path,
                                                           monkeypatch):
    app = load(tmp_path, monkeypatch)
    doc = app.project_document()
    app.save_workspace()
    again = App(None, None, workspace=tmp_path / "workspace.json")
    assert again.project_document() == doc
    asyncio.run(again.apply_template("mc00-rc"))
    assert again.project_document()["design"] is None


def test_a_dev_board_says_what_a_board_from_it_needs(tmp_path, monkeypatch):
    """PCB, on a prototype: no footprint, a PCB starts from the chip; the
    step is named, and enabled once the chip and every Click on the board
    have their records. Until then it says what is missing."""
    app = load(tmp_path, monkeypatch, "mc00-rotary-oled")
    doc = app.project_document()
    board, oled, rotary = (doc["pcb_states"][c["id"]]
                           for c in doc["components"])
    assert board["state"] == "prototype"
    assert "PIC32CM1216MC00048" in board["detail"]
    assert board["action"] == {
        "id": "make-board", "label": "Make a board from this",
        "enabled": True, "twin": "b1", "device": DEVICE, "record": True,
        "example": {"id": "mc00-product-board",
                    "name": "PIC32CM1216MC00048 on its own board"},
        "why": board["action"]["why"]}
    assert "pad for pad" in board["action"]["why"]
    assert "SSD1351" in oled["detail"] and oled["action"]["enabled"]
    assert oled["action"]["record"] and rotary["action"]["record"]
    assert "74HC595" in rotary["detail"]
    # A Click with no record yet stops it, and both cards say which
    thermo = load(tmp_path, monkeypatch, "mc00-thermo").project_document()
    board, click = (thermo["pcb_states"][c["id"]]
                    for c in thermo["components"][:2])
    assert board["action"]["record"] and not board["action"]["enabled"]
    assert not click["action"]["enabled"] and not click["action"]["record"]
    for state in (board, click):
        assert "No functional-circuit record for the Thermo 8 Click" in \
            state["action"]["why"]
    # A chip with no record yet says so
    jh = load(tmp_path, monkeypatch, "jh01").project_document()
    state = jh["pcb_states"][jh["components"][0]["id"]]
    assert state["action"]["record"] is False
    assert not state["action"]["enabled"]
    assert "No support-circuit record" in state["action"]["why"]


@pytest.mark.qemu
def test_the_twin_runs_the_product_design(qemu_path, qemu_machines, tmp_path):
    """The design is a board the twin simulates: firmware built for the
    same chip (the MC00 Nano's blinky, LED0 on PA23) runs on it, with the
    support circuit on the bench."""
    if "pic32cm1216mc00048-chip" not in qemu_machines:
        pytest.skip("QEMU build has no pic32cm1216mc00048-chip machine")
    if not NANO_BLINKY.is_file():
        pytest.skip("blinky.elf not built (make -C firmware/hello "
                    "BOARD=pic32cm_mc00_cnano APP=blinky)")

    async def scenario():
        app = App(None, None, workspace=tmp_path / "workspace.json")
        seen, states = set(), []

        def emit(msg):
            if msg["type"] == "pins" and "a" in msg["pins"]:
                seen.add(msg["pins"]["a"][23][1] > 0.5)
            elif msg["type"] == "status":
                states.append(msg["state"])
        app.emit = emit
        await app.apply_template("mc00-product-board")
        twin = app.twins[0]
        try:
            assert await twin.run(NANO_BLINKY)
            for _ in range(60):
                await asyncio.sleep(0.1)
                if seen == {True, False}:
                    break
        finally:
            await twin.stop()
        return seen, states, len(app.bench.data["parts"])

    seen, states, parts = asyncio.run(scenario())
    assert parts == 15          # the checklist's parts, bead and header too
    assert "running" in states
    assert seen == {True, False}, "PA23 did not blink"


# A Click's record, as the schema asks for it. Not a real Click: the parts
# and documents are made up to exercise the rules, and it ships nowhere.
CLICK_RECORD = {
    "schema": 1, "click": "example",
    "documents": {
        "DS-IC": {"kind": "datasheet", "title": "the IC maker's data sheet"},
        "SCH-1": {"kind": "schematic", "title": "the Click's schematic"}},
    "nets": {"vcc_ic": {"source": "DS-IC 1"}, "3v3": {"source": "SCH-1"},
             "sda": {"source": "DS-IC 2"}, "gnd": {"source": "DS-IC 1"},
             "led": {"source": "SCH-1"}},
    "parts": [
        {"id": "sensor", "tag": "function", "type": "ic",
         "pins": {"1": "vcc_ic", "2": "sda", "3": "gnd"},
         "role": "the sensor", "source": "DS-IC 1", "cross_check": "SCH-1 U1"},
        {"id": "decouple", "tag": "support", "type": "capacitor",
         "value": {"farads": 1e-07}, "pins": {"a": "vcc_ic", "b": "gnd"},
         "role": "decoupling", "source": "DS-IC 8.1",
         "cross_check": "SCH-1 C1"},
        {"id": "shifter", "tag": "support", "type": "ic",
         "pins": {"1": "3v3", "2": "vcc_ic", "3": "sda"},
         "needed_when": {"rails_differ": ["3v3", "vcc_ic"]},
         "reason": "shifts SDA between the host's rail and the sensor's",
         "role": "level shifter", "source": "DS-IC 8.2",
         "cross_check": "SCH-1 U2"},
        {"id": "power_led", "tag": "convenience", "type": "led",
         "pins": {"a": "led", "k": "gnd"},
         "reason": "shows that the Click board has power",
         "role": "power LED", "source": "SCH-1 LD1"},
        # Which net each pin of the socket is on: the Click's interface
        {"id": "mikrobus", "tag": "convenience", "type": "mikrobus",
         "pins": {"3v3": "3v3", "gnd": "gnd", "gnd2": "gnd", "sda": "sda"},
         "not_connected": ["an", "rst", "cs", "sck", "miso", "mosi", "pwm",
                           "int", "rx", "tx", "scl", "5v"],
         "reason": "the headers into the socket",
         "role": "mikroBUS headers", "source": "SCH-1"}]}


def test_a_clicks_record_tags_every_part():
    assert product.check(CLICK_RECORD) == []
    assert product.TAGS == ("function", "support", "convenience")

    def broken(change):
        record = json.loads(json.dumps(CLICK_RECORD))
        change(record)
        return product.check(record)

    assert any("sensor: no tag" in p for p in
               broken(lambda r: r["parts"][0].pop("tag")))
    assert any("unknown tag decoration" in p for p in
               broken(lambda r: r["parts"][3].update(tag="decoration")))
    assert any("says why it is one" in p for p in
               broken(lambda r: r["parts"][3].pop("reason")))
    assert any("only a support part is conditional" in p for p in
               broken(lambda r: r["parts"][2].update(tag="function")))
    assert any("rails_differ: two nets" in p for p in broken(
        lambda r: r["parts"][2].update(
            needed_when={"rails_differ": ["3v3", "nowhere"]})))
    assert any("no part is the Click's function" in p for p in
               broken(lambda r: r["parts"][0].update(tag="support")))
    # The IC maker's data sheet first, the Click's schematic to check it
    assert any("no IC data sheet" in p for p in
               broken(lambda r: r["documents"].pop("DS-IC")))
    assert any("no Click schematic" in p for p in
               broken(lambda r: r["documents"].pop("SCH-1")))
    assert any("decouple: not cross-checked" in p for p in
               broken(lambda r: r["parts"][1].pop("cross_check")))
    # The socket's pins are part of the record: every one on a net or
    # said to be open, in one part
    assert any("one convenience part of type mikrobus" in p for p in
               broken(lambda r: r["parts"].pop()))
    assert any("mikrobus: pins do not match" in p for p in
               broken(lambda r: r["parts"][4]["not_connected"].remove("an")))
    # What becomes of a part's nets when it is left out: only said of a
    # part that can be, and about nets the record has
    assert broken(lambda r: r["parts"][2].update(
        when_left_out={"join": [["3v3", "vcc_ic"]]})) == []
    assert any("always taken" in p for p in broken(
        lambda r: r["parts"][1].update(
            when_left_out={"join": [["3v3", "vcc_ic"]]})))
    assert any("joins two known nets" in p for p in broken(
        lambda r: r["parts"][3].update(
            when_left_out={"join": [["led", "nowhere"]]})))
    # A net a jumper selects says from which, and by what part
    assert any("select is from" in p for p in broken(
        lambda r: r["nets"]["vcc_ic"].update(
            select={"from": ["3v3", "gnd"], "fitted": "5v", "by": "shifter"})))
    assert any("limits_v is [low, high]" in p for p in broken(
        lambda r: r["nets"]["vcc_ic"].update(limits_v=[5.5, 2.7])))
    assert any("kind is one of" in p for p in broken(
        lambda r: r["documents"]["SCH-1"].update(kind="drawing")))
    # A chip's support record needs no tags, but a tag it has is a known one
    chip = json.loads(json.dumps(product.records()[DEVICE]))
    assert product.check(chip) == []
    chip["parts"][0]["tag"] = "decoration"
    assert any("unknown tag" in p for p in product.check(chip))


def test_a_product_board_takes_the_functional_circuit():
    """Function and support by default, convenience left out; a support
    part that depends on the design is checked against it; any part can
    be overridden; every part left out says why."""
    def taken(**kw):
        rows = product.carry_over(CLICK_RECORD, **kw)
        assert all(row["reason"] for row in rows)
        return {row["id"]: row for row in rows}

    # The MCU and the sensor on one rail: no level shifter
    same = taken(rails={"3v3": "3V3", "vcc_ic": "3V3"})
    assert [same[p]["take"] for p in ("sensor", "decouple", "shifter",
                                      "power_led")] == [True, True, False,
                                                        False]
    assert "both on 3V3" in same["shifter"]["reason"]
    assert "shifts SDA" in same["shifter"]["reason"]
    assert same["power_led"]["reason"] == \
        "left out: shows that the Click board has power"
    # On different rails it stays, and says why
    apart = taken(rails={"3v3": "3V3", "vcc_ic": "5V"})
    assert apart["shifter"]["take"]
    assert "3v3 is on 3V3, vcc_ic on 5V" in apart["shifter"]["reason"]
    # Not known yet: kept, not guessed away
    assert taken()["shifter"]["take"]
    assert "not known yet" in taken()["shifter"]["reason"]
    # The user's or the assistant's choice wins, and is recorded as one
    chosen = taken(rails={"3v3": "3V3", "vcc_ic": "3V3"},
                   overrides={"power_led": True, "decouple": False,
                              "sensor": True})
    assert chosen["power_led"]["take"] and not chosen["decouple"]["take"]
    assert chosen["power_led"]["reason"].startswith("kept by choice")
    assert chosen["decouple"]["reason"].startswith("left out by choice")
    assert chosen["sensor"]["reason"] == "function: the sensor"

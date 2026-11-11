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
    # What the bench cannot hold is named, not dropped and not faked
    pending = {x["ref"]: x for x in made["design"]["pending"]}
    assert set(pending) == {"FB1", "J1"}
    assert pending["FB1"]["pins"] == {"a": "VDD", "b": "VDDANA"}
    assert pending["J1"]["pins"] == {"1": "VDD", "2": "SWDIO", "3": "GND",
                                     "4": "SWCLK", "5": "GND", "10": "RESET"}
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
    assert {x["ref"] for x in doc["design"]["pending"]} == {"FB1", "J1"}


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
    step is named and not yet enabled, and the chip's example opens."""
    app = load(tmp_path, monkeypatch, "mc00-rotary-oled")
    doc = app.project_document()
    board, oled, rotary = (doc["pcb_states"][c["id"]]
                           for c in doc["components"])
    assert board["state"] == "prototype"
    assert "PIC32CM1216MC00048" in board["detail"]
    assert board["action"] == {
        "id": "make-board", "label": "Make a board from this",
        "enabled": False, "device": DEVICE, "record": True,
        "example": {"id": "mc00-product-board",
                    "name": "PIC32CM1216MC00048 on its own board"},
        "why": board["action"]["why"]}
    assert "SSD1351" in oled["detail"] and not oled["action"]["enabled"]
    assert "74HC595" in rotary["detail"]
    # A chip with no record yet says so
    jh = load(tmp_path, monkeypatch, "jh01").project_document()
    state = jh["pcb_states"][jh["components"][0]["id"]]
    assert state["action"]["record"] is False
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
    assert parts == 13
    assert "running" in states
    assert seen == {True, False}, "PA23 did not blink"

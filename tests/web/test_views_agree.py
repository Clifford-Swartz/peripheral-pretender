# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Circuit, PCB and Simulation show the same design.

Simulation draws what the workspace, clicks and bench messages say; Circuit
and PCB draw the project document. For every template: whatever Simulation
shows is a component of the document, wired as Simulation wires it, and PCB
says something about each one.
"""
import asyncio
import json
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from tools.pp_web import server
from tools.pp_web.server import App, make_app

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = json.loads((ROOT / "tools/pp_web/templates.json")
                       .read_text(encoding="utf-8"))
MIKROBUS = ["an", "rst", "cs", "sck", "miso", "mosi", "3v3", "gnd",
            "pwm", "int", "rx", "tx", "scl", "sda", "5v", "gnd2"]


def load(tid, tmp_path, monkeypatch):
    """The workspace as template @tid sets it up, with no engine started"""
    async def start(twin, elf=None):
        twin.elf = elf
    monkeypatch.setattr(server.Twin, "start", start)
    app = App(None, None, workspace=tmp_path / "workspace.json")
    asyncio.run(app.apply_template(tid))
    return app


def simulation_items(app):
    """What Simulation draws, from the messages it draws it from: each
    board, each Click on a board's socket, each part on the bench
    ({source: name})."""
    msg = app.workspace_message()
    items = {}
    for twin in msg["twins"]:
        items["twin:" + twin["key"]] = twin["board"]["name"]
        clicks = app.twin(twin["key"]).clicks_message()["clicks"]
        for slot, click in clicks.items():
            if click:
                items[f"slot:{twin['key']}/{slot}"] = \
                    msg["catalog"][click["id"]]["name"]
    for part in app.bench_message()["bench"]["parts"]:
        items["part:" + part["id"]] = msg["bench_lib"][part["type"]]["name"]
    return items


def net_of(doc, pin_id):
    return next((n for n in doc["nets"] if pin_id in n["pins"]), None)


@pytest.mark.parametrize("tid", [t["id"] for t in TEMPLATES])
def test_every_view_has_every_item(tid, tmp_path, monkeypatch):
    app = load(tid, tmp_path, monkeypatch)
    doc = app.project_document()
    sim = simulation_items(app)
    components = {c["source"]: c for c in doc["components"]}
    ids = {c["id"] for c in doc["components"]}
    assert len(ids) == len(doc["components"]) == len(components)

    # Circuit: nothing Simulation shows is absent, and nothing is extra
    assert set(components) == set(sim)
    for source, name in sim.items():
        if not source.startswith("part:") or \
                components[source]["model"].startswith("click:"):
            assert components[source]["name"] == name

    # PCB: a state for each component, saying what it is when it cannot
    # be placed
    assert set(doc["pcb_states"]) == ids
    assert set(doc["pcb_options"]) == ids
    assert set(doc["pcb_pin_maps"]) == ids
    for c in doc["components"]:
        state = doc["pcb_states"][c["id"]]
        assert state["state"] in ("placed", "unassigned", "no-footprint",
                                  "prototype")
        assert state["label"]
        if not doc["pcb_options"][c["id"]]:
            assert state["state"] in ("no-footprint", "prototype")
            assert state["detail"]
        if c["source"].startswith(("twin:", "slot:")) and c["kind"] != "mcu":
            assert state["state"] == "prototype"
            assert state["action"]["id"] == "make-board"

    # Simulation: a place for each component
    assert set(doc["views"]["simulation"]["placements"]) == ids

    # One set of nets: every member is a pin of a listed component, every
    # drawn connection ends on a pin or a power port
    pins = {p["id"]: (c, p) for c in doc["components"] for p in c["pins"]}
    ports = {p["id"] for p in doc["power_ports"]}
    assert len(pins) == sum(len(c["pins"]) for c in doc["components"])
    for net in doc["nets"]:
        assert set(net["pins"]) <= set(pins)
    for w in doc["connections"]:
        assert {w["a"], w["b"]} <= set(pins) | ports
        assert w["kind"] in ("wire", "plug")
    wires = app.bench_message()["bench"]["wires"]
    assert len([w for w in doc["connections"] if w["kind"] == "wire"]) == \
        len(wires)


@pytest.mark.parametrize("tid", [t["id"] for t in TEMPLATES
                                 if t.get("clicks")])
def test_a_plugged_click_is_wired_as_simulation_wires_it(tid, tmp_path,
                                                         monkeypatch):
    app = load(tid, tmp_path, monkeypatch)
    doc = app.project_document()
    msg = app.workspace_message()
    pins = {p["id"]: (c, p) for c in doc["components"] for p in c["pins"]}
    plugs = [w for w in doc["connections"] if w["kind"] == "plug"]
    for twin in msg["twins"]:
        key = twin["key"]
        host = next(c for c in doc["components"]
                    if c["source"] == "twin:" + key)
        clicks = app.twin(key).clicks_message()["clicks"]
        for header in twin["board"]["headers"]:
            slot = header.get("slot")
            if not slot or not clicks.get(slot):
                continue
            click = next(c for c in doc["components"]
                         if c["source"] == f"slot:{key}/{slot}")
            assert click["kind"] == "assembly"
            assert click["model"] == "click:" + clicks[slot]["id"]
            assert click["host"] == {"component": host["id"], "slot": slot,
                                     "header": header["id"],
                                     "adapter": header.get("adapter")}
            assert [p["number"] for p in click["pins"]] == MIKROBUS
            by_role = {p["number"]: p for p in click["pins"]}
            # The pads Simulation shows the socket on (board.json
            # "mikrobus": what the machine wires) are the Click's nets
            for role, pad in header["mikrobus"].items():
                net = net_of(doc, by_role[role]["id"])
                assert net, f"{slot} {role} is on no net"
                ends = {e for pid in net["pins"] if pins[pid][0] is host
                        for e in pins[pid][1]["endpoints"]}
                assert f"pin:{key}/{pad}" in ends, (slot, role, pad)
            # ... and each is drawn: one socket connection per wired pin,
            # to a pin of the host or to a supply
            for role in MIKROBUS:
                pin = by_role[role]
                mine = [w for w in plugs if w["a"] == pin["id"]]
                if not pin["connectable"]:
                    assert not mine
                    continue
                assert len(mine) == 1, (slot, role)
                other = mine[0]["b"]
                assert other in {p["id"] for p in doc["power_ports"]} or \
                    pins[other][0] is host
                assert net_of(doc, pin["id"])
            # Power and ground reach the Click
            for role, rail in (("3v3", "3V3"), ("gnd", "GND")):
                assert rail in net_of(doc, by_role[role]["id"])["rails"]


def test_rotary_oled_is_three_components(tmp_path, monkeypatch):
    """The owner's example: MC00 + OLED C + Rotary R is three things in
    every view, not one."""
    app = load("mc00-rotary-oled", tmp_path, monkeypatch)
    doc = app.project_document()
    assert [(c["ref"], c["name"]) for c in doc["components"]] == [
        ("b1", "PIC32CM MC00 Curiosity Pro (EV15N46A)"),
        ("b1.ext1", "OLED C Click"), ("b1.ext2", "Rotary R Click")]
    # SPI is shared: one net holds SCK of both Clicks and the board's PA19
    oled, rotary = doc["components"][1:]
    sck = [next(p for p in c["pins"] if p["number"] == "sck")
           for c in (oled, rotary)]
    net = net_of(doc, sck[0]["id"])
    assert sck[1]["id"] in net["pins"]
    board_ends = {e for p in doc["components"][0]["pins"]
                  if p["id"] in net["pins"] for e in p["endpoints"]}
    assert "pin:b1/PA19" in board_ends
    # Chip selects are not: PA17 and PA15
    cs = [net_of(doc, next(p for p in c["pins"] if p["number"] == "cs")["id"])
          for c in (oled, rotary)]
    assert cs[0]["id"] != cs[1]["id"]


def test_ids_survive_a_save_and_unplugging_forgets(tmp_path, monkeypatch):
    app = load("mc00-rotary-oled", tmp_path, monkeypatch)
    doc = app.project_document()
    before = {c["source"]: (c["id"], [p["id"] for p in c["pins"]])
              for c in doc["components"]}
    nets = {n["id"]: n["pins"] for n in doc["nets"]}
    app.save_workspace()
    again = App(None, None, workspace=tmp_path / "workspace.json")
    doc2 = again.project_document()
    assert {c["source"]: (c["id"], [p["id"] for p in c["pins"]])
            for c in doc2["components"]} == before
    assert {n["id"]: n["pins"] for n in doc2["nets"]} == nets
    assert doc2["connections"] == doc["connections"]
    # Another Click in the socket is another component
    asyncio.run(again.twins[0].plug("ext1", "thermo8"))
    doc3 = again.project_document()
    swapped = next(c for c in doc3["components"]
                   if c["source"] == "slot:b1/ext1")
    assert swapped["model"] == "click:thermo8"
    assert swapped["id"] != before["slot:b1/ext1"][0]
    asyncio.run(again.twins[0].plug("ext1", None))
    assert "slot:b1/ext1" not in {c["source"] for c in
                                  again.project_document()["components"]}


def test_selection_is_shared_for_components_and_nets(tmp_path, monkeypatch):
    async def start(twin, elf=None):
        twin.elf = elf
    monkeypatch.setattr(server.Twin, "start", start)

    async def scenario():
        webapp = make_app(None, workspace=tmp_path / "workspace.json")
        async with TestClient(TestServer(webapp)) as client:
            post = lambda req: client.post("/api/request", json=req)  # noqa
            assert (await post({"type": "template",
                                "id": "mc00-rotary-oled"})).status == 200
            doc = await (await client.get("/api/project")).json()
            click = next(c for c in doc["components"]
                         if c["source"] == "slot:b1/ext2")
            # Chosen in PCB, it is the selection of every view
            assert (await post({"type": "project-view", "view": "pcb",
                                "selected": click["id"]})).status == 200
            doc = await (await client.get("/api/project")).json()
            assert doc["ui"] == {"view": "pcb", "selected": click["id"]}
            # A net is a selection too
            net = next(n for n in doc["nets"]
                       if click["pins"][3]["id"] in n["pins"])
            assert (await post({"type": "project-view", "view": "circuit",
                                "selected": net["id"]})).status == 200
            doc = await (await client.get("/api/project")).json()
            assert doc["ui"] == {"view": "circuit", "selected": net["id"]}
            # ... but has no place to move
            bad = await post({"type": "project-view", "view": "circuit",
                              "selected": net["id"], "at": [10, 10]})
            assert bad.status == 400
            # Selecting a Click in Simulation (its socket) selects it here
            assert (await post({"type": "select-item",
                                "source": "slot:b1/ext1"})).status == 200
            doc = await (await client.get("/api/project")).json()
            assert next(c for c in doc["components"]
                        if c["id"] == doc["ui"]["selected"])["source"] == \
                "slot:b1/ext1"
            assert (await post({"type": "select-item",
                                "source": "slot:b1/nowhere"})).status == 400
    asyncio.run(scenario())


def test_a_socket_connection_is_not_a_wire_to_delete(tmp_path, monkeypatch):
    app = load("mc00-rotary-oled", tmp_path, monkeypatch)
    doc = app.project_document()
    plug = next(w for w in doc["connections"] if w["kind"] == "plug")
    error = asyncio.run(app.request({"type": "circuit-edit",
                                     "action": "disconnect",
                                     "connection": plug["id"]}))
    assert error and "socket" in error
    assert app.project_document()["connections"] == doc["connections"]


def test_wiring_from_a_click_pin_lands_on_its_net(tmp_path, monkeypatch):
    """A wire drawn from a plugged Click's pin in Circuit is a wire on the
    board pad it sits on: the bench (and so the twin) sees it."""
    app = load("mc00-rotary-oled", tmp_path, monkeypatch)
    doc = app.project_document()
    click = next(c for c in doc["components"]
                 if c["source"] == "slot:b1/ext2")
    pwm = next(p for p in click["pins"] if p["number"] == "pwm")
    assert not asyncio.run(app.request({
        "type": "circuit-part", "action": "add", "part_type": "resistor",
        "ref": "r1"}))
    doc = app.project_document()
    resistor = next(c for c in doc["components"]
                    if c["source"].startswith("part:"))
    error = asyncio.run(app.request({
        "type": "circuit-edit", "action": "connect",
        "a": pwm["id"], "b": resistor["pins"][0]["id"]}))
    assert not error
    doc = app.project_document()
    net = net_of(doc, pwm["id"])
    assert resistor["pins"][0]["id"] in net["pins"]
    assert [w for w in app.bench.data["wires"]
            if "hole:b1/EXT2.7" in w]          # PWM+: PB22


def test_socket_pin_data_agrees_with_what_the_machine_wires():
    """board.json "socket_pins" and the adapter's pin map name the same
    pads as "mikrobus" (RST, PWM, INT, CS: what pp-qemu's machine wires)."""
    from tools import store
    from tools.pp_web import bench, project
    adapters = server.ADAPTERS
    for folder in store.boards().values():
        board = json.loads((folder / "board.json").read_text("utf-8"))
        holes = bench.header_holes(board)
        for header in board.get("headers", []):
            if "slot" not in header:
                continue
            ends = project.socket_ends(board, header, adapters, holes)
            assert set(ends) == set(MIKROBUS), board["id"]
            for role, pad in header["mikrobus"].items():
                end = ends[role]
                if end.startswith("hole:"):
                    end = holes[end]["net"]
                assert end == "pin:" + pad, (board["id"], header["id"], role)
            for role, rail in (("3v3", "rail:3V3"), ("gnd", "rail:GND"),
                               ("gnd2", "rail:GND")):
                end = ends[role]
                if end and end.startswith("hole:"):
                    end = holes[end]["net"]
                assert end == rail, (board["id"], header["id"], role)

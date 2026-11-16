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


def test_the_page_asks_for_no_picture_a_board_lacks():
    """A board with no picture yet (its art is not rendered) is listed
    without one, and the palette asks for none: no 404 in the console."""
    from tools import store
    boards = {b["id"]: b for b in server.board_list()}
    for board_id, folder in store.boards().items():
        b = json.loads((folder / "board.json").read_text("utf-8"))
        assert boards[board_id]["pictured"] == (folder / b["image"]).is_file()
    script = (ROOT / "tools/pp_web/static/workspace.js").read_text("utf-8")
    assert "pictured !== false" in script
    assert 'src="${b.image}"' not in script.replace(
        'b && b.pictured !== false ? `<img src="${b.image}" alt="">`', "")
    assert "boardImage(" not in script


NODE_CHECK = r"""
const fs = require("fs");
const el = name => ({name, attrs: {}, children: [], textContent: "",
  setAttribute(k, v) { this.attrs[k] = String(v); },
  append(...c) { this.children.push(...c); }});
global.document = {createElementNS: (ns, name) => el(name)};
const Schematic = new Function(fs.readFileSync(process.argv[2], "utf8") +
                               ";return Schematic;")();
const texts = node => [node.textContent, ...node.children.flatMap(texts)];
const at = s => s.pins.map(p => [p.id, p.side, p.x, p.y]);
const pin = (id, number, name, more = {}) =>
  ({id, number, name, connectable: true, ...more});
// A dev board: two headers of 12 pins (given out of order, as the server
// sorts them as text) and three pads on no header; three pins in use
const board = {kind: "assembly", ref: "b1", name: "Some Board (EV0)",
  properties: {device: "chip1"}, source: "twin:b1",
  groupSides: {EXT2: 0},
  pins: [...["EXT1", "EXT2"].flatMap(h => [1, 10, 11, 12, 2, 3, 4, 5, 6, 7, 8, 9]
           .map(n => pin(h + n, h + "." + n, "S" + n,
                         {group: h, used: h === "EXT2" && n < 3}))),
         ...["PA24", "PA25", "PA06"].map(n => pin(n, n, n,
                         {group: "Not on a header", used: n === "PA25"}))]};
const full = Schematic.symbol(board), few = Schematic.symbol(board, true);
// A Click on a socket: pins facing its board, on the rows it is given
const click = {kind: "assembly", ref: "b1.ext1", name: "A Click", host: {},
  face: 1, properties: {chip: "IC1"}, source: "slot:b1/ext1",
  pins: ["an", "rst", "cs", "sck", "5v"].map((n, i) => pin(n, n, n.toUpperCase(),
      {used: i < 4, ...(i < 4 ? {row: [2, 4, 14, 17][i]} : {})}))};
const c = Schematic.symbol(click);
// A 100-pin chip: three ports and the supply pins, numbered round the package
const chip = {kind: "mcu", ref: "u1", name: "MCU", properties: {device: "m"},
  package: {name: "TQFP100"},
  pins: [...Array(100).keys()].map(i => {
    const port = "ABC"[i % 3], power = i % 10 === 9;
    return pin("u" + i, String(i + 1), power ? "VDD" : `P${port}${String(Math.floor(i / 3)).padStart(2, "0")}`,
               {group: power ? "Power and system" : "Port " + port});
  })};
const u = Schematic.symbol(chip);
console.log(JSON.stringify({
  full: at(full), fullText: texts(full.g), few: at(few), fewText: texts(few.g),
  click: at(c), clickWidth: c.width, rowPitch: c.rowPitch, firstRow: c.firstRow,
  chip: at(u), chipText: texts(u.g), chipHeight: u.height,
  flag: typeof Schematic.flag}));
"""


def test_circuit_symbols_show_the_whole_pinout(tmp_path):
    """schematic.js, run in node with a stand-in document. A symbol draws
    every pin, in groups (a board's headers, a chip's ports) and in pin
    order, no two in one place; hiding the unused ones is asked for, not
    the default. A Click on a socket has its pins facing its board, on the
    rows of the board pins they sit on."""
    import shutil
    import subprocess
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    static = ROOT / "tools/pp_web/static"
    for script in sorted(static.glob("*.js")):
        parsed = subprocess.run([node, "--check", str(script)],
                                capture_output=True, text=True)
        assert parsed.returncode == 0, parsed.stderr
    check = tmp_path / "check.js"
    check.write_text(NODE_CHECK, encoding="utf-8")
    run = subprocess.run([node, str(check), str(static / "schematic.js")],
                         capture_output=True, text=True, encoding="utf-8")
    assert run.returncode == 0, run.stderr
    out = json.loads(run.stdout)
    first, pitch = out["firstRow"], out["rowPitch"]

    def column(pins, side):
        return [p for p, s, _, _ in sorted(
            (q for q in pins if q[1] == side), key=lambda q: q[3])]

    # The whole pinout by default: 27 pins, each in a place of its own
    full = out["full"]
    assert len(full) == 27
    assert len({(x, y) for _, _, x, y in full}) == 27
    assert len({y for _, s, _, y in full if s == 0}) == \
        len([1 for q in full if q[1] == 0])
    # EXT2 where it was asked (the side its Click is docked), in pin order
    # 1..12 (not 1, 10, 11, 12, 2 ...), under its name
    assert column(full, 0)[:12] == [f"EXT2{n}" for n in range(1, 13)]
    assert column(full, 1)[:12] == [f"EXT1{n}" for n in range(1, 13)]
    assert column(full, 0)[12:] == ["PA06", "PA24", "PA25"]
    for name in ("EXT1", "EXT2", "Not on a header", "dev board · CHIP1"):
        assert name in out["fullText"]
    assert "2 S2" in out["fullText"]            # the header's name not repeated
    assert not [t for t in out["fullText"] if "hidden" in t]
    ys = sorted(y for _, s, _, y in full if s == 0)
    assert ys[0] == first + pitch               # under the group's name
    assert all((y - first) % pitch == 0 for y in ys)
    # Asked to hide the unused: the three in use, and how many are not drawn
    assert [p for p, *_ in out["few"]] == ["EXT21", "EXT22", "PA25"]
    assert "24 unused pins hidden" in out["fewText"]
    # A docked Click: one column on the side facing the board, each pin on
    # the row it was given, the pin that sits on no board pin after them
    assert {(s, x) for _, s, x, _ in out["click"]} == {(1, out["clickWidth"])}
    assert {p: (y - first) // pitch for p, _, _, y in out["click"]} == {
        "an": 2, "rst": 4, "cs": 14, "sck": 17, "5v": 18}
    # A 100-pin chip: every pin, by port, both sides in use, readable rows
    chip = out["chip"]
    assert len(chip) == 100 and len({(x, y) for _, _, x, y in chip}) == 100
    left, right = column(chip, 0), column(chip, 1)
    assert 35 <= len(left) <= 65 and len(left) + len(right) == 100
    for name in ("Port A", "Port B", "Port C", "Power and system"):
        assert name in out["chipText"]
    assert out["chipHeight"] < 80 * pitch
    assert out["flag"] == "function"


def test_every_pin_is_drawn_by_default_and_hiding_is_kept(tmp_path,
                                                          monkeypatch):
    """Circuit's view state: no symbol hides its unused pins until asked;
    what is asked is saved with the project. Pins carry the group Circuit
    draws them in, and an unused pin can be wired."""
    app = load("mc00-rotary-oled", tmp_path, monkeypatch)
    doc = app.project_document()
    assert doc["views"]["circuit"]["hide_unused"] == []
    board, oled, _ = doc["components"]
    groups = {p["group"] for p in board["pins"]}
    assert {"EXT1", "EXT2", "J801", "J803", "Not on a header"} <= groups
    assert all(p.get("group") for p in board["pins"])
    # An unused pin (A2 on J803) takes a wire
    a2 = next(p for p in board["pins"] if p["number"] == "J803.3")
    assert a2["connectable"] and not [
        w for w in doc["connections"] if a2["id"] in (w["a"], w["b"])]
    assert not asyncio.run(app.request({
        "type": "circuit-part", "action": "add", "part_type": "resistor",
        "ref": "r1"}))
    r1 = next(c for c in app.project_document()["components"]
              if c["ref"] == "r1")
    assert not asyncio.run(app.request({
        "type": "circuit-edit", "action": "connect", "a": a2["id"],
        "b": r1["pins"][0]["id"]}))
    assert ["hole:b1/J803.3", "r1.a"] in [sorted(w) for w in
                                         app.bench.data["wires"]]
    # Hide the board's unused pins: kept, per symbol, across a save
    assert not asyncio.run(app.request({
        "type": "project-view", "view": "circuit",
        "hide_unused": {"component": board["id"], "hidden": True}}))
    assert app.project_document()["views"]["circuit"]["hide_unused"] == \
        [board["id"]]
    again = App(None, None, workspace=tmp_path / "workspace.json")
    assert again.project_document()["views"]["circuit"]["hide_unused"] == \
        [board["id"]]
    for bad in ({"component": "nothing", "hidden": True},
                {"component": board["id"], "hidden": "yes"}, "all"):
        assert asyncio.run(again.request({"type": "project-view",
                                          "hide_unused": bad}))
    assert not asyncio.run(again.request({
        "type": "project-view",
        "hide_unused": {"component": board["id"], "hidden": False}}))
    assert again.project_document()["views"]["circuit"]["hide_unused"] == []
    # A bare chip's pins are grouped by port, the supply pins together
    chip = load("mc00-product-board", tmp_path,
                monkeypatch).project_document()["components"][0]
    by_number = {p["number"]: p["group"] for p in chip["pins"]}
    assert by_number["28"] == "Port A" and by_number["7"] == "Port B"
    assert by_number["43"] == by_number["40"] == "Power and system"

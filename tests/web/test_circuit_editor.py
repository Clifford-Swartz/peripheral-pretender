# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Logical-pin edits must reach the real solver and survive reopening."""
import asyncio
from copy import deepcopy

import pytest

from tools.pp_web.bench import Pad
from tools.pp_web.server import App


def setup(tmp_path):
    app = App("chip-avr64ea48-tqfp48", None, workspace=tmp_path / "design.json")
    app.load_bench({"parts": [{"id":"R1", "type":"resistor", "ohms":330, "x":30,"y":20},
                              {"id":"D1", "type":"led", "x":60,"y":20}]})
    app.project_document()
    return app


def pin(app, source, number):
    c = next(c for c in app.project_document()["components"] if c["source"] == source)
    return next(p["id"] for p in c["pins"] if p["number"] == str(number))


def port(app, name):
    return next(p["id"] for p in app.project_document()["power_ports"] if p["name"] == name)


def edit(app, action, **args):
    return asyncio.run(app.request({"type":"circuit-edit", "action":action, **args}))


def test_drawn_connections_drive_the_led_in_the_existing_solver(tmp_path):
    app = setup(tmp_path)
    assert edit(app, "connect", a=port(app,"3V3"), b=pin(app,"part:R1","a")) is None
    assert edit(app, "connect", a=pin(app,"part:R1","b"), b=pin(app,"part:D1","a")) is None
    assert edit(app, "connect", a=pin(app,"part:D1","k"), b=pin(app,"twin:b1",7)) is None
    assert app.bench.solve({"b1/PB3": Pad(low=1)}).parts["D1"]["amps"] > 0.001
    assert app.bench.solve({"b1/PB3": Pad(high=1)}).parts["D1"]["amps"] < 0.0001
    assert ["D1.k", "hole:b1/U.7"] in app.bench.data["wires"]
    assert len(app.project_document()["connections"]) == 3
    before = deepcopy(app.project_document())
    again = App(None, None, workspace=app.workspace_file)
    assert again.bench.data == app.bench.data
    assert again.project_document()["connections"] == before["connections"]
    assert again.project_document()["components"] == before["components"]


def test_delete_undo_redo_preserve_other_wires_positions_and_net_ids(tmp_path):
    app = setup(tmp_path)
    edit(app,"connect",a=port(app,"3V3"),b=pin(app,"part:R1","a"))
    edit(app,"connect",a=pin(app,"part:R1","b"),b=pin(app,"part:D1","a"))
    before = deepcopy(app.project_document())
    physical = deepcopy(app.bench.data["parts"])
    cid = before["connections"][0]["id"]
    assert edit(app,"disconnect",connection=cid) is None
    assert len(app.bench.data["wires"]) == 1
    assert edit(app,"undo") is None
    after = app.project_document()
    assert after["connections"] == before["connections"]
    assert after["nets"] == before["nets"]
    assert after["views"] == before["views"]
    assert app.bench.data["parts"] == physical
    assert edit(app,"redo") is None
    assert len(app.bench.data["wires"]) == 1


def test_duplicate_and_reversed_connection_do_not_create_extra_history(tmp_path):
    app = setup(tmp_path)
    a,b=pin(app,"part:R1","a"), pin(app,"part:D1","a")
    edit(app,"connect",a=a,b=b)
    assert edit(app,"connect",a=b,b=a) is None
    assert len(app.bench.data["wires"]) == 1
    assert len(app.circuit_past) == 1


@pytest.mark.parametrize("args", [
    {"action":"connect","a":"pin:b1/PB3","b":"rail:GND"},
    {"action":"connect","a":[],"b":None},
    {"action":"disconnect","connection":"stale"},
    {"action":"undo"}, {"action":"redo"}, {"action":"anything"},
])
def test_invalid_or_stale_edits_do_not_mutate_the_bench(tmp_path,args):
    app = setup(tmp_path)
    before = deepcopy(app.bench.data)
    assert edit(app, **args)
    assert app.bench.data == before
    assert not app.circuit_past and not app.circuit_future


def test_same_pin_and_removed_pin_are_rejected(tmp_path):
    app = setup(tmp_path)
    a=pin(app,"part:R1","a")
    assert edit(app,"connect",a=a,b=a)
    app.load_bench({})
    assert edit(app,"connect",a=a,b=port(app,"GND"))
    assert app.bench.data["wires"] == []


def test_topology_changes_on_simulation_bench_invalidate_history(tmp_path):
    app = setup(tmp_path)
    edit(app,"connect",a=pin(app,"part:R1","a"),b=port(app,"GND"))
    assert app.circuit_past
    asyncio.run(app.set_bench({"parts":[],"wires":[]}))
    assert not app.circuit_past and not app.circuit_future
    assert edit(app,"undo")


def test_recording_blocks_circuit_edits(tmp_path):
    app = setup(tmp_path)
    app.primary.recording_since=1
    error=edit(app,"connect",a=pin(app,"part:R1","a"),b=port(app,"GND"))
    assert "recording" in error
    assert not app.bench.data["wires"]


def test_branch_after_undo_drops_redo(tmp_path):
    app = setup(tmp_path)
    edit(app,"connect",a=pin(app,"part:R1","a"),b=port(app,"GND"))
    edit(app,"undo")
    edit(app,"connect",a=pin(app,"part:R1","a"),b=port(app,"3V3"))
    assert not app.circuit_future
    assert edit(app,"redo")


def test_power_only_connection_has_stable_net_identity(tmp_path):
    app = setup(tmp_path)
    edit(app,"connect",a=port(app,"3V3"),b=port(app,"GND"))
    first = deepcopy(app.project_document())
    assert first["nets"][0]["rails"] == ["3V3","GND"]
    assert app.project_document()["nets"] == first["nets"]


def test_edit_api_rejects_raw_endpoints_and_broadcasts_project(tmp_path):
    from aiohttp.test_utils import TestClient, TestServer
    from tools.pp_web.server import make_app
    async def scenario():
        webapp=make_app(None, workspace=tmp_path / "api.json")
        app=webapp["state"]
        app.load_bench({"parts":[{"id":"R1","type":"resistor"}]})
        async with TestClient(TestServer(webapp)) as client:
            ws=await client.ws_connect("/ws")
            bad=await client.post("/api/request",json={"type":"circuit-edit","action":"connect","a":"R1.a","b":"rail:GND"})
            assert bad.status == 400
            good=await client.post("/api/request",json={"type":"circuit-edit","action":"connect","a":pin(app,"part:R1","a"),"b":port(app,"GND")})
            assert good.status == 200
            while True:
                msg=await ws.receive_json(timeout=3)
                if msg.get("type")=="bench" and msg["bench"]["wires"]:
                    assert len(msg["project"]["connections"]) == 1
                    assert msg["project"]["circuit_edit"]["undo"]
                    break
            await ws.close()
    asyncio.run(scenario())

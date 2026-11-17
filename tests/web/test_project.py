# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Shared graph identities, connectivity, view separation and migration."""
import asyncio
from copy import deepcopy
import json

import pytest
from aiohttp.test_utils import TestClient, TestServer

from tools.pp_web.server import App, make_app


def circuit(app):
    app.load_bench({"parts": [{"id": "r1", "type": "resistor", "x": 30, "y": 40},
                              {"id": "d1", "type": "led", "x": 50, "y": 40}],
                    "wires": [["hole:U.7", "r1.a"], ["r1.b", "d1.a"],
                              ["d1.k", "rail:GND"]]})
    return app.project_document()


def test_solver_terminals_are_derived_without_claiming_packaged_ic_models():
    from tools.pp_web.bench import PARTS
    packaged = next(k for k, spec in PARTS.items() if spec.get('packaged'))
    app = App('ev29g58a', None)
    app.load_bench({'parts': [{'id': 'r1', 'type': 'resistor', 'x': 0, 'y': 0},
                              {'id': 'c1', 'type': 'capacitor', 'x': 30, 'y': 0},
                              {'id': 'u1', 'type': packaged, 'x': 60, 'y': 0}],
                    'wires': []})
    doc = app.project_document()
    by_source = {c['source']: c for c in doc['components']}
    assert by_source['part:r1']['solver_terminals'] == ['a', 'b']
    assert by_source['part:c1']['solver_terminals'] == ['a', 'b']
    assert 'solver_terminals' not in by_source['part:u1']
    assert 'solver_terminals' not in by_source['twin:b1']


def test_package_pin_aliases_are_the_same_logical_pin():
    app = App("chip-avr64ea48-tqfp48", None)
    doc = circuit(app)
    chip, resistor, led = doc["components"]
    pin7 = next(p for p in chip["pins"] if p["number"] == "7")
    assert pin7["name"] == "PB3"
    assert set(pin7["endpoints"]) == {"hole:b1/U.7", "pin:b1/PB3"}
    net = next(n for n in doc["nets"] if pin7["id"] in n["pins"])
    assert resistor["pins"][0]["id"] in net["pins"]
    assert len(doc["nets"]) == 3
    assert chip["footprint"] is None
    assert chip["package"]["name"] == "TQFP48"
    assert not doc["views"]["pcb"]["placements"]
    assert not doc["views"]["pcb"]["routes"]


def test_circuit_placement_does_not_move_the_simulation_or_change_nets():
    app = App("chip-avr64ea48-tqfp48", None)
    doc = circuit(app)
    before = deepcopy(doc)
    cid = doc["components"][0]["id"]
    app.project.update_view({"view": "circuit", "selected": cid, "at": [500, 200]})
    after = app.project_document()
    assert after["views"]["circuit"]["placements"][cid] == [500, 200]
    assert after["views"]["simulation"] == before["views"]["simulation"]
    assert after["nets"] == before["nets"]
    assert app.primary.at == [0, 0]


def test_save_reopen_preserves_ids_selection_and_all_view_state(tmp_path):
    path = tmp_path / "design.json"
    app = App("chip-avr64ea48-tqfp48", None, workspace=path)
    doc = circuit(app)
    cid = doc["components"][1]["id"]
    app.project.update_view({"view": "circuit", "selected": cid, "at": [320, 250]})
    app.project.data["views"]["pcb"]["outline"] = [[0,0], [45,0], [45,30], [0,30]]
    app.save_workspace()
    again = App(None, None, workspace=path)
    assert again.project_document() == app.project_document()
    assert json.loads(path.read_text())["version"] == 3


def test_legacy_workspace_migrates_once_and_keeps_a_backup(tmp_path):
    path = tmp_path / "workspace.json"
    legacy = {"version": 2, "boards": [{"key": "b7", "type": "ev15n46a",
                "at": [20,30], "clicks": {}}], "selected": "b7",
              "bench": {"parts": [{"id": "r1", "type": "resistor"}],
                        "wires": [["r1.a", "hole:b7/J803.1"]]}}
    path.write_text(json.dumps(legacy))
    app = App(None, None, workspace=path)
    doc = deepcopy(app.project_document())
    assert doc["components"][0]["kind"] == "assembly"
    app.save_workspace()
    assert json.loads(path.with_suffix(".v2.bak").read_text()) == legacy
    app.save_workspace()
    assert json.loads(path.with_suffix(".v2.bak").read_text()) == legacy
    assert App(None, None, workspace=path).project_document() == doc


def test_unknown_future_workspace_is_never_overwritten(tmp_path):
    path = tmp_path / "workspace.json"
    path.write_text('{"version": 999}')
    with pytest.raises(ValueError, match="newer version"):
        App(None, None, workspace=path)
    assert path.read_text() == '{"version": 999}'


@pytest.mark.parametrize("change", [
    {"view":"gerbers"}, {"selected": "missing"}, {"selected": []},
    {"view":"pcb", "at":[1,2]}, {"at":[float("nan"), 2]},
    {"view":"circuit", "at":[True, 0]}, {"at":"bad"},
])
def test_invalid_view_change_is_atomic(change):
    app = App("chip-avr64ea48-tqfp48", None)
    circuit(app)
    before = deepcopy(app.project.data)
    with pytest.raises(ValueError):
        app.project.update_view(change)
    assert app.project.data == before


def test_reused_runtime_key_does_not_resurrect_a_deleted_component():
    app = App(None, None)
    app.load_bench({"parts":[{"id":"r1", "type":"resistor"}]})
    original = deepcopy(app.project_document()["components"][0])
    app.load_bench({})
    assert app.project_document()["components"] == []
    app.load_bench({"parts":[{"id":"r1", "type":"resistor"}]})
    replacement = app.project_document()["components"][0]
    assert original["id"] != replacement["id"]
    assert original["pins"][0]["id"] != replacement["pins"][0]["id"]


def test_nets_keep_identity_on_moves_and_merges():
    app = App("chip-avr64ea48-tqfp48", None)
    before = deepcopy(circuit(app))
    app.bench.data["parts"][0]["x"] = 99
    app.bench.set(app.bench.data)
    assert app.project_document()["nets"] == before["nets"]
    app.bench.data["wires"].append(["r1.a", "r1.b"])
    app.bench.set(app.bench.data)
    after = app.project_document()
    assert len(after["nets"]) == 2
    assert {n["id"] for n in after["nets"]} <= {n["id"] for n in before["nets"]}


def test_project_api_selection_persists_and_validates():
    async def scenario():
        app = make_app("chip-avr64ea48-tqfp48")
        async with TestClient(TestServer(app)) as client:
            doc = await (await client.get("/api/project")).json()
            cid = doc["components"][0]["id"]
            response = await client.post("/api/request", json={"type":"project-view",
                "view":"circuit", "selected":cid, "at":[400,240]})
            assert response.status == 200
            result = await (await client.get("/api/project")).json()
            assert result["ui"] == {"view":"circuit", "selected":cid}
            assert result["views"]["circuit"]["placements"][cid] == [400,240]
            invalid = await client.post("/api/request", json={"type":"project-view", "selected":"bogus"})
            assert invalid.status == 400
            assert (await (await client.get("/api/project")).json()) == result
    asyncio.run(scenario())


def test_coverage_api_is_read_only_and_rejects_unknown_targets():
    async def scenario():
        app = make_app(None)
        async with TestClient(TestServer(app)) as client:
            before = await (await client.get('/api/project')).json()
            response = await client.get('/api/models?board=ev10n93a')
            assert response.status == 200
            data = await response.json()
            assert data['board']['hardware_compared'] is False
            assert data['models'][0]['device'] == 'pic32cm1216mc00032'
            assert (await client.get('/api/models?device=pic32cm')).status == 400
            assert await (await client.get('/api/project')).json() == before
    asyncio.run(scenario())

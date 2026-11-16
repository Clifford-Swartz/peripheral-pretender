"""Cosmetic bundles must survive save/load without changing circuit behavior."""
from copy import deepcopy
import json
from tools.pp_web.bench import Bench, clean
from tools.pp_web.server import App


def fixture():
    return {"parts": [{"id": "R1", "type": "resistor"}, {"id": "R2", "type": "resistor"}],
            "wires": [["rail:3V3", "R1.a"], ["rail:3V3", "R2.a"],
                      ["R1.b", "rail:GND"], ["R2.b", "rail:GND"]],
            "anchors": {"rail:3V3": [0, 0]},
            "ties": [{"id": "t1", "x": 20, "y": 10, "angle": 90, "collapsed": True,
                      "length": 12, "members": [["R1.a", "rail:3V3"], ["rail:3V3", "R2.a"]]}]}


def test_cosmetic_only():
    data = fixture()
    plain = deepcopy(data); plain.pop("ties")
    assert clean(data)["wires"] == clean(plain)["wires"]
    assert Bench(data).solve({}) == Bench(plain).solve({})
    assert clean(clean(data)) == clean(data)


def test_prunes_deleted_wires_and_invalid_geometry():
    data = fixture(); data["wires"].pop(0)
    assert "ties" not in clean(data)
    for value in [float("nan"), float("inf"), "bad", None]:
        data = fixture(); data["ties"][0]["x"] = value
        assert "ties" not in clean(data)
    data=fixture(); data["ties"][0]["members"] *= 3
    assert len(clean(data)["ties"][0]["members"]) == 2


def test_workspace_round_trip(tmp_path):
    app = App(None, None); app.workspace_file = tmp_path / "workspace.json"
    app.load_bench(fixture()); app.save_workspace()
    saved = json.loads(app.workspace_file.read_text(encoding="utf-8"))["bench"]
    assert saved["ties"][0]["id"] == "t1"
    other = App(None, None); other.load_bench(saved)
    assert other.bench.data == app.bench.data

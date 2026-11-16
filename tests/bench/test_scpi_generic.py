# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Model-file variants: a family member that lacks a channel maps it to
null (the other table features are in test_scpi_table.py)."""

from tools.bench import model

MODEL = {
    "schema": model.SCHEMA, "id": "x-gen", "driver": "scpi",
    "manual": [{"title": "test", "document": "T-1"}],
    "capabilities": ["source"], "channels": [],
}


def test_a_variant_can_drop_a_channel():
    m = model.parse({**MODEL, "channels": [
        {"id": "1", "capability": "source", "max_v": 5},
        {"id": "2", "capability": "source", "max_v": 5}],
        "variants": {"Y1": {"channels": {"source:2": None}},
                     "Y2": {"channels": {"source:2": {"max_v": 3}}}}})
    assert m.for_variant("Y1").channel_ids("source") == ["1"]
    assert m.for_variant("Y2").limit("source", "2", "max_v") == 3
    assert m.for_variant("Y9").channel_ids("source") == ["1", "2"]

# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Packs (docs/design/packs.md): every file the extension ships is in
exactly one pack, the packs' needs resolve, and every board and Click
says how far it was checked."""

import importlib.util
import json
import os
from pathlib import Path

import pytest

from tools.pp import kits, packs
from tools.pp.cli import main

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "tools" / "pp_web"


def _build_vsix():
    spec = importlib.util.spec_from_file_location(
        "build_vsix", ROOT / "scripts" / "build_vsix.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _shipped() -> set[str]:
    """What an install can need from the repository: each tool package (less
    the catalogs, whose entries travel in their packs' manifests), the
    devices and the firmware."""
    bv = _build_vsix()
    files = {"tools/__init__.py", "tools/store.py", "tools/model_registry.py",
             "tools/validate_pwm_rc_adc.py", "firmware/hello/tests/pwm_rc_adc.c",
             "firmware/hello/circuits/pwm_rc_adc.cir",
             # the wrapper the web PCB tools import; its compiled module is
             # a build output and not in any pack yet (docs/design/eda-core.md)
             "tools/pp_eda/__init__.py"}
    for directory in ("models", "board_support", "profiles"):
        files.update(packs.tree(ROOT / directory))
    for pkg in ("pp", "pp_web", "pp_analog", "pp_mcp", "pp_renode", "bench",
                "instruments"):
        for dirpath, dirnames, filenames in os.walk(ROOT / "tools" / pkg):
            skip = bv.SKIP(dirpath, dirnames + filenames)
            dirnames[:] = [d for d in dirnames if d not in skip]
            files |= {(Path(dirpath) / f).relative_to(ROOT).as_posix()
                      for f in filenames if f not in skip}
    files |= {p.relative_to(ROOT).as_posix()
              for p in (ROOT / "devices").glob("*.json")}
    files |= set(bv.bundled_firmware())
    # The source of the QEMU packs: the patch series and how to build it
    files |= set(packs._patches(ROOT)) | {"qemu/setup.sh", "qemu/README.md"}
    return files - {"tools/pp_web/clicks.json", "tools/pp_web/templates.json"}


def test_every_shipped_file_in_exactly_one_pack():
    seen: dict[str, str] = {}
    for p in packs.inventory():
        for f in p.files:
            assert f not in seen, f"{f} in {seen.get(f)} and {p.id}"
            seen[f] = p.id
    shipped = _shipped()
    assert set(seen) == shipped, (sorted(shipped - set(seen))[:10],
                                  sorted(set(seen) - shipped)[:10])


def test_catalogs_travel_with_their_packs():
    """Every template and Click reaches a slim install through a manifest."""
    found = packs.manifests(qemu=False)
    templates = [t["id"] for m in found for t in m.get("templates", [])]
    clicks = [c for m in found for c in m.get("clicks", {})]
    catalog = json.loads((WEB / "templates.json").read_text(encoding="utf-8"))
    assert sorted(templates) == sorted(t["id"] for t in catalog)
    assert sorted(clicks) == sorted(json.loads(
        (WEB / "clicks.json").read_text(encoding="utf-8")))


def test_a_templates_clicks_come_with_its_board():
    """Else the template sets up with empty sockets and says nothing."""
    catalog = json.loads((WEB / "clicks.json").read_text(encoding="utf-8"))
    templates = json.loads((WEB / "templates.json").read_text(encoding="utf-8"))
    found = {p.id: p for p in packs.inventory()}
    used = 0
    for t in templates:
        for click in (t.get("clicks") or {}).values():
            used += 1
            assert f"clicks-{catalog[click]['category']}" in \
                found[t["board"]].requires, (t["id"], click)
    assert used


def test_needs_resolve_and_kinds():
    found = packs.inventory()
    ids = {p.id for p in found}
    assert len(ids) == len(found)
    for p in found:
        assert p.kind in packs.KINDS, p.id
        assert set(p.requires) <= ids, (p.id, set(p.requires) - ids)


def test_boards_and_clicks_say_how_far_they_were_checked():
    for b in sorted((WEB / "boards").glob("*/board.json")):
        f = json.loads(b.read_text(encoding="utf-8"))["fidelity"]
        assert f["level"] in packs.FIDELITY and f["checked"], b.parent.name
    clicks = json.loads((WEB / "clicks.json").read_text(encoding="utf-8"))
    for cid, c in clicks.items():
        assert c["category"] in packs.CLICK_CATEGORIES, cid
        assert c["fidelity"]["level"] in packs.FIDELITY, cid
        assert c["fidelity"]["checked"], cid
    for device in (ROOT / "devices").glob("*.json"):
        assert device.stem in packs.FAMILIES, device.stem


def test_engines_have_what_the_content_needs(qemu_path):
    """Each QEMU build has the machines of the boards that run on it and
    every Click model the catalog offers. A kit pp-qemu has no model of
    needs the Renode pack instead, and no QEMU build claims its machine."""
    found = {m["id"]: m for m in packs.manifests(qemu=True)}
    clicks = set(json.loads((WEB / "clicks.json").read_text(encoding="utf-8")))
    qemu_machines = {n for m in found.values() if m["kind"] == "engine"
                     for n in (m["provides"] or {}).get("machines", [])}
    for m in found.values():
        if m["kind"] != "board":
            continue
        engines = [r for r in m["requires"] if r.startswith("qemu-")]
        board = json.loads((WEB / "boards" / m["id"] / "board.json")
                           .read_text(encoding="utf-8"))
        if kits.renode_only(board):
            assert "renode" in m["requires"] and not engines, m["id"]
            assert not m["provides"].get("chips"), m["id"]
            assert not set(m["provides"]["machines"]) & qemu_machines, m["id"]
            continue
        engine, = engines
        if not found[engine]["provides"]:
            pytest.skip(f"no {engine} build here")
        assert set(m["provides"]["machines"]) <= \
            set(found[engine]["provides"]["machines"]), m["id"]
        assert set(m["provides"].get("chips", [])) <= \
            set(found[engine]["provides"]["chips"]), m["id"]
    for engine in ("qemu-arm", "qemu-avr"):
        if found[engine]["provides"]:
            assert clicks <= set(found[engine]["provides"]["clicks"]), engine


def test_manifests_are_stable_and_written(tmp_path):
    first = packs.manifests(qemu=False)
    assert first == packs.manifests(qemu=False)
    assert main(["packs", "--no-qemu", "--write", str(tmp_path)]) == 0
    for m in first:
        on_disk = json.loads((tmp_path / m["id"] / "pack.json")
                             .read_text(encoding="utf-8"))
        assert on_disk["sha256"] == m["sha256"], m["id"]

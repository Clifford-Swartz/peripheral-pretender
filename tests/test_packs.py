# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Packs (docs/design/packs.md): every file the extension ships is in
exactly one pack, the packs' needs resolve, and every board and Click
says how far it was checked."""

import importlib.util
import json
import os
from pathlib import Path

import pytest

from tools.pp import packs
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
    """The repository files build_vsix.py stages into the engine's app/."""
    bv = _build_vsix()
    files = {"tools/__init__.py"}
    for pkg in ("pp", "pp_web", "pp_analog", "pp_mcp"):
        for dirpath, dirnames, filenames in os.walk(ROOT / "tools" / pkg):
            skip = bv.SKIP(dirpath, dirnames + filenames)
            dirnames[:] = [d for d in dirnames if d not in skip]
            files |= {(Path(dirpath) / f).relative_to(ROOT).as_posix()
                      for f in filenames if f not in skip}
    files |= {p.relative_to(ROOT).as_posix()
              for p in (ROOT / "devices").glob("*.json")}
    files |= set(bv.bundled_firmware())
    return files


def test_every_shipped_file_in_exactly_one_pack():
    seen: dict[str, str] = {}
    for p in packs.inventory():
        for f in p.files:
            assert f not in seen, f"{f} in {seen.get(f)} and {p.id}"
            seen[f] = p.id
    shipped = _shipped()
    assert set(seen) == shipped, (sorted(shipped - set(seen))[:10],
                                  sorted(set(seen) - shipped)[:10])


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
    every Click model the catalog offers."""
    found = {m["id"]: m for m in packs.manifests(qemu=True)}
    clicks = set(json.loads((WEB / "clicks.json").read_text(encoding="utf-8")))
    for m in found.values():
        if m["kind"] != "board":
            continue
        engine = next(r for r in m["requires"] if r.startswith("qemu-"))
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

# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Licences of what ships (licences/inventory.yaml, tools/pp/licences.py):
every file of every pack is declared, labels come from the inventory, each
artefact carries its notices and the source of its GPL and LGPL parts, and
the data generated from Microchip's packs keeps their notice."""

import importlib.util
import json
import re
import zipfile
from pathlib import Path

import pytest

from tools.pp import licences, packs

ROOT = Path(__file__).resolve().parents[1]


def _build_vsix():
    spec = importlib.util.spec_from_file_location(
        "build_vsix", ROOT / "scripts" / "build_vsix.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# -- The inventory ------------------------------------------------------------

def test_every_pack_file_has_a_declared_licence():
    """A file no component of the inventory covers would ship with no
    licence said: every repository file of every pack is covered."""
    for p in packs.inventory():
        if not (p.files or p.built):
            continue                    # never built (analog: no files)
        t = p.terms()
        assert not t.unmatched, (p.id, t.unmatched[:5])
        assert t.ids, p.id


def test_an_undeclared_file_fails():
    t = licences.terms("qemu-arm", "engine", ["qemu/libunknown-1.dll"])
    assert t.unmatched == ["qemu/libunknown-1.dll"]
    t = licences.terms("ev15n46a", "board", ["tools/pp_web/boards/x/y.bin"])
    assert t.unmatched


def test_inventory_is_consistent():
    inv = licences.load()
    ids = [c.id for c in inv.components]
    assert len(ids) == len(set(ids))
    source_packs = {p.id for p in packs.inventory() if p.kind == "source"}
    for c in inv.components:
        assert bool(c.licence) != bool(c.licence_from), c.id
        for n in c.notices:
            if n.startswith("texts/"):
                assert (ROOT / "licences" / n).is_file(), (c.id, n)
            else:
                assert n == "LICENSE" or n.startswith("pack:"), (c.id, n)
        assert set(c.source_in) <= source_packs, c.id
        if c.source_in:
            assert c.source, c.id
        for s in c.ships:
            assert s.get("files") and ("pack" in s or "kind" in s), c.id
    # Every LicenseRef used is explained
    for c in inv.components:
        for i in licences.licence_ids(c.licence):
            if i.startswith("LicenseRef-"):
                assert i in inv.refs, (c.id, i)


def test_copyleft_binaries_name_their_source():
    """Every GPL or LGPL program or library in a binary pack names the
    source pack that carries its corresponding source."""
    inv = licences.load()
    for c in inv.components:
        lic = c.licence
        if not c.msys2 or "GCC-exception" in lic:
            continue
        if re.search(r"\bL?GPL-", lic) and "BSD-2-Clause" not in lic \
                and "BSD-3-Clause OR" not in lic:
            assert c.source_in, c.id
    assert inv.component("qemu").source_in == ["qemu-src"]
    assert inv.component("gdb").source_in == ["debug-src"]


# -- Labels come from the inventory -------------------------------------------

def test_labels_come_from_data_not_strings():
    """No hand-typed licence in the pack list; each pack's label is what its
    files are."""
    src = (ROOT / "tools" / "pp" / "packs.py").read_text(encoding="utf-8")
    assert "licence=" not in src and "GPL-" not in src
    found = {m["id"]: m for m in packs.manifests(qemu=False)}
    for pack_id in ("qemu-arm", "qemu-avr"):
        assert {"GPL-2.0-only", "LGPL-2.1-or-later"} <= \
            set(found[pack_id]["licences"]), pack_id
    assert {"MIT", "LGPL-2.1-or-later", "LGPL-2.0-only", "LGPL-3.0-only",
            "MPL-2.0"} <= set(found["renode"]["licences"])
    assert {"GPL-3.0-or-later", "LGPL-3.0-or-later"} <= \
        set(found["debug"]["licences"])
    # Microchip data: the notice the generator wrote into each device file
    assert found["same5x"]["licences"] == ["Apache-2.0"]
    assert found["avr-ea"]["licences"] == [licences.NOASSERTION]
    # A board: its art, its firmware's runtime and DFP code, the owner's data
    ev15 = set(found["ev15n46a"]["licences"])
    assert {"MIT", "Apache-2.0", "LicenseRef-Microchip-Board-Art",
            "LicenseRef-Microchip-Harmony-CSP",
            "LicenseRef-Microchip-XC32"} <= ev15
    assert "LicenseRef-MikroE-Click-Art" in found["clicks-input"]["licences"]
    for m in found.values():
        if m["id"] != "analog":             # holds nothing: never built
            assert m["licence"] and m["licences"], m["id"]


def test_dist_info_licences_are_read():
    meta = ("Metadata-Version: 2.4\nName: x\nLicense-Expression: "
            "Apache-2.0 OR BSD-3-Clause\n\nbody")
    assert licences._wheel_licence(meta) == "Apache-2.0 OR BSD-3-Clause"
    meta = ("Metadata-Version: 2.1\nName: y\nClassifier: License :: OSI "
            "Approved :: MIT License\n\n")
    assert licences._wheel_licence(meta) == "MIT"
    # aiohttp 3.13.5: an SPDX expression in License:
    meta = "Name: aiohttp\nLicense: Apache-2.0 AND MIT\n\n"
    assert licences._wheel_licence(meta) == "Apache-2.0 AND MIT"
    t = licences.terms("assistant", "tool",
                       ["site-packages/x-1.dist-info/METADATA"],
                       lambda p: b"Name: x\nLicense: MIT\n\n")
    assert t.ids == ["MIT"] and not t.unmatched
    t = licences.terms("assistant", "tool",
                       ["site-packages/x-1.dist-info/METADATA"],
                       lambda p: b"Name: x\n\n")
    assert t.unmatched


# -- What each artefact carries ------------------------------------------------

def _stage(tmp_path: Path, series: dict | None = None,
           glib: str = "2.90.1-1") -> Path:
    """A stage with a QEMU pack (dummy binaries) and the QEMU source pack."""
    stage = tmp_path / "stage"
    q = stage / "qemu-arm" / "qemu"
    q.mkdir(parents=True)
    for f in ("qemu-system-arm.exe", "libglib-2.0-0.dll", "zlib1.dll"):
        (q / f).write_bytes(b"MZ" + f.encode())
    stamp = {"describe": "v11.1.2-141-gcbfe876d", "commit": "0" * 40,
             "series": series or packs.patch_series(),
             "packages": {"mingw-w64-ucrt-x86_64-glib2": glib,
                          "mingw-w64-ucrt-x86_64-zlib": "1.3.2-2"}}
    (stage / "qemu-arm" / packs.STAMP).write_text(json.dumps(stamp))
    src = stage / "qemu-src"
    (src / "msys2").mkdir(parents=True)
    (src / "qemu-11.1.2.tar.xz").write_bytes(b"xz")
    (src / "msys2" / "mingw-w64-glib2-2.90.1-1.src.tar.zst").write_bytes(b"z")
    return stage


def test_binary_and_source_packs_carry_notices_and_match(tmp_path):
    out = tmp_path / "packs"
    index = packs.build(out, _stage(tmp_path), only=["qemu-arm", "qemu-src"],
                        qemu=False)
    got = {e["id"]: e for e in index["packs"]}
    assert list(got) == ["qemu-src", "qemu-arm"]      # source first
    assert got["qemu-arm"]["source"]["series"] == got["qemu-src"]["series"]
    with zipfile.ZipFile(out / got["qemu-arm"]["url"]) as z:
        names = set(z.namelist())
        m = json.loads(z.read("pack.json"))
        offer = z.read(licences.OFFER).decode()
        notices = z.read(licences.NOTICES).decode()
    assert {"LICENSES/qemu/COPYING", "LICENSES/qemu/COPYING.LIB",
            "LICENSES/glib2/COPYING", "LICENSES/zlib/LICENSE",
            "LICENSES/LICENSE", licences.OFFER, licences.NOTICES} <= names
    assert set(m["notices"]) <= names
    assert m["source"]["pack"] == "qemu-src"
    assert "qemu-src" in offer and "Written offer" in offer
    assert "GLib" in notices and "LGPL-2.1-or-later" in notices
    with zipfile.ZipFile(out / got["qemu-src"]["url"]) as z:
        names = set(z.namelist())
        build = z.read("BUILD.txt").decode()
    assert "qemu/setup.sh" in names and "qemu-11.1.2.tar.xz" in names
    assert {p for p in names if p.startswith("qemu/patches/")} == \
        {p for p in packs._patches(ROOT)}
    assert got["qemu-src"]["series"]["sha256"] in build


def test_a_binary_whose_source_pack_differs_is_refused(tmp_path):
    other = dict(packs.patch_series(), sha256="0" * 64)
    with pytest.raises(packs.PackError, match="source pack does not match"):
        packs.build(tmp_path / "packs", _stage(tmp_path, series=other),
                    only=["qemu-arm", "qemu-src"], qemu=False)
    # A library at another version than the inventory (and the source pack)
    with pytest.raises(packs.PackError, match="glib2"):
        packs.build(tmp_path / "packs2", _stage(tmp_path / "b", glib="2.91.0-1"),
                    only=["qemu-arm", "qemu-src"], qemu=False)
    # No source pack at all
    with pytest.raises(packs.PackError, match="not built"):
        packs.build(tmp_path / "packs3", _stage(tmp_path / "c"),
                    only=["qemu-arm"], qemu=False)


def test_a_staged_file_with_no_licence_is_refused(tmp_path):
    stage = _stage(tmp_path)
    (stage / "qemu-arm" / "qemu" / "libmystery-1.dll").write_bytes(b"MZ")
    with pytest.raises(packs.PackError, match="libmystery"):
        packs.build(tmp_path / "packs", stage, only=["qemu-arm", "qemu-src"],
                    qemu=False)


def test_patch_series_is_the_commits_series():
    """The source pack's series is the git patch-id series of the patch
    files: the same ids the commits they made give (qemu_built_from)."""
    s = packs.patch_series()
    assert s["patches"] == len(packs._patches(ROOT))
    assert s["base"] == packs.QEMU_BASE and len(s["sha256"]) == 64
    first = (ROOT / packs._patches(ROOT)[0]).read_bytes()
    assert len(packs._patch_ids(first)) == 1


def test_board_and_family_packs_carry_microchip_notices(tmp_path):
    out = tmp_path / "packs"
    index = packs.build(out, None, only=["avr-ea", "ev66e56a"], qemu=False)
    got = {e["id"]: e for e in index["packs"]}
    with zipfile.ZipFile(out / got["avr-ea"]["url"]) as z:
        text = z.read(licences.NOTICES).decode()
        assert "no licence statement found" in text
        assert "AVR64EA48.atdf (AVR-Ex_DFP 2.8.189)" in text
    with zipfile.ZipFile(out / got["ev66e56a"]["url"]) as z:
        names = set(z.namelist())
        text = z.read(licences.NOTICES).decode()
    assert "LICENSES/microchip-xc8/license.txt" in names
    assert "LicenseRef-Microchip-Board-Art" in text
    assert licences.OFFER not in names          # nothing copyleft in it


def test_vsix_has_a_licence_and_no_skip():
    pkg = json.loads((ROOT / "vscode" / "package.json")
                     .read_text(encoding="utf-8"))
    assert pkg["license"] == "MIT"
    assert "--skip-license" not in json.dumps(pkg)
    assert "--skip-license" not in (ROOT / "scripts" / "build_vsix.py") \
        .read_text(encoding="utf-8")


def test_vsix_members_map_to_packs():
    bv = _build_vsix()
    kinds = {"qemu-arm": "engine"}
    assert bv.vsix_part("extension/engine/app/packs/qemu-arm/0.1/qemu/x.dll",
                        kinds) == ("qemu-arm", "engine", "qemu/x.dll")
    assert bv.vsix_part("extension/engine/app/tools/store.py", kinds) == \
        ("core", "core", "tools/store.py")
    assert bv.vsix_part("extension/LICENSES/qemu/COPYING", kinds) is None
    assert bv.vsix_part("extension/engine/app/packs/qemu-arm/0.1/"
                        "THIRD-PARTY-NOTICES.txt", kinds) is None
    inv = licences.load()
    for member in ("extension/out/extension.js", "extension/media/chat.js",
                   "extension/engine/python/python.exe",
                   "extension/engine/python/Lib/site-packages/yarl/x.py",
                   "extension/package.json", "extension/LICENSE.txt"):
        part = bv.vsix_part(member, kinds)
        assert inv.covering(*part), member


# -- Notices on data derived from Microchip's packs ---------------------------

def _pack(tmp_path: Path, name: str, licence_txt: str | None,
          atdf_header: str) -> Path:
    pack = tmp_path / name
    (pack / "atdf").mkdir(parents=True)
    (pack / f"Microchip.{name}.pdsc").write_text(
        "<package><name>X_DFP</name><releases><release version='1.0.0'/>"
        "</releases></package>")
    if licence_txt is not None:
        (pack / "LICENSE.txt").write_text(licence_txt)
    atdf = pack / "atdf" / "X.atdf"
    atdf.write_text(f'<?xml version="1.0"?>\n{atdf_header}\n<x/>')
    return atdf


def test_generator_notice_by_pack_file_and_none(tmp_path):
    import sys
    sys.path.insert(0, str(ROOT / "generator"))
    from mchpgen import notice
    apache = ("Copyright (c) 2025 Microchip Technology Inc.\n\nLicensed under "
              "the Apache License, Version 2.0 (the \"License\");")
    n = notice.dfp_notice(str(_pack(tmp_path, "A", apache, "")))
    assert n == {"copyright": "Copyright (c) 2025 Microchip Technology Inc.",
                 "licence": "Apache-2.0", "basis": "the pack's LICENSE.txt"}
    spdx = ("<!--\n Copyright (c) 2019 Microchip Technology Inc.\n\n "
            "SPDX-License-Identifier: Apache-2.0\n-->")
    n = notice.dfp_notice(str(_pack(tmp_path, "B", None, spdx)))
    assert n["licence"] == "Apache-2.0" and "SPDX line" in n["basis"]
    assert n["copyright"] == "Copyright (c) 2019 Microchip Technology Inc."
    n = notice.dfp_notice(str(_pack(tmp_path, "C", None, "")))
    assert n["licence"] == notice.NONE_FOUND and not n["copyright"]
    lines = notice.c_lines([("X.atdf", "X_DFP", "1.0.0", n)])
    text = " ".join(line[3:] for line in lines)
    assert "no copyright or licence statement found" in text
    assert all(len(line) <= 80 for line in lines)


def test_generated_device_files_carry_their_source_notice():
    """devices/*.json (and so the family packs) keep the pack's notice; the
    AVR64EA48 file says none was found, as the licence inventory has it."""
    for f in sorted((ROOT / "devices").glob("*.json")):
        with open(f, encoding="utf-8") as fh:
            head = fh.read(4096)
        assert '"notice": {' in head, f.name
    doc = json.loads((ROOT / "devices" / "avr64ea48.json")
                     .read_text(encoding="utf-8"))
    assert doc["source"]["notice"]["licence"] == "NOASSERTION"
    doc = json.loads((ROOT / "devices" / "pic32cm1216mc00048.json")
                     .read_text(encoding="utf-8"))
    assert doc["source"]["notice"] == {
        "copyright": "Copyright (c) 2019 Microchip Technology Inc.",
        "licence": "Apache-2.0",
        "basis": "the file's SPDX line; the pack has no LICENSE.txt"}


def test_renode_tables_carry_the_source_notice():
    from tools.pp_renode import platform
    dev = json.loads((ROOT / "devices" / "atsame51j20a.json")
                     .read_text(encoding="utf-8"))
    lines = platform.source_notice(dev)
    text = " ".join(lines)
    assert "ATSAME51J20A.atdf (SAME51_DFP 3.9.267)" in text
    assert "Apache-2.0" in text
    table = platform.regblock_table(
        {"name": "X", "ip": "x", "module": "X", "params": {}},
        {"size": 4, "views": [{"value": None, "mode": None, "registers": []}]},
        lambda a: 0, notice=lines)
    assert table.splitlines()[1] == f"# {lines[0]}"

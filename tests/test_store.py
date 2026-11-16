# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Reading from packs and installing them (tools/store.py).

The tests that matter run on a slim root: the core's files alone in a temp
folder, as a slim install has them. In a checkout the repository answers
first, so anything that still reads it directly only shows up there."""

import functools
import hashlib
import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
import zipfile
from pathlib import Path

import pytest

from tools import store
from tools.pp import packs
from tools.pp.cli import main

ROOT = Path(__file__).resolve().parents[1]
BOARD = "ev15n46a"          # compiled: a machine this QEMU has by name
KIT = "atsamd21-xpro"       # a kit: only data in its pack


@pytest.fixture(autouse=True)
def pack_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("PP_PACKS", str(home))
    monkeypatch.delenv("PP_PACK_INDEX", raising=False)
    store.changed()
    yield home
    store.changed()


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Path:
    """Real packs of two boards and a Click group, with stand-in engines."""
    out = tmp_path_factory.mktemp("packs")
    stage = tmp_path_factory.mktemp("stage")
    for pack, name in (("qemu-arm", "qemu/qemu-system-arm.exe"),
                       ("debug", "gdb/bin/gdb-multiarch.exe")):
        (stage / pack / name).parent.mkdir(parents=True)
        (stage / pack / name).write_bytes(b"stand-in")
    (stage / "renode" / "renode").mkdir(parents=True)
    (stage / "renode" / "renode" / "renode.exe").write_bytes(b"stand-in")
    (stage / "assistant" / "site-packages").mkdir(parents=True)
    (stage / "assistant" / "site-packages" / "pp_fake_wheel.py").write_text(
        "WHEEL = 1\n")
    # What the binaries were built from, and their source packs (stand-ins)
    (stage / "qemu-arm" / packs.STAMP).write_text(json.dumps(
        {"series": packs.patch_series(), "packages": {}}))
    (stage / "debug" / packs.STAMP).write_text(json.dumps({"packages": {}}))
    for pack, name in (("qemu-src", "qemu-11.1.2.tar.xz"),
                       ("debug-src",
                        "msys2/mingw-w64-gdb-18.1-3.src.tar.zst")):
        (stage / pack / name).parent.mkdir(parents=True)
        (stage / pack / name).write_bytes(b"stand-in")
    only = ["qemu-arm", "debug", "assistant", "renode", "pic32cm-mc", "samd2x",
            BOARD, "qemu-src", "debug-src",
            KIT, *(f"clicks-{c}" for c in packs.CLICK_CATEGORIES)]
    try:
        packs.build(out, stage, only, qemu=False)
    except FileNotFoundError as e:
        pytest.skip(f"not built here: {e}")
    return out


@pytest.fixture
def index(built) -> dict:
    return store.read_index(str(built / "packs.json"))


@pytest.fixture
def served(built, tmp_path):
    """The packs over HTTP, as a release serves them; a copy, to tamper with."""
    folder = tmp_path / "served"
    shutil.copytree(built, folder)
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    handler = functools.partial(Quiet, directory=str(folder))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield folder, f"http://127.0.0.1:{server.server_address[1]}/packs.json"
    server.shutdown()
    server.server_close()


def write_pack(path: Path, members: dict[str, bytes], **manifest) -> dict:
    """A pack zip by hand, for the ones a build would never make."""
    m = {"id": "bad", "version": "1.0.0", "kind": "tool", **manifest}
    data = {"pack.json": json.dumps(m).encode(), **members}
    with zipfile.ZipFile(path, "w") as z:
        for name, body in data.items():
            z.writestr(name, body)
    return {"id": m["id"], "version": m["version"], "kind": "tool",
            "size": sum(map(len, data.values())), "requires": {},
            "provides": {}, "platform": "any", "url": path.name,
            "download": path.stat().st_size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def one_pack_index(tmp_path: Path, entry: dict) -> dict:
    return {"format": 1, "packs": [entry],
            "source": str(tmp_path / "packs.json")}


def nothing_installed(home: Path) -> bool:
    return not list(home.glob("*/*/pack.json"))


# -- reading -------------------------------------------------------------------

def test_a_checkout_wins_over_a_pack(pack_home):
    rel = "devices/atsamd21j18a.json"
    pack = pack_home / "samd2x" / "1.0.0"
    (pack / "devices").mkdir(parents=True)
    (pack / "pack.json").write_text('{"id": "samd2x", "version": "1.0.0"}')
    (pack / rel).write_text("stale")
    store.changed()
    assert store.find(rel) == ROOT / rel
    assert store.find("devices/nothing.json") is None
    assert store.path("devices/nothing.json") == ROOT / "devices/nothing.json"


def test_the_newest_version_is_read_and_half_a_pack_is_not(pack_home):
    for version in ("1.9.0", "1.10.0", "1.2.0"):
        d = pack_home / "x" / version
        d.mkdir(parents=True)
        (d / "pack.json").write_text(json.dumps({"id": "x",
                                                 "version": version}))
    (pack_home / "y" / "1.0.0").mkdir(parents=True)         # no manifest
    d = pack_home / "z" / "1.0.0"
    d.mkdir(parents=True)
    (d / "pack.json").write_text("{half a file")
    d = pack_home / "w" / ".1.0.0-abc"                      # on its way
    d.mkdir(parents=True)
    (d / "pack.json").write_text('{"id": "w", "version": "1.0.0"}')
    store.changed()
    assert [(m["id"], m["version"]) for m in store.installed()] == \
        [("x", "1.10.0")]


def test_boards_in_pp_boards_reach_everything_that_reads_boards(
        pack_home, tmp_path, monkeypatch):
    folder = tmp_path / "mine" / "my-kit"
    folder.mkdir(parents=True)
    (folder / "board.json").write_text('{"id": "my-kit"}')
    monkeypatch.setenv("PP_BOARDS", str(tmp_path / "mine"))
    assert store.board("my-kit") == folder
    assert store.board(BOARD) == ROOT / store.BOARDS / BOARD


def test_a_name_cannot_walk_out_of_the_boards():
    assert store.board("../..") is None
    assert store.board("..\\..") is None
    assert store.board(None) is None


# -- installing ----------------------------------------------------------------

def test_install_over_http_brings_what_a_board_needs(served, pack_home):
    _, url = served
    done = store.install([KIT], store.read_index(url))
    assert {e["id"] for e in done} == {"samd2x", "qemu-arm", KIT}
    assert done[-1]["id"] == KIT            # what it needs goes in first
    assert store.board(KIT) == ROOT / store.BOARDS / KIT    # checkout first
    assert (pack_home / KIT / done[-1]["version"] / store.BOARDS / KIT /
            "board.json").is_file()
    assert (pack_home / "samd2x" / done[-1]["version"] / "devices" /
            "atsamd21j18a.json").is_file()
    assert store.install([KIT], store.read_index(url)) == []


def test_force_installs_again(served):
    _, url = served
    store.install(["debug"], store.read_index(url))
    done = store.install(["debug"], store.read_index(url), force=True)
    assert [e["id"] for e in done] == ["debug"]


def test_a_tampered_download_installs_nothing(served, pack_home):
    folder, url = served
    index = store.read_index(url)
    entry = next(e for e in index["packs"] if e["id"] == KIT)
    with open(folder / entry["url"], "r+b") as f:
        f.seek(40)
        f.write(b"\xff")
    with pytest.raises(store.PackError, match="sha256"):
        store.install([KIT], index)
    assert nothing_installed(pack_home), "a dependency went in on its own"


def test_a_pack_is_only_fetched_over_https(monkeypatch):
    with pytest.raises(store.PackError, match="use https"):
        store.read_index("http://example.com/packs.json")
    with pytest.raises(store.PackError, match="use https"):
        store.read_index("ftp://127.0.0.1/packs.json")


def test_an_offline_index_says_so():
    with pytest.raises(store.PackError, match="cannot reach"):
        store.read_index("http://127.0.0.1:1/packs.json")


@pytest.mark.parametrize("name", [
    "../outside.txt", "a/../../outside.txt", "/outside.txt",
    "C:/outside.txt", "..\\outside.txt"])
def test_a_pack_cannot_write_outside_itself(tmp_path, pack_home, name):
    archive = tmp_path / "bad.zip"
    entry = write_pack(archive, {name: b"x"})
    with pytest.raises(store.PackError, match="refusing"):
        store.install(["bad"], one_pack_index(tmp_path, entry))
    assert nothing_installed(pack_home)
    assert not list(tmp_path.rglob("outside.txt"))


def test_a_symlink_in_a_pack_is_refused(tmp_path):
    archive = tmp_path / "bad.zip"
    entry = write_pack(archive, {})
    with zipfile.ZipFile(archive, "a") as z:
        info = zipfile.ZipInfo("link")
        info.external_attr = 0o120777 << 16
        z.writestr(info, "/etc/passwd")
    with pytest.raises(store.PackError, match="refusing"):
        store.unpack(archive, None)
    assert entry


def test_a_pack_that_unpacks_bigger_than_listed_is_refused(tmp_path):
    archive = tmp_path / "bad.zip"
    entry = write_pack(archive, {"a.bin": bytes(100000)})
    entry["size"] = 10
    with pytest.raises(store.PackError, match="unpacks to"):
        store.unpack(archive, entry)


def test_a_pack_that_is_not_the_one_listed_is_refused(tmp_path):
    archive = tmp_path / "bad.zip"
    entry = write_pack(archive, {})
    entry["id"] = "other"
    with pytest.raises(store.PackError, match="expected other"):
        store.unpack(archive, entry)


def test_a_pack_installs_while_a_scanner_holds_its_files(tmp_path, pack_home,
                                                        monkeypatch):
    """A virus scanner, an indexer or an editor's language server opens
    files as they land. On Windows an open file anywhere under a folder
    stops the folder's rename (WinError 5): build_vsix.py --full failed so
    on the Renode pack (2026-11-09)."""
    archive = tmp_path / "held.zip"
    entry = write_pack(archive, {"renode/renode.exe": b"x" * 100,
                                 "renode/lib/a.dll": b"y" * 10}, id="held")
    held = []
    extract = zipfile.ZipFile.extract

    def scanned(self, member, path=None, pwd=None):
        out = extract(self, member, path, pwd)
        if os.path.isfile(out):
            held.append(open(out, "rb"))
        return out

    monkeypatch.setattr(zipfile.ZipFile, "extract", scanned)
    try:
        store.unpack(archive, entry)
    finally:
        for f in held:
            f.close()
    monkeypatch.setattr(zipfile.ZipFile, "extract", extract)
    store.unpack(archive, entry)                # again, over itself
    assert (pack_home / "held" / "1.0.0" / "renode" / "lib" / "a.dll") \
        .read_bytes() == b"y" * 10
    store.changed()
    assert [m["id"] for m in store.installed()] == ["held"]


def test_a_pack_that_fails_to_unpack_leaves_no_pack(tmp_path, pack_home,
                                                    monkeypatch):
    archive = tmp_path / "full.zip"
    entry = write_pack(archive, {"a.bin": b"a", "b.bin": b"b"}, id="full")
    extract = zipfile.ZipFile.extract

    def disk_full(self, member, path=None, pwd=None):
        name = member if isinstance(member, str) else member.filename
        if name == "b.bin":
            raise OSError(28, "No space left on device")
        return extract(self, member, path, pwd)

    monkeypatch.setattr(zipfile.ZipFile, "extract", disk_full)
    with pytest.raises(store.PackError, match="No space"):
        store.unpack(archive, entry)
    store.changed()
    assert store.installed() == [] and nothing_installed(pack_home)


@pytest.mark.parametrize("pack_id", ["..", "a/b", "A b", "..\\x"])
def test_a_pack_cannot_name_itself_out_of_the_store(tmp_path, pack_id,
                                                    pack_home):
    archive = tmp_path / "bad.zip"
    write_pack(archive, {}, id=pack_id)
    with pytest.raises(store.PackError, match="refusing"):
        store.unpack(archive)
    assert nothing_installed(pack_home)


def test_needs_that_cannot_be_met_are_said_up_front(tmp_path):
    archive = tmp_path / "a.zip"
    entry = write_pack(archive, {}, id="a")
    entry["requires"] = {"b": ">=1.0"}
    with pytest.raises(store.PackError, match=r"no pack b .*a needs it"):
        store.install(["a"], one_pack_index(tmp_path, entry))
    entry["requires"] = {"core": ">=99.0"}
    with pytest.raises(store.PackError, match="needs Peripheral Pretender 99"):
        store.install(["a"], one_pack_index(tmp_path, entry))
    with pytest.raises(store.PackError, match="no pack nosuch"):
        store.install(["nosuch"], one_pack_index(tmp_path, entry))


def test_a_pack_for_another_machine_is_not_offered(tmp_path):
    archive = tmp_path / "a.zip"
    entry = write_pack(archive, {}, id="a")
    entry["platform"] = "plan9-mips"
    with pytest.raises(store.PackError, match="no pack a"):
        store.install(["a"], one_pack_index(tmp_path, entry))


def test_offers_say_what_a_download_comes_to(index):
    found = {o["id"]: o for o in store.offers()}
    plan = store.plan([KIT], index)
    assert found[KIT]["download"] == sum(e["download"] for e in plan)
    assert found[KIT]["fidelity"] == "datasheet"
    assert found[KIT]["title"].startswith("SAM D21")
    assert "samd2x" not in found            # a family comes with its boards
    store.install(["debug"], index)
    assert "debug" not in {o["id"] for o in store.offers()}


def test_what_cannot_be_had_is_offered_with_the_reason(index):
    old = json.loads(json.dumps(index))
    next(e for e in old["packs"] if e["id"] == KIT)["requires"]["core"] = ">=99"
    (store.home() / "index.json").write_text(json.dumps(old))
    offer = next(o for o in store.offers() if o["id"] == KIT)
    assert "99" in offer["blocked"] and "download" not in offer


def test_a_kit_is_refused_on_an_engine_without_its_chip(index):
    """A new board on an old engine: said at install, not at run."""
    old = json.loads(json.dumps(index))
    engine = next(e for e in old["packs"] if e["id"] == "qemu-arm")
    engine["provides"]["chips"] = ["some-other-soc"]
    with pytest.raises(store.PackError, match=f"{KIT} needs a newer qemu-arm"):
        store.install([KIT], old)


def test_remove_says_who_still_needs_a_pack(index, pack_home):
    store.install([KIT], index)
    with pytest.raises(store.PackError, match=f"{KIT} needs samd2x"):
        store.remove("samd2x")
    assert store.remove(KIT)
    assert store.remove("samd2x")
    assert not store.remove("samd2x")
    assert store.manifest(KIT) is None


def test_remove_cannot_leave_the_store(pack_home, tmp_path):
    (tmp_path / "keep").mkdir()
    assert not store.remove("../keep", force=True)
    assert (tmp_path / "keep").is_dir()


def test_a_bundled_pack_is_read_but_never_removed(pack_home, tmp_path,
                                                  monkeypatch):
    base = tmp_path / "root" / "packs"
    d = base / "x" / "1.0.0"
    d.mkdir(parents=True)
    (d / "pack.json").write_text('{"id": "x", "version": "1.0.0"}')
    monkeypatch.setattr(store, "bundled", lambda: base)
    store.changed()
    assert store.manifest("x")["removable"] is False
    assert not store.remove("x")
    assert (d / "pack.json").is_file()


def test_a_bundle_installs_with_no_network(index, tmp_path, pack_home):
    out = tmp_path / "laptop.zip"
    store.bundle([KIT], out, index)
    assert nothing_installed(pack_home)
    done = store.import_bundle(out)
    assert {e["id"] for e in done} == {"samd2x", "qemu-arm", KIT}
    assert store.manifest(KIT)


def test_a_damaged_bundle_installs_nothing(index, tmp_path, pack_home):
    out = tmp_path / "laptop.zip"
    store.bundle(["debug"], out, index)
    with zipfile.ZipFile(out) as z:
        items = {n: z.read(n) for n in z.namelist()}
    damaged = bytearray(items["packs/debug.zip"])
    damaged[len(damaged) // 2] ^= 0xff
    items["packs/debug.zip"] = bytes(damaged)
    with zipfile.ZipFile(out, "w") as z:
        for name, body in items.items():
            z.writestr(name, body)
    with pytest.raises(store.PackError, match="sha256"):
        store.import_bundle(out)
    assert nothing_installed(pack_home)


def test_the_command_line(index, built, capsys):
    source = str(built / "packs.json")
    assert main(["packs", "install", "debug", "--index", source]) == 0
    assert main(["packs", "find", "gdb/bin/gdb-multiarch.exe"]) == 0
    assert capsys.readouterr().out.strip().endswith("gdb-multiarch.exe")
    assert main(["packs", "list", "--index", source, "--json"]) == 0
    rows = {r["id"]: r for r in json.loads(capsys.readouterr().out)}
    assert rows["debug"]["installed"] and rows[KIT]["installed"] is None
    assert main(["packs", "install", "nosuch", "--index", source]) == 2
    assert "no pack nosuch" in capsys.readouterr().err
    assert main(["packs", "remove", "debug"]) == 0
    assert main(["packs", "find", "gdb/bin/gdb-multiarch.exe"]) == 1


# -- building ------------------------------------------------------------------

def test_the_same_tree_builds_the_same_packs(built, tmp_path):
    packs.build(tmp_path, None, [KIT], qemu=False)
    entry = next(e for e in json.loads((built / "packs.json").read_text())
                 ["packs"] if e["id"] == KIT)
    again = json.loads((tmp_path / "packs.json").read_text())["packs"]
    assert again[0]["sha256"] == entry["sha256"]


def test_a_pack_missing_its_build_products_is_said(tmp_path):
    index = packs.build(tmp_path, None, ["debug", KIT], qemu=False)
    assert index["skipped"] == ["debug"]
    assert [e["id"] for e in index["packs"]] == [KIT]


def test_every_pack_has_a_name_the_store_accepts():
    import re
    for pack in packs.inventory():
        assert re.fullmatch(r"[a-z0-9][a-z0-9._-]*", pack.id), pack.id


def test_what_the_vsix_bundles_exists():
    ids = {p.id for p in packs.inventory()}
    assert set(packs.BUNDLED) <= ids


# -- a slim install ------------------------------------------------------------

@pytest.fixture(scope="module")
def slim(tmp_path_factory) -> Path:
    """The core's files alone, as a slim install has them."""
    root = tmp_path_factory.mktemp("slim")
    core = next(p for p in packs.inventory() if p.kind == "core")
    for f in core.files:
        (root / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / f, root / f)
    (root / "pack.json").write_text(json.dumps(
        {"id": "core", "version": store.core_version()}))
    return root


def in_slim(slim: Path, code: str, home: Path, **env) -> subprocess.CompletedProcess:
    # A slim install has its engines from packs: a checkout's own (PP_QEMU,
    # PP_RENODE) would be found first and hide what the packs lack
    clean = {k: v for k, v in os.environ.items()
             if k not in ("PYTHONPATH", "PP_BOARDS", "PP_QEMU", "PP_QEMU_AVR",
                          "PP_RENODE")}
    clean.update(PP_PACKS=str(home), **env)
    return subprocess.run([sys.executable, "-c", code], cwd=slim, env=clean,
                          capture_output=True, text=True, timeout=120)


def test_the_core_holds_no_content(slim):
    assert not (slim / "devices").exists()
    assert not (slim / store.BOARDS).exists()
    assert not (slim / "tools" / "pp_web" / "clicks.json").exists()
    assert not (slim / "tools" / "pp_renode").exists()
    assert not (slim / "tools" / "pp_mcp").exists()


def test_the_engine_starts_with_nothing_installed(slim, pack_home):
    r = in_slim(slim, """
import tools.pp_web.server as s
print(s.board_list(), s.template_list(), sorted(s.CLICKS), s.renode_session())
""", pack_home)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["[]", "[]", "[]", "None"]


def test_a_slim_engine_reads_everything_from_packs(slim, index, pack_home,
                                                   tmp_path):
    store.install([KIT, BOARD, "clicks-sensor"], index)
    r = in_slim(slim, f"""
import json, tools.pp_web.server as s
from tools import store
from tools.pp import kits
from tools.pp_analog import circuit
assert str(store.ROOT) != {str(ROOT)!r}
boards = {{b["id"]: b for b in s.board_list()}}
assert set(boards) == {{"{KIT}", "{BOARD}"}}, boards
assert kits.expand("samd21-xpro").startswith("mchp-kit,chip=atsamd21j18a-soc")
assert s.device_pads("atsamd21j18a")[0]
assert circuit.machine_device("samd21-xpro") == "atsamd21j18a"
assert "thermo8" in s.CLICKS
t = s.template_list()
assert t and all(x["board"] == "{BOARD}" for x in t)
assert all(x["built"] for x in t if x.get("firmware")), t
import tools.pp_web.bench as b
assert "thermo8" in b.CLICK_IDS
print("ok")
""", pack_home)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["ok"]


def test_a_slim_engine_serves_a_packs_files(slim, index, pack_home):
    """Over the page's own routes: pictures and Click art in packs."""
    store.install([BOARD, "clicks-sensor"], index)
    r = in_slim(slim, f"""
import asyncio, tempfile
from pathlib import Path
from aiohttp.test_utils import TestClient, TestServer
import tools.pp_web.server as s

async def main():
    home = tempfile.mkdtemp()
    app = s.make_app(workspace=Path(home) / "w.json")
    async with TestClient(TestServer(app)) as c:
        b = s.board_list()[0]
        assert (await c.get(b["image"])).status == 200
        assert (await c.get("/clicks/thermo8/top.png")).status == 200
        for bad in ("/clicks/%2e%2e/top.png", "/clicks/thermo8/%2e%2e%2fx.png",
                    "/boards/{BOARD}/board.json", "/boards/nosuch/top.png"):
            assert (await c.get(bad)).status == 404, bad
        assert (await c.get("/api/state")).status == 200
    print("ok")

asyncio.run(main())
""", pack_home, PP_WEB_BENCH_DIR=str(pack_home / "bench"))
    assert r.returncode == 0, r.stderr
    assert r.stdout.split()[-1] == "ok"


def test_a_slim_page_installs_a_board_and_runs_it(slim, built, pack_home,
                                                  qemu_path):
    """The page's whole path: offered, asked for over its WebSocket, the
    catalog updated, on the bench and running, in a slim engine."""
    r = in_slim(slim, f"""
import asyncio, json, tempfile
from pathlib import Path
from aiohttp.test_utils import TestClient, TestServer
import tools.pp_web.server as s

async def next_of(ws, kind):
    while True:
        m = json.loads((await ws.receive(timeout=30)).data)
        if m["type"] == kind:
            return m

async def main():
    app = s.make_app(workspace=Path(tempfile.mkdtemp()) / "w.json")
    async with TestClient(TestServer(app)) as c:
        state = app["state"]
        await state.pack_task
        ws = await c.ws_connect("/ws")
        m = await next_of(ws, "workspace")
        assert m["boards"] == [], m["boards"]
        offers = {{o["id"]: o for o in m["offers"]}}
        assert offers["{KIT}"]["download"] > 0

        await ws.send_json({{"type": "install-pack", "id": "nosuch"}})
        m = await next_of(ws, "packs")
        assert m["state"] == "failed" and "no pack nosuch" in m["text"], m

        await ws.send_json({{"type": "install-pack", "id": "{KIT}",
                            "add": True}})
        while True:
            m = await next_of(ws, "packs")
            assert m["state"] != "failed", m
            if m["state"] == "done":
                break
        await state.pack_task
        assert [t.board["id"] for t in state.twins] == ["{KIT}"]
        for _ in range(100):
            if "PP blinky" in state.twins[0].uart_log:
                break
            await asyncio.sleep(0.1)
        assert "PP blinky" in state.twins[0].uart_log, state.twins[0].uart_log
        assert "{KIT}" not in [o["id"] for o in state.offers]
    print("ok")

asyncio.run(main())
""", pack_home, PP_PACK_INDEX=str(built / "packs.json"),
                PP_QEMU=str(qemu_path),
                PP_WEB_BENCH_DIR=str(pack_home / "bench"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.split()[-1] == "ok"


def test_a_template_keeps_its_clicks_on_a_slim_engine(slim, index, pack_home):
    """The MC00's rotary template, from packs alone: both Clicks plugged."""
    store.install([BOARD], index)
    r = in_slim(slim, """
import asyncio, tempfile
from pathlib import Path
import tools.pp_web.server as s

async def main():
    app = s.make_app(workspace=Path(tempfile.mkdtemp()) / "w.json")
    state = app["state"]
    tpl = next(t for t in s.TEMPLATES if t["id"] == "mc00-rotary-oled")
    assert set(tpl["clicks"].values()) <= set(s.CLICKS), sorted(s.CLICKS)
    async def no_start(self, *a):
        pass
    s.Twin.start = no_start
    await state.apply_template(tpl["id"])
    plugged = {k: v and v["id"] for k, v in state.twins[0].clicks.items()}
    assert plugged == tpl["clicks"], plugged
    print("ok")

asyncio.run(main())
""", pack_home, PP_WEB_BENCH_DIR=str(pack_home / "bench"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.split()[-1] == "ok"


def test_a_checkout_asks_no_one_for_an_index(monkeypatch):
    """Development and CI stay off the network unless told otherwise."""
    from tools.pp_web import server
    monkeypatch.setattr(store, "read_index",
                        lambda *a: pytest.fail("a checkout went to the network"))
    app = server.App(None, None, workspace=store.home() / "w.json")
    import asyncio
    asyncio.run(app.read_offers())


def test_tools_in_a_pack_import_as_if_they_were_here(slim, index, pack_home):
    """The assistant pack: its tools/ and its wheels."""
    store.install(["assistant"], index)
    r = in_slim(slim, """
import importlib.util, tools
spec = importlib.util.find_spec("tools.pp_mcp")
assert "packs" in spec.origin or "home" in spec.origin, spec.origin
import pp_fake_wheel
print("ok")
""", pack_home)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["ok"]


def test_renodes_command_line_needs_nothing_a_slim_install_lacks(slim, index,
                                                                 pack_home):
    """yaml is a checkout's, for the silicon scoreboard."""
    store.install(["renode"], index)
    r = in_slim(slim, """
import sys
sys.modules["yaml"] = None      # as an import of it fails on a slim Python
import tools.pp_renode.__main__ as m
from tools.pp_renode.run import find_renode
assert "packs" in str(find_renode()) or "home" in str(find_renode())
try:
    m.main(["--help"])
except SystemExit as e:
    assert e.code == 0
print("ok")
""", pack_home)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split()[-1] == "ok"


def test_a_tool_installed_while_the_engine_runs_arrives(slim, built, pack_home):
    r = in_slim(slim, f"""
import importlib.util, tools
from tools import store
assert importlib.util.find_spec("tools.pp_mcp") is None
store.install(["assistant"], store.read_index({str(built / "packs.json")!r}))
tools.refresh()
assert importlib.util.find_spec("tools.pp_mcp") is not None
print("ok")
""", pack_home)
    assert r.returncode == 0, r.stderr


def test_hello_runs_on_a_slim_engine_from_a_pack(slim, index, pack_home,
                                                 qemu_path):
    store.install([BOARD], index)
    pack = pack_home / BOARD / store.manifest(BOARD)["version"]
    board = json.loads((pack / store.BOARDS / BOARD / "board.json")
                       .read_text(encoding="utf-8"))
    elf = pack / board["demo_elf"]
    assert elf.is_file()
    r = subprocess.run(             # blinky never exits: its banner will do
        [sys.executable, "-m", "tools.pp", "run", str(elf), "--machine",
         board["machine"], "--qemu", str(qemu_path), "--timeout", "3"],
        cwd=slim, capture_output=True, text=True, timeout=60,
        env={**{k: v for k, v in os.environ.items() if k != "PYTHONPATH"},
             "PP_PACKS": str(pack_home)})
    assert "PP blinky" in r.stdout, r.stdout + r.stderr

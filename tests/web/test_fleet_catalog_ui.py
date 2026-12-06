# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Fleet-scale Web Bench catalog endpoints, caching, and board picker UI tests."""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from tools.pp_web import server

ROOT = Path(__file__).resolve().parents[2]
REQUIRED_BOARD_FIELDS = {
    "id", "name", "part", "device", "category", "form_factor",
    "vendor", "engine", "image", "pictured",
}


async def _with_client(tmp_path: Path, fn):
    webapp = server.make_app(None, workspace=tmp_path / "workspace.json")
    async with TestClient(TestServer(webapp)) as client:
        return await fn(client)


def test_board_list_cold_and_cached_latency_and_fields():
    server.clear_catalog_caches()
    t0 = time.perf_counter()
    cold = server.board_list()
    cold_ms = (time.perf_counter() - t0) * 1000.0

    t1 = time.perf_counter()
    cached = server.board_list()
    cached_ms = (time.perf_counter() - t1) * 1000.0

    assert len(cold) >= 836
    assert len(cached) == len(cold)
    assert cold_ms < 500.0, f"cold board_list() took {cold_ms:.1f} ms (>= 500 ms)"
    assert cached_ms < 50.0, f"cached board_list() took {cached_ms:.1f} ms (>= 50 ms)"

    for item in cold[:20] + cold[-20:]:
        assert REQUIRED_BOARD_FIELDS <= set(item)
        assert item["id"]
        assert item["name"]
        assert item["vendor"]
        assert item["engine"] in ("renode", "qemu")

    # Mutating a returned item must not poison the in-memory cache
    cached[0]["name"] = "MUTATED"
    assert server.board_list()[0]["name"] != "MUTATED"


def test_api_boards_listing_caching_and_filters(tmp_path):
    async def run(client: TestClient):
        server.clear_catalog_caches()
        t0 = time.perf_counter()
        r_cold = await client.get("/api/boards")
        assert r_cold.status == 200
        d_cold = await r_cold.json()
        cold_ms = (time.perf_counter() - t0) * 1000.0

        t1 = time.perf_counter()
        r_cached = await client.get("/api/boards")
        assert r_cached.status == 200
        d_cached = await r_cached.json()
        cached_ms = (time.perf_counter() - t1) * 1000.0

        assert d_cold["total"] >= 836
        assert d_cold["count"] == d_cold["total"]
        assert len(d_cold["boards"]) == d_cold["total"]
        assert len(d_cold["vendors"]) >= 101
        assert len(d_cold["categories"]) >= 15
        assert d_cached["count"] == d_cold["count"]
        assert cold_ms < 500.0, f"cold GET /api/boards took {cold_ms:.1f} ms"
        assert cached_ms < 50.0, f"cached GET /api/boards took {cached_ms:.1f} ms"

        r_vendor = await client.get("/api/boards", params={"vendor": "Adafruit"})
        assert r_vendor.status == 200
        d_vendor = await r_vendor.json()
        assert d_vendor["count"] >= 50
        assert all(b["vendor"] == "Adafruit" for b in d_vendor["boards"])

        r_arch = await client.get("/api/boards", params={"arch": "avr8", "limit": "10"})
        assert r_arch.status == 200
        d_arch = await r_arch.json()
        assert d_arch["matched"] >= 100
        assert d_arch["count"] == 10
        assert all(b["category"] == "avr8" for b in d_arch["boards"])

        r_q = await client.get("/api/boards", params={"q": "picadillo"})
        assert r_q.status == 200
        d_q = await r_q.json()
        assert d_q["count"] >= 1
        assert any("picadillo" in b["id"] for b in d_q["boards"])

        r_bad = await client.get("/api/boards", params={"limit": "-3"})
        assert r_bad.status == 400

    asyncio.run(_with_client(tmp_path, run))


def test_api_carriers_catalog(tmp_path):
    async def run(client: TestClient):
        r = await client.get("/api/carriers")
        assert r.status == 200
        data = await r.json()
        assert data["total"] >= 44
        assert data["count"] == data["total"]
        assert len(data["carriers"]) >= 44
        assert all("id" in c and "name" in c for c in data["carriers"])

        r_q = await client.get("/api/carriers", params={"q": "xpro"})
        assert r_q.status == 200
        d_q = await r_q.json()
        assert d_q["count"] >= 1

    asyncio.run(_with_client(tmp_path, run))


def test_api_clicks_catalog_and_fallback(tmp_path, monkeypatch):
    async def run(client: TestClient):
        r = await client.get("/api/clicks/catalog")
        assert r.status == 200
        data = await r.json()
        assert data["total"] >= 149
        assert data["count"] == data["total"]
        assert data["modeled"] >= 38
        assert len(data["clicks"]) >= 149
        assert any(c["id"] == "thermo8" and c["modeled"] is True for c in data["clicks"])

        r_mod = await client.get("/api/clicks/catalog", params={"modeled": "true"})
        assert r_mod.status == 200
        d_mod = await r_mod.json()
        assert d_mod["count"] == data["modeled"]
        assert all(c["modeled"] is True for c in d_mod["clicks"])

        r_q = await client.get("/api/clicks/catalog", params={"q": "thermo"})
        assert r_q.status == 200
        d_q = await r_q.json()
        assert d_q["count"] >= 1

    asyncio.run(_with_client(tmp_path, run))

    # Fallback cleanly to store.clicks() when catalog/clicks_catalog.json is absent
    orig_find = server.store.find
    monkeypatch.setattr(
        server.store,
        "find",
        lambda rel: None if str(rel) == "catalog/clicks_catalog.json" else orig_find(rel),
    )
    server.clear_catalog_caches()
    fallback = server.clicks_catalog()
    assert len(fallback) == len(server.CLICKS)
    assert all(c["modeled"] is True for c in fallback)
    server.clear_catalog_caches()


def test_api_chips_verified_filtering_and_default_cap(tmp_path):
    async def run(client: TestClient):
        r_default = await client.get("/api/chips/verified")
        assert r_default.status == 200
        d_default = await r_default.json()
        assert d_default["total"] >= 3127
        assert d_default["matched"] >= 3127
        # Default limit caps the response so 3,127 rows are not dumped unfiltered
        assert d_default["limit"] == 100
        assert d_default["count"] == 100
        assert len(d_default["chips"]) == 100
        assert isinstance(d_default["summary"], dict)
        assert len(d_default["architectures"]) >= 19

        r_q = await client.get("/api/chips/verified", params={"q": "atmega328p"})
        assert r_q.status == 200
        d_q = await r_q.json()
        assert d_q["count"] >= 1
        assert any(c["device"] == "atmega328p" for c in d_q["chips"])

        r_arch = await client.get("/api/chips/verified", params={"arch": "AVR8", "limit": "20"})
        assert r_arch.status == 200
        d_arch = await r_arch.json()
        assert d_arch["count"] == 20
        assert d_arch["matched"] >= 150
        assert all(c["arch"] == "AVR8" for c in d_arch["chips"])

        r_bad = await client.get("/api/chips/verified", params={"limit": "bad"})
        assert r_bad.status == 400

    asyncio.run(_with_client(tmp_path, run))


def test_api_fleet_summary(tmp_path):
    async def run(client: TestClient):
        r = await client.get("/api/fleet/summary")
        assert r.status == 200
        s = await r.json()
        assert s["boards"] >= 836
        assert s["vendors"] >= 101
        assert s["architectures"] >= 19
        assert s["carriers_and_wings"] >= 44
        assert s["clicks_modeled"] >= 38
        assert s["clicks_catalog"] >= 149
        assert s["verified_chips"] >= 3127

    asyncio.run(_with_client(tmp_path, run))


def test_frontend_serves_board_picker_search_and_filters(tmp_path):
    async def run(client: TestClient):
        r_html = await client.get("/")
        assert r_html.status == 200
        html = await r_html.text()
        for dom_id in (
            'id="palette"', 'id="pal-q"', 'id="pal-list"',
            'id="pal-arch"', 'id="pal-vendor"', 'id="pal-count"',
            'id="pal-clear-filters"',
        ):
            assert dom_id in html, f"missing {dom_id} in index.html"

        r_js = await client.get("/static/workspace.js")
        assert r_js.status == 200
        js = await r_js.text()
        for token in (
            "pal-arch", "pal-vendor", "pal-count", "pal-clear-filters",
            "rebuildIndex", "BOARD_PAGE", "pictured !== false",
        ):
            assert token in js, f"missing {token} in workspace.js"

        r_css = await client.get("/static/style.css")
        assert r_css.status == 200
        css = await r_css.text()
        assert ".pal-filters" in css and "#pal-count" in css

    asyncio.run(_with_client(tmp_path, run))


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_workspace_js_client_filtering_behavior():
    """Verify workspace.js client-side search, arch/vendor filters and live counter."""
    script = r"""
const fs = require("fs");
class El {
  constructor(tag, id = "") {
    this.tagName = tag.toUpperCase();
    this.id = id;
    this.value = "";
    this._textContent = "";
    this._innerHTML = "";
    this.hidden = false;
    this.className = "";
    this.title = "";
    this.children = [];
    this.listeners = {};
    this.dataset = {};
    this.style = { setProperty() {} };
    this.classList = {
      set: new Set(),
      add(c) { this.set.add(c); },
      remove(c) { this.set.delete(c); },
      toggle(c, f) { if (f === undefined) { this.set.has(c) ? this.set.delete(c) : this.set.add(c); } else if (f) this.set.add(c); else this.set.delete(c); },
      contains(c) { return this.set.has(c); },
    };
  }
  set textContent(v) { this._textContent = String(v); if (this._textContent === "") this.children = []; }
  get textContent() { return this._textContent; }
  set innerHTML(v) { this._innerHTML = String(v); }
  get innerHTML() { return this._innerHTML; }
  appendChild(c) { this.children.push(c); return c; }
  append(...cs) { this.children.push(...cs); }
  remove() {}
  setAttribute() {}
  getBoundingClientRect() { return { left: 0, top: 0, right: 800, bottom: 600, width: 800, height: 600 }; }
  addEventListener(ev, fn) { (this.listeners[ev] ||= []).push(fn); }
  dispatch(ev) { for (const fn of this.listeners[ev] || []) fn({ target: this, preventDefault() {} }); }
  querySelector(sel) {
    if (sel === "b" || sel === "small" || sel === "h3") return new El(sel);
    if (sel === ".pal-thumb img") return this._innerHTML.includes("<img") ? new El("img") : null;
    return null;
  }
  querySelectorAll() { return []; }
}
const ids = [
  "canvas", "world", "bench-svg", "zoom-in", "zoom-out", "zoom-fit",
  "pal-q", "pal-arch", "pal-vendor", "pal-count", "pal-clear-filters",
  "pal-list", "palette-toggle", "empty", "ws-title", "ws-hint",
];
const byId = Object.fromEntries(ids.map((id) => [id, new El("div", id)]));
global.window = {
  innerWidth: 1200,
  addEventListener() {},
  removeEventListener() {},
};
global.document = {
  body: new El("body"),
  getElementById(id) { return byId[id] || null; },
  createElement(tag) { return new El(tag); },
  addEventListener() {},
  querySelector() { return null; },
  querySelectorAll() { return []; },
};
global.ResizeObserver = class { observe() {} };
global.requestAnimationFrame = () => {};
global.localStorage = { getItem() { return "open"; }, setItem() {} };
global.selected = null;

const src = fs.readFileSync(process.argv[1], "utf8");
const Workspace = new Function(src + "; return Workspace;")();
Workspace.init();

const boards = [
  { id: "ev15n46a", name: "PIC32CM MC00 Curiosity Pro (EV15N46A)", kind: "board", part: "EV15N46A", device: "pic32cm1216mc00048", category: "arm_m0p", vendor: "Microchip", form_factor: "cpro", engine: "renode", image: "/boards/ev15n46a/top.png", pictured: true },
  { id: "4dsystems-picadillo-35t", name: "4D Systems PICadillo 35T (PIC32MX795F512L)", kind: "board", part: "PICADILLO-35T", device: "pic32mx795f512l", category: "mips", vendor: "4D Systems", form_factor: "handheld", engine: "renode", image: "/boards/4dsystems-picadillo-35t/top.svg", pictured: true },
  { id: "adafruit-metro-m0", name: "Adafruit Metro M0 Express", kind: "board", part: "METRO-M0", device: "atsamd21g18a", category: "arm_m0p", vendor: "Adafruit", form_factor: "arduino_uno", engine: "renode", image: "/boards/adafruit-metro-m0/top.svg", pictured: true },
  { id: "arduino-uno", name: "Arduino Uno", kind: "board", part: "A000066", device: "atmega328p", category: "avr8", vendor: "Arduino", form_factor: "arduino_uno", engine: "renode", image: "/boards/arduino-uno/top.svg", pictured: true },
];
Workspace.board({ twins: [], boards, templates: [], catalog: {}, offers: [], bench_lib: {}, bench_pins: [] });

function renderedBoardIds() {
  const sec = byId["pal-list"].children.find((s) => s.className.includes("pal-board"));
  if (!sec) return [];
  const grid = sec.children.find((c) => c.className === "pal-items");
  return grid ? grid.children.map((el) => el.entry.id) : [];
}

const out = {};
out.initialCount = byId["pal-count"].textContent;
out.initialIds = renderedBoardIds();
out.archOptions = byId["pal-arch"].children.map((o) => o.value);
out.vendorOptions = byId["pal-vendor"].children.map((o) => o.value);

byId["pal-arch"].value = "arm_m0p";
byId["pal-arch"].dispatch("change");
out.archFilteredIds = renderedBoardIds();
out.archFilteredCount = byId["pal-count"].textContent;

byId["pal-vendor"].value = "Adafruit";
byId["pal-vendor"].dispatch("change");
out.archAndVendorIds = renderedBoardIds();

byId["pal-clear-filters"].dispatch("click");
byId["pal-q"].value = "atmega328p";
byId["pal-q"].dispatch("input");
out.queryIds = renderedBoardIds();
out.queryCount = byId["pal-count"].textContent;

console.log(JSON.stringify(out));
"""
    res = subprocess.run(
        ["node", "-e", script, str(ROOT / "tools/pp_web/static/workspace.js")],
        capture_output=True, text=True,
    )
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out["initialCount"] == "4 boards · 4 vendors"
    assert len(out["initialIds"]) == 4
    assert set(out["archOptions"]) == {"", "arm_m0p", "avr8", "mips"}
    assert set(out["vendorOptions"]) == {"", "4D Systems", "Adafruit", "Arduino", "Microchip"}
    assert out["archFilteredIds"] == ["ev15n46a", "adafruit-metro-m0"]
    assert out["archFilteredCount"] == "2 / 4 boards"
    assert out["archAndVendorIds"] == ["adafruit-metro-m0"]
    assert out["queryIds"] == ["arduino-uno"]
    assert "1 match" in out["queryCount"]

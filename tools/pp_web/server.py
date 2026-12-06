# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Web board view: serves the page, runs a twin per upload, and streams its
state over a WebSocket.

    py -m tools.pp_web [--port 8080] [--elf firmware.elf] [--board ev15n46a]
                       [--watch <project folder or ELF>] [--workspace FILE]

The workspace is what the page shows: a board (or none yet), its Click
boards, its firmware and the parts bench. It is kept in a file
(~/.pp_web/workspace.json, PP_WEB_BENCH_DIR or --workspace), so the engine
starts where it left off; --board picks a board instead. Templates
(templates.json) set up a board, its Clicks, a bench and firmware at once.

--watch follows a firmware project: whenever a newer ELF appears (an
MPLAB for VS Code build in out/, an MPLAB X build in dist/, or the file
itself), the twin restarts with it.

Messages to the page: {"type": "status"|"pins"|"uart"|"board"|"clicks",
...}; "pins" maps a PORT group ("a", "b") to 32 [driven-high, driven-low]
fractions of the last frame, "levels" each group's pad levels as a
32-bit mask (whoever drives them); "clickstate" maps "<slot>.<property>" to
the value of each property a plugged Click shows (display, sound); "board" carries the board, the Click
catalog and the adapters; "clicks" maps each header slot ("ext1") to its Click and control
values, or null.
Messages from the page: {"type": "select-board", "board": "<id>"|null}
(switches boards; null leaves the workspace without one), {"type":
"template", "id": "<template>"}, {"type": "button", "id": "sw0"|"reset",
"pressed": bool}, {"type": "uart", "data": str}, {"type": "click",
"slot": "ext1", "click": "thermo8"|null} (plugs or unplugs a Click: the
twin restarts with it, like a power cycle) and {"type": "control",
"slot": "ext1", "id": "temperature", "value": 31.5} (live) and
{"type": "stick", "slot": "ext1", "id": "stick", "x": .5, "y": -.2,
"pressed": false} (a joystick or a tilt, live; see stick_values()). POST
/api/firmware with the ELF as the body (re)starts the twin, and the
workspace keeps a copy to run next time; POST /api/board {"board": id|null}
switches boards and GET /api/state says which board and firmware run (the
VS Code extension's sidebar).

Engines: a board's twin runs on pp-qemu or on Renode (tools/pp_renode).
Which: the workspace's choice for that board ({"type": "engine", "twin":
key, "engine": "qemu"|"renode"|"auto"}), else the workspace's for all its
boards (the same message without "twin"), else $PP_TWIN_ENGINE, else the
board's own (board.json "engine"), else Renode. A board chosen for Renode
runs on pp-qemu when Renode cannot run it as the workspace has it (a Click
with no Renode model, a recording, a fault): {"type": "engine", "engine":
the one wanted, "running": the one running, "reason": why not the one
wanted, "unsupported": what the running one said it cannot do} says so,
and "status" carries "engine" (docs/design/renode-workspace.md).

The parts bench (bench.py): the page sends {"type": "bench", "bench":
{...}} (the whole bench, replaced) and {"type": "bench-prop", "id": "sw1",
"prop": "pressed", "value": true} (one property, live); it gets "bench"
(the bench as stored) and "benchstate" (the solved circuit: parts, pads,
nets, warnings, and "solver": "dc" or "ngspice"). The bench belongs to the
workspace: it stays when the board changes (its wires into the old board's
header holes go). --bench loads one from a file. A bench with a capacitor or an inductor changes in
time: when ngspice is installed and the machine has the co-simulation
port, it runs in the analog host (tools/pp_analog) in lockstep with the
twin, which restarts with it when the circuit changes; live properties (a
button, a switch, a pot) reach it without a restart.

Local, single-user prototype: one twin shared by every open page.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import shutil
import tempfile
import time
from copy import deepcopy
from pathlib import Path

from aiohttp import WSMsgType, web

import tools
from tools import store

from . import bench as benchlib
from . import timeline as tl
from .dgiview import DgiView
from . import product
from .project import Project
from . import pcb, pcb_export
from tools.model_registry import coverage
from tools.pp_analog import ngspice as ngspice_lib
from tools.pp_analog.launch import COSIM_MACHINES, HostError, HostProcess
from .session import DETERMINISTIC_ICOUNT, PORT_PATH, Session
from tools.pp import circuitpython, fatfs
from tools.pp import trace as tr

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
MAX_ELF = 4 * 1024 * 1024
WATCH_S = 1.0
FAULT_KINDS = ("short: pad, level (0 GND, 1 VDD); nack: addr (7-bit) or "
               "slot (its I2C Click); miso: host (an SPI host: sercom1, "
               "spi0), value")
# Build output: any .elf under an out/ (MPLAB for VS Code) or dist/
# (MPLAB X) folder of the watched project
WATCH_DIRS = {"out", "dist"}
WATCH_SKIP = {"node_modules", "__pycache__", "venv"}
TEMPLATES = store.templates()
# A wired Click's pins the twin routes (pp-qemu "wired"); RX/TX are not
WIRED_ROLES = ("an", "rst", "cs", "sck", "miso", "mosi", "pwm", "int",
               "scl", "sda")
BOARD_IMAGE = {".png", ".jpg", ".jpeg", ".svg", ".webp"}


def clear_catalog_caches() -> None:
    """Drop in-memory fleet/board catalog caches (called on pack reload)."""
    _CATALOG_CACHE.clear()


def reload_packs() -> None:
    """The installed packs changed: what they bring reaches what was read
    at the start."""
    store.changed()
    tools.refresh()
    clear_catalog_caches()
    TEMPLATES[:] = store.templates()
    CLICKS.clear()
    CLICKS.update(store.clicks())
    benchlib.CLICK_IDS.clear()
    benchlib.CLICK_IDS.update(CLICKS)


def device_file(device: str | None) -> Path:
    return store.path(f"devices/{device}.json")


def renode_session():
    """Renode's adapter (tools/pp_renode), where this install has one: the
    renode pack brings it. None without."""
    try:
        from tools.pp_renode import session
    except ImportError:
        return None
    return session


def renode_available(board: dict) -> bool:
    session = renode_session()
    return bool(session) and session.available(board)


def renode_clicks() -> list[str]:
    from tools.pp_renode.platform import CLICK_MODELS
    return sorted(CLICK_MODELS)


ENGINES = ("qemu", "renode")


def board_engine(board: dict) -> str:
    """The engine @board runs on unless the workspace says otherwise:
    $PP_TWIN_ENGINE, else board.json "engine" (a kit Renode alone runs says
    so in its "kit" block), else Renode; as the bench layer picks it
    (tools/bench/drivers/twin_engines.choose())."""
    pick = str(os.environ.get("PP_TWIN_ENGINE") or board.get("engine") or
               (board.get("kit") or {}).get("engine") or "renode").lower()
    return pick if pick in ENGINES else "renode"


def board_engines(board: dict) -> list[str]:
    """The engines that have @board at all: pp-qemu unless it is a kit of
    Renode's alone, Renode where it has the CPU and a console and is
    installed."""
    from tools.pp import kits
    return ([] if kits.renode_only(board) else ["qemu"]) + \
        (["renode"] if renode_available(board) else [])


def bench_dir() -> Path:
    return Path(os.environ.get("PP_WEB_BENCH_DIR") or
                Path.home() / ".pp_web")


def engines_dir() -> Path:
    """Where each running engine says where it listens (the MCP server
    finds it there): PP_WEB_ENGINES, else ~/.pp_web/engines"""
    return Path(os.environ.get("PP_WEB_ENGINES") or
                Path.home() / ".pp_web" / "engines")


def sercom_pads(device: str | None) -> dict[str, dict[str, int]]:
    """Per SERCOM, its PAD index on each pad: {"SERCOM1": {"PA16": 0}}."""
    path = device_file(device)
    if not device or not path.is_file():
        return {}
    out: dict[str, dict[str, int]] = {}
    for sig in json.loads(path.read_text(encoding="utf-8"))["signals"]:
        if sig["instance"].startswith("SERCOM") and sig["group"] == "PAD":
            out.setdefault(sig["instance"], {})[sig["pad"]] = sig["index"]
    return out


def bus_hosts(device: str | None) -> dict[str, list[str]]:
    """The models that host each bus, as the QOM names them: {"spi":
    ["sercom0", ...], "i2c": [...]} (SERCOMs host both; on AVR SPIn and
    TWIn)."""
    path = device_file(device)
    out: dict[str, list[str]] = {"spi": [], "i2c": []}
    if not device or not path.is_file():
        return out
    for inst in json.loads(path.read_text(encoding="utf-8"))["instances"]:
        name = inst["name"]
        if re.fullmatch(r"SERCOM\d+", name):
            out["spi"].append(name.lower())
            out["i2c"].append(name.lower())
        elif re.fullmatch(r"SPI\d+", name):
            out["spi"].append(name.lower())
        elif re.fullmatch(r"TWI\d+", name):
            out["i2c"].append(name.lower())
    return out


def wiring_fits(bus: str, pins: dict[str, str],
                sercoms: dict[str, dict[str, int]]) -> list[str]:
    """The SERCOMs that can drive a Click's SPI or I2C on @pins (as
    pp-qemu's pic32cm_soc_wire_click() looks for them)."""
    fits = []
    for inst, pads in sorted(sercoms.items()):
        if bus == "SPI":
            do, sck = pads.get(pins.get("mosi")), pads.get(pins.get("sck"))
            di = pads.get(pins.get("miso")) if "miso" in pins else -2
            if (do, sck) in ((0, 1), (2, 3), (3, 1), (0, 3)) and \
                    di is not None and di not in (do, sck):
                fits.append(inst)
        elif bus == "I2C":
            if pads.get(pins.get("sda")) == 0 and \
                    pads.get(pins.get("scl")) == 1:
                fits.append(inst)
    return fits


def click_i2c_address(click: str) -> int | None:
    """The 7-bit address of an I2C Click (the catalog's "I2C 0x18")"""
    m = re.match(r"I2C\s+0x([0-9a-fA-F]+)", CLICKS.get(click, {}).get("bus", ""))
    return int(m.group(1), 16) if m else None


def device_pads(device: str | None) -> tuple[list[str], dict]:
    """The pads of @device (devices/<device>.json), and per pad the ADC
    channels on it: {pad: [(QOM path of the ADC, channel)]}."""
    path = device_file(device)
    if not device or not path.is_file():
        return [], {}
    dev = json.loads(path.read_text(encoding="utf-8"))
    pads, ain = set(), {}
    for sig in dev["signals"]:
        if not re.fullmatch(r"P[A-Z]\d+", sig["pad"]):
            continue                    # RESET_N, VDD...
        pads.add(sig["pad"])
        if sig["instance"].startswith("ADC") and \
                sig["group"] in ("AIN", "AINP"):
            ain.setdefault(sig["pad"], []).append(
                (f"/machine/soc/{sig['instance'].lower()}", sig["index"]))
        elif sig["instance"] == "SDADC" and sig["group"] in ("INN", "INP"):
            # The SDADC's "ain": 2n is INNn, 2n + 1 is INPn
            ain.setdefault(sig["pad"], []).append(
                ("/machine/soc/sdadc",
                 2 * sig["index"] + (sig["group"] == "INP")))
    key = lambda p: (p[1], int(p[2:]))                  # noqa: E731
    return sorted(pads, key=key), ain


def newest_elf(target: Path) -> Path | None:
    """The newest build output of a project folder, or @target itself."""
    if target.is_file():
        return target
    best, best_mtime = None, -1.0
    for top, dirs, files in os.walk(target):
        # Not build output, and slow to walk (a workspace with an extension
        # in it has node_modules and a downloaded VS Code)
        dirs[:] = [d for d in dirs if d not in WATCH_SKIP and
                   not d.startswith(".")]
        rel = Path(top).relative_to(target).parts
        if not set(rel) & WATCH_DIRS:
            continue
        for name in files:
            if name.endswith(".elf"):
                try:
                    mtime = os.stat(os.path.join(top, name)).st_mtime
                except OSError:
                    continue            # being rewritten
                if mtime > best_mtime:
                    best, best_mtime = Path(top) / name, mtime
    return best


def build_stamp(elf: Path) -> list | None:
    """Which build @elf is: its path, time and size (as JSON keeps them)"""
    try:
        st = elf.stat()
    except OSError:
        return None
    return [str(elf), st.st_mtime_ns, st.st_size]


CLICKS = store.clicks()
ADAPTERS = json.loads((HERE / "adapters.json").read_text(encoding="utf-8"))


def watched(click: dict) -> list[tuple[str, ...]]:
    """QOM properties of a catalog Click that the page shows: its display,
    its sound (frequency, duty). A display panel's picture comes as
    (property, generation property): it is fetched only when the
    generation moves."""
    props = []
    # Toggles and monitors in the Click's panel (a BLE module's link and
    # what it sent the phone) follow their properties
    props += [(x["property"],) for x in click.get("toggles", [])]
    props += [(x["property"],) for x in click.get("monitors", [])]
    # A swatch shows the Click's own controls: nothing to poll
    if "display" in click and "property" in click["display"]:
        d = click["display"]
        props.append((d["property"], d["gen_property"]) if "gen_property" in d
                     else (d["property"],))
    if "sound" in click:
        props += [(click["sound"]["property"],),
                  (click["sound"]["duty_property"],)]
    return props


def stick_values(stick: dict, x: float, y: float) -> dict[str, int | str]:
    """QOM property values for a catalog stick at (@x, @y) in the unit
    circle. "stick": the axes scaled to "range". "tilt": the Click leans
    toward (x, y) by asin(r): an accelerometer at rest reads the opposite
    of gravity, so the axis that dips reads negative, and z (up from the
    Click) the rest of 1 g; "range" is 1 g in the properties' units. With
    "xyz_property" the three go in one "x y z" string, so the sensor
    never samples a half-updated vector."""
    full = stick["range"]
    if stick.get("mode") == "tilt":
        z = math.sqrt(max(0.0, 1 - x * x - y * y))
        g = [round(-x * full), round(-y * full), round(z * full)]
        if "xyz_property" in stick:
            return {stick["xyz_property"]: " ".join(map(str, g))}
        return {stick["x_property"]: g[0], stick["y_property"]: g[1],
                stick["z_property"]: g[2]}
    return {stick["x_property"]: round(x * full),
            stick["y_property"]: round(y * full)}


def slot_watch(slot: str, *prop: str) -> tuple[str, ...]:
    """The Session watch entry of a Click property (property[, generation
    property]) on @slot."""
    return (f"{slot}.{prop[0]}", f"/machine/{slot}-click", *prop)


def part_watch(board: dict) -> list[tuple[str, ...]]:
    """(key, path, property[, generation]) of what the board's own parts
    show or play (board.json "parts": a display panel, NeoPixels, a
    speaker)."""
    out = []
    for part in board.get("parts", []):
        for kind in ("display", "pixels", "audio"):
            d = part.get(kind)
            if d:
                out.append((f"{part['id']}.{d['property']}", part["path"],
                            d["property"],
                            *([d["gen_property"]] if "gen_property" in d
                              else [])))
    return out


_CATALOG_CACHE: dict[str, tuple[tuple[int, str | None], object]] = {}


def _catalog_cache_key() -> tuple[int, str | None]:
    return (store.generation(), os.environ.get("PP_PACKS"))


def _infer_board_category(b: dict) -> str:
    dev = str(b.get("device") or "").lower()
    if not dev:
        return ""
    if dev.startswith(("mpfs", "pic64gx")):
        return "riscv64"
    if dev.startswith(("atsama5", "sama5", "atsam9", "sam9")):
        return "mpu"
    if dev.startswith(("atsame7", "atsamv7", "atsams7", "atsamrh7", "samrh7")):
        return "arm_m7"
    if dev.startswith(("pic32ck", "pic32cz")):
        return "arm_m33"
    if dev.startswith(("atsame5", "atsamd5", "atsamg5", "atsam4", "wbz45",
                       "pic32wm", "pic32cx")):
        return "arm_m4"
    if dev.startswith(("atsaml10", "atsaml11")) or (
            dev.startswith("pic32cm") and ("ls00" in dev or "le00" in dev)):
        return "arm_m23"
    if dev.startswith(("atsamd", "atsamc", "atsaml", "atsamr", "atsamha",
                       "atsamda", "pic32cm")):
        return "arm_m0p"
    if dev.startswith("pic32m"):
        return "mips"
    if dev.startswith("dspic33"):
        return "dspic33"
    if dev.startswith("dspic30"):
        return "dspic30"
    if dev.startswith("pic24"):
        return "pic24"
    if dev.startswith("pic18"):
        return "pic18"
    if dev.startswith("pic16"):
        return "pic16"
    if dev.startswith("atxmega"):
        return "xmega"
    if dev.startswith("avr"):
        return "avr8x"
    if re.match(r"^attiny\d{1,2}[012][2467]$", dev):
        return "avr8x"
    if dev.startswith(("atmega", "attiny", "at90")):
        return "avr8"
    return ""


def _board_summary_engine(b: dict) -> str:
    pick = str(b.get("engine") or (b.get("kit") or {}).get("engine") or
               "renode").lower()
    if pick == "pp-renode":
        return "renode"
    return pick if pick in ENGINES else "renode"


def _board_list_cached() -> tuple[list[dict], list[str], list[str]]:
    key = _catalog_cache_key()
    hit = _CATALOG_CACHE.get("boards")
    if hit is not None and hit[0] == key:
        return hit[1]  # type: ignore[return-value]
    boards: list[dict] = []
    vendors: set[str] = set()
    categories: set[str] = set()
    for folder in store.boards().values():
        b = json.loads((folder / "board.json").read_text(encoding="utf-8"))
        bid = b["id"]
        img = b.get("image") or ""
        vendor = b.get("vendor") or "Microchip"
        category = b.get("category") or _infer_board_category(b)
        if vendor:
            vendors.add(vendor)
        if category:
            categories.add(category)
        boards.append({
            "id": bid,
            "name": b["name"],
            "kind": b.get("kind", "board"),
            "part": b.get("part") or "",
            "device": b.get("device"),
            "machine": b.get("machine"),
            "category": category,
            "form_factor": (b.get("form_factor") or
                            ("chip" if b.get("kind") == "chip" else "")),
            "vendor": vendor,
            "engine": _board_summary_engine(b),
            "image": f"/boards/{bid}/{img}" if img else "",
            # A board with no picture yet: the page asks for none
            "pictured": bool(img) and (folder / img).is_file(),
        })
    packed = (boards, sorted(vendors), sorted(categories))
    _CATALOG_CACHE["boards"] = (key, packed)
    return packed


def board_list() -> list[dict]:
    """Every board the page can show: lightweight cached summaries from
    boards/*/board.json."""
    boards, _, _ = _board_list_cached()
    return [dict(b) for b in boards]


def carriers_catalog() -> list[dict]:
    """Every carrier, wing, adapter and daughter board from catalog/carriers."""
    key = _catalog_cache_key()
    hit = _CATALOG_CACHE.get("carriers")
    if hit is not None and hit[0] == key:
        return hit[1]  # type: ignore[return-value]
    from tools.pp.compose import list_carriers
    items = list(list_carriers().values())
    _CATALOG_CACHE["carriers"] = (key, items)
    return items


def clicks_catalog() -> list[dict]:
    """Full Click catalog from catalog/clicks_catalog.json, falling back to
    store.clicks() when absent."""
    key = _catalog_cache_key()
    hit = _CATALOG_CACHE.get("clicks_catalog")
    if hit is not None and hit[0] == key:
        return hit[1]  # type: ignore[return-value]
    raw: dict = {}
    path = store.find("catalog/clicks_catalog.json")
    if path is not None and path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded
        except (OSError, ValueError):
            raw = {}
    if not raw:
        raw = store.clicks()
    modeled = set(CLICKS)
    items = [{"id": cid, "modeled": cid in modeled, **meta}
             for cid, meta in raw.items() if isinstance(meta, dict)]
    _CATALOG_CACHE["clicks_catalog"] = (key, items)
    return items


def verified_chips_catalog() -> dict:
    """Verified Microchip silicon catalog from catalog/chips-renode-verified.json."""
    key = _catalog_cache_key()
    hit = _CATALOG_CACHE.get("verified_chips")
    if hit is not None and hit[0] == key:
        return hit[1]  # type: ignore[return-value]
    data: dict = {"summary": {}, "chips": []}
    path = store.find("catalog/chips-renode-verified.json")
    if path is not None and path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, ValueError):
            pass
    _CATALOG_CACHE["verified_chips"] = (key, data)
    return data


def fleet_summary() -> dict:
    """Live fleet counts across boards, vendors, carriers, Clicks and chips."""
    boards, vendors, categories = _board_list_cached()
    carriers = carriers_catalog()
    clicks_full = clicks_catalog()
    vc = verified_chips_catalog()
    vc_summary = vc.get("summary") or {}
    chips = vc.get("chips") or []
    by_arch = vc_summary.get("by_architecture") or {}
    verified_count = int(
        vc_summary.get("renode_117_verified_pass")
        or sum(1 for c in chips if c.get("status") == "pass")
    )
    arch_count = sum(
        1 for v in by_arch.values()
        if isinstance(v, dict) and v.get("pass", 0) > 0
    )
    if not arch_count:
        arch_count = len({c.get("arch") for c in chips
                          if c.get("status") == "pass" and c.get("arch")})
    return {
        "boards": len(boards),
        "vendors": len(vendors),
        "categories": len(categories),
        "architectures": arch_count,
        "carriers_and_wings": len(carriers),
        "clicks_modeled": len(CLICKS),
        "clicks_catalog": len(clicks_full),
        "verified_chips": verified_count,
        "chips_total_in_matrix": len(chips),
    }


def template_firmware(tpl: dict) -> str | None:
    """The firmware of template @tpl: its own, else that of the prototype
    template it is the product design of ("product": {"from": ...}: the
    same ELF runs on both, and it ships once, with the prototype)."""
    src = (tpl.get("product") or {}).get("from")
    return tpl.get("firmware") or next(
        (t.get("firmware") for t in TEMPLATES if t["id"] == src), None)


def template_list() -> list[dict]:
    """The templates the page offers, each with whether its firmware is
    built here (else the board's own firmware runs)."""
    return [{**t, "built": bool(template_firmware(t)) and
             store.find(template_firmware(t)) is not None}
            for t in TEMPLATES if store.board(t["board"])]


def pin_groups(board: dict) -> tuple[str, ...]:
    """PORT groups ("a", "b", ...) the page shows: those of the board's
    LEDs and header INT pins, and A and B where the chip has them (a 32-pin
    PIC32CM has port A alone)."""
    pins = [p["pin"] for p in board["leds"]]
    pins += [p["pad"] for p in board.get("package", {}).get("pins", [])
             if p["gpio"]]
    pins += [h["int_pin"] for h in board["headers"] if "int_pin" in h]
    pins += [p for h in board["headers"] for p in h.get("mikrobus", {}).values()]
    return tuple(sorted(({"a", "b"} & chip_ports(board))
                        | {p[1].lower() for p in pins}))


def chip_ports(board: dict) -> set[str]:
    """The ports of the board's chip, from its pads in the device's signal
    table; A and B when it has no device file."""
    path = device_file(board.get("device"))
    if not path.is_file():
        return {"a", "b"}
    dev = json.loads(path.read_text(encoding="utf-8"))
    return {s["pad"][1].lower() for s in dev["signals"]
            if re.fullmatch(r"P[A-Z][0-9]+", s["pad"])}


def _bare_end(end: str) -> str:
    """A bench end without its board's key: "hole:b1/EXT1.3" ->
    "hole:EXT1.3"."""
    kind, sep, rest = end.partition(":")
    return f"{kind}:{rest.rpartition('/')[2]}" if sep and \
        kind in ("hole", "pin") else end


def _bare(pad: str) -> tuple[str, str]:
    """"b2/PA05" -> ("b2", "PA05"); "PA05" -> ("", "PA05")."""
    key, _, bare = pad.rpartition("/")
    return key, bare


class Twin:
    """One board on the workspace: its Click boards, its firmware and the
    QEMU running it. Its pads and header holes are the bench's
    "pin:<key>/PA05" and "hole:<key>/J801.3"; its messages to the page
    carry "twin": <key>."""

    def __init__(self, app: "App", key: str, board: str,
                 at: list[float] | tuple[float, float] = (0.0, 0.0)):
        self.app, self.key = app, key
        self.board_dir = store.board(board)
        self.board = json.loads((self.board_dir / "board.json").read_text(
            encoding="utf-8"))
        self.at = [float(at[0]), float(at[1])]
        self.slots = [h["slot"] for h in self.board["headers"] if "slot" in h]
        # slot -> {"id": click, "values": {control: value}} or None
        self.clicks: dict[str, dict | None] = {s: None for s in self.slots}
        self.drive = None               # the CIRCUITPY image, if any
        cp = self.board.get("circuitpython")
        if cp:
            self.drive = Path(tempfile.mkdtemp(prefix="pp_drive_")) / \
                "circuitpy.img"
            fatfs_files = fatfs.folder_files(self.board_dir / cp["drive"])
            self.drive.write_bytes(fatfs.build_image(fatfs_files))
        self.pads, self.ain = device_pads(self.board.get("device"))
        self.sercoms = sercom_pads(self.board.get("device"))
        self.hosts = bus_hosts(self.board.get("device"))
        self.chip_setup = dict(self.board.get("chip_setup", {}))
        descriptor = store.path(f"devices/{self.board.get('device')}.json")
        self.revisions = (json.loads(descriptor.read_text(encoding='utf-8')).get('core', {}).get('revisions') or {}) if descriptor.is_file() else {}
        self.revision_choice: int | None = None
        self.running_revision: int | None = None
        if self.board.get("kind") == "chip":
            bonded = {p["pad"] for p in self.board["package"]["pins"]
                      if p["gpio"]}
            self.pads = sorted(bonded)
            self.ain = {p: a for p, a in self.ain.items() if p in bonded}
        self.session: Session | None = None
        self.debug_run: dict | None = None
        self.debug_launch_token: str | None = None
        self._session_cleanups: set[asyncio.Task] = set()
        # The engine it runs on (docs/design/renode-workspace.md): the
        # workspace's choice for it (None: the workspace's for all, else
        # the board's own), the one running now, why that is not the one
        # wanted, and what the running one said it cannot do
        self.engine_choice: str | None = None
        self.engines = board_engines(self.board) or ["qemu"]
        self.running_engine: str | None = None
        self.engine_reason: str | None = None
        self.unsupported: list[str] = []
        self.elf: Path | None = None
        self.kept_elf: Path | None = None   # an upload, run again next time
        self.uart_log = ""
        self.uart_total = 0             # characters ever, a mark to wait from
        self.lock = asyncio.Lock()
        self.dgi: DgiView | None = None
        self.dgi_wanted: list[int] = []
        self.frame: dict = {}           # the last bench frame of its session
        self.bench_applied: dict[str, str] = {}     # PORT group -> value
        self.ain_applied: dict[str, dict[int, int]] = {}    # ADC -> ch: mV
        self.wired_running: str | None = None
        # Injected faults (not saved: a test's, not the board's)
        self.faults: list[dict] = []
        self.short_groups: set[str] = set()     # PORT groups shorted
        # Recording (since when, wall clock) and replaying a recording
        self.recording_since: float | None = None
        self.replaying: dict | None = None

    # -- where it is ----------------------------------------------------

    @property
    def view(self) -> dict:
        b = self.board
        return b.get("view_mm") or {"origin": b["origin_mm"],
                                    "size": b["size_mm"]}

    def to_bench(self, at_mm: list[float]) -> list[float]:
        """Board millimetres (y up) to the bench's (y down)."""
        v = self.view
        return [round(at_mm[0] - v["origin"][0] + self.at[0], 3),
                round(v["origin"][1] - at_mm[1] + self.at[1], 3)]

    def holes(self) -> dict[str, dict]:
        """Its header holes on the bench: {end: {"net", "label", "at_mm"
        (board), "at" (bench)}}."""
        out = {}
        for end, h in benchlib.header_holes(self.board).items():
            net = h["net"]
            if net and net.startswith("pin:"):
                net = f"pin:{self.key}/{net[4:]}"
            elif net and net.startswith("terminal:"):
                net = f"terminal:{self.key}/{net[9:]}"
            out[f"hole:{self.key}/{end[5:]}"] = {
                "net": net, "label": h["label"], "at_mm": h["at_mm"],
                "radius_mm": h.get("radius_mm", 0.8),
                "at": self.to_bench(h["at_mm"])}
        return out

    def bench_pins(self) -> list[dict]:
        """Its pads, as the palette offers them for wiring, with their
        board names."""
        names: dict[str, list[str]] = {}
        for label, pad in self.board.get("pin_labels", {}).items():
            names.setdefault(pad, []).append(label)
        for led in self.board["leds"]:
            names.setdefault(led["pin"], []).append(led["id"])
        return [{"pad": f"{self.key}/{p}", "label": " ".join(names.get(p, [])),
                 "adc": p in self.ain, "twin": self.key} for p in self.pads]

    def describe(self) -> dict:
        return {"key": self.key, "board": self.board, "at": self.at,
                "chip_setup": self.chip_setup, "name": self.board["name"], "spi_hosts": self.hosts["spi"],
                "engine": self.engine, "engines": self.engines,
                "engine_choice": self.engine_choice or "auto",
                "engine_default": self.engine_default,
                "engine_running": self.running_engine,
                "engine_reason": self.engine_reason,
                **self.revision_message(),
                "unsupported": self.unsupported,
                # The Clicks a Renode run has a model of
                "renode_clicks": renode_clicks() if "renode" in self.engines
                else []}

    # -- the engine --------------------------------------------------------

    @property
    def engine(self) -> str:
        """The engine wanted: this board's choice, else the workspace's,
        else the board's own; one that has the board."""
        want = self.engine_choice or self.app.engine_choice or \
            board_engine(self.board)
        return want if want in self.engines else self.engines[0]

    @property
    def engine_default(self) -> str:
        """What it runs on with no choice of its own ("auto")"""
        want = self.app.engine_choice or board_engine(self.board)
        return want if want in self.engines else self.engines[0]

    def engine_message(self) -> dict:
        return {"type": "engine", "twin": self.key, "engine": self.engine,
                "choice": self.engine_choice or "auto",
                "default": self.engine_default,
                "engines": self.engines, "running": self.running_engine,
                "reason": self.engine_reason,
                "unsupported": self.unsupported, **self.revision_message()}

    def checked_revision(self, revision) -> int | None:
        if revision is not None and (type(revision) is not int or not 0 <= revision <= 15 or revision not in self.revisions.values()):
            raise ValueError('Choose a declared silicon revision for this exact device, or Default')
        return revision

    def revision_message(self) -> dict:
        return dict(revisions=self.revisions, revision_choice=self.revision_choice,
                    revision_default=next(iter(self.revisions.values()), None),
                    revision_running=self.running_revision)

    async def set_revision(self, revision) -> None:
        revision = self.checked_revision(revision)
        pending_launch = any(item.get('twin') is self and item['state'] in {'pending','uploading','ready','claimed'}
                             for item in self.app.debug_launches.entries.values())
        if self.debug_run or self.debug_launch_token or pending_launch or self.recording_since or self.replaying:
            raise ValueError('Disconnect the debugger and finish recording/replay before changing silicon revision')
        if self.engine != 'renode':
            raise ValueError('Silicon revision selection requires Renode')
        if revision == self.revision_choice:
            return
        restart = self.running_engine == 'renode'
        self.revision_choice = revision
        self.app.save_workspace()
        self.app.emit(self.app.workspace_message())
        if restart:
            await self.stop()
            await self.start(self.elf)

    async def set_engine(self, engine: str) -> None:
        """Run on @engine ("qemu", "renode"; "auto": the workspace's, else
        the board's own) from now on: the firmware starts again on it."""
        choice = engine if engine in ENGINES else None
        if (choice and choice not in self.engines) or \
                choice == self.engine_choice:
            return
        before = self.running_engine
        self.engine_choice = choice
        self.app.save_workspace()
        self.app.emit(self.app.workspace_message())
        if self.engine != before:
            await self.stop()
            await self.start(self.elf)

    def renode_gaps(self, *, record: bool = False,
                    debug: bool = False) -> list[str]:
        """Why Renode cannot run this board as the workspace has it now
        (@record: a run to record or replay; @debug: under a debugger);
        empty when it can. What Renode has is tools/pp_renode's to say
        (session.features(), click_gap())."""
        rs = renode_session()
        if not rs or "renode" not in self.engines:
            return ["Renode is not installed, or has no CPU or console for "
                    f"the {self.board['name']}"]
        feats = rs.features(self.board)
        gaps = []
        if record:
            gaps.append("record and replay need pp-qemu's event recorder")
        if debug and not feats["debug"]:
            gaps.append("the debugger attaches to pp-qemu's gdb stub")
        plugged = [c["id"] for c in self.clicks.values() if c] + \
            [w["id"] for w in self.wired().values() if w["plugged"]]
        for cid in plugged:
            why = rs.click_gap(cid) or (None if feats["clicks"] else
                                        rs.PORT_GAP.format(what="A Click"))
            if why and why not in gaps:
                gaps.append(why)
        if self.bench_groups() and not feats["bench"]:
            gaps.append(rs.PORT_GAP.format(what="The parts bench"))
        if self.app.analog_for(self):
            gaps.append("the bench's circuit changes in time (a capacitor "
                        "or an inductor a pad can see): it runs in ngspice "
                        "in lockstep with pp-qemu")
        if self.faults:
            gaps.append("injected faults are pp-qemu's")
        if self.dgi_wanted:
            gaps.append("the data visualizer's streams (DGI) come from "
                        "pp-qemu")
        if self.drive:
            gaps.append("the CIRCUITPY drive is on pp-qemu's flash")
        parts = [p["id"] for p in self.board.get("parts", [])]
        if parts:
            gaps.append(f"the board's own parts ({', '.join(parts)}) have "
                        "no Renode model yet")
        if self.chip_setup != self.board.get("chip_setup", {}):
            gaps.append("a chip setup other than the package's defaults "
                        "(supply, crystals)")
        return gaps

    def pick_engine(self, *, record: bool = False, debug: bool = False
                    ) -> tuple[str | None, str | None]:
        """(the engine a run starts on, why it is not the one wanted):
        Renode when it is wanted and can; pp-qemu when Renode cannot,
        saying why; (None, why) when the board is Renode's alone and
        Renode cannot."""
        if self.engine != "renode":
            return "qemu", None
        gaps = self.renode_gaps(record=record, debug=debug)
        if not gaps:
            return "renode", None
        return ("qemu" if "qemu" in self.engines else None), "; ".join(gaps)

    async def recheck_engine(self) -> None:
        """The workspace changed under a twin running on Renode: when
        Renode can no longer run it (a part on its pads it has no model
        for, a fault), the firmware starts again, on pp-qemu, saying why."""
        if self.session and self.running_engine == "renode" and self.elf \
                and self.renode_gaps():
            await self.run(self.elf)

    @property
    def live(self) -> bool:
        """Whether its session takes controls now"""
        s = self.session
        return bool(s and (s.qmp or (s.engine == "renode" and s.monitor)))

    def emit(self, msg: dict) -> None:
        if msg["type"] == "uart":
            self.uart_log = (self.uart_log + msg["data"])[-20000:]
            self.uart_total += len(msg["data"])
        elif msg["type"] == "unsupported":
            # What the running engine said it cannot do: shown, not faked
            self.unsupported = list(msg.get("what") or [])
            msg = self.engine_message()
        elif msg["type"] == "status" and msg.get("state") == "running":
            msg = {**msg, "engine": self.running_engine or "qemu",
                   **({"engine_reason": self.engine_reason}
                      if self.engine_reason else {})}
        self.app.emit({**msg, "twin": self.key})

    # -- Click boards -----------------------------------------------------

    def wired(self) -> dict[str, dict]:
        """The Clicks on the bench wired to its pads"""
        return {p: w for p, w in self.app.wired.items()
                if w.get("twin") == self.key}

    def wired_option(self) -> str:
        """pp-qemu's "wired": name=click:role.PAD:... per plugged Click"""
        return "/".join(
            f"{pid}={w['id']}:" + ":".join(f"{r}.{pad}" for r, pad in
                                           sorted(w["pins"].items()))
            for pid, w in sorted(self.wired().items()) if w["plugged"])

    def clicks_message(self) -> dict:
        return {"type": "clicks", "clicks": self.clicks,
                "wired": self.wired(),
                "wired_warnings": self.app.wired_warnings,
                "twin": self.key}

    def machine(self) -> str:
        opts = [f"{slot}={c['id']}" for slot, c in self.clicks.items() if c]
        names = {"vcc_mv": "vcc", "xosc_hz": "xosc-hz",
                 "xosc32k_hz": "xosc32k-hz", "xosc1_hz": "xosc1-hz"}
        opts.extend(f"{names[k]}={v}" for k, v in self.chip_setup.items())
        if self.board.get("dgi"):
            opts.append("dgi=dgi")
        if self.wired_option():
            opts.append(f"wired={self.wired_option()}")
        return ",".join([self.board.get("machine") or self.board["id"], *opts])

    def checked_chip_setup(self, values: dict) -> dict:
        """Only supported, finite integer settings; never raw QEMU args."""
        out = dict(self.chip_setup)
        if not isinstance(values, dict) or set(values) - set(out):
            raise ValueError("unknown chip setup setting")
        for name, value in values.items():
            if isinstance(value, bool) or not isinstance(value, (int, float)) \
                    or not math.isfinite(value) or int(value) != value:
                raise ValueError(f"{name}: expected an integer")
            low, high = (0, 100_000_000)
            if self.board["device"] == "avr64ea48":
                high = 20_000_000
            if name == "vcc_mv":
                low, high = ((1710, 3630) if
                             self.board["device"] == "atsame51j20a" else
                             (2700, 5500))
            if not low <= value <= high:
                raise ValueError(f"{name}: expected {low}–{high}")
            out[name] = int(value)
        return out

    def click_at(self, slot: str) -> dict | None:
        """The Click in mikroBUS @slot, or the wired one with part id
        @slot (it is /machine/<slot>-click either way)."""
        c = self.clicks.get(slot)
        if c:
            return c
        w = self.wired().get(slot)
        return w if w and w["plugged"] else None

    def click_watch(self) -> list[tuple[str, ...]]:
        """(key, path, property[, generation property]) of what each
        plugged Click and the board's own parts show, polled live."""
        plugged = {**{s: c for s, c in self.clicks.items() if c},
                   **{s: w for s, w in self.wired().items() if w["plugged"]}}
        return [slot_watch(slot, *prop) for slot, c in plugged.items()
                for prop in watched(CLICKS[c["id"]])] + \
            part_watch(self.board)

    async def plug(self, slot: str, click: str | None) -> None:
        if slot not in self.clicks or (click and click not in CLICKS):
            return
        self.clicks[slot] = click and {
            "id": click,
            "values": {c["id"]: c["default"] for c in CLICKS[click]["controls"]}}
        self.app.save_workspace()
        self.emit(self.clicks_message())
        if self.elf:
            await self.run(self.elf)

    async def control(self, slot: str, cid: str, value: float) -> None:
        c = self.click_at(slot)
        ctl = c and next((x for x in CLICKS[c["id"]]["controls"]
                          if x["id"] == cid), None)
        btn = c and next((x for x in CLICKS[c["id"]].get("buttons", []) +
                          CLICKS[c["id"]].get("toggles", [])
                          if x["id"] == cid), None)
        if btn and self.live:
            try:                        # a button on the Click: held or not
                await self.session.set_click(slot, btn["property"], bool(value))
            except (RuntimeError, ConnectionError):
                pass
            return
        if not ctl:
            return
        value = min(max(float(value), ctl["min"]), ctl["max"])
        c["values"][cid] = value
        self.emit(self.clicks_message())
        if self.live:
            try:
                await self.session.set_click(slot, ctl["property"],
                                             round(value * ctl["scale"]))
            except (RuntimeError, ConnectionError):
                pass                    # restarting; run() applies it

    async def click_text(self, slot: str, iid: str, text: str) -> None:
        """A text input of the Click's panel ("inputs": what a phone sends
        the BLE module): the string to its property."""
        c = self.click_at(slot)
        inp = c and next((x for x in CLICKS[c["id"]].get("inputs", [])
                          if x["id"] == iid), None)
        if inp and self.live:
            try:
                await self.session.set_click(slot, inp["property"], text)
            except (RuntimeError, ConnectionError):
                pass

    async def part_stick(self, pid: str, sid: str, x: float,
                         y: float) -> None:
        """A stick on a board part (board.json "parts") moved: the IMU's
        tilt goes to the part's QOM path and its "also" paths."""
        part = next((p for p in self.board.get("parts", [])
                     if p["id"] == pid), None)
        st = part and next((k for k in part.get("sticks", [])
                            if k["id"] == sid), None)
        if not st or not self.live:
            return
        r = math.hypot(x, y)
        if r > 1:
            x, y = x / r, y / r
        for path in [part["path"], *part.get("also", [])]:
            for prop, value in stick_values(st, x, y).items():
                try:
                    await self.session.set_prop(path, prop, value)
                except (RuntimeError, ConnectionError):
                    pass                # absent (an optional breakout)

    async def stick(self, slot: str, sid: str, x: float, y: float,
                    pressed: bool | None) -> None:
        """A stick on the Click in @slot moved to (@x, @y), both -1..1 (y
        up, inside the unit circle): a joystick's axes, or, in "tilt"
        mode, which way the Click leans (gravity on its x, y, z)."""
        c = self.click_at(slot)
        st = c and next((k for k in CLICKS[c["id"]].get("sticks", [])
                         if k["id"] == sid), None)
        if not st or not self.live:
            return
        r = math.hypot(x, y)
        if r > 1:
            x, y = x / r, y / r
        values = stick_values(st, x, y)
        if pressed is not None and "press_property" in st:
            values[st["press_property"]] = bool(pressed)
        try:
            for prop, value in values.items():
                await self.session.set_click(slot, prop, value)
        except (RuntimeError, ConnectionError):
            pass

    # -- firmware -----------------------------------------------------------

    def circuitpython_elf(self) -> Path | None:
        """The board's stock CircuitPython (from the cache; fetched once
        with py -m tools.pp.circuitpython fetch)."""
        cp = self.board.get("circuitpython")
        if not cp:
            return None
        elf = circuitpython.elf_path(cp["version"], cp["board_id"])
        return elf if elf.is_file() else None

    async def default_firmware(self) -> Path | None:
        """What the board runs until the user gives it firmware: its demo
        (board.json "demo_elf", if built), else its stock CircuitPython,
        downloaded once into the cache."""
        demo = self.board.get("demo_elf")
        if demo and store.find(demo):
            return store.find(demo)
        cp = self.board.get("circuitpython")
        if not cp or self.circuitpython_elf():
            return self.circuitpython_elf()
        self.emit({"type": "status", "state": "idle",
                   "text": f"downloading CircuitPython {cp['version']} "
                           "(once)..."})
        try:
            return await asyncio.get_running_loop().run_in_executor(
                None, circuitpython.fetch, cp["version"], cp["board_id"])
        except (OSError, ValueError) as err:
            self.emit({"type": "status", "state": "idle",
                       "text": f"no CircuitPython: download failed ({err})"})
            return None

    def keep_firmware(self, elf: Path) -> None:
        """Keep a copy of an uploaded @elf beside the workspace file: the
        workspace runs it again next time."""
        try:
            d = self.app.workspace_file.parent / "firmware"
            d.mkdir(parents=True, exist_ok=True)
            dest = d / (elf.name if len(self.app.twins) < 2 else
                        f"{self.key}-{elf.name}")
            if elf.resolve() != dest.resolve():
                shutil.copyfile(elf, dest)
            self.kept_elf = dest
        except OSError:
            return
        self.app.save_workspace()

    def files_message(self) -> dict:
        """The CIRCUITPY drive for the page: every file, and code.py."""
        if not self.drive:
            return {"type": "files", "files": None, "twin": self.key}
        try:
            fat = fatfs.FatImage(bytearray(self.drive.read_bytes()))
            files = [{"path": p, "size": e.size, "dir": e.is_dir}
                     for p, e in fat.walk()]
            code = fat.read("code.py").decode("utf-8", "replace") \
                if fat.lookup("code.py") else ""
        except (OSError, fatfs.FatError) as e:
            return {"type": "files", "files": [], "error": str(e),
                    "twin": self.key}
        return {"type": "files", "files": files, "code": code,
                "twin": self.key}

    async def save_file(self, path: str, text: str) -> None:
        """Write @path on the CIRCUITPY drive; the twin restarts with it
        (the twin holds the image while it runs)."""
        if not self.drive or not path:
            return
        await self.stop()
        data = bytearray(self.drive.read_bytes())
        fatfs.FatImage(data).write(path, text.encode("utf-8"))
        self.drive.write_bytes(data)
        self.emit(self.files_message())
        if self.elf:
            await self.run(self.elf)

    def status_message(self) -> dict:
        if self.session:
            return {"type": "status", "state": "running",
                    "elf": self.session.elf.name, "twin": self.key,
                    "engine": self.running_engine or "qemu",
                    **({"engine_reason": self.engine_reason}
                       if self.engine_reason else {})}
        if self.elf:
            return {"type":"status", "state":"stopped", "text":"Stopped",
                    "elf":self.elf.name, "code":0, "twin":self.key}
        return {"type": "status", "state": "idle",
                "text": "no firmware: drop an ELF built for this board",
                "twin": self.key}

    # -- the bench -------------------------------------------------------

    def bench_groups(self) -> tuple[str, ...]:
        """PORT groups of its pads the bench uses"""
        return tuple(sorted({benchlib.pad_ref(p)[0]
                             for p in self.app.bench.pads
                             if _bare(p)[0] == self.key}))

    def bench_session(self) -> None:
        """Tell its session what the bench needs polled."""
        if self.session:
            groups = self.bench_groups()
            self.session.bench_active = bool(groups)
            self.session.bench_groups = groups
            self.session.groups = tuple(sorted(set(self.session.groups) |
                                               set(groups)))

    async def bench_apply(self, res: benchlib.Result) -> None:
        """Its input pads read the level the bench settles them at; its
        ADC channels read their pad's voltage."""
        if not self.live:
            return
        inputs = {b: lvl for p, lvl in res.inputs.items()
                  for k, b in [_bare(p)] if k == self.key}
        groups = set(self.bench_groups()) | set(self.bench_applied)
        for g, (mask, level) in benchlib.pad_drives(inputs, groups).items():
            val = f"{mask:x} {level:x}"
            if self.bench_applied.get(g, "0 0") == val:
                continue
            self.bench_applied[g] = val
            try:
                await self.session.set_prop(PORT_PATH, f"p{g}-bench", val)
            except (RuntimeError, ConnectionError):
                pass                    # no such group, or restarting
        want: dict[str, dict[int, int]] = {}
        for pad, volts in res.volts.items():
            key, bare = _bare(pad)
            if key != self.key:
                continue
            for path, ch in self.ain.get(bare, []):
                want.setdefault(path, {})[ch] = round(volts * 1000)
        for path in set(want) | set(self.ain_applied):
            new, old = want.get(path, {}), self.ain_applied.get(path, {})
            if new == old:
                continue
            items = {**{ch: -1 for ch in old}, **new}
            self.ain_applied[path] = new
            try:
                await self.session.set_prop(
                    path, "ain", ",".join(f"{c}={mv}"
                                          for c, mv in sorted(items.items())))
            except (RuntimeError, ConnectionError):
                pass                    # no ADC model on this device

    # -- injected faults ---------------------------------------------------

    def check_fault(self, f: dict) -> dict:
        """@f as a fault of this board, or ValueError: {"kind": "short",
        "pad", "level"} (shorted to VDD or GND), {"kind": "nack", "addr"}
        (or "slot": its I2C Click; that address NACKs), {"kind": "miso",
        "host", "value"} (what that SPI host reads; "sercom" names it
        too)."""
        kind = f.get("kind")
        if kind == "short":
            pad = str(f.get("pad", "")).upper()
            if pad not in self.pads:
                raise ValueError(f"{self.board['name']} has no pad {pad}")
            level = f.get("level", 0)
            return {"kind": "short", "pad": pad,
                    "level": 1 if level in (1, True, "1", "vdd", "high")
                    else 0}
        if kind == "nack":
            slot, addr = f.get("slot"), f.get("addr")
            if addr is None and slot:
                c = self.click_at(str(slot))
                addr = click_i2c_address(c["id"]) if c else None
                if addr is None:
                    raise ValueError(f"no I2C Click in {slot}")
            try:
                addr = int(addr, 16) if isinstance(addr, str) else int(addr)
            except (TypeError, ValueError):
                raise ValueError("nack needs addr or slot") from None
            if not 0 <= addr < 128:
                raise ValueError(f"0x{addr:x} is not a 7-bit address")
            return {"kind": "nack", "addr": addr,
                    **({"slot": str(slot)} if slot else {})}
        if kind == "miso":
            host = str(f.get("host") or f.get("sercom") or "").lower()
            if host not in self.hosts["spi"]:
                raise ValueError(f"{self.board['name']} has no SPI host "
                                 f"{host!r} ({', '.join(self.hosts['spi'])})")
            value = f.get("value", 0xFF)
            try:
                value = int(value, 16) if isinstance(value, str) \
                    else int(value)
            except ValueError:
                raise ValueError(f"miso value {value!r}") from None
            # A SERCOM's characters have up to 9 bits, an AVR SPI's 8
            mask = 0x1FF if host.startswith("sercom") else 0xFF
            return {"kind": "miso", "host": host, "value": value & mask}
        raise ValueError(f"unknown fault {kind!r} ({FAULT_KINDS})")

    async def set_faults(self, faults: list) -> None:
        """Replace its faults (ValueError: one is not a fault; none change)"""
        self.faults = [self.check_fault(f) for f in faults]
        await self.recheck_engine()     # faults are pp-qemu's
        await self.apply_faults()
        self.emit(self.faults_message())

    def faults_message(self) -> dict:
        return {"type": "faults", "faults": self.faults}

    async def apply_faults(self) -> None:
        """Its faults on its QEMU: shorts on the PORT, NACKed addresses on
        the I2C hosts, stuck MISO lines on the SPI hosts"""
        s = self.session
        if not (s and s.qmp):
            return
        shorts: dict[str, tuple[int, int]] = {}
        for f in self.faults:
            if f["kind"] == "short":
                g, bit = f["pad"][1].lower(), int(f["pad"][2:])
                mask, level = shorts.get(g, (0, 0))
                shorts[g] = (mask | 1 << bit, level | f["level"] << bit)
        sets = [(PORT_PATH, f"p{g}-short", "%x %x" % shorts.get(g, (0, 0)))
                for g in sorted(set(shorts) | self.short_groups)]
        self.short_groups = set(shorts)
        nack = ",".join(f"{f['addr']:x}" for f in self.faults
                        if f["kind"] == "nack")
        for name in self.hosts["i2c"]:
            sets.append((f"/machine/soc/{name}", "fault-nack", nack))
        for name in self.hosts["spi"]:
            miso = next((f"{f['value']:x}" for f in self.faults
                         if f["kind"] == "miso" and f["host"] == name), "")
            sets.append((f"/machine/soc/{name}", "fault-miso", miso))
        for path, prop, val in sets:
            try:
                await s.set_prop(path, prop, val)
            except (RuntimeError, ConnectionError):
                pass                    # an older QEMU, or restarting

    # -- recording and replaying ---------------------------------------------

    def recordings_dir(self) -> Path:
        return self.app.workspace_file.parent / "recordings"

    def recordings(self) -> list[dict]:
        """Its board type's recordings, the newest first"""
        out = []
        files = sorted(self.recordings_dir().glob("*.json"),
                       key=lambda p: p.stat().st_mtime, reverse=True) \
            if self.recordings_dir().is_dir() else []
        for f in files:
            try:
                rec = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if rec.get("board") == self.board["id"]:
                out.append({k: rec.get(k) for k in (
                    "name", "firmware", "duration_ns", "events", "saved")} |
                    {"inputs": len(rec.get("inputs", []))})
        return out

    def recorder_message(self) -> dict:
        s = self.session
        return {"type": "recorder", "twin": self.key,
                "recording_since": self.recording_since,
                "deterministic": bool(s and s.deterministic),
                "replaying": self.replaying,
                "recordings": self.recordings()}

    async def record_start(self) -> None:
        """Run its firmware again from reset, so that the run replays
        exactly: each input is kept with the virtual time it took effect"""
        if not self.elf:
            raise ValueError("no firmware to record")
        if await self.run(self.elf, deterministic=True):
            self.recording_since = time.time()
        self.emit(self.recorder_message())

    def record_stop(self, name: str | None = None) -> dict:
        """Save what was recorded (the firmware, the machine, the starting
        settings, the inputs and digests of all that happened) under
        @name, else the board and the time; its summary"""
        s = self.session
        if not (s and s.deterministic and self.recording_since and
                s.trace_store):
            raise ValueError("not recording")
        name = re.sub(r"[^A-Za-z0-9_.-]+", "-", name or "").strip("-.") or \
            f"{self.board['id']}-{time.strftime('%Y%m%d-%H%M%S')}"
        store, d = s.trace_store, self.recordings_dir()
        end = store.now
        d.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(s.elf, d / f"{name}.elf")
        digests = tr.digests(store, end)
        rec = {"version": 1, "name": name, "board": self.board["id"],
               "machine": s.machine, "icount": DETERMINISTIC_ICOUNT,
               "firmware": s.elf.name, "elf": f"{name}.elf",
               "duration_ns": end, **s.recording(), "digests": digests,
               "events": sum(b[2] for b in digests),
               "saved": time.strftime("%Y-%m-%dT%H:%M:%S")}
        (d / f"{name}.json").write_text(json.dumps(rec), encoding="utf-8")
        self.recording_since = None
        self.emit(self.recorder_message())
        return {k: rec[k] for k in ("name", "duration_ns", "events")} | \
            {"inputs": len(rec["inputs"]), "path": str(d / f"{name}.json")}

    async def replay(self, name: str, pace: bool = True) -> None:
        """Run recording @name again: its firmware and machine from reset,
        its inputs at their virtual times; then say whether everything
        happened as recorded"""
        path = self.recordings_dir() / f"{Path(name).stem}.json"
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise ValueError(f"no recording {name}") from None
        if rec.get("board") != self.board["id"]:
            raise ValueError(f"{name} was recorded on {rec.get('board')}")
        self.replaying = {"name": rec["name"], "end": rec["duration_ns"],
                          "pace": pace, "state": "running"}
        if not await self.run(self.recordings_dir() / rec["elf"],
                              replay=rec, pace=pace):
            self.replaying = None
            return
        self.emit(self.recorder_message())
        asyncio.create_task(self._judge(self.session, rec))

    async def _judge(self, s: Session, rec: dict) -> None:
        """Once replay @s passes the recording's end, compare digests"""
        last, still = -1, 0.0
        while s is self.session and s.trace_store.now < rec["duration_ns"]:
            await asyncio.sleep(0.1)
            still = 0.0 if s.trace_store.now != last else still + 0.1
            last = s.trace_store.now
            if still > 15:
                self.replaying["state"] = "stalled"
                self.emit(self.recorder_message())
                return
        if s is not self.session:
            return
        verdict = tr.compare(rec["digests"],
                             tr.digests(s.trace_store, rec["duration_ns"]))
        self.replaying.update(state="same" if verdict["same"] else "differs",
                              verdict=verdict)
        self.emit(self.recorder_message())

    # -- running -----------------------------------------------------------

    async def _stop_dgi(self) -> None:
        if self.dgi:
            await self.dgi.stop()
        self.dgi = None

    async def stop(self, *, expected_debug_token: str | None = None) -> bool:
        """Stop its QEMU (and the circuit simulated with it)."""
        async with self.lock:
            if expected_debug_token and expected_debug_token not in ((self.debug_run or {}).get('token'), self.debug_launch_token):
                return False
            self.debug_run = None
            self.debug_launch_token = None
            await self._stop_dgi()
            if self.session:
                await self.session.stop()
                self.session = None
            if self.app.analog_twin is self:
                self.app._stop_analog()
            if self.running_engine:
                self.running_engine = None
                self.running_revision = None
                self.emit(self.engine_message())
            return True

    async def run(self, elf: Path, debug_port: int | None = None, *,
                  deterministic: bool = False, replay: dict | None = None,
                  pace: bool = True, revision: int | None = None,
                  debug_token: str | None = None,
                  expected_debug_token: str | None = None) -> bool:
        """Run @elf (False if it did not start). With @debug_port, QEMU
        starts paused with its gdbstub on that port. @deterministic: a run
        that can be recorded; @replay: a recording to repeat (its machine
        and inputs), paced to real time or not."""
        engine, why = self.pick_engine(
            record=deterministic or bool(replay), debug=debug_port is not None)
        constrained_revision = revision is not None or (self.revision_choice is not None and self.engine == 'renode')
        if constrained_revision and engine != 'renode':
            self.emit(dict(type='status', state='error', error='The selected silicon revision requires Renode; '+str(why or 'choose Renode')))
            return False
        if revision is not None and engine != 'renode':
            raise ValueError('An explicit silicon revision requires Renode')
        if engine is None:
            self.emit({"type": "status", "state": "error",
                       "error": f"Renode alone runs this board, and {why}"})
            return False
        if engine == "renode":
            if revision is None and self.revision_choice is not None:
                revision = self.revision_choice
            started = await self._run_renode(elf, debug_port, revision=revision,
                                           debug_token=debug_token,
                                           expected_debug_token=expected_debug_token)
            if started is not None:
                return started
            if constrained_revision:
                self.emit(dict(type='status', state='error', error='The selected silicon revision requires Renode: '+str(self.engine_reason)))
                return False
            # Renode found at the start that it cannot: pp-qemu, saying why
            why = self.engine_reason
            if "qemu" not in self.engines:
                self.emit({"type": "status", "state": "error",
                           "error": f"Renode alone runs this board, and {why}"})
                return False
        async with self.lock:
            if expected_debug_token and (self.debug_run or {}).get('token') != expected_debug_token:
                return False
            if debug_port is not None and self not in self.app.twins:
                return False
            if not replay:
                self.replaying = None
            self.debug_run = None
            self.debug_launch_token = debug_token if debug_port is not None else None
            await self._stop_dgi()
            if self.session:
                await self.session.stop()
            if self.app.analog_twin is self:
                self.app._stop_analog()
            self.uart_log = ""
            self.emit({"type": "reset"})
            self.elf = elf
            self.bench_applied, self.ain_applied = {}, {}
            self.frame = {}
            self.running_engine, self.engine_reason = "qemu", why
            self.running_revision = None
            self.unsupported = []
            self.emit(self.engine_message())
            groups = self.bench_groups()
            analog_args = self.app._start_analog(self)
            self.wired_running = self.wired_option()
            self.recording_since = None
            self.session = Session(replay["machine"] if replay
                                   else self.machine(), elf, self.emit,
                                   deterministic=deterministic,
                                   replay=replay, pace=pace,
                                   vcom=tl.vcom_source(self.board),
                                   groups=tuple(sorted(
                                       set(pin_groups(self.board)) |
                                       set(groups))),
                                   watch=self.click_watch(),
                                   drive=self.drive,
                                   bench=lambda frame: self.app.bench_frame(
                                       frame, self),
                                   bench_active=bool(groups),
                                   bench_groups=groups,
                                   bench_analog=tuple(
                                       (a["pad"], a["path"], a["property"])
                                       for a in self.board.get("analog_out",
                                                               [])),
                                   dgi=bool(self.board.get("dgi")),
                                   # the Clicks' controls before the first
                                   # instruction (a debugger's run stays
                                   # halted for it)
                                   hold=debug_port is None,
                                   extra_args=(*analog_args, *(
                                       () if debug_port is None else (
                                           "-gdb",
                                           f"tcp:127.0.0.1:{debug_port}",
                                           "-S"))))
            try:
                await self.session.start()
                if self.session.dgi_port:
                    self.dgi = DgiView(self.session.dgi_port, self.emit)
                    await self.dgi.start()
                    self.dgi.set_wanted(self.dgi_wanted)
                for slot in [*self.clicks, *self.wired()]:
                    c = self.click_at(slot)
                    for ctl in CLICKS[c["id"]]["controls"] if c else ():
                        await self.session.set_click(
                            slot, ctl["property"],
                            round(c["values"][ctl["id"]] * ctl["scale"]))
                self.short_groups = set()
                await self.apply_faults()
                if self.session.deterministic:
                    await self.session.go()
                elif self.session.hold:
                    await self.session.release()
            except Exception as e:      # report to the page, keep serving
                self.emit({"type": "status", "state": "error", "error": str(e)})
                return False
            if debug_port is not None:
                self.debug_run = self.debug_receipt(elf, debug_port, debug_token)
                self.emit({"type": "status", "state": "running",
                           "elf": f"{elf.name} (debugger on {debug_port})"})
            return True

    def renode_clicks(self) -> dict[str, str | dict]:
        """Its Clicks as tools/pp_renode takes them: the one in each
        socket by its id; a wired one (a bench part, a product design's
        circuit) with its pads and every SERCOM that fits them, as pp-qemu
        taps each (pic32cm_soc_wire_click)."""
        out: dict[str, str | dict] = {s: c["id"]
                                      for s, c in self.clicks.items() if c}
        for pid, w in self.wired().items():
            if not w["plugged"]:
                continue
            bus = (CLICKS[w["id"]].get("bus") or "").split()
            fits = wiring_fits(bus[0], w["pins"], self.sercoms) \
                if bus and bus[0] in ("SPI", "I2C") else []
            out[pid] = {"id": w["id"], "pads": dict(w["pins"]),
                        "bus": " ".join(f.lower() for f in fits)}
        return out

    def debug_receipt(self, elf: Path, port: int, token: str | None,
                      revision: int | None = None) -> dict:
        import hashlib
        import uuid
        return dict(token=token or uuid.uuid4().hex, twin=self.key,
                    board=self.board['id'], engine=self.running_engine,
                    endpoint=f'127.0.0.1:{port}', revision=revision,
                    elf=str(elf), elf_sha256=hashlib.sha256(elf.read_bytes()).hexdigest())

    async def _run_renode(self, elf: Path, debug_port: int | None = None, *,
                          revision: int | None = None, debug_token: str | None = None,
                          expected_debug_token: str | None = None) -> bool | None:
        """Run @elf on Renode, as run() does on pp-qemu: the console, the
        pads, the buttons, the Clicks in sockets and wired to pads with
        what they show, the parts bench, the timeline's pads. None: Renode
        found at the start that it cannot (engine_reason says why), and
        nothing runs."""
        rs = renode_session()
        async with self.lock:
            if expected_debug_token and (self.debug_run or {}).get('token') != expected_debug_token:
                return False
            if debug_port is not None and self not in self.app.twins:
                return False
            self.replaying = None
            self.debug_run = None
            self.debug_launch_token = debug_token if debug_port is not None else None
            await self._stop_dgi()
            if self.session:
                await self.session.stop()
                self.session = None
            if self.app.analog_twin is self:
                self.app._stop_analog()
            self.recording_since = None
            self.uart_log = ""
            self.emit({"type": "reset"})
            self.elf = elf
            self.bench_applied, self.ain_applied = {}, {}
            self.frame = {}
            self.short_groups = set()
            groups = self.bench_groups()
            self.wired_running = self.wired_option()
            self.running_engine, self.engine_reason = "renode", None
            self.running_revision = revision if revision is not None else next(iter(self.revisions.values()), None)
            self.unsupported = []
            if self.board.get("dgi"):
                # Said at once: nothing on the page pretends otherwise
                self.unsupported.append("the data visualizer (DGI)")
            self.emit(self.engine_message())
            session = None
            try:
                session = rs.RenodeSession(
                    self.board, elf, lambda message: self._renode_message(session, message),
                    groups=tuple(sorted(set(pin_groups(self.board)) |
                                        set(groups))),
                    clicks=self.renode_clicks(), watch=self.click_watch(),
                    bench=lambda frame: self.app.bench_frame(frame, self),
                    bench_active=bool(groups), bench_groups=groups,
                    bench_analog=tuple((a["pad"], a["path"], a["property"])
                                       for a in self.board.get("analog_out", [])),
                    duty=True, trace=True, hold=True, frame_s=1 / 30,
                    revision=revision)
                session.unsupported = list(self.unsupported)
                self.session = session
                await session.start()
                for slot in [*self.clicks, *self.wired()]:
                    c = self.click_at(slot)
                    for ctl in CLICKS[c["id"]]["controls"] if c else ():
                        await session.set_click(
                            slot, ctl["property"],
                            round(c["values"][ctl["id"]] * ctl["scale"]))
                if debug_port is not None:
                    await session.start_gdb(debug_port)
                await session.release()
                if getattr(session, 'proc', None) is not None and session.proc.returncode is not None:
                    raise ConnectionError('Renode exited during launch')
            except Exception as e:
                # What Renode says it cannot do, or a Renode that did not
                # start: pp-qemu runs it, and the page gets the reason
                if session is not None:
                    await session.stop()
                self.session = None
                self.running_engine = None
                self.running_revision = None
                self.engine_reason = str(e) if isinstance(e, rs.Unsupported) \
                    else f"Renode did not start it ({e})"
                self.emit(self.engine_message())
                if debug_port is not None:
                    # A failed debug launch must not silently change engines.
                    self.emit({'type':'status','state':'error','error':self.engine_reason})
                    return False
                return None
            if debug_port is not None:
                self.debug_run = self.debug_receipt(elf, debug_port, debug_token, revision)
            return True

    def _renode_message(self, session, message: dict) -> None:
        if self.session is not session:
            return  # Late output from a replaced process has no current owner.
        if message.get('type') == 'status' and message.get('state') == 'stopped':
            token = (self.debug_run or {}).get('token') or self.debug_launch_token
            self.debug_run = None
            self.debug_launch_token = None
            self.running_engine = None
            self.running_revision = None
            if token:
                self.app.debug_launches.finish(token)
            async def cleanup():
                async with self.lock:
                    if self.session is session:
                        try:
                            await session.stop()
                            self.session = None
                        except Exception as error:
                            self.emit(dict(type='status', state='error', error=f'Renode cleanup failed: {error}'))
            task = asyncio.create_task(cleanup())
            self._session_cleanups.add(task)
            task.add_done_callback(self._session_cleanups.discard)
        self.emit(message)

    async def start(self, elf: Path | None = None) -> None:
        """Run @elf, else what it ran last (an upload), else its default"""
        self.elf = elf or self.kept_elf or await self.default_firmware()
        if self.elf:
            await self.run(self.elf)
        elif not self.board.get("circuitpython"):
            self.emit({"type": "status", "state": "idle",
                       "text": "no firmware: drop an ELF built for this board"})

    def summary(self, uart_tail: int = 2000) -> dict:
        """What an assistant needs to know about it (the MCP tools)"""
        s = self.session
        levels = s.levels if s else {}

        def level(pad: str) -> int | None:
            g = pad[1].lower()
            return (levels[g] >> int(pad[2:])) & 1 if g in levels else None

        leds = []
        for led in self.board["leds"]:
            lvl = level(led["pin"])
            leds.append({"id": led["id"], "pin": led["pin"],
                         "on": None if lvl is None else
                         bool(lvl) != bool(led.get("active_low"))})
        store = s.trace_store if s else None
        return {
            "key": self.key, "board": self.board["id"],
            "name": self.board["name"], "machine": self.board.get("machine"),
            "running": bool(s), "firmware": str(self.elf) if self.elf else None,
            "engine": self.running_engine or self.engine,
            "engine_reason": self.engine_reason,
            "unsupported": self.unsupported,
            "clicks": {slot: c["id"] for slot, c in self.clicks.items() if c},
            "click_slots": list(self.clicks),
            "click_values": {slot: c["values"]
                             for slot, c in self.clicks.items() if c},
            "wired": {p: {"click": w["id"], "plugged": w["plugged"],
                          "pins": w["pins"]}
                      for p, w in self.wired().items()},
            "buttons": [b["action"] for b in self.board["buttons"]],
            "leds": leds, "faults": self.faults,
            "timeline": bool(store),
            "virtual_time_ns": store.now if store else None,
            "uart_tail": self.uart_log[-uart_tail:],
            "uart_mark": self.uart_total,
            "recording": bool(self.recording_since),
            "replaying": self.replaying,
            "recordings": [r["name"] for r in self.recordings()]}

    def snapshot(self) -> list[str]:
        """What a page that just connected needs about it"""
        msgs = [self.clicks_message(), self.files_message(),
                self.status_message(), self.faults_message(),
                self.recorder_message(), self.engine_message()]
        if self.dgi and self.dgi.info:
            msgs.append({**self.dgi.info, "twin": self.key})
        if self.session:
            msgs += [{"type": "uart", "data": self.uart_log},
                     {"type": "pins", "pins": self.session.pins},
                     {"type": "levels", "levels": self.session.levels},
                     {"type": "clickstate",
                      "state": self.session.click_state}]
        return [json.dumps({**m, "twin": self.key}) for m in msgs]


class App:
    """The workspace: the boards on it (each a Twin), the parts bench they
    share, and the page's WebSocket. With one board, the App answers for
    it (session, run, plug...) as it did before workspaces had several."""

    def __init__(self, board: str | None, elf: Path | None,
                 watch: Path | None = None, bench: Path | None = None,
                 workspace: Path | None = None, port: int | None = None):
        self.port = port                # where it listens, to announce
        self.workspace_file = workspace or bench_dir() / "workspace.json"
        self.first_run = not self.workspace_file.is_file()
        saved = self._read_workspace()
        # The engine of every board that has no choice of its own (None:
        # each board's own)
        self.engine_choice: str | None = saved.get("engine") \
            if saved.get("engine") in ENGINES else None
        self.project = Project(saved.get("project"))
        self.circuit_past: list[dict] = []
        self.circuit_future: list[dict] = []
        if self.first_run and board is None and elf is None:
            self.project.data["ui"]["view"] = "circuit"
        # The watched project's newest build when the workspace last looked:
        # {"folder", "build": build_stamp}
        self.watch_seen = saved.get("watched") \
            if isinstance(saved.get("watched"), dict) else None
        self.clients: set[web.WebSocketResponse] = set()
        self.watch = watch
        self.tmp = Path(tempfile.mkdtemp(prefix="pp_web_"))
        self.lock = asyncio.Lock()
        self.twins: list[Twin] = []
        from .debug_launch import DebugLaunches
        self.debug_launches = DebugLaunches()
        self.offers: list[dict] = store.offers()    # what can be downloaded
        self.installing: str | None = None
        self.pack_task: asyncio.Task | None = None
        entries = [e for e in saved.get("boards") or [] if isinstance(e, dict)]
        if board is not None:
            # --board: that board alone (its Clicks if it was there)
            entries = [next((e for e in entries if e.get("type") == board),
                            {"type": board})]
        for e in entries:
            if not store.board(e.get("type")):
                continue
            key = e.get("key") if e.get("key") and \
                not self.twin(e.get("key")) else self._next_key()
            t = Twin(self, key, e["type"], e.get("at") or [0.0, 0.0])
            try:
                t.chip_setup = t.checked_chip_setup(e.get("chip_setup", {}))
            except ValueError:
                pass                 # invalid saved setup: package defaults
            if not e.get("at") and self.twins:
                t.at = self._free_at(t)
            for slot, c in (e.get("clicks") or {}).items():
                if slot in t.clicks and c and c.get("id") in CLICKS:
                    t.clicks[slot] = {"id": c["id"], "values": {
                        k["id"]: c.get("values", {}).get(k["id"], k["default"])
                        for k in CLICKS[c["id"]]["controls"]}}
            kept = e.get("firmware")
            t.kept_elf = Path(kept) if kept and Path(kept).is_file() else None
            if e.get("engine") in t.engines:
                t.engine_choice = e["engine"]
            t.revision_choice = t.checked_revision(e.get('revision'))
            self.twins.append(t)
        if elf and not self.twins:
            # --elf on an empty workspace: a board for its architecture
            from tools.pp.qemu import elf_target
            arch = elf_target(elf) if elf.is_file() else None
            self.twins.append(Twin(self, "b1", "ev66e56a" if arch == "avr"
                                   else "ev15n46a"))
        if elf and self.twins:
            self.twins[0].elf = elf
        sel = saved.get("selected")
        self.selected = sel if self.twin(sel) else \
            (self.twins[0].key if self.twins else None)
        # The bench: the workspace's, else the board's from before the
        # workspace file existed (bench-<board>.json)
        data = saved.get("bench")
        if data is None and self.twins:
            try:
                data = json.loads((bench_dir() /
                                   f"bench-{self.twins[0].board['id']}.json")
                                  .read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = None
        self.bench = benchlib.Bench({}, holes={})
        self.bench_view = ""
        self.wired: dict[str, dict] = {}
        self.wired_warnings: list[str] = []
        # The bench in ngspice (a dynamic bench, one board): the host, the
        # netlist it runs (without the live controls' values), the controls
        # as sent, and its latest averages
        self.analog: HostProcess | None = None
        self.analog_twin: Twin | None = None
        self.analog_bench = benchlib.Analog(self.bench)
        self.analog_key: str | None = None
        self.analog_controls: dict[str, float] = {}
        self.analog_avg: dict[str, float] | None = None
        self.load_bench(data or {})
        if bench:
            self.load_bench(json.loads(bench.read_text(encoding="utf-8")))

    # -- the boards ---------------------------------------------------------

    def twin(self, key: str | None) -> Twin | None:
        return next((t for t in self.twins if t.key == key), None)

    @property
    def primary(self) -> Twin | None:
        """The board the page has selected (else the first)"""
        return self.twin(self.selected) or (self.twins[0] if self.twins
                                            else None)

    def _next_key(self) -> str:
        n = 1
        while self.twin(f"b{n}"):
            n += 1
        return f"b{n}"

    def _free_at(self, t: Twin) -> list[float]:
        """Right of the boards already there, tops lined up"""
        if not self.twins:
            return [0.0, 0.0]
        right = max(o.at[0] + o.view["size"][0] for o in self.twins)
        return [round(right + 20, 1), 0.0]

    def owner(self, slot: str) -> Twin | None:
        """The board with mikroBUS @slot or a wired Click @slot"""
        w = self.wired.get(slot)
        if w and w.get("twin"):
            return self.twin(w["twin"])
        if self.primary and slot in self.primary.clicks:
            return self.primary
        return next((t for t in self.twins if slot in t.clicks), None)

    # The first (selected) board, as before a workspace had several
    board = property(lambda self: self.primary and self.primary.board)
    session = property(lambda self: self.primary and self.primary.session)
    uart_log = property(lambda self: self.primary.uart_log
                        if self.primary else "")
    clicks = property(lambda self: self.primary.clicks if self.primary
                      else {})
    kept_elf = property(lambda self: self.primary and self.primary.kept_elf)
    drive = property(lambda self: self.primary and self.primary.drive)

    @property
    def elf(self) -> Path | None:
        return self.primary and self.primary.elf

    @elf.setter
    def elf(self, value: Path | None) -> None:
        if self.primary:
            self.primary.elf = value

    def machine(self) -> str:
        return self.primary.machine() if self.primary else ""

    async def run(self, elf: Path, debug_port: int | None = None) -> bool:
        if not self.primary:
            self.emit({"type": "status", "state": "error",
                       "error": "add a board first"})
            return False
        return await self.primary.run(elf, debug_port)

    async def plug(self, slot: str, click: str | None) -> None:
        t = self.owner(slot)
        if t:
            await t.plug(slot, click)

    async def control(self, slot: str, cid: str, value: float) -> None:
        t = self.owner(slot)
        if t:
            await t.control(slot, cid, value)

    async def click_text(self, slot: str, iid: str, text: str) -> None:
        t = self.owner(slot)
        if t:
            await t.click_text(slot, iid, text)

    async def stick(self, slot: str, sid: str, x: float, y: float,
                    pressed: bool | None) -> None:
        t = self.owner(slot)
        if t:
            await t.stick(slot, sid, x, y, pressed)

    async def default_firmware(self) -> Path | None:
        return await self.primary.default_firmware() if self.primary else None

    def keep_firmware(self, elf: Path) -> None:
        if self.primary:
            self.primary.keep_firmware(elf)

    def status_message(self) -> dict:
        if self.primary:
            return self.primary.status_message()
        return {"type": "status", "state": "idle",
                "text": "add a board to start"}

    def clicks_message(self) -> dict:
        return self.primary.clicks_message() if self.primary else \
            {"type": "clicks", "clicks": {}, "wired": {},
             "wired_warnings": self.wired_warnings}

    # -- the workspace file ------------------------------------------------

    def _read_workspace(self) -> dict:
        try:
            data = json.loads(self.workspace_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if isinstance(data, dict) and data.get("version", 2) > 4:
            raise ValueError("workspace was written by a newer version")
        return data if isinstance(data, dict) else {}

    def project_document(self) -> dict:
        from . import pcb_probe, pcb_routed
        doc = self.project.reconcile(self.twins, self.bench, self.selected,
                                     CLICKS, ADAPTERS)
        # What "Make a board from this" still lacks, per board
        lacks = {t.key: product.missing(
            t.board, {s: c["id"] for s, c in t.clicks.items() if c})
            for t in self.twins}
        probe_bindings, probe_report = pcb_probe.compile_project(doc, pcb.pin_map)
        native_report = pcb.native_report(doc)
        routed_report = pcb_routed.inspect(doc, probe_bindings, native_report, pcb.pin_map)
        if native_report:
            pcb_routed.constrain_probes(probe_bindings, routed_report, native_report['connectivity'])
        return {**doc, "design_api": 2, "pcb_library": pcb.LIBRARY,
                "pcb_probe_bindings": probe_bindings,
                "pcb_probe_report": probe_report,
                "pcb_native_report": native_report,
                "pcb_routed_report": routed_report,
                "pcb_options": {c["id"]: pcb.options(c) for c in doc["components"]},
                "pcb_states": pcb.states(doc, product.devices(), {
                    t["product"]["device"]: {"id": t["id"], "name": t["name"]}
                    for t in TEMPLATES if t.get("product", {}).get("device")},
                    lacks, set(product.click_records())),
                "pcb_routing": pcb.pcb_routing.inspect(doc, pcb.LIBRARY, pcb.pin_map),
                "pcb_pin_maps": {c["id"]: pcb.pin_map(c) for c in doc["components"]}, "circuit_edit": {"undo": bool(self.circuit_past),
                                        "redo": bool(self.circuit_future)}}

    def save_workspace(self) -> None:
        """The boards (each with its Clicks, place and firmware) and the
        bench, to the workspace file."""
        bench = {"parts": [{k: v for k, v in p.items() if k != "pressed"}
                           for p in self.bench.data["parts"]],
                 "wires": self.bench.data["wires"],
                 "anchors": self.bench.data["anchors"],
                 "ties": self.bench.data.get("ties", [])}
        boards = [{"key": t.key, "type": t.board["id"], "at": t.at,
                   "chip_setup": t.chip_setup,
                   "clicks": {s: c for s, c in t.clicks.items() if c},
                   "firmware": str(t.kept_elf) if t.kept_elf else None,
                   **({"engine": t.engine_choice} if t.engine_choice else {}),
                   **({'revision': t.revision_choice} if t.revision_choice is not None else {})}
                  for t in self.twins]
        try:
            self.workspace_file.parent.mkdir(parents=True, exist_ok=True)
            if self.workspace_file.is_file():
                previous = self._read_workspace()
                backup = self.workspace_file.with_suffix(".v2.bak")
                if previous.get("version", 2) < 3 and not backup.exists():
                    shutil.copy2(self.workspace_file, backup)
            pending = self.workspace_file.with_suffix(self.workspace_file.suffix+".tmp")
            pending.write_text(json.dumps(
                {"version": 4 if any(t.revision_choice is not None for t in self.twins) else 3, "boards": boards, "bench": bench,
                 **({"engine": self.engine_choice} if self.engine_choice
                    else {}),
                 "project": {k:v for k,v in self.project_document().items()
                             if k not in ("pcb_routed_report", "pcb_probe_report", "pcb_probe_bindings", "pcb_native_report", "pcb_library", "pcb_options", "pcb_pin_maps", "pcb_routing", "pcb_states", "design_api")},
                 "selected": self.selected, "watched": self.watch_seen},
                indent=1), encoding="utf-8")
            pending.replace(self.workspace_file)
        except OSError:
            pass

    save_bench = save_workspace

    # -- the parts bench -----------------------------------------------------

    def _holes(self) -> dict[str, dict]:
        return {k: v for t in self.twins for k, v in t.holes().items()}

    def _qualify(self, end: str) -> str | None:
        """A bench end with its board's key: one from before boards had
        keys ("pin:PA05", "hole:J801.3") is the first board's; one of a
        board that has gone is None"""
        for kind in ("pin:", "hole:"):
            if end.startswith(kind):
                key, bare = _bare(end[len(kind):])
                if not key:
                    if not self.twins:
                        return None
                    return self._qualify(f"{kind}{self.twins[0].key}/{bare}")
                t = self.twin(key)
                if not t:
                    return None
                if kind == "pin:" and t.board.get("kind") == "chip" \
                        and bare not in t.pads:
                    return None
                return end
        return end

    def load_bench(self, data: dict) -> None:
        """Replace the bench (its ends qualified with board keys), for the
        boards on the workspace now."""
        data = dict(data or {})
        wires = []
        for w in data.get("wires") or []:
            if isinstance(w, (list, tuple)) and len(w) == 2:
                q = [self._qualify(str(e)) for e in w]
                if all(q):
                    wires.append(q)
        anchors = {}
        for end, at in (data.get("anchors") or {}).items():
            q = self._qualify(str(end))
            if q:
                anchors[q] = at
        ties = []
        for tie in data.get("ties", []) if isinstance(data.get("ties"), list) else []:
            if not isinstance(tie, dict):
                continue
            members = []
            for pair in tie.get("members", []) if isinstance(tie.get("members"), list) else []:
                if isinstance(pair, list) and len(pair) == 2:
                    q = [self._qualify(str(e)) for e in pair]
                    if all(q):
                        members.append(q)
            ties.append({**tie, "members": members})
        data.update(wires=wires, anchors=anchors, ties=ties)
        first = self.twins[0].board if self.twins else {}
        self.bench.vdd = (self.twins[0].chip_setup.get("vcc_mv", 3300) / 1000
                          if self.twins and first.get("kind") == "chip"
                          else first.get("vdd", 3.3))
        self.bench.pad_max = first.get("pad_max_ma", 20.0) / 1000
        self.bench.holes = self._holes()
        self.bench.set(data)
        self.update_wired()

    def bench_message(self) -> dict:
        return {"type": "bench", "bench": self.bench.data,
                "project": self.project_document()}

    async def set_bench(self, data: dict, *, circuit_edit=False) -> None:
        if not circuit_edit:
            self.circuit_past.clear()
            self.circuit_future.clear()
        self.load_bench(data)
        self.save_workspace()
        self.emit(self.bench_message())
        for t in self.twins:
            t.bench_session()
            t.emit(t.clicks_message())
        await self._sync()
        await self.bench_frame(None)

    async def edit_circuit_part(self, req: dict) -> str | None:
        """A scoped part mutation, without replacing a client's stale bench snapshot."""
        async with self.lock:
            if any(t.recording_since or t.replaying for t in self.twins):
                return "finish recording or replay before changing parts"
            self.project_document()
            data=deepcopy(self.bench.data)
            action=req.get("action")
            if action=="add":
                ptype,pid=req.get("part_type"),req.get("ref")
                if not isinstance(ptype,str) or ptype not in benchlib.PARTS:return "unknown circuit part type"
                if not isinstance(pid,str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,63}",pid):return "part ref must be 1 to 64 letters, digits, underscores or hyphens, starting with a letter or underscore"
                if any(p["id"]==pid for p in data["parts"]):return "a part with this ref already exists"
                part=benchlib.new_part(ptype,pid,30+(len(data["parts"])%4)*30,30+(len(data["parts"])//4)*30)
            else:
                component=next((c for c in self.project.data["components"] if c["id"]==req.get("component")),None)
                if not component or not component["source"].startswith("part:"):return "choose a circuit part; boards use bench_remove_board"
                pid=component["source"][5:]
                part=next(p for p in data["parts"] if p["id"]==pid)
                if action=="remove":
                    data["parts"]=[p for p in data["parts"] if p["id"]!=pid]
                    data["wires"]=[w for w in data["wires"] if not any(end.startswith(pid+".") for end in w)]
                    await self.set_bench(data);return None
                if action!="update":return "unknown circuit part edit"
                ptype=part["type"]
            properties=req.get("properties",{})
            spec=benchlib.PARTS[ptype]["props"]
            if not isinstance(properties,dict) or set(properties)-set(spec):return "unknown part property; use circuit_catalog for editable properties"
            for key,value in properties.items():
                default=spec[key]
                if isinstance(default,bool):
                    if not isinstance(value,bool):return key+" must be boolean"
                elif isinstance(default,float):
                    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or abs(value)>1e12:return key+" must be finite numeric within 1e12"
                    if key=="position":
                        if not 0<=value<=1:return "position must be between 0 and 1"
                    elif value<0 or (key!="vth" and value==0):return key+" must be positive"
                    if key in ("ohms","ron","rpm_per_volt") and value<.001:return key+" must be at least 0.001"
                    if key in ("farads","henries") and value<1e-15:return key+" must be at least 1e-15"
                elif key=="color":
                    if not isinstance(value,str) or value not in benchlib.LED_VF:return "unknown LED color"
                elif key=="click":
                    if not isinstance(value,str) or value not in benchlib.CLICK_IDS:return "unknown Click board"
            part.update(properties)
            if ptype=="click" and part.get("click") not in benchlib.CLICK_IDS:return "choose a Click board id"
            if action=="add":data["parts"].append(part)
            await self.set_bench(data)
        return None

    async def edit_circuit(self, req: dict) -> str | None:
        """Circuit writes through the same bench adapter as physical wiring."""
        async with self.lock:
            if any(t.recording_since or t.replaying for t in self.twins):
                return "finish recording or replay before changing connections"
            doc = self.project_document()
            action = req.get("action")
            before = deepcopy(self.bench.data["wires"])
            snapshot = {"wires": before, "nets": deepcopy(doc["nets"])}
            wires = deepcopy(before)
            if action == "connect":
                try:
                    a = self.project.endpoint(req.get("a"))
                    b = self.project.endpoint(req.get("b"))
                except ValueError as e:
                    return str(e)
                if a == b:
                    return "choose two different pins"
                # The graph includes aliases inside board assemblies. Do not
                # add redundant wires between pins already on the same net.
                def net_for(ref, end):
                    return {n["id"] for n in doc["nets"] if ref in n["pins"] or
                            (end.startswith("rail:") and end[5:] in n["rails"])}
                if net_for(req["a"], a) & net_for(req["b"], b):
                    return None
                if [a, b] in wires or [b, a] in wires:
                    return None
                wires.append([a, b])
            elif action == "disconnect":
                cid = req.get("connection")
                if self.project.is_plug(cid):
                    return ("this is a Click's socket contact, not a wire: "
                            "take the Click off its socket in Simulation")
                wires = [w for w in wires if self.project.connection_id(*w) != cid]
                if len(wires) == len(before):
                    return "connection is no longer in this project"
            elif action in ("undo", "redo"):
                source = self.circuit_past if action == "undo" else self.circuit_future
                destination = self.circuit_future if action == "undo" else self.circuit_past
                if not source:
                    return "no Circuit connection edit to "+action
                restored = source.pop()
                wires = restored["wires"]
                self.project.data["nets"] = restored["nets"]
                destination.append(snapshot)
            else:
                return "unknown Circuit edit"
            if action in ("connect", "disconnect"):
                self.circuit_past.append(snapshot)
                self.circuit_past = self.circuit_past[-100:]
                self.circuit_future.clear()
            data = deepcopy(self.bench.data)
            data["wires"] = wires
            await self.set_bench(data, circuit_edit=True)
        return None

    async def bench_prop(self, pid: str, prop: str, value) -> None:
        """One property of a bench part, live (a button held, a knob)."""
        part = next((p for p in self.bench.data["parts"] if p["id"] == pid),
                    None)
        if not part or prop not in benchlib.PARTS[part["type"]]["props"]:
            return
        part[prop] = value
        self.bench.set(self.bench.data)
        if prop != "pressed":
            self.save_workspace()
        self.emit(self.bench_message())
        if self.update_wired():
            for t in self.twins:
                t.emit(t.clicks_message())
        await self._sync()
        await self.bench_frame(None)

    async def _sync(self) -> None:
        """After a bench change: restart each board whose wired Clicks
        changed, or the one with the circuit if that changed (or went in
        or out of ngspice); send changed live controls."""
        want = self._analog_wanted()
        key = self._analog_key(want[0]) if want else None
        for t in self.twins:
            analog = t is (self.twins[0] if len(self.twins) == 1 else None) \
                and key != self.analog_key
            if t.session and t.elf and \
                    (analog or t.wired_option() != t.wired_running):
                await t.run(t.elf)
            else:
                await t.recheck_engine()
        if self.analog and want and key == self.analog_key:
            for name, value in want[1].items():
                if self.analog_controls.get(name) != value:
                    self.analog.set_control(name, value)
                    self.analog_controls[name] = value

    async def bench_frame(self, frame: dict | None,
                          twin: Twin | None = None) -> None:
        """Solve the bench for the boards' pads (@frame: @twin's session's
        latest; else the last ones), drive the input pads and ADC channels
        it feeds, and send the page what changed."""
        if twin is not None and frame is not None:
            twin.frame = frame
        pads = {}
        for pad in self.bench.pads:
            key, bare = _bare(pad)
            t = self.twin(key)
            fr = t.frame if t and t.session else {}
            pins, pulls = fr.get("pins", {}), fr.get("pulls", {})
            analog = fr.get("analog", {})
            ohms = {a["pad"]: a.get("ohms", 100.0)
                    for a in (t.board if t else {}).get("analog_out", [])}
            g, bit = benchlib.pad_ref(bare)
            group = pins.get(g) or []
            hi, lo = group[bit] if bit < len(group) else (0, 0)
            mask, up = pulls.get(g, (0, 0))
            pull = (1 if up >> bit & 1 else -1) if mask >> bit & 1 else 0
            mv = analog.get(bare, -1)
            pads[pad] = benchlib.Pad(high=hi, low=lo, pull=pull,
                                     analog_mv=mv if mv >= 0 else None,
                                     analog_ohms=ohms.get(bare, 100.0))
        if self.analog:
            # ngspice drives the board's pads and ADC itself; the page
            # shows its averages (the DC solve until the first arrive)
            res = self.analog_bench.result(self.analog_avg, pads) \
                if self.analog_avg else self.bench.solve(pads)
            solver = "ngspice"
        else:
            res = self.bench.solve(pads)
            for t in self.twins:
                await t.bench_apply(res)
            solver = "dc"
        view = json.dumps({"type": "benchstate", "parts": res.parts,
                           "pads": res.pads, "nets": res.nets,
                           "warnings": res.warnings + self.wired_warnings,
                           "solver": solver})
        if view != self.bench_view:
            self.bench_view = view
            self.emit(json.loads(view))

    # -- Click boards wired on the bench -----------------------------------

    def update_wired(self) -> bool:
        """The Clicks on the bench and what their pins are wired to
        (through jumpers, header holes and tags), with warnings for one
        no board can plug in. True if that changed."""
        b, old = self.bench, self.wired
        routed = self.project_document()['pcb_routed_report'] if self.project.data['views']['pcb'].get('simulate_routed') else None
        wired, warn = {}, []
        roots: dict[str, set[str]] = {}
        for e in b.ends.up:
            roots.setdefault(b.ends.find(e), set()).add(e)
        for p in b.data["parts"]:
            if p["type"] != "click" or not p.get("click"):
                continue
            pid, cid = p["id"], p["click"]
            net = lambda t: roots.get(b.ends.find(f"{pid}.{t}"), set()) \
                # noqa: E731
            pins, keys = {}, set()
            for role in WIRED_ROLES:
                pads = sorted(e[4:] for e in net(role)
                              if e.startswith("pin:"))
                if pads:
                    key, pins[role] = _bare(pads[0])
                    keys.add(key)
            twin = self.twin(next(iter(keys))) if len(keys) == 1 else None
            power = bool({"rail:3V3", "rail:5V"} & (net("3v3") | net("5v")))
            ground = "rail:GND" in net("gnd") | net("gnd2")
            name = CLICKS[cid]["name"]
            bus = CLICKS[cid].get("bus", "").split()[0] if \
                CLICKS[cid].get("bus") else ""
            ok = power and ground
            if not ok:
                warn.append(f"{pid} ({name}): wire 3V3 or 5V and GND to "
                            "power it")
            elif len(keys) > 1:
                warn.append(f"{pid} ({name}): its pins go to two boards")
                ok = False
            elif bus == "UART":
                warn.append(f"{pid} ({name}): a UART Click goes on a "
                            "mikroBUS header")
                ok = False
            elif bus in ("SPI", "I2C"):
                need = ("sck", "mosi") if bus == "SPI" else ("sda", "scl")
                if not all(r in pins for r in need):
                    warn.append(f"{pid} ({name}): wire its "
                                f"{' and '.join(r.upper() for r in need)} "
                                f"for {bus}")
                elif not wiring_fits(bus, pins, twin.sercoms if twin else {}):
                    warn.append(f"{pid} ({name}): no SERCOM has {bus} on "
                                + ", ".join(f"{r.upper()} {pins[r]}"
                                            for r in need))
            values = (old.get(pid) or {}).get("values") \
                if (old.get(pid) or {}).get("id") == cid else None
            wired[pid] = {"id": cid, "pins": pins, "plugged": ok and
                          twin is not None, "twin": twin and twin.key,
                          "values": values or {
                              c["id"]: c["default"]
                              for c in CLICKS[cid]["controls"]}}
        # A product design's circuits: each Click's model goes on the
        # pads the nets say (the part terminal of each socket signal,
        # followed through the bench's wires to a pad)
        design = self.project.data.get("design") or {}
        owner = self.twin(design.get("twin"))
        for cid, circuit in (design.get("circuits") or {}).items():
            model = circuit.get("model")
            if not owner or owner.board["id"] != design.get("board") or \
                    model not in CLICKS:
                continue
            on = lambda end: roots.get(b.ends.find(end), set()) \
                if end in b.ends.up else set()      # noqa: E731
            pins = {}
            for role, end in circuit["terminals"].items():
                pads = sorted(e[4:] for e in on(end) if e.startswith("pin:"))
                if role in WIRED_ROLES and pads:
                    pins[role] = _bare(pads[0])[1]
            name = circuit["name"]
            ok = all(any(e.startswith("rail:") for e in on(end))
                     for end in circuit.get("power", []))
            bus = CLICKS[model].get("bus", "").split()[0] if \
                CLICKS[model].get("bus") else ""
            if not ok:
                warn.append(f"{cid} ({name}): a supply pin of its circuit "
                            "is on no rail")
            elif bus in ("SPI", "I2C"):
                need = ("sck", "mosi") if bus == "SPI" else ("sda", "scl")
                if not all(r in pins for r in need):
                    warn.append(f"{cid} ({name}): its "
                                f"{' and '.join(r.upper() for r in need)} "
                                "reach no pad")
                    ok = False
                elif not wiring_fits(bus, pins, owner.sercoms):
                    warn.append(f"{cid} ({name}): no SERCOM has {bus} on "
                                + ", ".join(f"{r.upper()} {pins[r]}"
                                            for r in need))
            values = (old.get(cid) or {}).get("values") \
                if (old.get(cid) or {}).get("id") == model else None
            if routed and not routed['circuits'].get(cid, {}).get('connected', False):
                ok = False
                warn.append(f'{cid} ({name}): disconnected by routed PCB copper.')
            wired[cid] = {"id": model, "pins": pins, "plugged": ok,
                          "twin": owner.key, "circuit": name,
                          "drives": circuit.get("drives", []),
                          "values": values or {
                              c["id"]: c["default"]
                              for c in CLICKS[model]["controls"]}}
        # A pad the model of a circuit drives (an encoder's outputs)
        # reads what the model says, not the level the bench would give
        # the net its pull-up is on
        b.model_pads = {f"{w['twin']}/{w['pins'][r]}" for w in wired.values()
                        if w["plugged"] for r in w.get("drives", [])
                        if r in w["pins"]}
        changed = wired != old or warn != self.wired_warnings
        self.wired, self.wired_warnings = wired, warn
        return changed

    # -- the bench in ngspice ------------------------------------------------

    def _analog_wanted(self) -> tuple[str, dict[str, float]] | None:
        """(netlist, controls) when the bench should run in ngspice: it
        changes in time, and there is one board, which has the port"""
        if not self.bench.dynamic or len(self.twins) != 1 or \
                self.twins[0].board.get("machine") not in COSIM_MACHINES or \
                not ngspice_lib.available():
            return None
        return self.analog_bench.netlist()

    @staticmethod
    def _analog_key(netlist: str) -> str:
        return "\n".join(ln for ln in netlist.splitlines()
                         if not ln.startswith("*pp control"))

    def analog_for(self, twin: Twin) -> bool:
        """Whether a run of @twin takes the bench into ngspice"""
        return bool(self.twins) and twin is self.twins[0] and \
            self._analog_wanted() is not None

    def _start_analog(self, twin: Twin) -> list[str]:
        """Start the analog host for a dynamic bench, for @twin: QEMU's
        arguments to reach it (none, and the DC bench, without one)."""
        want = self._analog_wanted() if twin is self.twins[0] else None
        if twin is self.twins[0] or self.analog_twin is twin:
            self.analog_key = self._analog_key(want[0]) if want else None
            self.analog_avg = None
        if not want:
            return []
        path = self.tmp / "bench.cir"
        path.write_text(want[0], encoding="utf-8")
        loop = asyncio.get_running_loop()

        def on_state(t: float, avg: dict) -> None:
            loop.call_soon_threadsafe(self._analog_state, avg)
        try:
            self.analog = HostProcess(path, on_state=on_state)
        except HostError as e:
            self.analog_key = None
            twin.emit({"type": "status", "state": "warning",
                       "text": f"bench in DC only: {e}"})
            return []
        self.analog_twin = twin
        self.analog_controls = dict(want[1])
        return self.analog.qemu_args()

    def _analog_state(self, avg: dict) -> None:
        self.analog_avg = avg

    def _stop_analog(self) -> None:
        if self.analog:
            self.analog.kill()
        self.analog = None
        self.analog_twin = None
        self.analog_avg = None

    # -- changing the workspace -------------------------------------------------

    def workspace_message(self) -> dict:
        """Everything the page draws the workspace from"""
        return {"type": "workspace",
                "project": self.project_document(),
                "twins": [t.describe() for t in self.twins],
                "selected": self.selected,
                "board": self.board,
                "boards": board_list(), "templates": template_list(),
                "catalog": CLICKS, "adapters": ADAPTERS,
                "offers": self.offers,
                "bench_lib": {t: {"name": d["name"],
                                  "terminals": d["terminals"],
                                  "props": d["props"],
                                  **({"packaged": d["packaged"],
                                      "pin_names": d["pin_names"]}
                                     if d.get("packaged") else {})}
                              for t, d in benchlib.PARTS.items()},
                "bench_pins": [p for t in self.twins for p in t.bench_pins()],
                "bench_holes": self.bench.holes}

    board_message = workspace_message

    # -- packs ----------------------------------------------------------------

    async def read_offers(self) -> None:
        """What can be downloaded. A checkout has everything and asks no one,
        unless $PP_PACK_INDEX says where; no network is no offers, not an
        error."""
        if os.environ.get("PP_PACK_INDEX") or \
                not (store.ROOT / ".git").exists():
            try:
                await asyncio.to_thread(store.read_index)
            except store.PackError as e:
                print(f"[pp_web] no pack index: {e}", flush=True)
        fresh = await asyncio.to_thread(store.offers)
        if fresh != self.offers:
            self.offers = fresh
            self.emit(self.workspace_message())

    def packs_changed(self) -> None:
        reload_packs()
        self.offers = store.offers()
        for t in self.twins:
            t.engines = board_engines(t.board) or ["qemu"]
        self.emit(self.workspace_message())

    async def install_pack(self, pack_id: str, add: bool = False,
                           at: list[float] | None = None) -> None:
        """Fetch a pack and what it needs; @add puts the board it is on the
        bench. The page follows by "packs" messages."""
        index = store.cached_index()
        if self.installing or not index:
            self.emit({"type": "packs", "state": "failed", "id": pack_id,
                       "text": f"installing {self.installing}, one moment"
                       if self.installing else "no pack index here"})
            return
        self.installing = pack_id
        loop = asyncio.get_running_loop()
        last = [0.0]

        def progress(entry: dict, done: int, total: int) -> None:
            now = time.monotonic()
            if done == total or now - last[0] > 0.25:
                last[0] = now
                loop.call_soon_threadsafe(self.emit, {
                    "type": "packs", "state": "installing", "id": entry["id"],
                    "title": entry.get("title") or entry["id"],
                    "done": done, "total": total})

        try:
            await asyncio.to_thread(store.install, [pack_id], index, False,
                                    progress)
        except (store.PackError, OSError) as e:
            self.emit({"type": "packs", "state": "failed", "id": pack_id,
                       "text": str(e)})
            return
        finally:
            self.installing = None
        self.packs_changed()
        self.emit({"type": "packs", "state": "done", "id": pack_id})
        if add and store.board(pack_id):
            await self.add_board(pack_id, at)

    def _changed(self) -> None:
        """The boards changed: the bench follows, the page redraws"""
        self.circuit_past.clear()
        self.circuit_future.clear()
        self.load_bench(self.bench.data)
        self.save_workspace()
        self.emit(self.workspace_message())
        self.emit(self.bench_message())
        for t in self.twins:
            t.emit(t.clicks_message())
            t.emit(t.files_message())
        if not self.twins:
            self.emit(self.status_message())

    async def add_board(self, board: str, at: list[float] | None = None,
                        clicks: dict[str, str] | None = None,
                        elf: Path | None = None) -> Twin | None:
        """Put @board on the workspace (at @at, bench mm; else right of
        the others) with @clicks ({slot: Click}), and start it on @elf
        (else its default firmware)."""
        if not store.board(board):
            return None
        async with self.lock:
            t = Twin(self, self._next_key(), board)
            t.at = [float(at[0]), float(at[1])] if at else self._free_at(t)
            for slot, cid in (clicks or {}).items():
                if slot in t.clicks and cid in CLICKS:
                    t.clicks[slot] = {"id": cid, "values": {
                        c["id"]: c["default"]
                        for c in CLICKS[cid]["controls"]}}
            if elf and elf.is_file():
                t.kept_elf = elf
            self.twins.append(t)
            self.selected = t.key
            self.project.data["ui"]["selected"] = None
            if len(self.twins) == 2:
                # A second board: the circuit runs in DC now
                for o in self.twins:
                    if o is self.analog_twin and o.elf:
                        await o.run(o.elf)
            self._changed()
        await t.start(elf)
        return t

    async def remove_board(self, key: str) -> None:
        t = self.twin(key)
        if not t:
            return
        await t.stop()
        async with self.lock:
            self.twins.remove(t)
            if self.selected == key:
                self.selected = self.twins[0].key if self.twins else None
            self._changed()
        await self.bench_frame(None)

    async def move_board(self, key: str, at: list[float]) -> None:
        t = self.twin(key)
        if not t:
            return
        t.at = [float(at[0]), float(at[1])]
        self._changed()

    async def select_board(self, board: str | None) -> None:
        """Make @board the selected board's (None: no boards at all); the
        bench stays."""
        if board is None:
            for t in list(self.twins):
                await t.stop()
            self.twins, self.selected = [], None
            self._changed()
            await self.bench_frame(None)
            return
        cur = self.primary
        if cur and cur.board["id"] == board:
            self.emit(self.workspace_message())
            self.emit(self.status_message())
            return
        if not store.board(board):
            return
        if not cur:
            await self.add_board(board)
            return
        print(f"[pp_web] board {cur.key}: {cur.board['id']} -> {board}",
              flush=True)
        await cur.stop()
        async with self.lock:
            t = Twin(self, cur.key, board, cur.at)
            self.twins[self.twins.index(cur)] = t
            self.selected = t.key
            self._changed()
        await t.start()

    async def apply_template(self, tid: str) -> None:
        """Set the workspace up as template @tid says: one board, its
        Clicks, the bench (replacing the workspace's) and firmware (the
        board's own if that is not built)."""
        tpl = next((x for x in TEMPLATES if x["id"] == tid), None)
        if not tpl or not store.board(tpl["board"]):
            return
        fw = store.path(template_firmware(tpl)) if template_firmware(tpl) \
            else None
        for t in list(self.twins):
            await t.stop()
        self.twins, self.selected = [], None
        self.load_bench({})
        t = Twin(self, "b1", tpl["board"])
        for slot, cid in (tpl.get("clicks") or {}).items():
            if slot in t.clicks and cid in CLICKS:
                t.clicks[slot] = {"id": cid, "values": {
                    c["id"]: c["default"] for c in CLICKS[cid]["controls"]}}
        t.kept_elf = fw if fw and fw.is_file() else None
        self.twins, self.selected = [t], t.key
        # A product design: the chip and what its data sheet asks for
        # around it, from its support-circuit record; "from": a
        # prototype template made into a board (product.convert)
        made = None
        want = tpl.get("product") or {}
        try:
            if want.get("from"):
                src = next(x for x in TEMPLATES if x["id"] == want["from"])
                proto = json.loads((store.board(src["board"]) / "board.json")
                                   .read_text(encoding="utf-8"))
                made = product.convert(
                    proto, src.get("clicks") or {}, ADAPTERS, key=t.key,
                    package=want.get("package"), bench=src.get("bench"))
                made["design"]["from"]["template"] = src["id"]
            elif want:
                made = product.design(want["device"], want["package"], t.key)
        except ValueError as e:         # no record here: the bare chip
            print(f"[pp_web] template {tid}: {e}", flush=True)
        self._take_design(t, made, tpl.get("bench"))
        self._changed()
        await self.bench_frame(None)
        await t.start(t.kept_elf)

    def _take_design(self, t: Twin, made: dict | None,
                     bench: dict | None = None) -> None:
        """The workspace's one board @t is product design @made (else a
        prototype with @bench): its bench, its design block, a first
        placement."""
        if made and made.get("chip_setup"):
            t.chip_setup = t.checked_chip_setup(made["chip_setup"])
        self.project.data["design"] = made["design"] if made else None
        self.load_bench(made["bench"] if made else bench or {})
        if made:
            self.project.data["nets"] = []      # named by the design
            self.project.data["views"]["pcb"].update(
                assignments={}, placements={}, rotations={}, routes=[])
            self.project_document()
            product.place(self.project)

    async def make_board(self, key: str | None = None) -> str | None:
        """ "Make a board from this": the prototype (board @key with the
        Clicks on its sockets and its bench) becomes a product design on
        this workspace, running the same firmware. The prototype is kept
        in a file beside the workspace. Returns why not, if not."""
        t = self.twin(key) or self.primary
        if not t:
            return "add a board first"
        if len(self.twins) != 1:
            return "a board is made from one prototype board at a time"
        clicks = {s: c["id"] for s, c in t.clicks.items() if c}
        try:
            made = product.convert(
                t.board, clicks, ADAPTERS, key=t.key,
                vdd_mv=int(round(self.bench.vdd * 1000)),
                bench={"parts": self.bench.data["parts"],
                       "wires": [[_bare_end(e) for e in w]
                                 for w in self.bench.data["wires"]]})
        except ValueError as e:
            return str(e)
        self.save_workspace()
        kept = self.workspace_file.with_name(
            self.workspace_file.stem + ".prototype.json")
        try:
            shutil.copy2(self.workspace_file, kept)
            made["design"]["from"]["workspace"] = str(kept)
        except OSError:
            pass
        made["design"]["from"]["project"] = self.project.data["id"]
        fw = t.kept_elf or t.elf
        for old in list(self.twins):
            await old.stop()
        self.twins, self.selected = [], None
        self.load_bench({})
        # A new project: the prototype's is in the file kept beside it
        self.project = Project({"name": made["design"]["title"]})
        self.project.data["ui"]["view"] = "circuit"
        new = Twin(self, t.key, made["board"])
        new.kept_elf = fw if fw and Path(fw).is_file() else None
        self.twins, self.selected = [new], new.key
        self._take_design(new, made)
        self._changed()
        await self.bench_frame(None)
        await new.start(new.kept_elf)
        return None

    # -- the page -------------------------------------------------------------

    def emit(self, msg: dict) -> None:
        data = json.dumps(msg)
        for ws in list(self.clients):
            asyncio.create_task(self._send(ws, data))

    async def _send(self, ws: web.WebSocketResponse, data: str) -> None:
        try:
            await ws.send_str(data)
        except ConnectionError:
            self.clients.discard(ws)

    async def index(self, request: web.Request) -> web.StreamResponse:
        return web.FileResponse(STATIC / "index.html")

    async def board_file(self, request: web.Request) -> web.StreamResponse:
        """The selected board's files (?board=: that board's)"""
        name = request.match_info["name"]
        board = request.query.get("board") or (self.board or {}).get("id")
        if not board:
            raise web.HTTPNotFound()
        root = store.board(board)
        if root is None or (root / name).resolve().parent != root.resolve() \
                or not (root / name).is_file():
            raise web.HTTPNotFound()
        path = root / name
        return web.FileResponse(path)

    async def board_picture(self, request: web.Request) -> web.StreamResponse:
        """Any board's picture (the palette shows them all)."""
        board = request.match_info["board"]
        root = store.board(board)
        if root is None:
            raise web.HTTPNotFound()
        path = root / request.match_info["name"]
        if path.resolve().parent != root.resolve() or \
                path.suffix.lower() not in BOARD_IMAGE or not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path)

    async def api_board(self, request: web.Request) -> web.Response:
        """{"board": id or null}: the selected board becomes that one (null:
        no boards); with "add": true, another board joins the workspace."""
        try:
            req = await request.json()
        except ValueError:
            raise web.HTTPBadRequest(text="expected JSON") from None
        board = req.get("board")
        if board is not None and not store.board(board):
            raise web.HTTPBadRequest(text=f"no board {board}")
        if board and req.get("add"):
            await self.add_board(str(board))
        else:
            await self.select_board(board and str(board))
        return web.json_response(self.state())

    def state(self) -> dict:
        t = self.primary
        from .process_guard import status as process_guard_status
        return {"debug_protocol": 1, "debug_launch_protocol": 1, "process_guard": process_guard_status(), "debug": t.debug_run if t else None,
                "board": t and t.board["id"], "name": t and t.board["name"],
                "machine": t and t.board.get("machine"),
                "elf": t.session.elf.name if t and t.session else None,
                "twins": [{"key": o.key, "board": o.board["id"],
                           "name": o.board["name"],
                           "engine": o.running_engine or o.engine,
                           "engine_reason": o.engine_reason,
                           **o.revision_message(),
                           "elf": o.session.elf.name if o.session else None}
                          for o in self.twins]}

    async def api_state(self, request: web.Request) -> web.Response:
        return web.json_response(self.state())

    async def debug_prepare(self, request: web.Request) -> web.Response:
        data = await request.json()
        if not isinstance(data, dict):
            raise web.HTTPBadRequest(text='Supply a debug launch ticket')
        token, port, sha = data.get('token'), data.get('port'), data.get('elf_sha256')
        if not isinstance(token, str) or not re.fullmatch('[a-f0-9]{32}', token) or type(port) is not int or not 0 < port < 65536 or not isinstance(sha, str) or not re.fullmatch('[a-f0-9]{64}', sha):
            raise web.HTTPBadRequest(text='Supply a ticket, loopback port and ELF digest')
        twin = self.primary
        if not twin or data.get('board') != twin.board['id']:
            raise web.HTTPConflict(text='Debug board selection changed')
        revision = data.get('revision')
        if revision is not None and (type(revision) is not int or not 0 <= revision <= 15):
            raise web.HTTPBadRequest(text='Choose silicon revision 0..15')
        self.debug_launches.reserve(token, twin, (twin.board['id'], port, sha, revision))
        return web.json_response({'ok': True, 'token': token, 'lease_seconds': 90})

    async def debug_claim(self, request: web.Request) -> web.Response:
        data = await request.json()
        self.debug_launches.claim(data.get('token') if isinstance(data, dict) else None)
        return web.json_response({'ok': True})

    async def firmware(self, request: web.Request) -> web.Response:
        # StreamReader.read(n) may return one network chunk before EOF.
        # Accumulate the body with a strict cap before parsing or saving it.
        data = bytearray()
        while len(data) <= MAX_ELF:
            chunk = await request.content.read(min(65536, MAX_ELF + 1 - len(data)))
            if not chunk:
                break
            data.extend(chunk)
        data = bytes(data)
        if len(data) > MAX_ELF or data[:4] != b"\x7fELF":
            raise web.HTTPBadRequest(text="expected an ELF file up to 4 MiB")
        # ?twin=: the board it is for (else the selected one); ?name=: the
        # file name the page shows; ?debug=<port>: start paused with the
        # gdbstub on 127.0.0.1:<port> (the VS Code extension's debugging)
        t = self.twin(request.query.get("twin")) or self.primary
        if not t:
            raise web.HTTPBadRequest(text="no board on the workspace")
        debug = request.query.get("debug")
        if debug is not None and not (debug.isdigit() and
                                      0 < int(debug) < 65536):
            raise web.HTTPBadRequest(text="debug must be a TCP port")
        if debug is not None and request.query.get('board') != t.board['id']:
            raise web.HTTPConflict(text='Debug board selection changed; choose the exact board again')
        revision = request.query.get('revision')
        if revision is not None and (debug is None or not revision.isascii() or not revision.isdigit() or not 0 <= int(revision) <= 15):
            raise web.HTTPBadRequest(text='revision requires a debug launch and integer 0..15')
        if revision is not None:
            desc = json.loads(store.path(f"devices/{t.board['device']}.json").read_text(encoding='utf8'))
            if int(revision) not in (desc.get('core',{}).get('revisions') or {}).values():
                raise web.HTTPBadRequest(text='Choose a declared exact-device silicon revision')
            if t.pick_engine(debug=True)[0] != 'renode':
                raise web.HTTPBadRequest(text='An explicit silicon revision requires Renode')
        import uuid
        import hashlib
        supplied_token = request.query.get('debug_token')
        lease = None
        if supplied_token is not None:
            if debug is None or not re.fullmatch('[a-f0-9]{32}', supplied_token):
                raise web.HTTPBadRequest(text='Invalid debug launch ticket')
            lease = self.debug_launches.upload(supplied_token, t,
                (t.board['id'], int(debug), hashlib.sha256(data).hexdigest(),
                 int(revision) if revision is not None else None))
        token = supplied_token or (uuid.uuid4().hex if debug else None)
        name = Path(request.query.get("name") or "firmware.elf").name
        folder = self.tmp / t.key
        if debug:
            folder = folder / ('debug-' + token)
        elf = folder / (name if name.endswith('.elf') else 'firmware.elf')
        elf.parent.mkdir(parents=True, exist_ok=True)
        elf.write_bytes(data)
        if debug is None:
            t.keep_firmware(elf)
        operation = t.run(elf, int(debug) if debug else None,
                          revision=int(revision) if revision is not None else None,
                          debug_token=token)
        if lease is None:
            ok = await operation
        else:
            lease['task'] = asyncio.create_task(operation)
            try:
                ok = await asyncio.shield(lease['task'])
            except BaseException:
                await self.debug_launches.cancel(token)
                raise
            if not ok or (t.debug_run or {}).get('token') != token or lease['state'] != 'uploading':
                await self.debug_launches.cancel(token)
                raise web.HTTPConflict(text='Debug launch was cancelled, replaced or failed')
            lease['state'] = 'ready'
        if not ok:
            raise web.HTTPInternalServerError(text="the twin did not start")
        return web.json_response({"ok": True, **({'debug': t.debug_run} if debug else {})})

    async def debug_finish(self, request: web.Request) -> web.Response:
        """Only the still-current debug run may be restarted after detach."""
        import hashlib
        data = await request.json()
        token = data.get('token') if isinstance(data, dict) else None
        if not isinstance(token, str) or not re.fullmatch('[a-f0-9]{32}', token):
            raise web.HTTPBadRequest(text='Supply the owned debug token')
        action = data.get('action', 'run')
        if action not in ['run', 'stop']:
            raise web.HTTPBadRequest(text='Choose run or stop after debugging')
        if action == 'stop' and (token in self.debug_launches.entries or data.get('pending') is True):
            await self.debug_launches.cancel(token)
            return web.json_response({'ok': True, 'stopped': True})
        twin = next((t for t in self.twins if (t.debug_run or {}).get('token') == token), None)
        if not twin:
            raise web.HTTPConflict(text='Debug run was replaced or stopped')
        if action == 'stop':
            stopped = await twin.stop(expected_debug_token=token)
            if not stopped:
                raise web.HTTPConflict(text='Debug run changed')
            return web.json_response({'ok': True, 'stopped': True})
        info = dict(twin.debug_run)
        elf = Path(info['elf'])
        if not elf.is_file() or hashlib.sha256(elf.read_bytes()).hexdigest() != info['elf_sha256']:
            raise web.HTTPConflict(text='Debug ELF changed; refusing stale restart')
        ok = await twin.run(elf, revision=info.get('revision'), expected_debug_token=token)
        if not ok:
            raise web.HTTPConflict(text='Debug run changed or could not restart')
        self.debug_launches.finish(token)
        return web.json_response({'ok': True, 'restarted': True, 'engine': twin.running_engine})

    async def ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=20)
        await ws.prepare(request)
        self.clients.add(ws)
        await ws.send_str(json.dumps(self.workspace_message()))
        await ws.send_str(json.dumps(self.bench_message()))
        if self.bench_view:
            await ws.send_str(self.bench_view)
        if not self.twins:
            await ws.send_str(json.dumps(self.status_message()))
        for t in self.twins:
            for m in t.snapshot():
                await ws.send_str(m)
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            req = json.loads(msg.data)
            if req.get("type") == "timeline":
                # The asking page's own answer, worked out off the loop
                reply = await asyncio.to_thread(self.timeline_message, req)
                await self._send(ws, json.dumps(reply))
                continue
            await self.request(req)
        self.clients.discard(ws)
        return ws

    async def request(self, req: dict) -> str | None:
        """One message from the page; what was wrong with it, if anything"""
        kind = req.get("type")
        t = self.twin(req.get("twin"))
        if kind == "install-pack":
            self.pack_task = asyncio.create_task(self.install_pack(
                str(req.get("id")), bool(req.get("add")), req.get("at")))
        elif kind == "packs-changed":
            self.packs_changed()
        elif kind == "firmware-control":
            if req.get("twin") is not None and not t:
                return "firmware target is no longer on the bench"
            t = t or self.primary
            if not t:
                return "select a firmware target first"
            if t.recording_since or t.replaying:
                return "finish recording or replay before stopping or restarting firmware"
            if req.get("action") == "stop":
                await t.stop()
                t.frame = {}
                t.emit({"type":"status", "state":"stopped", "text":"Stopped",
                        "elf":t.elf.name if t.elf else "", "code":0})
                await self.bench_frame(None)
            elif req.get("action") == "restart":
                elf = t.elf or t.kept_elf
                if not elf or not elf.is_file():
                    return "choose a firmware ELF first"
                if not await t.run(elf):
                    return "firmware did not start; see the engine log"
            else:
                return "unknown firmware action"
        elif kind == "circuit-part":
            return await self.edit_circuit_part(req)
        elif kind == "circuit-edit":
            return await self.edit_circuit(req)
        elif kind == "pcb-edit":
            async with self.lock:
                before = self.project_document()
                if req.get('action') == 'simulate-routed' and req.get('enabled') and before['pcb_routed_report']['blockers']:
                    return ' '.join(before['pcb_routed_report']['blockers'])
                try:
                    pcb.edit(self.project, req)
                except ValueError as e:
                    return str(e)
                self.save_workspace()
                self.emit({"type": "project", "project": self.project_document()})
                if self.update_wired():
                    for twin in self.twins:
                        twin.emit(twin.clicks_message())
                await self._sync()
        elif kind == "project-view":
            self.project_document()
            try:
                self.project.update_view(req)
            except ValueError as e:
                return str(e)
            component = next((c for c in self.project.data["components"]
                              if c["id"] == self.project.data["ui"]["selected"]), None)
            if component and component["source"].startswith(("twin:",
                                                             "slot:")):
                self.selected = component["source"][5:].split("/")[0]
            self.save_workspace()
            self.emit({"type": "project", "project": self.project_document()})
        elif kind == "select-item":
            # What Simulation calls it ("twin:b1", "slot:b1/ext1",
            # "part:r1"): the selection of every view
            self.project_document()
            try:
                self.project.select_source(str(req.get("source")))
            except ValueError as e:
                return str(e)
            source = str(req.get("source"))
            key = source.split(":", 1)[1].split("/")[0]
            if source.startswith(("twin:", "slot:")) and self.twin(key):
                self.selected = key
            self.save_workspace()
            self.emit({"type": "project", "project": self.project_document()})
        elif kind == "select-board":
            b = req.get("board")
            await self.select_board(str(b) if b else None)
        elif kind == "add-board":
            at = req.get("at")
            await self.add_board(str(req.get("board")),
                                 at if isinstance(at, list) and
                                 len(at) == 2 else None)
        elif kind == "remove-board":
            await self.remove_board(str(req.get("twin")))
        elif kind == "move-board":
            at = req.get("at")
            if isinstance(at, list) and len(at) == 2:
                await self.move_board(str(req.get("twin")), at)
        elif kind == "select":
            if t:
                self.selected = t.key
                self.project_document()
                component = next(c for c in self.project.data["components"]
                                 if c["source"] == "twin:"+t.key)
                self.project.data["ui"]["selected"] = component["id"]
                self.save_workspace()
                self.emit({"type": "project", "project": self.project_document()})
        elif kind == "engine":
            if t:
                await t.set_engine(str(req.get("engine")))
            elif req.get("twin") is None:
                # Every board without a choice of its own
                choice = req.get("engine") if req.get("engine") in ENGINES \
                    else None
                if choice != self.engine_choice:
                    before = {o.key: o.engine for o in self.twins}
                    self.engine_choice = choice
                    self.save_workspace()
                    self.emit(self.workspace_message())
                    for o in self.twins:
                        if o.engine != before[o.key]:
                            await o.stop()
                            await o.start(o.elf)
        elif kind == 'revision':
            if not t or 'revision' not in req:
                return 'Choose an exact board and revision, or Default'
            try:
                await t.set_revision(req['revision'])
            except ValueError as error:
                return str(error)
        elif kind == "template":
            await self.apply_template(str(req.get("id")))
        elif kind == "make-board":
            return await self.make_board(req.get("twin"))
        elif kind == "bench":
            await self.set_bench(req.get("bench") or {})
        elif kind == "bench-prop":
            await self.bench_prop(str(req.get("id")), str(req.get("prop")),
                                  req.get("value"))
        elif kind in ("click", "control", "click-text") or \
                (kind == "stick" and not req.get("part")):
            slot = str(req.get("slot"))
            t = t if t and (slot in t.clicks or slot in t.wired()) \
                else self.owner(slot)
            if not t:
                return
            if kind == "click":
                await t.plug(slot, req.get("click"))
            elif kind == "control":
                await t.control(slot, str(req.get("id")),
                                req.get("value", 0))
            elif kind == "click-text":
                await t.click_text(slot, str(req.get("id")),
                                   str(req.get("text", ""))[:200])
            else:
                await t.stick(slot, str(req.get("id")),
                              float(req.get("x", 0)), float(req.get("y", 0)),
                              req.get("pressed"))
        else:
            t = t or self.primary
            if not t:
                return
            if kind == "stick":
                await t.part_stick(str(req.get("part")), str(req.get("id")),
                                   float(req.get("x", 0)),
                                   float(req.get("y", 0)))
            elif kind == "chip-setup":
                try:
                    setup = t.checked_chip_setup(req.get("settings", {}))
                except ValueError as e:
                    return str(e)
                if t.recording_since or t.replaying:
                    return "finish recording or replay before changing chip setup"
                t.chip_setup = setup
                self.load_bench(self.bench.data)
                self.save_workspace()
                if t.elf:
                    await t.run(t.elf)
                self._changed()
            elif kind == "save-file":
                await t.save_file(str(req.get("path", "")),
                                  str(req.get("text", "")))
            elif kind == "dgi":
                t.dgi_wanted = [int(i) for i in req.get("enable", [])]
                await t.recheck_engine()    # DGI streams are pp-qemu's
                if t.dgi:
                    t.dgi.set_wanted(t.dgi_wanted)
            elif kind == "button" and t.session:
                btn = next((b for b in t.board["buttons"]
                            if b["action"] == req.get("id")), {})
                await t.session.press(str(req.get("id")),
                                      bool(req.get("pressed")),
                                      btn.get("property"))
            elif kind == "uart" and t.session:
                await t.session.uart_send(str(req.get("data", "")))
            elif kind == "faults":
                try:
                    await t.set_faults(list(req.get("faults") or []))
                except ValueError as e:
                    t.emit({**t.faults_message(), "error": str(e)})
                    return str(e)
            elif kind in ("record", "replay"):
                try:
                    if kind == "replay":
                        await t.replay(str(req.get("name", "")),
                                       bool(req.get("pace", True)))
                    elif req.get("action") == "stop":
                        t.record_stop(req.get("name"))
                    else:
                        await t.record_start()
                except ValueError as e:
                    t.emit({**t.recorder_message(), "error": str(e)})
                    return str(e)
        return None

    # -- the timeline and the assistants' view ------------------------------

    def timeline_message(self, req: dict) -> dict:
        """Board @req["twin"]'s timeline (the selected board's without):
        @req["rows"] (else the suggested ones) from t1 - span to t1 (ns;
        t1 None: now), for a view @req["width"] px wide. "suggest": true
        adds the rows worth showing."""
        t = self.twin(req.get("twin")) or self.primary
        base = {"type": "timeline", "twin": t.key if t else None}
        if not t:
            return {**base, "available": False, "rows": []}
        store = t.session.trace_store if t.session else None
        suggested = tl.suggest(t.board, t.clicks, t.wired(), store)
        # What the running engine's recorder does not see is said, so an
        # empty bus row is not read as a silent bus (Renode: pads only)
        base["engine"] = t.running_engine or t.engine
        if t.running_engine == "renode":
            base["unsupported"] = ["uart", "spi", "i2c", "irq"]
        if not store:
            return {**base, "available": False, "rows": [],
                    "suggested": suggested}
        now = store.now
        t1 = now if req.get("t1") is None else min(int(req["t1"]), now)
        span = max(1000, int(req.get("span") or 2_000_000_000))
        t0 = max(0, t1 - span)
        rows = req.get("rows") or suggested
        return {**base, "available": True, "now": now, "start": store.start,
                "t0": t0, "t1": t1, "lost": store.lost,
                "rows": tl.build(store, rows, t0, t1,
                                 int(req.get("width") or 1000)),
                **({"suggested": suggested} if req.get("suggest") else {})}

    def bench_state(self) -> dict:
        """The workspace for an assistant: each board's summary, the parts
        on the bench, what can be added"""
        return {"selected": self.selected,
                "boards": [t.summary() for t in self.twins],
                "parts": [{k: v for k, v in p.items() if k != "pressed"}
                          for p in self.bench.data["parts"]],
                "wires": self.bench.data["wires"],
                "board_types": sorted(store.boards()),
                "clicks": sorted(CLICKS),
                "templates": [t["id"] for t in TEMPLATES],
                "faults_help": FAULT_KINDS}

    async def api_request(self, request: web.Request) -> web.Response:
        """Any message the page sends ({"type": ...}), from a script or an
        assistant; the reply is the workspace as bench_state() has it"""
        try:
            req = await request.json()
        except ValueError:
            raise web.HTTPBadRequest(text="expected JSON") from None
        if not isinstance(req, dict) or not req.get("type"):
            raise web.HTTPBadRequest(text="expected {\"type\": ...}")
        err = await self.request(req)
        if err:
            raise web.HTTPBadRequest(text=err)
        return web.json_response(self.bench_state())

    async def api_bench(self, request: web.Request) -> web.Response:
        return web.json_response(self.bench_state())

    async def api_pcb_export_report(self, request: web.Request) -> web.Response:
        async with self.lock:
            report=pcb_export.preflight(self.project_document())
        return web.json_response({k:v for k,v in report.items() if k!="checks"})

    async def api_pcb_export(self, request: web.Request) -> web.Response:
        mode=request.query.get("mode", "fabrication")
        async with self.lock:
            document=deepcopy(self.project_document())
        try:
            contents,filename,_=await asyncio.to_thread(pcb_export.build,document,mode)
        except ValueError as error:
            raise web.HTTPBadRequest(text=str(error))
        return web.Response(body=contents,content_type="application/zip",
                            headers={"Content-Disposition":f'attachment; filename="{filename}"',
                                     "Cache-Control":"no-store"})

    async def api_project(self, request: web.Request) -> web.Response:
        return web.json_response(self.project_document())

    async def api_pcb_probe(self, request: web.Request) -> web.Response:
        from . import pcb_probe
        doc = self.project_document()
        component, pad = request.query.get('component'), request.query.get('pad')
        native = doc['views']['pcb'].get('native')
        candidates = ([c['reference'] for c in native['design']['components'] if component in (c['reference'], c.get('id'))]
                      if native else [c['id'] for c in doc['components'] if component in (c['id'], c['ref'])])
        if len(candidates) != 1 or pad not in doc['pcb_probe_bindings'].get(candidates[0], {}):
            raise web.HTTPBadRequest(text='Unknown or ambiguous physical component/pad; inspect pcb_board and pcb_signal_map.')
        binding = doc['pcb_probe_bindings'][candidates[0]][pad]
        targets = {t.key: {'running': bool(t.session), 'levels': t.session.levels if t.session else {},
                           'clicks': t.session.click_state if t.session else {}} for t in self.twins}
        solved = json.loads(self.bench_view) if self.bench_view else {}
        reading = pcb_probe.sample(binding, targets, solved, (doc.get('design') or {}).get('twin'))
        return web.json_response({'project_id': doc['id'], 'reference': candidates[0], 'pad': pad,
                                  'binding': {**binding, 'endpoints': binding['endpoints'][:12], 'endpoint_count': len(binding['endpoints'])},
                                  'sample': reading, 'captured_at': time.time(),
                                  'scope': 'Sampled simulator state; not a waveform capture or hardware measurement.'})

    async def api_models(self, request: web.Request) -> web.Response:
        try:
            return web.json_response(coverage(request.query.get('device'), request.query.get('board')))
        except ValueError as error:
            raise web.HTTPBadRequest(text=str(error))

    async def api_boards(self, request: web.Request) -> web.Response:
        """Cached lightweight listing of all dev boards & chip packages,
        with optional q/vendor/category(arch)/form_factor/engine/kind/limit."""
        boards, vendors, categories = _board_list_cached()
        q = (request.query.get("q") or "").strip().lower()
        vendor = (request.query.get("vendor") or "").strip().lower()
        category = (request.query.get("category") or
                    request.query.get("arch") or "").strip().lower()
        form_factor = (request.query.get("form_factor") or "").strip().lower()
        engine = (request.query.get("engine") or "").strip().lower()
        kind = (request.query.get("kind") or "").strip().lower()
        limit_raw = request.query.get("limit")
        limit: int | None = None
        if limit_raw is not None and limit_raw != "":
            try:
                limit = int(limit_raw)
                if limit < 0:
                    raise ValueError
            except ValueError:
                raise web.HTTPBadRequest(text="limit must be a non-negative integer") from None

        if not any((q, vendor, category, form_factor, engine, kind)) and limit is None:
            key = _catalog_cache_key()
            hit = _CATALOG_CACHE.get("boards_json")
            if hit is not None and hit[0] == key:
                body = hit[1]
            else:
                body = json.dumps({
                    "total": len(boards),
                    "count": len(boards),
                    "vendors": vendors,
                    "categories": categories,
                    "boards": boards,
                })
                _CATALOG_CACHE["boards_json"] = (key, body)
            return web.Response(text=body, content_type="application/json")

        tokens = q.split() if q else []
        out = []
        for b in boards:
            if vendor and (b.get("vendor") or "").lower() != vendor:
                continue
            if category and (b.get("category") or "").lower() != category:
                continue
            if form_factor and (b.get("form_factor") or "").lower() != form_factor:
                continue
            if engine and (b.get("engine") or "").lower() != engine:
                continue
            if kind and (b.get("kind") or "").lower() != kind:
                continue
            if tokens:
                hay = " ".join(str(b.get(f) or "") for f in (
                    "id", "name", "part", "device", "vendor",
                    "category", "form_factor", "machine"
                )).lower()
                if not all(tok in hay for tok in tokens):
                    continue
            out.append(b)
        matched = len(out)
        if limit is not None and limit > 0:
            out = out[:limit]
        return web.json_response({
            "total": len(boards),
            "matched": matched,
            "count": len(out),
            "vendors": vendors,
            "categories": categories,
            "boards": out,
        })

    async def api_carriers(self, request: web.Request) -> web.Response:
        """All carriers, wings, adapters and daughter boards from
        tools.pp.compose.list_carriers()."""
        items = carriers_catalog()
        q = (request.query.get("q") or "").strip().lower()
        category = (request.query.get("category") or "").strip().lower()
        out = items
        if category or q:
            tokens = q.split() if q else []
            out = []
            for c in items:
                if category and str(c.get("category") or "").lower() != category:
                    continue
                if tokens:
                    hay = " ".join(str(c.get(f) or "") for f in (
                        "id", "part", "name", "category", "source"
                    )).lower()
                    if not all(tok in hay for tok in tokens):
                        continue
                out.append(c)
        return web.json_response({
            "total": len(items),
            "count": len(out),
            "carriers": out,
        })

    async def api_clicks_catalog(self, request: web.Request) -> web.Response:
        """Full Click board catalog from catalog/clicks_catalog.json
        (falling back cleanly to store.clicks())."""
        items = clicks_catalog()
        q = (request.query.get("q") or "").strip().lower()
        bus = (request.query.get("bus") or "").strip().lower()
        modeled_q = (request.query.get("modeled") or "").strip().lower()
        out = items
        if q or bus or modeled_q:
            tokens = q.split() if q else []
            want_modeled = (modeled_q in ("1", "true", "yes")
                            if modeled_q in ("1", "true", "yes", "0", "false", "no")
                            else None)
            out = []
            for c in items:
                if want_modeled is not None and bool(c.get("modeled")) != want_modeled:
                    continue
                if bus and bus not in str(c.get("bus") or "").lower():
                    continue
                if tokens:
                    hay = " ".join(str(c.get(f) or "") for f in (
                        "id", "name", "chip", "bus", "description"
                    )).lower()
                    if not all(tok in hay for tok in tokens):
                        continue
                out.append(c)
        return web.json_response({
            "total": len(items),
            "modeled": len(CLICKS),
            "count": len(out),
            "clicks": out,
        })

    async def api_chips_verified(self, request: web.Request) -> web.Response:
        """Summary + filterable list from catalog/chips-renode-verified.json.
        Defaults to limit=100 so 3,127+ rows are never dumped unfiltered
        unless ?limit=0 or an explicit larger limit is requested."""
        vc = verified_chips_catalog()
        summary = vc.get("summary") or {}
        chips = vc.get("chips") or []
        arch = (request.query.get("arch") or "").strip().lower()
        family = (request.query.get("family") or "").strip().lower()
        status = (request.query.get("status") or "pass").strip().lower()
        q = (request.query.get("q") or "").strip().lower()
        limit_raw = request.query.get("limit")
        offset_raw = request.query.get("offset")
        try:
            limit = 100 if (limit_raw is None or limit_raw == "") else int(limit_raw)
            offset = 0 if (offset_raw is None or offset_raw == "") else int(offset_raw)
            if limit < 0 or offset < 0:
                raise ValueError
        except ValueError:
            raise web.HTTPBadRequest(text="limit and offset must be non-negative integers") from None

        tokens = q.split() if q else []
        matched_list = []
        for c in chips:
            if status != "all" and str(c.get("status") or "").lower() != status:
                continue
            if arch:
                c_arch = str(c.get("arch") or "").lower()
                c_fam = str(c.get("family") or "").lower()
                if c_arch != arch and c_fam != arch:
                    continue
            if family and str(c.get("family") or "").lower() != family:
                continue
            if tokens:
                hay = " ".join(str(c.get(f) or "") for f in (
                    "device", "arch", "family", "pack", "compile_mode"
                )).lower()
                if not all(tok in hay for tok in tokens):
                    continue
            matched_list.append(c)

        total_pass = int(summary.get("renode_117_verified_pass")
                         or sum(1 for c in chips if c.get("status") == "pass"))
        page = (matched_list[offset:offset + 10000] if limit == 0
                else matched_list[offset:offset + min(limit, 5000)])
        by_arch = summary.get("by_architecture") or {}
        architectures = sorted(k for k, v in by_arch.items()
                               if isinstance(v, dict) and v.get("pass", 0) > 0)
        return web.json_response({
            "summary": summary,
            "architectures": architectures,
            "total": total_pass,
            "matched": len(matched_list),
            "offset": offset,
            "limit": limit,
            "count": len(page),
            "chips": page,
        })

    async def api_fleet_summary(self, request: web.Request) -> web.Response:
        """Live counts across dev boards, vendors, carriers/wings, Clicks
        and verified Microchip silicon."""
        return web.json_response(fleet_summary())

    async def api_timeline(self, request: web.Request) -> web.Response:
        """POST the timeline request as JSON (see timeline_message())"""
        try:
            req = await request.json() if request.can_read_body else {}
        except ValueError:
            raise web.HTTPBadRequest(text="expected JSON") from None
        msg = await asyncio.to_thread(self.timeline_message, req)
        return web.json_response(msg)

    async def api_recordings(self, request: web.Request) -> web.Response:
        """?twin=: the recordings of a board's type"""
        t = self.twin(request.query.get("twin")) or self.primary
        return web.json_response({"twin": t.key if t else None,
                                  "recordings": t.recordings() if t else []})

    async def api_uart(self, request: web.Request) -> web.Response:
        """?twin=&tail=: the console of a board, its last characters;
        ?since=<mark>: what came after that mark (as much as is kept).
        "mark": the mark now (characters ever received)."""
        t = self.twin(request.query.get("twin")) or self.primary
        if not t:
            return web.json_response({"twin": None, "text": "", "mark": 0})
        since = request.query.get("since")
        if since is not None:
            n = max(0, t.uart_total - int(since))
            text = t.uart_log[-n:] if n else ""
        else:
            text = t.uart_log[-int(request.query.get("tail") or 4000):]
        return web.json_response({"twin": t.key, "text": text,
                                  "mark": t.uart_total})

    def engine_file(self) -> Path | None:
        return engines_dir() / f"{os.getpid()}.json" if self.port else None

    def announce(self) -> None:
        """Say where this engine listens, for the MCP server"""
        path = self.engine_file()
        if not path:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({
                "pid": os.getpid(), "port": self.port,
                "url": f"http://127.0.0.1:{self.port}",
                "workspace": str(self.workspace_file),
                "watch": str(self.watch) if self.watch else None}),
                encoding="utf-8")
        except OSError:
            pass

    # -- a watched project ------------------------------------------------------

    def build_is_new(self, elf: Path) -> bool:
        """Whether @elf, the watched project's newest build, is new to the
        workspace: built since it last looked (a first workspace has seen
        nothing; a workspace that looked at another folder keeps its own)"""
        seen = self.watch_seen
        if not seen or seen.get("folder") != str(self.watch):
            return self.first_run
        return seen.get("build") != build_stamp(elf)

    def saw_build(self, elf: Path) -> None:
        self.watch_seen = {"folder": str(self.watch),
                           "build": build_stamp(elf)}
        self.save_workspace()

    async def _watch(self, fresh: Path | None = None) -> None:
        """Run each new build of the watched project once it is complete
        (unchanged for one poll); a copy, so the linker can overwrite it.
        @fresh: the newest build, new to the workspace, runs first (unless
        the board was given --elf)."""
        seen = pending = None
        # The walk can take a while on a big workspace: off the event loop
        first = await asyncio.to_thread(newest_elf, self.watch)
        if first:
            seen = (first, first.stat().st_mtime_ns, first.stat().st_size)
            if first == fresh and self.elf is None:
                await self._load(first)
            else:
                self.saw_build(first)
        while True:
            await asyncio.sleep(WATCH_S)
            elf = await asyncio.to_thread(newest_elf, self.watch)
            try:
                now = elf and (elf, elf.stat().st_mtime_ns, elf.stat().st_size)
            except OSError:
                continue                # being rewritten
            if not now or now == seen:
                pending = None
            elif now == pending:
                seen, pending = now, None
                await self._load(elf)
            else:
                pending = now

    async def _load(self, elf: Path) -> None:
        if elf.read_bytes()[:4] != b"\x7fELF":
            return
        self.saw_build(elf)
        dest = self.tmp / "watch" / elf.name
        dest.parent.mkdir(exist_ok=True)
        shutil.copyfile(elf, dest)
        if self.primary:
            self.primary.emit({"type": "status", "state": "idle",
                               "text": f"new build: {elf.name}"})
        await self.run(dest)
        self.keep_firmware(elf)         # the board runs it again next time

    async def on_startup(self, app: web.Application) -> None:
        self.announce()
        self.pack_task = asyncio.create_task(self.read_offers())
        await self.bench_frame(None)
        if not self.twins:
            self.emit(self.status_message())
        # Every board starts where it left off, except that the selected
        # board takes a watched project's build that is new to the
        # workspace (built while the bench was closed): the watcher runs it
        build = self.watch and await asyncio.to_thread(newest_elf, self.watch)
        fresh = build if build and self.build_is_new(build) else None
        for t in self.twins:
            if t is self.primary and fresh and t.elf is None:
                continue
            await t.start(t.elf)
        if self.watch:
            self.watcher = asyncio.create_task(self._watch(fresh))

    async def on_cleanup(self, app: web.Application) -> None:
        path = self.engine_file()
        if path:
            path.unlink(missing_ok=True)
        if getattr(self, "watcher", None):
            self.watcher.cancel()
        if self.pack_task:
            self.pack_task.cancel()
        await self.debug_launches.close()
        for t in self.twins:
            await t.stop()
            await asyncio.gather(*t._session_cleanups, return_exceptions=True)
        self._stop_analog()


@web.middleware
async def revalidate(request: web.Request, handler) -> web.StreamResponse:
    """The page and its scripts are checked on every load (a 304 when they
    have not changed), so an updated engine never runs a stale page."""
    resp = await handler(request)
    if request.path == "/" or request.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


async def part_image(request: web.Request) -> web.StreamResponse:
    """A Click's or adapter's rendered image (clicks/<id>/top.png)."""
    kind, part, name = (request.match_info[k] for k in ("kind", "id", "name"))
    if any(x in (".", "..") or Path(x).name != x for x in (part, name)) or \
            not name.endswith(".png"):
        raise web.HTTPNotFound()
    path = store.find(f"tools/pp_web/{kind}/{part}/{name}")
    if path is None or not path.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(path)


def make_app(board: str | None = None, elf: Path | None = None,
             watch: Path | None = None, bench: Path | None = None,
             workspace: Path | None = None,
             port: int | None = None) -> web.Application:
    state = App(board, elf, watch, bench, workspace, port)
    app = web.Application(client_max_size=MAX_ELF + 1024,
                          middlewares=[revalidate])
    app.add_routes([
        web.get("/", state.index),
        web.get("/board/{name}", state.board_file),
        web.post("/api/firmware", state.firmware),
        web.post("/api/debug/finish", state.debug_finish),
        web.post("/api/debug/prepare", state.debug_prepare),
        web.post("/api/debug/claim", state.debug_claim),
        web.post("/api/board", state.api_board),
        web.get("/api/boards", state.api_boards),
        web.get("/api/carriers", state.api_carriers),
        web.get("/api/clicks/catalog", state.api_clicks_catalog),
        web.get("/api/chips/verified", state.api_chips_verified),
        web.get("/api/fleet/summary", state.api_fleet_summary),
        web.get("/api/state", state.api_state),
        web.get("/api/bench", state.api_bench),
        web.get("/api/project", state.api_project),
        web.get('/api/pcb/probe', state.api_pcb_probe),
        web.get("/api/models", state.api_models),
        web.get("/api/pcb/export", state.api_pcb_export),
        web.get("/api/pcb/export-report", state.api_pcb_export_report),
        web.post("/api/request", state.api_request),
        web.post("/api/timeline", state.api_timeline),
        web.get("/api/uart", state.api_uart),
        web.get("/api/recordings", state.api_recordings),
        web.get("/boards/{board}/{name}", state.board_picture),
        web.get("/ws", state.ws),
        web.static("/static", STATIC),
        web.get("/{kind:clicks|adapters}/{id}/{name}", part_image),
    ])
    app.on_startup.append(state.on_startup)
    app.on_cleanup.append(state.on_cleanup)
    app["state"] = state
    return app


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pp_web", description=__doc__.split("\n")[0])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--board", default=None,
                    help="board to open (default: the workspace's)")
    ap.add_argument("--elf", type=Path, help="firmware to start with")
    ap.add_argument("--watch", type=Path, metavar="PATH",
                    help="project folder (or ELF) whose new builds to run")
    ap.add_argument("--bench", type=Path, metavar="JSON",
                    help="parts bench to start with (see bench.py)")
    ap.add_argument("--workspace", type=Path, metavar="JSON",
                    help="workspace file (default: workspace.json in "
                         "PP_WEB_BENCH_DIR or ~/.pp_web)")
    args = ap.parse_args(argv)
    from .process_guard import install as install_process_guard
    install_process_guard()
    web.run_app(make_app(args.board, args.elf, args.watch, args.bench,
                         args.workspace, args.port),
                host=args.host, port=args.port)
    return 0

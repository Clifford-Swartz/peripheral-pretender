# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The bench file: which instrument channel is wired to which board net.

    schema: pp-bench/1
    name: avr-desk
    board: ev66e56a                 # tools/pp_web/boards/<id>/board.json
    instruments:
      la:    {driver: saleae, device: F4241}
      psu:   {model: keysight-e36100b, resource: "USB0::0x2A8D::0x1602::MY0001::0::INSTR"}
      scope: {model: rigol-ds1000z, resource: "TCPIP0::192.168.1.20::INSTR"}
    wiring:
      pin:PC0: la.0                 # net: instrument.channel
      rail:3V3: psu.1
      pin:PA05: {to: scope.CH2, probe: 10}
      pin:PD1: [la.1, scope.CH1]    # one net, two instruments
      target: prog                  # the programmer/debugger
    limits:
      rail:3V3: {min_v: 0, max_v: 3.6, max_a: 0.1}
      "pin:*": {min_v: -0.3, max_v: 3.6}
    safety:
      approval: arm                 # none | arm | every
      ramp_v_per_s: 5.0
      ramp_step_v: 0.1
      audit_log: bench-audit.jsonl  # relative to the bench file

Nets are the board's own names, as the web bench writes them
(tools/pp_web/bench.py): "pin:<pad>" for an MCU pad ("pin:PA05", "pin:PC0")
and "rail:<name>" for a supply rail ("rail:3V3", "rail:5V", "rail:GND").
A pad the board's device does not have is an error; so is an instrument
channel wired twice.

An instrument entry names a model file ("model": its id or a path) or a
driver ("driver"), and everything else is the driver's options (resource,
device, port...). A model file names its driver.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .. import store
from .safety import APPROVAL_POLICIES, Limit

SCHEMA = "pp-bench/1"
TARGET = "target"               # the wiring key of the programmer
# Rails the web bench knows (tools/pp_web/bench.py RAILS) and VDD
RAILS = ("3V3", "5V", "GND", "VDD")
NET = re.compile(r"(pin|rail):([A-Za-z0-9_]+)$")


class BenchFileError(ValueError):
    pass


@dataclass
class Route:
    """A net wired to an instrument channel, through a probe of @probe
    attenuation (10 for a 10x probe)."""
    net: str
    instrument: str
    channel: str
    probe: float = 1.0

    def to_json(self) -> dict:
        return {"net": self.net, "instrument": self.instrument,
                "channel": self.channel, "probe": self.probe}


@dataclass
class BenchSpec:
    name: str
    board: str | None
    instruments: dict[str, dict]
    routes: list[Route]
    target: str | None
    limits: dict[str, Limit]
    safety: dict
    path: Path | None = None
    board_json: dict | None = None
    warnings: list[str] = field(default_factory=list)

    def routes_of(self, net: str) -> list[Route]:
        return [r for r in self.routes if r.net == net]

    def nets(self) -> list[str]:
        return sorted({r.net for r in self.routes})

    def to_json(self) -> dict:
        return {"name": self.name, "board": self.board,
                "instruments": self.instruments,
                "wiring": [r.to_json() for r in self.routes],
                "target": self.target,
                "limits": {k: v.to_json() for k, v in self.limits.items()},
                "safety": self.safety, "warnings": self.warnings}


# -- the board --------------------------------------------------------------------

def read_board(board_id: str) -> dict | None:
    folder = store.board(board_id)
    if folder is None:
        return None
    return json.loads((folder / "board.json").read_text(encoding="utf-8"))


def board_pads(board: dict) -> set[str]:
    """Every MCU pad the board or its device names."""
    pads: set[str] = set()
    for x in board.get("leds", []) + board.get("buttons", []):
        if x.get("pin"):
            pads.add(x["pin"])
    for h in board.get("headers", []):
        pads |= {p for p in (h.get("mikrobus") or {}).values() if p}
    for h in board.get("pin_headers", []):
        pads |= {net for net, _ in h.get("pins", []) if net and net not in RAILS}
    for p in board.get("package", {}).get("pins", []):
        if p.get("gpio"):
            pads.add(p["pad"])
    dev = board.get("device")
    if dev:
        path = store.find(f"devices/{dev.lower()}.json")
        if path:
            data = json.loads(path.read_text(encoding="utf-8"))
            pads |= {s["pad"] for s in data.get("signals", []) if s.get("pad")}
    return pads


def board_limits(board: dict, board_id: str) -> dict[str, Limit]:
    """Limits the board states: board.json "power": {"rails": {name:
    {"min_v", "max_v", "max_a", "source"}}, "pins": {"min_v", "max_v",
    "source"}}. "source" names the document each comes from."""
    power = board.get("power") or {}
    out = {}
    for name, r in (power.get("rails") or {}).items():
        src = f"board {board_id}: {r.get('source', 'board.json')}"
        out[f"rail:{name}"] = Limit(r.get("min_v"), r.get("max_v"),
                                    r.get("max_a"), [src])
    pins = power.get("pins")
    if pins:
        out["pin:*"] = Limit(pins.get("min_v"), pins.get("max_v"),
                             pins.get("max_a"),
                             [f"board {board_id}: {pins.get('source', 'board.json')}"])
    return out


def board_rails(board: dict | None) -> set[str]:
    rails = set(RAILS)
    if board:
        rails |= set(((board.get("power") or {}).get("rails") or {}))
    return rails


# -- parsing -------------------------------------------------------------------------

def _route(net: str, item, instruments: dict, where: str) -> Route:
    probe = 1.0
    if isinstance(item, dict):
        probe = float(item.get("probe", 1.0))
        item = item.get("to")
    if not isinstance(item, str) or "." not in item:
        raise BenchFileError(f"{where}: wiring of {net}: want "
                             "'instrument.channel' or {to: ..., probe: ...}")
    inst, ch = item.split(".", 1)
    if inst not in instruments:
        raise BenchFileError(f"{where}: {net} is wired to {inst!r}, which "
                             "is not in instruments")
    if probe <= 0:
        raise BenchFileError(f"{where}: {net}: probe must be above 0")
    return Route(net, inst, ch, probe)


def _resolve_files(entry: dict, path: Path | None) -> None:
    """Relative files in an instrument's options (a simulated VISA
    backend "file.yaml@sim", a model file, a VCD) are from the bench
    file's folder, else from the project (tools/store.py)."""
    def resolve(rel: str) -> str:
        p = Path(rel)
        if p.is_absolute():
            return rel
        if path is not None and (path.parent / p).exists():
            return str((path.parent / p).resolve())
        found = store.find(p)
        return str(found) if found else rel
    vb = entry.get("visa_backend", "")
    if "@sim" in vb and vb.split("@")[0]:
        entry["visa_backend"] = resolve(vb.split("@")[0]) + "@sim"
    m = entry.get("model", "")
    if str(m).endswith((".yaml", ".yml")):
        entry["model"] = resolve(m)


def parse(data: dict, path: Path | None = None) -> BenchSpec:
    where = str(path) if path else "bench file"
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise BenchFileError(f"{where}: schema must be {SCHEMA!r}")
    instruments = {k: dict(e) if isinstance(e, dict) else e
                   for k, e in (data.get("instruments") or {}).items()}
    for iid, entry in instruments.items():
        if not isinstance(entry, dict) or not ({"model", "driver"} & set(entry)):
            raise BenchFileError(f"{where}: instrument {iid} needs a model "
                                 "or a driver")
        _resolve_files(entry, path)
    board_id = data.get("board")
    board = read_board(board_id) if board_id else None
    warnings = []
    if board_id and board is None:
        warnings.append(f"board {board_id!r} not found: net names are not "
                        "checked against it")
    pads = board_pads(board) if board else None
    rails = board_rails(board)

    routes, target = [], None
    for net, items in (data.get("wiring") or {}).items():
        if net == TARGET:
            if items not in instruments:
                raise BenchFileError(f"{where}: target {items!r} is not in "
                                     "instruments")
            target = items
            continue
        m = NET.match(net)
        if not m:
            raise BenchFileError(f"{where}: {net!r} is not a net: pin:<pad> "
                                 "or rail:<name>")
        kind, name = m.groups()
        if kind == "pin" and pads is not None and name not in pads:
            raise BenchFileError(f"{where}: board {board_id} has no pad "
                                 f"{name}")
        if kind == "rail" and name not in rails:
            warnings.append(f"{net}: not a rail the board names "
                            f"({', '.join(sorted(rails))})")
        for item in items if isinstance(items, list) else [items]:
            routes.append(_route(net, item, instruments, where))
    seen = {}
    for r in routes:
        key = (r.instrument, r.channel)
        if key in seen:
            raise BenchFileError(f"{where}: {r.instrument}.{r.channel} is "
                                 f"wired to both {seen[key]} and {r.net}")
        seen[key] = r.net

    limits = board_limits(board, board_id) if board else {}
    for net, d in (data.get("limits") or {}).items():
        try:
            lim = Limit.from_json(d, "bench file")
        except ValueError as e:
            raise BenchFileError(f"{where}: limits of {net}: {e}") from None
        limits[net] = limits[net].tighter(lim) if net in limits else lim

    safety = dict(data.get("safety") or {})
    if safety.get("approval", "arm") not in APPROVAL_POLICIES:
        raise BenchFileError(f"{where}: safety.approval: one of "
                             f"{', '.join(APPROVAL_POLICIES)}")
    if safety.get("audit_log") and path is not None:
        safety["audit_log"] = str((path.parent / safety["audit_log"]).resolve())
    return BenchSpec(data.get("name") or (path.stem if path else "bench"),
                     board_id, instruments, routes, target, limits, safety,
                     path, board, warnings)


def load(path: str | Path) -> BenchSpec:
    path = Path(path)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        raise BenchFileError(f"{path}: {e}") from None
    return parse(data, path)

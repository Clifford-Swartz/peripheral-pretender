# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""A product board starts from the chip (docs/design/product-board.md).

A chip's support-circuit record (tools/pp_web/chips/support/<device>.json)
lists what its data sheet's schematic checklist asks for around it: the
nets, the parts on them, each with its value and the place in the document
the value comes from. design() turns a record into what the workspace
already runs: the bare chip (a "chip-<device>-<package>" board, simulated
directly) and bench parts wired to its package pins. A part the bench has
no type for yet (a ferrite bead, a connector) is reported, not guessed at.
"""
from __future__ import annotations

import functools
import json

from .. import store
from . import pcb
from .bench import PARTS, RAILS

SUPPORT = "tools/pp_web/chips/support"
SCHEMA = 1


@functools.lru_cache(maxsize=None)
def _records(_generation: int) -> dict[str, dict]:
    found: dict[str, dict] = {}
    for root in store.roots():
        for path in sorted((root / SUPPORT).glob("*.json")):
            record = json.loads(path.read_text(encoding="utf-8"))
            if record.get("schema") == SCHEMA:
                found.setdefault(record["device"], record)
    return found


def records() -> dict[str, dict]:
    """Device -> its support-circuit record, here and in the packs"""
    return _records(store.generation())


def devices() -> frozenset[str]:
    return frozenset(records())


def check(record: dict) -> list[str]:
    """What is wrong with @record: every part names known nets and says
    where its value comes from"""
    problems = []
    nets = record.get("nets", {})
    documents = record.get("documents", {})
    seen = set()
    for part in record.get("parts", []):
        pid = part.get("id")
        if not pid or pid in seen:
            problems.append(f"part id {pid!r} missing or repeated")
        seen.add(pid)
        for net in part.get("pins", {}).values():
            if net not in nets:
                problems.append(f"{pid}: unknown net {net}")
        if not any(doc in part.get("source", "") for doc in documents):
            problems.append(f"{pid}: its source names no document")
        spec = PARTS.get(part.get("type"))
        if spec:
            if set(part.get("pins", {})) != set(spec["terminals"]):
                problems.append(f"{pid}: pins do not match a {part['type']}")
            for key in part.get("value", {}):
                if key not in spec["props"]:
                    problems.append(f"{pid}: a {part['type']} has no {key}")
        each = part.get("each")
        if each and not any(each in n.get("pads", []) for n in nets.values()):
            problems.append(f"{pid}: 'each' pad {each} is on no net")
    for name, net in nets.items():
        if "source" not in net:
            problems.append(f"net {name}: no source")
        if net.get("rail") and net["rail"] not in RAILS:
            problems.append(f"net {name}: unknown rail {net['rail']}")
    return problems


def design(device: str, package: str, key: str = "b1") -> dict:
    """The product design of @device in @package as the workspace takes
    it: {"board", "bench": {"parts", "wires"}, "design"}. "design" is
    what the project keeps beside the graph: the documents, each part's
    role and source, the net names, and the parts left out ("pending")
    because the bench cannot hold them yet."""
    record = records().get(device)
    if record is None:
        raise ValueError(f"no support-circuit record for {device}")
    board_id = f"chip-{device}-{package.lower()}"
    folder = store.board(board_id)
    if folder is None:
        raise ValueError(f"no {package} package of {device} here")
    board = json.loads((folder / "board.json").read_text(encoding="utf-8"))
    by_pad: dict[str, list[str]] = {}
    for p in board["package"]["pins"]:
        by_pad.setdefault(p["pad"], []).append(p["number"])
    nets = record["nets"]

    def chip_pins(net: str) -> list[str]:
        return [n for pad in nets[net].get("pads", [])
                for n in by_pad.get(pad, [])]

    wires: list[list[str]] = []
    anchors: dict[str, str] = {}
    net_names: dict[str, str] = {}
    for name, net in nets.items():
        holes = [f"hole:U.{n}" for n in chip_pins(name)]
        if net.get("rail"):
            anchors[name] = "rail:" + net["rail"]
            wires += [[h, anchors[name]] for h in holes]
        elif holes:
            anchors[name] = holes[0]
            wires += [[h, holes[0]] for h in holes[1:]]
            net_names[f"hole:{key}/U.{chip_pins(name)[0]}"] = name
    parts, pending, notes, counts = [], [], {}, {}

    def ref(prefix: str) -> str:
        counts[prefix] = counts.get(prefix, 0) + 1
        return f"{prefix}{counts[prefix]}"

    for part in record["parts"]:
        at = by_pad.get(part.get("each"), [None]) if part.get("each") \
            else [None]
        for number in at:
            rid = ref(part["prefix"])
            note = {"record": part["id"], "role": part["role"],
                    "source": part["source"],
                    **({"at_pin": number} if number else {})}
            if part["type"] not in PARTS:
                pending.append({
                    "ref": rid, **note, "type": part["type"],
                    "pins": part["pins"],
                    **{k: part[k] for k in ("spec", "part") if k in part},
                    "why": f"the bench has no {part['type'].replace('_', ' ')}"
                           " part yet: it is in the record and the bill of "
                           "materials, not in the graph"})
                continue
            i = len(parts)
            parts.append({"id": rid, "type": part["type"],
                          "x": 20 + (i % 6) * 22, "y": 60 + (i // 6) * 22,
                          **part.get("value", {})})
            notes[rid] = note
            for terminal, net in part["pins"].items():
                end = f"{rid}.{terminal}"
                if net not in anchors:
                    anchors[net] = end      # a net of parts alone
                    net_names[end] = net
                    continue
                near = f"hole:U.{number}" if number and \
                    number in chip_pins(net) else anchors[net]
                wires.append([end, near])
    return {
        "board": board_id,
        "bench": {"parts": parts, "wires": wires, "anchors": {}},
        "design": {
            "kind": "product", "device": device, "package": package,
            "twin": key, "board": board_id, "title": record["title"],
            "record": f"{SUPPORT}/{device}.json",
            "documents": record["documents"],
            "orderable": record["packages"].get(package, {}),
            "parts": notes, "pending": pending, "net_names": net_names,
            "options": [{k: o[k] for k in ("id", "what", "source")}
                        for o in record.get("options", [])]}}


def place(project) -> None:
    """Give every component of a fresh product design the footprint the
    library has for it, set out in rows on a board, the chip in the
    middle. A start to drag from: decoupling is not yet placed at its
    pin."""
    data = project.data
    if data["views"]["pcb"]["assignments"]:
        return
    pcb.edit(project, {"action": "outline", "width": 50, "height": 40})
    circuit = data["views"]["circuit"]["placements"]
    parts = [c for c in data["components"] if c["kind"] == "part"]
    for i, c in enumerate(parts):
        circuit[c["id"]] = [900 + (i % 4) * 230, 80 + (i // 4) * 170]
    small = 0
    for c in data["components"]:
        choices = pcb.options(c)
        if not choices:
            continue
        pcb.edit(project, {"action": "assign", "component": c["id"],
                           "footprint": choices[0]})
        if c["kind"] == "mcu":
            at = [25.0, 15.0]
        else:
            at = [5.0 + (small % 9) * 5.0, 30.0 + (small // 9) * 5.0]
            small += 1
        pcb.edit(project, {"action": "place", "component": c["id"],
                           "at": at})

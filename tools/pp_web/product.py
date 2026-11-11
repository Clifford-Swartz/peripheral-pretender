# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""A product board starts from the chip (docs/design/product-board.md).

A chip's support-circuit record (tools/pp_web/chips/support/<device>.json)
lists what its data sheet's schematic checklist asks for around it: the
nets, the parts on them, each with its value and the place in the document
the value comes from. design() turns a record into what the workspace
already runs: the bare chip (a "chip-<device>-<package>" board, simulated
directly) and bench parts wired to its package pins. A part the bench has
no type for yet (a ferrite bead, a connector) is reported, not guessed at.

A Click's record ("click": its catalog id) is its functional circuit: every
part is tagged "function" (what the Click is for), "support" (what the
function needs to work) or "convenience" (what only the Click board needs).
carry_over() says which a product board takes, each with its reason.
"""
from __future__ import annotations

import functools
import json

from .. import store
from . import pcb
from .bench import PARTS, RAILS

SUPPORT = "tools/pp_web/chips/support"
SCHEMA = 1
# What a part of a Click is there for (the owner's decision, 2026-11-11:
# docs/design/product-board.md section 4)
TAGS = ("function", "support", "convenience")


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
    where its value comes from. A Click's record also tags every part,
    cites the IC maker's data sheet and is cross-checked against the
    Click's schematic."""
    problems = []
    nets = record.get("nets", {})
    documents = record.get("documents", {})
    click = "click" in record
    schematics = [d for d, doc in documents.items()
                  if doc.get("kind") == "schematic"]
    if click:
        if not any(doc.get("kind") == "datasheet"
                   for doc in documents.values()):
            problems.append("no IC data sheet among the documents")
        if not schematics:
            problems.append("no Click schematic to cross-check against")
        if not any(part.get("tag") == "function"
                   for part in record.get("parts", [])):
            problems.append("no part is the Click's function")
    seen = set()
    for part in record.get("parts", []):
        pid = part.get("id")
        problems += _tag_problems(part, nets, click, schematics)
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


def _tag_problems(part: dict, nets: dict, click: bool,
                  schematics: list[str]) -> list[str]:
    pid, tag = part.get("id"), part.get("tag")
    problems = []
    if tag is None:
        if click:
            problems.append(f"{pid}: no tag (one of {', '.join(TAGS)})")
    elif tag not in TAGS:
        problems.append(f"{pid}: unknown tag {tag}")
    if tag == "convenience" and not part.get("reason"):
        problems.append(f"{pid}: a convenience part says why it is one")
    if click and tag in ("function", "support") and not any(
            doc in part.get("cross_check", "") for doc in schematics):
        problems.append(f"{pid}: not cross-checked against the schematic")
    when = part.get("needed_when")
    if when is not None:
        pair = when.get("rails_differ") if isinstance(when, dict) else None
        if tag != "support":
            problems.append(f"{pid}: only a support part is conditional")
        elif not (isinstance(pair, list) and len(pair) == 2 and
                  set(when) == {"rails_differ"} and
                  all(net in nets for net in pair)):
            problems.append(f"{pid}: needed_when is rails_differ: two nets")
        if not part.get("reason"):
            problems.append(f"{pid}: a conditional part says what it is for")
    return problems


def carry_over(record: dict, rails: dict[str, str] | None = None,
               overrides: dict[str, bool] | None = None) -> list[dict]:
    """Which parts of a Click's @record a product board takes: [{"id",
    "tag", "take", "reason"}]. Function and support parts are taken,
    convenience parts are not. A support part that is only needed when two
    nets are on different rails ("needed_when") is checked against the
    design: @rails is {net: the product's rail it is on}. @overrides
    ({part id: take}) is the user's or the assistant's choice. Every part
    left out says why."""
    rails, overrides = rails or {}, overrides or {}
    out = []
    for part in record["parts"]:
        tag = part["tag"]
        if tag == "convenience":
            take, reason = False, "left out: " + part["reason"]
        elif "needed_when" in part:
            a, b = part["needed_when"]["rails_differ"]
            on_a, on_b = rails.get(a), rails.get(b)
            if on_a is None or on_b is None:
                take = True
                reason = (f"kept: the rails of {a} and {b} are not known "
                          f"yet ({part['reason']})")
            elif on_a == on_b:
                take = False
                reason = (f"left out: {a} and {b} are both on {on_a} "
                          f"({part['reason']})")
            else:
                take = True
                reason = (f"kept: {a} is on {on_a}, {b} on {on_b} "
                          f"({part['reason']})")
        else:
            take, reason = True, f"{tag}: {part['role']}"
        if part["id"] in overrides and bool(overrides[part["id"]]) != take:
            take = bool(overrides[part["id"]])
            reason = (f"{'kept' if take else 'left out'} by choice "
                      f"(default: {reason})")
        out.append({"id": part["id"], "tag": tag, "take": take,
                    "reason": reason})
    return out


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

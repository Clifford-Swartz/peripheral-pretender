# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""A product board starts from the chip (docs/design/product-board.md).

A chip's support-circuit record (tools/pp_web/chips/support/<device>.json)
lists what its data sheet's schematic checklist asks for around it: the
nets, the parts on them, each with its value and the place in the document
the value comes from. design() turns a record into what the workspace
already runs: the bare chip (a "chip-<device>-<package>" board, simulated
directly) and bench parts wired to its package pins. A part the bench has
no type for yet (a ferrite bead, a connector) is reported, not guessed at.

A Click's record ("click": its catalog id; tools/pp_web/clicks/<id>/
circuit.json) is its functional circuit: every part is tagged "function"
(what the Click is for), "support" (what the function needs to work) or
"convenience" (what only the Click board needs). carry_over() says which a
product board takes, each with its reason.

convert() is "Make a board from this": a prototype (a dev board with Clicks
on its sockets) becomes the chip, its support circuit and each Click's
functional circuit, every net carried over pad for pad.
"""
from __future__ import annotations

import functools
import json

from .. import store
from . import pcb
from .bench import PACKAGED, PARTS, RAILS, header_holes
from .project import MIKROBUS, socket_ends

SUPPORT = "tools/pp_web/chips/support"
CLICKS = "tools/pp_web/clicks"
SCHEMA = 1
# The documents a record may name, by what they are
KINDS = ("datasheet", "schematic", "cad")
# Reference prefixes of the bench's own part types (a packaged part's is
# in parts.json; a record's part may give its own)
PREFIX = {"resistor": "R", "capacitor": "C", "inductor": "L", "led": "D",
          "diode": "D", "ferrite_bead": "FB", "button": "SW", "switch": "SW"}
# The footprint a bench part type gets on a board unless its record names
# one, and the pad each terminal is on. Defaults to change, not facts: a
# passive's size follows its rating, and no record says 0805. A packaged
# part's footprint is in parts.json, its pads numbered as its pins are.
FOOTPRINTS = {
    "resistor": "Resistor_SMD:R_0805_2012Metric",
    "capacitor": "Capacitor_SMD:C_0805_2012Metric",
    "ferrite_bead": "Inductor_SMD:L_0805_2012Metric",
    "inductor": "Inductor_SMD:L_1210_3225Metric",
    "led": "LED_SMD:LED_0805_2012Metric",
    "diode": "Diode_SMD:Nexperia_CFP3_SOD-123W",
    "button": "Button_Switch_THT:SW_PUSH_6mm"}
# A diode's and an LED's pad 1 is the cathode in KiCad's footprints
PADS = {"led": {"a": "2", "k": "1"}, "diode": {"a": "2", "k": "1"}}
PACKAGE_FOOTPRINT = {"TQFP48": "Package_QFP:TQFP-48_7x7mm_P0.5mm"}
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


@functools.lru_cache(maxsize=None)
def _click_records(_generation: int) -> dict[str, dict]:
    found: dict[str, dict] = {}
    for root in store.roots():
        for path in sorted((root / CLICKS).glob("*/circuit.json")):
            record = json.loads(path.read_text(encoding="utf-8"))
            if record.get("schema") == SCHEMA and "click" in record:
                found.setdefault(record["click"], record)
    return found


def click_records() -> dict[str, dict]:
    """Click id -> its functional-circuit record, here and in the packs"""
    return _click_records(store.generation())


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
        open_ = part.get("not_connected", [])
        if part.get("type") == "mikrobus":
            spec = {"terminals": MIKROBUS, "props": {}}
        if spec:
            # Every terminal is on a net or said to be left open
            if set(part.get("pins", {})) | set(open_) != \
                    set(spec["terminals"]) or \
                    set(part.get("pins", {})) & set(open_):
                problems.append(f"{pid}: pins do not match a {part['type']}")
            for key in part.get("value", {}):
                if key not in spec["props"]:
                    problems.append(f"{pid}: a {part['type']} has no {key}")
        each = part.get("each")
        if each and not any(each in n.get("pads", []) for n in nets.values()):
            problems.append(f"{pid}: 'each' pad {each} is on no net")
        problems += _left_out_problems(part, nets)
        if "gap" in part and not part["gap"]:
            problems.append(f"{pid}: a gap says what is not known")
    for name, net in nets.items():
        if "source" not in net:
            problems.append(f"net {name}: no source")
        if net.get("rail") and net["rail"] not in RAILS:
            problems.append(f"net {name}: unknown rail {net['rail']}")
        limits = net.get("limits_v")
        if limits is not None and not (
                isinstance(limits, list) and len(limits) == 2 and
                limits[0] < limits[1]):
            problems.append(f"net {name}: limits_v is [low, high]")
        select = net.get("select")
        if select is not None:
            ids = {part.get("id") for part in record.get("parts", [])}
            if not (isinstance(select, dict) and
                    len(select.get("from", [])) >= 2 and
                    all(n in nets for n in select["from"]) and
                    select.get("fitted") in select["from"] and
                    select.get("by") in ids):
                problems.append(f"net {name}: select is from: nets, fitted: "
                                "one of them, by: the part that selects")
    for name, doc in documents.items():
        if click and doc.get("kind") not in KINDS:
            problems.append(f"document {name}: kind is one of "
                            f"{', '.join(KINDS)}")
    if click:
        headers = [part for part in record.get("parts", [])
                   if part.get("type") == "mikrobus"]
        if len(headers) != 1 or headers[0].get("tag") != "convenience":
            problems.append("one convenience part of type mikrobus says "
                            "which net each socket pin is on")
        if record.get("model") and record["model"] not in store.clicks():
            problems.append(f"model {record['model']} is not in the catalog")
    return problems


def _left_out_problems(part: dict, nets: dict) -> list[str]:
    """ "when_left_out": what becomes of the nets of a part a product board
    does not take. {"join": [[net, net], ...]}: the part was in series,
    and without it its two sides are one net (a level translator, a 0 ohm
    link). {"select": net}: the part chose that net's supply (a jumper),
    and the design chooses instead."""
    pid, left = part.get("id"), part.get("when_left_out")
    if left is None:
        return []
    if part.get("tag") != "convenience" and "needed_when" not in part:
        return [f"{pid}: when_left_out on a part that is always taken"]
    if not isinstance(left, dict) or set(left) - {"join", "select"} or \
            not left:
        return [f"{pid}: when_left_out is join: pairs of nets, or select: "
                "a net"]
    problems = []
    for pair in left.get("join", []):
        if not (isinstance(pair, list) and len(pair) == 2 and
                all(n in nets for n in pair)):
            problems.append(f"{pid}: when_left_out joins two known nets")
    if "select" in left and "select" not in nets.get(left["select"], {}):
        problems.append(f"{pid}: when_left_out selects a net with a select")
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


def bench_type(part: dict) -> str | None:
    """The bench part type of a record's @part: its "type" when the bench
    has it, else the packaged part of that class with that name ("type":
    "connector", "part": "Cortex Debug Connector (10-pin)"). None: the
    bench cannot hold it yet."""
    if part.get("type") in PARTS:
        return part["type"]
    return next((t for t, lib in PACKAGED.items()
                 if lib["class"] == part.get("type") and
                 lib["name"] == part.get("part")), None)


def prefix_of(part: dict, btype: str) -> str:
    return part.get("prefix") or PREFIX.get(btype) or \
        PACKAGED.get(btype, {}).get("prefix") or "X"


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
            btype = bench_type(part)
            if btype is None:
                pending.append({
                    "ref": rid, **note, "type": part["type"],
                    "pins": part["pins"],
                    **{k: part[k] for k in ("spec", "part") if k in part},
                    "why": f"the bench has no {part['type'].replace('_', ' ')}"
                           " part yet: it is in the record and the bill of "
                           "materials, not in the graph"})
                continue
            i = len(parts)
            parts.append({"id": rid, "type": btype,
                          "x": 20 + (i % 6) * 22, "y": 60 + (i // 6) * 22,
                          **part.get("value", {})})
            notes[rid] = {**note, **{k: part[k] for k in ("spec", "part")
                                     if k in part}}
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


def _volts(rail: str, vdd_mv: int) -> float:
    return vdd_mv / 1000 if RAILS[rail] is None else RAILS[rail]


def click_rails(record: dict, rails: dict[str, str] | None = None,
                choices: dict[str, str] | None = None,
                vdd_mv: int = 3300) -> tuple[dict[str, str], list[str],
                                              list[str]]:
    """The product rail each supply net of a Click's @record is on:
    ({net: rail}, what was decided and why, what is wrong).

    The net on the socket's +3.3V pin is on the MCU's rail ("3V3": it
    follows the chip's VDD) and the ground pins on GND. The net on +5V is
    on "5V" when the product is given one (@rails {"5v": "5V"}); a product
    board has one rail unless it says otherwise, so by default that net
    goes on the MCU's rail when its limits (from the data sheets) allow
    the voltage, and stays on a 5 V rail the product must provide when
    they do not. A net a jumper selected ("select") follows @choices, else
    the jumper's fitted position. Every net with limits is checked against
    the voltage it gets."""
    rails, choices = rails or {}, choices or {}
    nets = record["nets"]
    header = next(part for part in record["parts"]
                  if part["type"] == "mikrobus")
    out, said, wrong = {}, [], []
    for role, net in header["pins"].items():
        if role in ("gnd", "gnd2"):
            out[net] = "GND"
        elif role == "3v3":
            out[net] = rails.get("3v3", "3V3")
        elif role == "5v":
            low, high = nets[net].get("limits_v", [5.0, 5.0])
            volts = vdd_mv / 1000
            if rails.get("5v"):
                out[net] = rails["5v"]
                said.append(f"{net} is on {out[net]}: the product was "
                            "given that rail")
            elif low <= volts <= high:
                out[net] = "3V3"
                said.append(
                    f"{net} (the socket's +5V) is on the MCU's "
                    f"{volts:g} V rail: a product board has one rail "
                    f"unless it says otherwise, and what is on this net "
                    f"works from {low:g} V to {high:g} V")
            else:
                out[net] = "5V"
                said.append(
                    f"{net} needs {low:g} V to {high:g} V: the product "
                    f"must provide a 5 V rail beside the MCU's "
                    f"{volts:g} V")
    for name, net in nets.items():
        select = net.get("select")
        if select:
            chosen = choices.get(name, select["fitted"])
            if chosen not in select["from"]:
                wrong.append(f"{name} is one of {', '.join(select['from'])}")
                chosen = select["fitted"]
            if chosen in out:
                out[name] = out[chosen]
                said.append(f"{name} is {chosen} ({out[name]}): "
                            + ("chosen" if name in choices else
                               "where the Click's jumper is fitted"))
    for name, rail in out.items():
        limits = nets[name].get("limits_v")
        if limits and not limits[0] <= _volts(rail, vdd_mv) <= limits[1]:
            wrong.append(
                f"{name} is on {rail} at {_volts(rail, vdd_mv):g} V, "
                f"outside its {limits[0]:g} V to {limits[1]:g} V "
                f"({nets[name]['source']})")
    return out, said, wrong


def missing(board: dict, clicks: dict[str, str]) -> list[str]:
    """What "Make a board from this" still lacks for @board with @clicks
    ({slot: Click id}) on its sockets: nothing when it can be done."""
    lacks = []
    device = board.get("device")
    if board.get("kind") == "chip":
        lacks.append("this already is a board that starts from the chip")
    elif device not in records():
        lacks.append("no support-circuit record for the "
                     f"{(device or 'chip').upper()} yet")
    names = store.clicks()
    for slot, cid in clicks.items():
        if cid and cid not in click_records():
            lacks.append("no functional-circuit record for the "
                         f"{names.get(cid, {}).get('name', cid)} yet")
    return lacks


def convert(board: dict, clicks: dict[str, str], adapters: dict | None = None,
            *, key: str = "b1", package: str | None = None,
            rails: dict[str, str] | None = None,
            choices: dict[str, dict[str, str]] | None = None,
            overrides: dict[str, dict[str, bool]] | None = None,
            vdd_mv: int = 3300, bench: dict | None = None) -> dict:
    """ "Make a board from this": the product design of the prototype
    @board (a dev board's board.json) with @clicks ({slot: Click id}) on
    its sockets, as the workspace takes it (the shape design() gives).

    The dev board becomes its MCU in @package (default: the first its
    record lists) with its support circuit. Each Click becomes its
    functional circuit: the parts carry_over() takes, on nets that reach
    the package pin of the pad each socket pin sat on (socket pin, header
    pin, pad, package pin: board.json and adapters.json say each step).
    @rails is the product's supply for a socket supply pin ({"5v": "5V"}:
    the product has a 5 V rail), @choices {slot: {net: net}} what a
    jumper's net is, @overrides {slot: {part id: take}} the user's choice
    per part, @vdd_mv the MCU rail. @bench: the prototype's own bench
    (parts wired to header holes), carried over by pad too.

    design["circuits"] says, per Click, the part terminal each socket
    signal is on: the twin attaches the Click's model to the pads those
    terminals are wired to. Nothing is guessed: what is not known is in
    design["gaps"], what was decided in design["decisions"], and it
    raises ValueError while a record is missing."""
    lacks = missing(board, clicks)
    if lacks:
        raise ValueError("; ".join(lacks))
    device = board["device"]
    record = records()[device]
    package = package or next(iter(record["packages"]))
    made = design(device, package, key)
    chip = json.loads((store.board(made["board"]) / "board.json")
                      .read_text(encoding="utf-8"))
    by_pad = {q["pad"]: q["number"] for q in chip["package"]["pins"]}
    holes = header_holes(board)
    names = store.clicks()

    def product_end(end: str | None) -> str | None:
        """A prototype end (a header hole, a pad, a supply) on the
        product: the package pin of its pad, or the supply"""
        if end and end.startswith("hole:"):
            end = holes.get("hole:" + end[5:].rpartition("/")[2], {}).get("net")
        if not end or end.startswith("rail:"):
            return end
        pad = end.split(":", 1)[1].rpartition("/")[2]
        if pad not in by_pad:
            raise ValueError(f"{pad} is not a pin of the {package} package")
        return f"hole:U.{by_pad[pad]}"

    data, info = made["bench"], made["design"]
    parts, wires, notes = data["parts"], data["wires"], info["parts"]
    pending, net_names = info["pending"], info["net_names"]
    counts: dict[str, int] = {}
    for ref in [q["id"] for q in parts] + [q["ref"] for q in pending]:
        letters = ref.rstrip("0123456789")
        counts[letters] = max(counts.get(letters, 0), int(ref[len(letters):]))
    counts["U"] = max(counts.get("U", 0), 1)    # U1 is the MCU itself
    circuits, carried, net_rows = {}, [], []
    decisions = [
        f"The MCU rail is {vdd_mv / 1000:g} V, one rail for the board.",
        f"The package is {package}"
        + ("" if board.get("package") else
           ": the first the chip's record lists (the kit's page does not "
           "say which is fitted; the packages of this chip share one "
           "numbered pinout)") + "."]
    gaps, problems, documents = [], [], dict(info["documents"])
    top = 60 + (len(parts) // 6 + 1) * 22 + 20
    for header in board["headers"]:
        slot = header.get("slot")
        cid = clicks.get(slot) if slot else None
        if not cid:
            continue
        rec = click_records()[cid]
        name = names.get(cid, {}).get("name", cid)
        nets = rec["nets"]
        socket = next(q for q in rec["parts"] if q["type"] == "mikrobus")
        proto = socket_ends(board, header, adapters, set(holes))
        rail_of, said, wrong = click_rails(
            rec, rails, (choices or {}).get(slot), vdd_mv)
        decisions += [f"{name}: {line}." for line in said]
        problems += [f"{name}: {line}" for line in wrong]
        rows = carry_over(rec, rail_of, (overrides or {}).get(slot))
        take = {row["id"]: row["take"] for row in rows}
        # One net where a part left out was in series, or selected
        up = {n: n for n in nets}

        def find(n: str) -> str:
            while up[n] != n:
                up[n] = up[up[n]]
                n = up[n]
            return n

        for part in rec["parts"]:
            if not take[part["id"]]:
                for a, b in part.get("when_left_out", {}).get("join", []):
                    up[find(a)] = find(b)
        for n, net in nets.items():
            if "select" in net and n in rail_of:
                chosen = (choices or {}).get(slot, {}).get(
                    n, net["select"]["fitted"])
                up[find(n)] = find(chosen)
        # Where each net is on the product: a supply, or the package pin
        # of the pad its socket pin sat on
        anchors: dict[str, str] = {}
        for n, rail in rail_of.items():
            anchors[find(n)] = "rail:" + rail
        for role, n in socket["pins"].items():
            if n in rail_of:
                continue
            end = product_end(proto.get(role))
            hole = proto.get(role) if (proto.get(role) or "").startswith(
                "hole:") else None
            pad = holes[hole]["net"][4:] if hole else \
                (proto.get(role) or ":").split(":", 1)[1] or None
            net_rows.append({"circuit": slot, "role": role, "net": n,
                             "header": hole[5:] if hole else None,
                             "pad": pad if end else None,
                             "pin": end.split(".")[-1] if end else None})
            if end is None:
                gaps.append(f"{name}: its {role.upper()} pin reaches no pad "
                            "on the prototype, so net " + n + " reaches none "
                            "here")
            elif anchors.setdefault(find(n), end) != end:
                problems.append(f"{name}: {role.upper()} and another pin "
                                "end on one net but sat on different pads")
        # The parts taken, each on its nets
        terminals: dict[str, str] = {}          # net -> a taken part's end
        refs, placed, big = {}, 0, 0
        for part in rec["parts"]:
            row = next(r for r in rows if r["id"] == part["id"])
            entry = {"circuit": slot, "click": cid, **row,
                     "was": part.get("ref", part["id"]), "ref": None}
            carried.append(entry)
            if not row["take"]:
                continue
            btype = bench_type(part)
            rid = prefix_of(part, btype or "")
            counts[rid] = counts.get(rid, 0) + 1
            rid = f"{rid}{counts[rid]}"
            entry["ref"] = refs[part["id"]] = rid
            note = {"record": part["id"], "circuit": slot,
                    "was": part.get("ref", part["id"]),
                    "role": part["role"], "source": part["source"],
                    **{k: part[k] for k in (
                        "cross_check", "part", "mpn", "manufacturer",
                        "rating", "gap", "note", "difference", "footprint", "spec")
                       if k in part}}
            if "gap" in part:
                gaps.append(f"{name} {part.get('ref', part['id'])} ({rid}): "
                            + part["gap"])
            if btype is None:
                pending.append({
                    "ref": rid, **note, "type": part["type"],
                    "pins": part["pins"],
                    "why": f"the bench has no {part['type']} part yet: it "
                           "is in the record and the bill of materials, "
                           "not in the graph"})
                continue
            if btype in PACKAGED:
                at = [140 + big * 60, top + 30]
                big += 1
            else:
                at = [20 + (placed % 8) * 20, top + 70 + (placed // 8) * 16]
                placed += 1
            parts.append({"id": rid, "type": btype, "x": at[0], "y": at[1],
                          **part.get("value", {})})
            notes[rid] = note
            for terminal, n in part["pins"].items():
                end, root = f"{rid}.{terminal}", find(n)
                terminals.setdefault(root, end)
                if root not in anchors:
                    anchors[root] = end         # a net of parts alone
                    net_names[end] = f"{slot}.{n}".upper()
                else:
                    wires.append([end, anchors[root]])
        top += 70 + (placed // 8 + 1) * 16 + 30
        circuits[slot] = {
            "click": cid, "name": name, "model": rec.get("model"),
            "record": f"{CLICKS}/{cid}/circuit.json",
            "title": rec["title"], "rails": rail_of,
            # The part terminal each socket signal is on: the Click's
            # model goes on the pads these are wired to
            "terminals": {role: terminals[find(n)]
                          for role, n in socket["pins"].items()
                          if n not in rail_of and find(n) in terminals},
            "power": sorted({terminals[find(n)] for n in rail_of
                             if find(n) in terminals}),
            # The socket signals the Click drives: their pads read what
            # its model says
            "drives": [role for role, n in socket["pins"].items()
                       if nets[n].get("driven_by") == "click"],
            "parts": refs,
            "findings": rec.get("findings", [])}
        for doc, what in rec["documents"].items():
            documents.setdefault(doc, what)
    # The prototype's own bench: its parts, each wire end by its pad
    for part in (bench or {}).get("parts", []):
        if part.get("type") == "click":
            gaps.append(f"{part['id']}: a Click wired on the bench is not "
                        "carried over; put it on a socket first")
        elif part.get("type") in PARTS:
            parts.append(dict(part))
    kept = {q["id"] for q in parts}
    for a, b in (bench or {}).get("wires", []):
        if all(e.split(":")[0] in ("hole", "pin", "rail") or
               e.partition(".")[0] in kept for e in (a, b)):
            wires.append([product_end(e) if ":" in e else e for e in (a, b)])
    # What the dev board itself had: offered, not placed (no values here)
    own = [{"id": led["id"], "pad": led["pin"], "kept": False,
            "what": "LED, lit when the pad is "
                    + ("low" if led.get("active_low") else "high")}
           for led in board.get("leds", [])]
    own += [{"id": b["id"], "pad": b["pin"], "kept": False,
             "what": "push button to ground"}
            for b in board.get("buttons", []) if b.get("pin")]
    if board.get("vcom"):
        own.append({"id": "VCOM", "pad": None, "kept": False,
                    "what": "the debugger's virtual COM port: "
                            + str(board["vcom"])})
    info.update({
        "from": {"board": board["id"], "name": board["name"],
                 "clicks": {s: c for s, c in clicks.items() if c}},
        "title": f"{info['title']}, with "
                 + " and ".join(c["name"] for c in circuits.values())
        if circuits else info["title"],
        "documents": documents, "circuits": circuits, "carried": carried,
        "nets": net_rows, "decisions": decisions, "gaps": gaps,
        "problems": problems, "board_parts": own,
        "rails": {"vdd_mv": vdd_mv, **(rails or {})}})
    made["chip_setup"] = {"vcc_mv": vdd_mv}
    return made


def _value_text(part: dict, note: dict) -> str:
    """A part's value as a bill of materials writes it"""
    lib = PACKAGED.get(part["type"])
    if lib:
        return lib.get("value") or lib["name"]
    if "farads" in part:
        f = part["farads"]
        for unit, scale in (("uF", 1e-6), ("nF", 1e-9), ("pF", 1e-12)):
            if f >= scale * 0.999:
                return f"{round(f / scale, 3):g}{unit}"
    if part["type"] == "ferrite_bead":
        spec = note.get("spec")
        return f"bead {spec['ohms_at_100_mhz']}R@100MHz" if spec else \
            "ferrite bead (value not known)"
    if "henries" in part:
        return f"{round(part['henries'] * 1e6, 3):g}uH"
    if "ohms" in part:
        r = part["ohms"]
        return f"{r / 1e6:g}M" if r >= 1e6 else f"{r / 1000:g}k" \
            if r >= 1000 else f"{r:g}R"
    if part["type"] == "led":
        return f"LED {part.get('color', '')}".strip()
    return note.get("part") or part["type"]


def description(made: dict) -> dict:
    """A made design (design() or convert()) as the EDA core's board
    description without the board itself (no outline, no placement):
    {"parts": [{"ref", "value", "kind", "footprint", "source", "pins",
    ...}], "nets": {name: [end, ...]}, "missing": [{"ref", "why"}]}.

    Every part has its record's source, a manufacturer part number where
    the record names one, and the footprint of its package (parts.json),
    of its record, or the default of its type (FOOTPRINTS). A part with no
    footprint is in "missing" with the reason, and in no net: a board
    without it is not the whole design, and says so. Net names: the
    supplies, the design's own names, else the pad a net is on."""
    info, data = made["design"], made["bench"]
    key = info["twin"]
    chip = json.loads((store.board(made["board"]) / "board.json")
                      .read_text(encoding="utf-8"))
    # Nets: the bench's wires as one graph (a package pin's hole is its
    # pin's own end)
    up: dict[str, str] = {}

    def find(x: str) -> str:
        up.setdefault(x, x)
        while up[x] != x:
            up[x] = up[up[x]]
            x = up[x]
        return x

    def bare(end: str) -> str:
        return end.replace(f":{key}/", ":")

    for a, b in data["wires"]:
        up[find(bare(a))] = find(bare(b))
    hints = {bare(e): n for e, n in info["net_names"].items()}
    pad_of = {f"hole:U.{q['number']}": q["pad"]
              for q in chip["package"]["pins"]}
    groups: dict[str, list[str]] = {}
    for end in list(up):
        groups.setdefault(find(end), []).append(end)
    name_of, used = {}, set()
    for root, ends in sorted(groups.items()):
        ends.sort()
        rail = next((e[5:] for e in ends if e.startswith("rail:")), None)
        name = {"3V3": "VDD", "GND": "GND", "5V": "+5V"}.get(rail) or \
            next((hints[e] for e in ends if e in hints), None) or \
            next((pad_of[e] for e in ends if e in pad_of), None)
        n = 1
        while not name or name in used:
            name, n = f"N${n}", n + 1
        used.add(name)
        name_of[root] = name

    def net(end: str) -> str | None:
        return name_of[find(end)] if end in up else None

    parts, missing = [], []
    package = info["package"]
    orderable = (info.get("orderable") or {}).get("orderable") or [""]

    def pin_type(pad: str) -> str:
        if pad == "VDDCORE":
            return "power_out"      # the regulator's pin: never fed
        if pad.startswith(("VDD", "GND")):
            return "power_in"
        return "input" if pad == "RESET_N" else "bidirectional"

    parts.append({
        "ref": "U1", "value": info["device"].upper(), "kind": "mcu",
        "footprint": PACKAGE_FOOTPRINT.get(package),
        "source": (info.get("orderable") or {}).get("source", ""),
        "manufacturer": "Microchip Technology", "mpn": orderable[0],
        "description": f"MCU, {package}",
        "pins": [{"number": q["number"], "name": q["pad"],
                  "type": pin_type(q["pad"]),
                  **({"net": net(f"hole:U.{q['number']}")}
                     if net(f"hole:U.{q['number']}") else {})}
                 for q in chip["package"]["pins"]]})
    for part in data["parts"]:
        note = info["parts"].get(part["id"], {})
        lib = PACKAGED.get(part["type"], {})
        footprint = note.get("footprint") or lib.get("footprint") or \
            FOOTPRINTS.get(part["type"])
        if not footprint:
            missing.append({"ref": part["id"],
                            "what": note.get("part") or lib.get("name")
                            or part["type"],
                            "why": lib.get("footprint_gap") or
                            "no footprint for this part type yet"})
            continue
        pads = PADS.get(part["type"], {"a": "1", "b": "2"})
        pins = []
        for terminal in PARTS[part["type"]]["terminals"]:
            number = terminal if lib else pads[terminal]
            end = f"{part['id']}.{terminal}"
            pin = {"number": number, "type": "passive"}
            if lib:
                pin["name"] = dict(lib["pins"])[terminal]
            if net(end):
                pin["net"] = net(end)
            elif lib:
                pin["no_connect"] = True
            pins.append(pin)
        entry = {"ref": part["id"], "value": _value_text(part, note),
                 "kind": lib.get("class") or part["type"],
                 "footprint": footprint, "source": note.get("source", ""),
                 "description": note.get("role", ""), "pins": pins}
        for field in ("manufacturer", "mpn"):
            if note.get(field) or lib.get(field):
                entry[field] = note.get(field) or lib[field]
        parts.append(entry)
    placed = {q["ref"] for q in parts}
    nets = {name_of[root]: [e for e in ends if e.partition(".")[0] in placed
                            or e.startswith("hole:U.")]
            for root, ends in groups.items()}
    return {"parts": parts, "nets": nets, "missing": missing}


def place(project) -> None:
    """Give every component of a fresh product design the footprint the
    library has for it, set out in rows on a board, the chip in the
    middle. A start to drag from: decoupling is not yet placed at its
    pin."""
    data = project.data
    if data["views"]["pcb"]["assignments"]:
        return
    circuit = data["views"]["circuit"]["placements"]
    parts = [c for c in data["components"] if c["kind"] == "part"]
    # Circuit: two-terminal parts in rows; a packaged part is a block as
    # tall as its pins, so those go in a column of their own
    blocks = [c for c in parts if c["model"].split(":")[0] in PACKAGED]
    small_parts = [c for c in parts if c not in blocks]
    for i, c in enumerate(small_parts):
        circuit[c["id"]] = [900 + (i % 6) * 230, 80 + (i // 6) * 170]
    down = 80
    for c in blocks:
        circuit[c["id"]] = [900 + 6 * 230 + 120, down]
        down += 140 + (len(c["pins"]) + 1) // 2 * 24
    footprints = sum(1 for c in data["components"]
                     if c["kind"] != "mcu" and pcb.options(c))
    pcb.edit(project, {"action": "outline", "width": 50,
                       "height": max(40, 35 + (footprints + 8) // 9 * 5)})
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

# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Shared project graph and independent view state.

Circuit and Simulation share the bench connectivity/runtime adapter. Reconcile its
normalized endpoints into one graph; Circuit and PCB never keep private copies
of connectivity. Positions are view-specific. UUIDs survive saves and moves;
deleting a component removes its identity, so a reused runtime key is new.

Everything Simulation draws is a component here: each board ("twin:<key>"),
each Click on a board's socket ("slot:<key>/<slot>", its sixteen mikroBUS
pins netted to the header pins or pads they sit on) and each bench part
("part:<id>"). "connections" are what Circuit draws: the bench's wires
("wire") and a socket's contacts ("plug", not editable: the Click comes off
in Simulation). tests/web/test_views_agree.py holds the views to this.
"""
from __future__ import annotations

from copy import deepcopy
import math
import re
from uuid import UUID, uuid4, uuid5

from .. import store
from .bench import PARTS, RAILS

VIEWS = ("circuit", "pcb", "simulation")
# A mikroBUS socket's pins, in the socket's order (1-8 down the left row,
# 16-9 down the right), and what the socket's silk calls them
MIKROBUS = PARTS["click"]["terminals"]
MIKROBUS_LABELS = {"an": "AN", "rst": "RST", "cs": "CS", "sck": "SCK",
                   "miso": "MISO", "mosi": "MOSI", "3v3": "+3.3V",
                   "gnd": "GND", "pwm": "PWM", "int": "INT", "rx": "RX",
                   "tx": "TX", "scl": "SCL", "sda": "SDA", "5v": "+5V",
                   "gnd2": "GND"}


def pad_group(pad):
    """The group Circuit draws a chip's pin in: its port, or the supply
    and system pins together"""
    port = re.match(r"P([A-Z])\d", pad or "")
    return f"Port {port[1]}" if port else "Power and system"


def socket_ends(board, header, adapters, holes):
    """Where each mikroBUS pin of @header's socket goes on @board: {role:
    end or None}, an end a header hole ("hole:EXT1.18", one of @holes), a
    pad ("pin:PA4") or a supply ("rail:3V3"), without a board key.

    A socket on an adapter follows the adapter's pin map (adapters.json
    "pins": the pin of the board's header each mikroBUS pin is on); a
    socket on the board says where its pins go ("socket_pins"); with
    neither, only the four pads the machine is told ("mikrobus")."""
    adapter = (adapters or {}).get(header.get("adapter") or "", {})
    ends = dict.fromkeys(MIKROBUS)
    if adapter.get("pins") and any(
            h["id"] == header["id"] for h in board.get("pin_headers", [])):
        for role, number in adapter["pins"].items():
            end = f"hole:{header['id']}.{number}"
            if role in ends and number and end in holes:
                ends[role] = end
        return ends
    wiring = header.get("socket_pins") or header.get("mikrobus") or {}
    for role, where in wiring.items():
        if role in ends and where:
            ends[role] = f"rail:{where}" if where in RAILS else f"pin:{where}"
    return ends


def _uuid(value):
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        return str(uuid4())


def _position(value):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError("position must contain x and y")
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or
           not math.isfinite(v) or abs(v) > 100_000 for v in value):
        raise ValueError("position must use finite coordinates within 100000")
    return list(value)


class Project:
    def __init__(self, saved=None):
        saved = saved if isinstance(saved, dict) else {}
        if saved.get("schema_version", 1) != 1:
            raise ValueError("unsupported project schema version")
        self.data = {"schema_version": 1, "id": _uuid(saved.get("id")),
                     "name": str(saved.get("name") or "Electronics workspace")[:120],
                     "components": [], "nets": [], "views": {
                         # hide_unused: the symbols drawn with only
                         # the pins in use (the default is every pin)
                         "circuit": {"placements": {}, "hide_unused": []},
                         "pcb": {"placements": {}, "assignments": {}, "rotations": {}, "outline": [],
                                 "layers": ["F.Cu", "B.Cu", "F.SilkS"],
                                 "routes": []},
                         "simulation": {"placements": {}}},
                     "ui": {"view": "simulation", "selected": None}}
        self.data["components"] = deepcopy(saved.get("components") or [])
        self.data["nets"] = deepcopy(saved.get("nets") or [])
        self.data["connections"] = deepcopy(saved.get("connections") or [])
        for view in VIEWS:
            placements = (saved.get("views", {}).get(view, {})
                          .get("placements", {}))
            for key, pos in placements.items():
                try:
                    self.data["views"][view]["placements"][key] = _position(pos)
                except ValueError:
                    pass
        hidden = saved.get("views", {}).get("circuit", {}).get("hide_unused")
        if isinstance(hidden, list):
            self.data["views"]["circuit"]["hide_unused"] = sorted(
                {h for h in hidden if isinstance(h, str)})
        saved_pcb = saved.get("views", {}).get("pcb", {})
        self.data['views']['pcb']['simulate_routed'] = saved_pcb.get('simulate_routed') is True
        if isinstance(saved_pcb.get("native"), dict):
            self.data["views"]["pcb"]["native"] = deepcopy(saved_pcb["native"])
        for key in ("outline", "layers", "routes"):
            if isinstance(saved_pcb.get(key), list):
                self.data["views"]["pcb"][key] = deepcopy(saved_pcb[key])
        for key in ("assignments", "rotations"):
            if isinstance(saved_pcb.get(key), dict):
                self.data["views"]["pcb"][key] = deepcopy(saved_pcb[key])
        ui = saved.get("ui", {})
        if ui.get("view") in VIEWS:
            self.data["ui"]["view"] = ui["view"]
        self.data["ui"]["selected"] = ui.get("selected")
        # A product design (product.design()): where its parts and net
        # names come from. None for a prototype.
        self.data["design"] = deepcopy(saved["design"]) \
            if isinstance(saved.get("design"), dict) else None
        self.data["power_ports"] = [
            {"id": str(uuid5(UUID(self.data["id"]), "rail:"+name)),
             "name": name, "endpoint": "rail:"+name}
            for name in RAILS]

    def reconcile(self, twins, bench, selected_twin=None, catalog=None,
                  adapters=None):
        """The graph of what is on the workspace now: @twins and the
        Clicks on their sockets (@catalog: the Click catalog, @adapters:
        adapters.json), and @bench's parts and wires."""
        catalog = store.clicks() if catalog is None else catalog
        design = self.data.get("design")
        if design and not any(t.key == design.get("twin") and
                              t.board["id"] == design.get("board")
                              for t in twins):
            design = self.data["design"] = None     # its chip has gone
        noted = (design or {}).get("parts", {})
        hints = (design or {}).get("net_names", {})
        old = {c["source"]: c for c in self.data["components"]}
        components, aliases, placed, plugs = [], {}, {}, []

        def component(source, model, kind, ref, name, properties, package=None):
            previous = old.get(source, {})
            cid = previous.get("id") if previous.get("model") == model else None
            item = {"id": _uuid(cid), "source": source, "model": model,
                    "kind": kind, "ref": ref, "name": name,
                    "properties": properties, "package": package,
                    "footprint": None, "pins": []}
            components.append(item)
            return item

        def pin(c, number, name, ends, group=None, legacy_end=None):
            ends = [e for e in ends if isinstance(e, str) and e]
            pid = str(uuid5(UUID(c["id"]), str(number)))
            previous = old.get(c["source"], {})
            if previous.get("id") == c["id"]:
                # A catalog can gain physical header contacts after a design
                # was wired through bare MCU pads. Carry one old pad identity
                # onto its first contact, then retain it by contact number on
                # later reconciles and reloads. Other aliases remain distinct.
                prior = previous.get("pins", [])
                candidates = [p for p in prior if p.get("number") == str(number)]
                if legacy_end and legacy_end.startswith("pin:") and "/" in legacy_end:
                    pad = legacy_end.rsplit("/", 1)[1]
                    candidates += [p for p in prior if p.get("number") == pad and
                                   p.get("endpoints") == [legacy_end]]
                claimed = {p["id"] for p in c["pins"]}
                for candidate in candidates:
                    try:
                        identity = str(UUID(str(candidate["id"])))
                    except (ValueError, KeyError, TypeError):
                        continue
                    if identity not in claimed:
                        pid = identity
                        break
            p = {"id": pid, "number": str(number), "name": name,
                 "endpoints": ends, "connectable": bool(ends)}
            if group:
                p["group"] = group      # Circuit draws a group together
            if ends and ends[0].startswith("hole:"):
                p["connectable"] = bool(bench.holes.get(ends[0], {}).get("net"))
            c["pins"].append(p)
            for end in ends:
                aliases.setdefault(end, set()).add(pid)
            return p

        def click(t, host, header, plugged):
            """The Click in @header's socket of @t: a component of its
            own, each mikroBUS pin on the hole, pad or supply it sits on."""
            slot, key = header["slot"], t.key
            info = catalog.get(plugged["id"], {})
            c = component(f"slot:{key}/{slot}", "click:" + plugged["id"],
                          "assembly", f"{key}.{slot}",
                          info.get("name") or plugged["id"],
                          {"click": plugged["id"], "chip": info.get("chip"),
                           "bus": info.get("bus"), "socket": header["id"]})
            c["host"] = {"component": host["id"], "slot": slot,
                         "header": header["id"],
                         "adapter": header.get("adapter")}
            holes = t.holes()
            ends = socket_ends(t.board, header, adapters,
                               {"hole:" + h.split("/", 1)[1] for h in holes})
            for role in MIKROBUS:
                end = ends[role]
                if end and not end.startswith("rail:"):
                    kind, bare = end.split(":", 1)
                    end = f"{kind}:{key}/{bare}"
                if end and end.startswith("hole:") and \
                        not holes[end].get("net"):
                    end = None
                p = pin(c, role, MIKROBUS_LABELS[role],
                        [f"slot:{key}/{slot}.{role}", end])
                p["connectable"] = bool(end)
                if end:
                    # A wire drawn from this pin is a wire on what it is
                    # plugged into (the bench knows no other end for it)
                    p["via"] = end
                    plugs.append((c, p, end))
            at = (header.get("socket") or header).get("at_mm",
                                                      header["at_mm"])
            placed[c["id"]] = t.to_bench(at)

        for t in twins:
            board = t.board
            package = board.get("package")
            c = component("twin:"+t.key, board["id"],
                          "mcu" if board.get("kind") == "chip" else "assembly",
                          t.key, board["name"],
                          {"device": board.get("device"),
                           "firmware": str(t.kept_elf or t.elf or ""),
                           "chip_setup": dict(t.chip_setup)},
                          {k: v for k, v in package.items() if k != "pins"}
                          if package else None)
            c["modules"] = deepcopy(t.clicks)
            c["simulation"] = {"id": str(uuid5(UUID(c["id"]), "firmware-target")),
                               "runtime_key": t.key,
                               "machine": board.get("machine") or board["id"],
                               "firmware": str(t.kept_elf or t.elf or "")}
            if package:
                for p in package["pins"]:
                    h = f"hole:{t.key}/U.{p['number']}"
                    net = t.holes()[h]["net"]
                    pin(c, p["number"], p["pad"], [h, net],
                        pad_group(p["pad"]) if p["gpio"] else
                        "Power and system")
            else:
                # The assembly exposes connectors; internal parts remain
                # encapsulated in its existing simulation model. Its pins
                # are grouped by header; pads on no header by port, or
                # together when the board has headers.
                exposed = set()
                for end, h in sorted(t.holes().items()):
                    number = end.split("/", 1)[1]
                    pin(c, number, h.get("label") or number, [end, h["net"]],
                        number.rsplit(".", 1)[0], legacy_end=h["net"])
                    exposed.add(h["net"])
                for pad in t.pads:
                    end = f"pin:{t.key}/{pad}"
                    if end not in exposed:
                        pin(c, pad, pad, [end], "Not on a header"
                            if exposed else pad_group(pad))
            placed[c["id"]] = list(t.at)
            for header in board["headers"]:
                plugged = t.clicks.get(header.get("slot"))
                if plugged:
                    click(t, c, header, plugged)
        for p in bench.data["parts"]:
            c = component("part:"+p["id"], p["type"]+":"+str(p.get("click", "")),
                          "assembly" if p["type"] == "click" else "part",
                          p["id"], PARTS[p["type"]]["name"],
                          {k: v for k, v in p.items()
                           if k not in ("x", "y", "rot", "plug", "id", "type", "pressed")})
            # Derived from the same definitions the electrical solver uses.
            # Packaged ICs and Clicks have no generic load model in that solve.
            if not PARTS[p["type"]].get("packaged") and p["type"] != "click":
                c["solver_terminals"] = list(PARTS[p["type"]]["terminals"])
            if p["id"] in noted:
                # Its role, where its value is from, and the rest its
                # record says (the Click it was part of, a gap)
                c["design"] = {k: v for k, v in noted[p["id"]].items()
                               if k != "record"}
            names = PARTS[p["type"]].get("pin_names", {})
            for terminal in PARTS[p["type"]]["terminals"]:
                pin(c, terminal, names.get(terminal, terminal),
                    [f"{p['id']}.{terminal}"])
            placed[c["id"]] = [p.get("x", 0), p.get("y", 0)]

        # Use a separate union-find, so looking at a project never mutates
        # the solver's nodes. Wire junctions have no coordinates here.
        parent = {}

        def find(x):
            parent.setdefault(x, x)
            if parent[x] != x:
                parent[x] = find(parent[x])
            return parent[x]

        def join(a, b):
            parent[find(a)] = find(b)

        for end in aliases:
            find(end)
        for c in components:
            for p in c["pins"]:
                for end in p["endpoints"][1:]:
                    join(p["endpoints"][0], end)
        for a, b in bench.data["wires"]:
            join(a, b)
        groups = {}
        for end in list(parent):
            groups.setdefault(find(end), []).append(end)
        old_nets = self.data["nets"]
        candidates = []
        wired = {end for wire in bench.data["wires"] for end in wire}
        for ends in groups.values():
            members = sorted({p for e in ends for p in aliases.get(e, ())})
            rails = sorted(e[5:] for e in ends if e.startswith("rail:"))
            if (not members and not (rails and wired.intersection(ends))) or \
                    (len(members) < 2 and not wired.intersection(ends)
                               and not rails):
                continue
            keys = set(members) | {"rail:"+r for r in rails}
            scores = sorted(((len(keys & (set(n["pins"]) |
                                  {"rail:"+r for r in n["rails"]})), n["id"])
                             for n in old_nets), reverse=True)
            # A new net is called what its design calls it, else after the
            # one pad it is on ("PA19"; "b2/PA19" with several boards)
            pads = sorted({e[4:] for e in ends if e.startswith("pin:")})
            hint = next((hints[e] for e in sorted(ends) if e in hints),
                        None)
            if hint is None and len(pads) == 1:
                hint = pads[0] if len(twins) > 1 else pads[0].split("/")[-1]
            candidates.append((members, rails, scores, hint))
        # Largest surviving group gets an old identity after a split;
        # after a merge, retain the most-overlapping original net.
        candidates.sort(key=lambda row: row[2][0][0] if row[2] else 0,
                        reverse=True)
        nets, claimed = [], set()
        names = {n["name"] for n in old_nets}
        for members, rails, scores, hint in candidates:
            nid = next((nid for score, nid in scores if score and nid not in claimed),
                       str(uuid4()))
            claimed.add(nid)
            previous = next((n for n in old_nets if n["id"] == nid), {})
            name = " / ".join(rails) if rails else previous.get("name")
            if not name and hint and hint not in names:
                name = hint                 # the design's name for it
            if not name:
                number = 1
                while f"N${number}" in names:
                    number += 1
                name = f"N${number}"
            names.add(name)
            nets.append({"id": nid, "name": name,
                         "pins": members, "rails": rails})
        nets.sort(key=lambda n: n["id"])
        self.data["components"], self.data["nets"] = components, nets
        ports = {p["endpoint"]: p["id"] for p in self.data["power_ports"]}
        primary = {p["endpoints"][0]: p["id"] for c in components
                   for p in c["pins"] if p["endpoints"]}

        def reference(end, preferred=None):
            if preferred is not None and (preferred == ports.get(end) or
                                          preferred in aliases.get(end, ())):
                return preferred
            return ports.get(end) or primary.get(end) or \
                next(iter(sorted(aliases.get(end, ()))), None)

        previous_wires = {c.get("id"):c for c in self.data.get("connections", [])
                          if isinstance(c, dict) and c.get("kind") == "wire"}
        connections = []
        for a, b in bench.data["wires"]:
            wid = str(uuid5(UUID(self.data["id"]), "wire:"+json_wire(a, b)))
            previous = previous_wires.get(wid, {})
            connections.append({"id": wid, "a": reference(a, previous.get("a")),
                                "b": reference(b, previous.get("b")), "kind": "wire"})
        self.data["connections"] = connections
        for c, p, end in plugs:
            own = {q["id"] for q in c["pins"]}
            other = ports.get(end) or primary.get(end) or next(
                (pid for pid in sorted(aliases.get(end, ()))
                 if pid not in own), None)
            if other is None or other in own:
                p["connectable"] = False
                p.pop("via", None)
                continue
            self.data["connections"].append(
                {"id": str(uuid5(UUID(c["id"]), "plug:" + p["number"])),
                 "a": p["id"], "b": other, "kind": "plug"})
        ids = {c["id"] for c in components}
        for view in VIEWS:
            positions = self.data["views"][view]["placements"]
            self.data["views"][view]["placements"] = {
                cid: pos for cid, pos in positions.items() if cid in ids}
        for key in ("assignments", "rotations"):
            self.data["views"]["pcb"][key] = {k:v for k,v in self.data["views"]["pcb"][key].items() if k in ids}
        for c in components:
            c["footprint"] = self.data["views"]["pcb"]["assignments"].get(c["id"])
        circuit = self.data["views"]["circuit"]["placements"]
        # A Click on a socket has no place of its own until it is moved:
        # Circuit draws it docked to its board. A block (a board, a chip)
        # draws every pin, so it is tall: blocks go side by side with room
        # for a docked Click on each side, parts in rows to their right.
        blocks = [c for c in components if c["kind"] != "part" and
                  "host" not in c]
        for i, c in enumerate(blocks):
            circuit.setdefault(c["id"], [400 + i*1000, 80])
        x0 = len(blocks)*1000 + 110 if blocks else 80
        for i, c in enumerate(c for c in components if c["kind"] == "part"):
            circuit.setdefault(c["id"], [x0 + (i % 3)*230, 80 + (i // 3)*170])
        self.data["views"]["circuit"]["hide_unused"] = [
            cid for cid in self.data["views"]["circuit"]["hide_unused"]
            if cid in ids]
        self.data["views"]["simulation"]["placements"] = placed
        if self.data["ui"]["selected"] not in ids | {n["id"] for n in nets}:
            chosen = next((c for c in components
                           if c["source"] == "twin:"+str(selected_twin)), None)
            self.data["ui"]["selected"] = (chosen or
                                               (components[0] if components else {})).get("id")
        return self.data

    def endpoint(self, reference):
        """Resolve a logical pin/rail UUID; accept no client-supplied raw ends."""
        if not isinstance(reference, str):
            raise ValueError("choose a valid pin or power port")
        for port in self.data["power_ports"]:
            if port["id"] == reference:
                return port["endpoint"]
        for c in self.data["components"]:
            for pin in c["pins"]:
                if pin["id"] == reference:
                    if not pin["connectable"]:
                        raise ValueError("this terminal is not connected by the board model")
                    return pin.get("via") or pin["endpoints"][0]
        raise ValueError("pin is no longer in this project")

    def connection_id(self, a, b):
        return str(uuid5(UUID(self.data["id"]), "wire:"+json_wire(a, b)))

    def is_plug(self, cid):
        """Whether connection @cid is a socket's contact, not a wire"""
        return any(w["id"] == cid and w["kind"] == "plug"
                   for w in self.data.get("connections", []))

    def select_source(self, source):
        """Select the component Simulation calls @source ("twin:b1",
        "slot:b1/ext1", "part:r1"); its id."""
        c = next((c for c in self.data["components"]
                  if c["source"] == source), None)
        if c is None:
            raise ValueError(f"nothing on the workspace is {source}")
        self.data["ui"]["selected"] = c["id"]
        return c["id"]

    def update_view(self, req):
        view = req.get("view", self.data["ui"]["view"])
        if view not in VIEWS:
            raise ValueError("unknown project view")
        selected = req.get("selected", self.data["ui"]["selected"])
        components = {c["id"] for c in self.data["components"]}
        if selected is not None and (not isinstance(selected, str) or
                selected not in components | {n["id"] for n in
                                              self.data["nets"]}):
            raise ValueError("unknown component")
        position = _position(req["at"]) if "at" in req else None
        if position is not None and (view != "circuit" or
                                     selected not in components):
            raise ValueError("only Circuit positions can be edited here")
        hide = req.get("hide_unused")
        if hide is not None and (
                not isinstance(hide, dict) or
                hide.get("component") not in components or
                not isinstance(hide.get("hidden"), bool)):
            raise ValueError("hide_unused needs a component and hidden: "
                             "true or false")
        # Commit only after every field has passed validation.
        self.data["ui"] = {"view": view, "selected": selected}
        if position is not None:
            self.data["views"][view]["placements"][selected] = position
        if hide is not None:
            # Circuit draws every pin unless a symbol is asked not to
            hidden = set(self.data["views"]["circuit"]["hide_unused"])
            (hidden.add if hide["hidden"] else hidden.discard)(
                hide["component"])
            self.data["views"]["circuit"]["hide_unused"] = sorted(hidden)


def json_wire(a, b):
    # Length prefixes avoid collisions even when a part ID contains separators.
    return "".join(f"{len(e)}:{e}" for e in sorted((a, b)))

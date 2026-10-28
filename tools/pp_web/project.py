# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Shared project graph and independent view state.

Circuit and Simulation share the bench connectivity/runtime adapter. Reconcile its
normalized endpoints into one graph; Circuit and PCB never keep private copies
of connectivity. Positions are view-specific. UUIDs survive saves and moves;
deleting a component removes its identity, so a reused runtime key is new.
"""
from __future__ import annotations

from copy import deepcopy
import math
from uuid import UUID, uuid4, uuid5

from .bench import PARTS, RAILS

VIEWS = ("circuit", "pcb", "simulation")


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
                         "circuit": {"placements": {}},
                         "pcb": {"placements": {}, "assignments": {}, "rotations": {}, "outline": [],
                                 "layers": ["F.Cu", "B.Cu", "F.SilkS"],
                                 "routes": []},
                         "simulation": {"placements": {}}},
                     "ui": {"view": "simulation", "selected": None}}
        self.data["components"] = deepcopy(saved.get("components") or [])
        self.data["nets"] = deepcopy(saved.get("nets") or [])
        for view in VIEWS:
            placements = (saved.get("views", {}).get(view, {})
                          .get("placements", {}))
            for key, pos in placements.items():
                try:
                    self.data["views"][view]["placements"][key] = _position(pos)
                except ValueError:
                    pass
        saved_pcb = saved.get("views", {}).get("pcb", {})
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
        self.data["power_ports"] = [
            {"id": str(uuid5(UUID(self.data["id"]), "rail:"+name)),
             "name": name, "endpoint": "rail:"+name}
            for name in RAILS]

    def reconcile(self, twins, bench, selected_twin=None):
        old = {c["source"]: c for c in self.data["components"]}
        components, aliases, placed = [], {}, {}

        def component(source, model, kind, ref, name, properties, package=None):
            previous = old.get(source, {})
            cid = previous.get("id") if previous.get("model") == model else None
            item = {"id": _uuid(cid), "source": source, "model": model,
                    "kind": kind, "ref": ref, "name": name,
                    "properties": properties, "package": package,
                    "footprint": None, "pins": []}
            components.append(item)
            return item

        def pin(c, number, name, ends):
            ends = [e for e in ends if isinstance(e, str) and e]
            pid = str(uuid5(UUID(c["id"]), str(number)))
            p = {"id": pid, "number": str(number), "name": name,
                 "endpoints": ends, "connectable": bool(ends)}
            if ends and ends[0].startswith("hole:"):
                p["connectable"] = bool(bench.holes.get(ends[0], {}).get("net"))
            c["pins"].append(p)
            for end in ends:
                aliases.setdefault(end, set()).add(pid)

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
                               "runtime_key": t.key, "machine": board["machine"],
                               "firmware": str(t.kept_elf or t.elf or "")}
            if package:
                for p in package["pins"]:
                    h = f"hole:{t.key}/U.{p['number']}"
                    net = t.holes()[h]["net"]
                    pin(c, p["number"], p["pad"], [h, net])
            else:
                # The assembly exposes connectors; internal parts remain
                # encapsulated in its existing simulation model.
                exposed = set()
                for end, h in sorted(t.holes().items()):
                    number = end.split("/", 1)[1]
                    pin(c, number, h.get("label") or number, [end, h["net"]])
                    exposed.add(h["net"])
                for pad in t.pads:
                    end = f"pin:{t.key}/{pad}"
                    if end not in exposed:
                        pin(c, pad, pad, [end])
            placed[c["id"]] = list(t.at)
        for p in bench.data["parts"]:
            c = component("part:"+p["id"], p["type"]+":"+str(p.get("click", "")),
                          "assembly" if p["type"] == "click" else "part",
                          p["id"], PARTS[p["type"]]["name"],
                          {k: v for k, v in p.items()
                           if k not in ("x", "y", "rot", "plug", "id", "type", "pressed")})
            for terminal in PARTS[p["type"]]["terminals"]:
                pin(c, terminal, terminal, [f"{p['id']}.{terminal}"])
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
            candidates.append((members, rails, scores))
        # Largest surviving group gets an old identity after a split;
        # after a merge, retain the most-overlapping original net.
        candidates.sort(key=lambda row: row[2][0][0] if row[2] else 0,
                        reverse=True)
        nets, claimed = [], set()
        names = {n["name"] for n in old_nets}
        for members, rails, scores in candidates:
            nid = next((nid for score, nid in scores if score and nid not in claimed),
                       str(uuid4()))
            claimed.add(nid)
            previous = next((n for n in old_nets if n["id"] == nid), {})
            name = " / ".join(rails) if rails else previous.get("name")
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

        def reference(end):
            return ports.get(end) or primary.get(end) or \
                next(iter(sorted(aliases.get(end, ()))), None)

        self.data["connections"] = [
            {"id": str(uuid5(UUID(self.data["id"]), "wire:"+json_wire(a, b))),
             "a": reference(a), "b": reference(b)}
            for a, b in bench.data["wires"]]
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
        for i, c in enumerate(components):
            circuit.setdefault(c["id"], [80 + (i % 2)*300, 80 + (i // 2)*250])
        self.data["views"]["simulation"]["placements"] = placed
        if self.data["ui"]["selected"] not in ids:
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
                    return pin["endpoints"][0]
        raise ValueError("pin is no longer in this project")

    def connection_id(self, a, b):
        return str(uuid5(UUID(self.data["id"]), "wire:"+json_wire(a, b)))

    def update_view(self, req):
        view = req.get("view", self.data["ui"]["view"])
        if view not in VIEWS:
            raise ValueError("unknown project view")
        selected = req.get("selected", self.data["ui"]["selected"])
        if selected is not None and (not isinstance(selected, str) or
                selected not in {c["id"] for c in self.data["components"]}):
            raise ValueError("unknown component")
        position = _position(req["at"]) if "at" in req else None
        if position is not None and (view != "circuit" or selected is None):
            raise ValueError("only Circuit positions can be edited here")
        # Commit only after every field has passed validation.
        self.data["ui"] = {"view": view, "selected": selected}
        if position is not None:
            self.data["views"][view]["placements"][selected] = position


def json_wire(a, b):
    # Length prefixes avoid collisions even when a part ID contains separators.
    return "".join(f"{len(e)}:{e}" for e in sorted((a, b)))

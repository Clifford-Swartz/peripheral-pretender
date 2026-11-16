# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""py -m tools.pp_accept build|run|suite; see tools/pp_accept/__init__.py."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

import yaml

from .build import build_all
from . import fleet, sweep
from .fleet import check, extra_leds
from .renode import Unsupported
from .scenario import board_leds, parse_steps, play, to_json


def cmd_build(a) -> int:
    results = build_all(Path(a.clone), a.kit, Path(a.out), a.force, a.only)
    for b in results:
        print(f"{'ok  ' if b.ok else 'FAIL'} {b.app}" + ("" if b.ok else f"  ({b.log})"))
    return 0 if all(b.ok for b in results) else 1


def cmd_run(a) -> int:
    res = asyncio.run(play(Path(a.elf), a.machine, parse_steps(a.steps),
                           engine=a.engine))
    if a.json:
        print(to_json(res))
    else:
        for led, trace in res.leds.items():
            print(f"{led}: {res.toggles(led)} toggles {trace[:20]}")
        print("uart:", res.uart[-1500:].encode("ascii", "backslashreplace")
              .decode())
        print("backlog:", res.backlog.get("total", 0), res.backlog.get("instances", {}))
        print("pads:", res.pads)
    return 0


def cmd_suite(a) -> int:
    suite = yaml.safe_load(Path(a.suite).read_text(encoding="utf-8"))
    elves, rows, out = Path(a.elves), [], {}
    names = a.only or list(suite["examples"])
    for name in names:
        ex = suite["examples"][name]
        elf = elves / f"{name}.elf"
        if not elf.is_file():
            rows.append((name, "not built", ex.get("verdict", "")))
            continue
        machine = ex.get("machine", suite["machine"])
        try:
            res = asyncio.run(play(elf, machine,
                                   parse_steps(ex.get("steps", "wait 2")),
                                   board_leds(machine) + extra_leds(suite),
                                   qemu_args=tuple(ex.get("qemu_args", ())),
                                   icount=ex.get("icount"),
                                   engine=a.engine))
        except Unsupported as exc:
            rows.append((name, f"skip: {exc}", ex.get("verdict", "")))
            print(f"{name}: skip: {exc}", flush=True)
            continue
        if "expect" in ex:
            fails = check(ex["expect"], res)
            result = "PASS" if not fails else "FAIL: " + "; ".join(fails)
        else:
            result = (f"ran (no expectations; backlog "
                      f"{res.backlog.get('total', 0)})")
        rows.append((name, result, ex.get("verdict", "")))
        out[name] = {"result": result, "leds": res.leds,
                     "uart": res.uart[-1500:], "backlog": res.backlog,
                     "pads": res.pads}
        print(f"{name}: {result}", flush=True)
    if a.json:
        Path(a.json).write_text(json.dumps(out, indent=1), encoding="utf-8")
    passed = sum(r[1] == "PASS" for r in rows)
    failed = [r for r in rows if r[1].startswith("FAIL")]
    print(f"\n{passed} expectations met, {len(failed)} failed, "
          f"{len(rows) - passed - len(failed)} unchecked or not built")
    unchecked = any(r[1] != "PASS" for r in rows)
    return 1 if failed or (getattr(a, "strict", False) and unchecked) else 0


def cmd_one(a) -> int:
    print(json.dumps(fleet.one(Path(a.suite), a.name, Path(a.elves),
                               a.engine)))
    return 0


def cmd_fleet(a) -> int:
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    # Each engine its own record: Renode's run is not QEMU's last one
    last = out / ("fleet.json" if a.engine == "qemu"
                  else f"fleet-{a.engine}.json")
    old = json.loads(last.read_text(encoding="utf-8")) if last.is_file() else {}
    files = fleet.suite_files(a.suites)
    t0 = time.monotonic()
    # Renode is heavy: one at a time unless asked
    jobs = a.jobs or (8 if a.engine == "qemu" else 1)
    results = fleet.run(files, Path(a.elves or fleet.elves_home()), jobs,
                        a.retry, a.only, engine=a.engine)
    if not a.only:
        last.write_text(json.dumps(results, indent=1), encoding="utf-8")
    print(fleet.summary(results))
    print(f"\n{time.monotonic() - t0:.0f} s")
    moved = fleet.changes(old, results)
    if moved:
        print(f"\n{len(moved)} changed since the last run:")
        print("\n".join("  " + m for m in moved))
    if a.versus:
        base = json.loads(Path(a.versus).read_text(encoding="utf-8"))
        print(f"\nagainst {a.versus}:")
        print(fleet.versus(base, results, ("there", a.engine)))
    bad = sum(fleet.tally(r)[s] for r in results.values() for s in fleet.BAD)
    return 1 if bad else 0


def cmd_draft(a) -> int:
    rows = fleet.draft(a.stem, a.kit, a.machine, Path(a.like),
                       Path(a.elves or fleet.elves_home()), a.repo, a.commit, a.jobs)
    print(fleet.summary({a.stem: rows}))
    return 0


def cmd_sweep(a) -> int:
    kinds = tuple(a.kinds.split(","))
    if a.engine == "renode":
        from . import renode_kits
        # Each access is a monitor round trip: a tenth of QEMU's writes
        writes = a.writes if a.writes is not None else 2000
        found = renode_kits.run(a.boards, a.seed, writes, kinds,
                                log=lambda m: print(m, flush=True))
    else:
        writes = a.writes if a.writes is not None else 20000
        found = sweep.run(a.boards, a.seed, writes, a.jobs, kinds, a.reduce)
    if a.json:
        Path(a.json).parent.mkdir(parents=True, exist_ok=True)
        Path(a.json).write_text(sweep.to_json(found), encoding="utf-8")
    groups = sweep.grouped(found)
    for (kind, ip, reg), e in sorted(groups.items()):
        print(f"{kind:6} {ip:14} {reg:20} {len(e['boards']):3} boards  "
              f"{e['detail'][:110]}")
    print(f"\n{len(found)} findings, {len(groups)} distinct")
    if a.engine == "renode" and a.versus:
        from . import renode_kits
        loaded = renode_kits.loaded(
            found, a.boards or sorted(renode_kits.renode_boards()))
        base = sweep.run(loaded, a.seed, 0, a.jobs,
                         tuple(k for k in kinds if k != "fuzz"))
        print(f"\nagainst QEMU on the {len(loaded)} boards Renode loaded:")
        print(renode_kits.versus(found, base))
    return 1 if any(f.kind in ("crash", "hang") for f in found) else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="pp_accept")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="build a kit's example projects (XC32 or XC8)")
    b.add_argument("clone", help="Harmony examples clone (has apps/), or a folder of example repositories")
    b.add_argument("--kit", required=True, help="project name, e.g. pic32cm_jh01_curiosity_pro")
    b.add_argument("--out", required=True, help="folder for <app>.elf and logs")
    b.add_argument("--force", action="store_true", help="rebuild cached ELFs")
    b.add_argument("--only", nargs="*", help="app names")
    r = sub.add_parser("run", help="play one scenario")
    r.add_argument("elf")
    r.add_argument("--machine", required=True)
    r.add_argument("--steps", default="wait 2")
    r.add_argument("--json", action="store_true")
    r.add_argument("--engine", choices=fleet.ENGINES, default="qemu")
    s = sub.add_parser("suite", help="play a kit's acceptance file")
    s.add_argument("suite", help="acceptance/<kit>.yaml")
    s.add_argument("--elves", required=True, help="folder with <app>.elf")
    s.add_argument("--only", nargs="*")
    s.add_argument("--strict", action="store_true", help="fail on missing firmware or unchecked examples")
    s.add_argument("--json", help="write results here")
    s.add_argument("--engine", choices=fleet.ENGINES, default="qemu")
    f = sub.add_parser("fleet", help="every suite, against its verdicts")
    f.add_argument("--elves", help="folder of <suite>/<app>.elf (default $PP_ELVES, ~/.pp/elves)")
    f.add_argument("--suites", nargs="*", help="acceptance file stems")
    f.add_argument("--only", nargs="*", help="examples whose names contain these")
    f.add_argument("--jobs", type=int, default=None,
                   help="plays at once (default 8; 1 on Renode)")
    f.add_argument("--retry", type=int, default=1, help="plays of a failure, alone")
    f.add_argument("--out", default="build/fleet",
                   help="folder for fleet.json (fleet-renode.json on Renode)")
    f.add_argument("--engine", choices=fleet.ENGINES, default="qemu",
                   help="the emulator that plays them (renode: the board's "
                        "Renode platform, tools/pp_accept/renode.py)")
    f.add_argument("--versus", metavar="FLEET_JSON",
                   help="then each row against another run's (QEMU's "
                        "fleet.json): what differs")
    w = sub.add_parser("sweep", help="every register of every kit, no firmware")
    w.add_argument("--boards", nargs="*")
    w.add_argument("--seed", type=int, default=1)
    w.add_argument("--writes", type=int, default=None,
                   help="fuzz writes per board (default 20000; 2000 on Renode)")
    w.add_argument("--jobs", type=int, default=8)
    w.add_argument("--kinds", default="reset,mask,fuzz")
    w.add_argument("--reduce", action="store_true",
                   help="shrink each death to the fewest operations that repeat it")
    w.add_argument("--json", help="write the findings here")
    w.add_argument("--engine", choices=fleet.ENGINES, default="qemu",
                   help="renode: each board Renode generates, through its "
                        "monitor (tools/pp_accept/renode_kits.py)")
    w.add_argument("--versus", action="store_true",
                   help="on Renode: then QEMU on the same boards, and every "
                        "register they read differently")
    d = sub.add_parser("draft", help="a new acceptance file from a sibling's")
    d.add_argument("stem", help="acceptance/<stem>.yaml; images in <elves>/<stem>")
    d.add_argument("--kit", required=True)
    d.add_argument("--machine", required=True)
    d.add_argument("--like", required=True, help="the sibling's acceptance file")
    d.add_argument("--elves")
    d.add_argument("--repo", default="")
    d.add_argument("--commit", default="")
    d.add_argument("--jobs", type=int, default=8)
    o = sub.add_parser("one", help=argparse.SUPPRESS)
    o.add_argument("suite")
    o.add_argument("name")
    o.add_argument("--elves", required=True)
    o.add_argument("--engine", choices=fleet.ENGINES, default="qemu")
    a = ap.parse_args(argv)
    return {"build": cmd_build, "run": cmd_run, "suite": cmd_suite,
            "fleet": cmd_fleet, "one": cmd_one, "sweep": cmd_sweep,
            "draft": cmd_draft}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())

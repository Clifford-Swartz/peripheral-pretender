# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Every acceptance suite at once, against what each file says it does.

An acceptance file records a verdict for each example on the day its kit was
onboarded. Models change after that day, so a verdict is a claim to re-check,
not a fact. This plays every example again and sets the result against the
claim:

    pass        verdict pass, every expectation met
    FAIL        verdict pass, an expectation not met: a regression
    CRASH       QEMU stopped by itself, whatever the verdict
    TIMEOUT     the run never finished
    FLAKY       failed, then passed alone: reported, never hidden
    gap, nt     as recorded; ran and did not get worse
    unchecked   verdict pass with nothing to check it by
    missing     no image for it
    skip        the engine cannot play it (--engine renode: a QEMU option,
                a property its model lacks, a board it cannot generate)

--engine renode plays the same steps on the board's Renode platform and
judges them the same way (renode.py says what maps across); an expectation
Renode cannot observe is named in the row's detail, not judged.

Each example runs in its own process, so a hang or a crash costs one row. The
images are built from Microchip's examples and stay out of the repository, in
$PP_ELVES (default ~/.pp/elves) as <suite>/<example>.elf.

The twin runs paced to the host clock here, so a run's counts lean on the host
being free. --jobs well under the core count, and a failure is played again
alone before it is called one.
"""

from __future__ import annotations

import asyncio
import collections
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

from .scenario import Led, board_leds, parse_steps, play

ROOT = Path(__file__).resolve().parents[2]
SUITES = ROOT / "acceptance"
BAD = ("FAIL", "CRASH", "TIMEOUT")
SLACK_S = 45            # past a scenario's own waits: start-up, a busy host
# Renode compiles its C# models at each start: about 25 s before the CPU runs
SLACK = {"qemu": SLACK_S, "renode": 150}
# A wait is in the twin's virtual time on both engines and may take this
# many times its length of the host's (Session.sleep, renode.wait_virtual);
# the deadline around a whole example allows the same, or a loaded host
# cut a row short while each of its waits was still within its own limit
WAIT_LIMIT = 20
ENGINES = ("qemu", "renode")


def elves_home() -> Path:
    return Path(os.environ.get("PP_ELVES") or Path.home() / ".pp" / "elves")


def check(expect: dict, res) -> list[str]:
    """Failed expectations of one run (empty = all met). What the engine
    that ran it cannot observe (res.unobserved) is not judged."""
    skip = set(getattr(res, "unobserved", ()))
    expect = {k: v for k, v in expect.items() if k not in skip}
    fails = []
    for led, (lo, hi) in expect.get("led_toggles", {}).items():
        n = res.toggles(led)
        if not lo <= n <= hi:
            fails.append(f"{led} toggled {n} times, expected {lo}..{hi}")
    for led, on in expect.get("led_on", {}).items():
        if res.led_on(led) != on:
            fails.append(f"{led} ends {res.led_on(led)}, expected {on}")
    for text in expect.get("uart", []):
        if text not in res.uart:
            fails.append(f"UART lacks {text!r}")
    for text, (lo, hi) in expect.get("uart_count", {}).items():
        n = res.uart.count(text)
        if not lo <= n <= hi:
            fails.append(f"UART has {text!r} {n} times, expected {lo}..{hi}")
    for text in expect.get("uart_not", []):
        if text in res.uart:
            fails.append(f"UART has {text!r}")
    for text in expect.get("uart_re", []):
        if not re.search(text, res.uart):
            fails.append(f"UART does not match {text!r}")
    for pad, want in expect.get("pads", {}).items():
        got = res.pads.get(pad, {"edges": 0, "hz": 0, "duty": 0})
        for key, (lo, hi) in want.items():
            if not lo <= got[key] <= hi:
                fails.append(f"{pad} {key} {got[key]}, expected {lo}..{hi}")
    for name, want in expect.get("probe", {}).items():
        got = res.probes.get(name, [])
        for key, (lo, hi) in want.items():
            v = {"min": min(got, default=None), "max": max(got, default=None),
                 "distinct": len(set(got))}[key]
            if v is None or not lo <= v <= hi:
                fails.append(f"{name} {key} {v}, expected {lo}..{hi}")
    total = res.backlog.get("total", 0)
    if "backlog_max" in expect and total > expect["backlog_max"]:
        fails.append(f"backlog {total} > {expect['backlog_max']}")
    if res.stopped is not None:
        engine = getattr(res, "engine", "qemu")
        fails.append(f"{'QEMU' if engine == 'qemu' else engine} stopped: "
                     f"{res.stopped[-200:]}")
    return fails


def judge(ex: dict, res) -> tuple[str, str]:
    """The state of one played example, and why."""
    verdict = ex.get("verdict", "")
    if res.stopped is not None:
        return "CRASH", res.stopped[-200:]
    if "expect" not in ex:
        return (("unchecked", "no expectations") if verdict == "pass"
                else (verdict or "unchecked", ""))
    # On a gap or nt, expectations are a floor, not the example's point: it
    # runs clean, say, with what it is for not observed. Holding one proves
    # nothing more; losing one is a regression all the same.
    fails = check(ex["expect"], res)
    if fails:
        return "FAIL", "; ".join(fails)
    blind = [k for k in ex["expect"] if k in getattr(res, "unobserved", ())]
    note = (f"not observed on {getattr(res, 'engine', 'qemu')}: "
            f"{', '.join(blind)}") if blind else ""
    if blind and len(blind) == len(ex["expect"]):
        return ("unchecked" if verdict == "pass" else verdict or "unchecked",
                note)
    return verdict or "pass", note


def extra_leds(suite: dict) -> list[Led]:
    """Pads an example's "LED" is on besides the kit's own (WBZ: Harmony's
    LED is the RGB LED's green, PB3, not the user LED)."""
    return [Led(k, v["pin"], v.get("active_low", False))
            for k, v in (suite.get("extra_leds") or {}).items()]


def waits(ex: dict) -> float:
    return sum(float(a) for k, a in parse_steps(ex.get("steps", "wait 2"))
               if k == "wait")


def deadline(ex: dict, engine: str) -> float:
    """Host seconds an example may take, all its waits and start-up."""
    return waits(ex) * WAIT_LIMIT + SLACK[engine]


async def play_example(suite: dict, name: str, elf: Path,
                       engine: str = "qemu"):
    ex = suite["examples"][name]
    machine = ex.get("machine", suite["machine"])
    return await play(elf, machine, parse_steps(ex.get("steps", "wait 2")),
                      board_leds(machine) + extra_leds(suite),
                      qemu_args=tuple(ex.get("qemu_args", ())),
                      icount=ex.get("icount"), engine=engine)


def one(suite_file: Path, name: str, elves: Path,
        engine: str = "qemu") -> dict:
    """One example, in this process; called through `pp_accept one`."""
    from .renode import Unsupported
    suite = yaml.safe_load(suite_file.read_text(encoding="utf-8"))
    ex = suite["examples"][name]
    t0 = time.monotonic()
    try:
        res = asyncio.run(asyncio.wait_for(
            play_example(suite, name, elves / f"{name}.elf", engine),
            deadline(ex, engine)))
    except Unsupported as exc:
        return {"state": "skip", "detail": str(exc)[:300],
                "seconds": round(time.monotonic() - t0, 1), "engine": engine}
    state, detail = judge(ex, res)
    return {"state": state, "detail": detail,
            "seconds": round(time.monotonic() - t0, 1),
            "uart": res.uart[-1500:], "backlog": res.backlog,
            "leds": {k: len(v) for k, v in res.leds.items()},
            "pads": res.pads, "engine": engine,
            "virtual_s": res.virtual_s}


def _spawn(suite_file: Path, name: str, elves: Path, ex: dict,
           engine: str = "qemu") -> dict:
    args = [sys.executable, "-m", "tools.pp_accept", "one", str(suite_file),
            name, "--elves", str(elves), "--engine", engine]
    limit = deadline(ex, engine) + SLACK[engine]
    try:
        p = subprocess.run(args, cwd=ROOT, capture_output=True, text=True,
                           timeout=limit, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        return {"state": "TIMEOUT", "detail": f"over {limit:.0f} s"}
    if p.returncode:
        tail = p.stderr.strip().splitlines()[-1:] or ["no output"]
        state = "TIMEOUT" if "TimeoutError" in p.stderr else "CRASH"
        return {"state": state, "detail": tail[0][-200:]}
    return json.loads(p.stdout.strip().splitlines()[-1])


def suite_files(names: list[str] | None = None) -> list[Path]:
    found = sorted(SUITES.glob("*.yaml"))
    return [p for p in found if not names or p.stem in names]


def run(files: list[Path], elves: Path, jobs: int = 8, retry: int = 1,
        only: list[str] | None = None, log=print,
        engine: str = "qemu") -> dict:
    """Every example of @files: {suite: {example: row}}. On @engine
    "renode", a suite whose board Renode cannot run is skipped whole."""
    work, out = [], {}
    for f in files:
        suite = yaml.safe_load(f.read_text(encoding="utf-8"))
        rows = out.setdefault(f.stem, {})
        cannot = None
        if engine == "renode":
            from .renode import why_not
            cannot = why_not(suite["machine"])
        for name, ex in suite["examples"].items():
            ex = ex or {}
            if only and not any(o in name for o in only):
                continue
            row = {"verdict": ex.get("verdict", ""),
                   "should": ex.get("should", ""), "note": ex.get("note", "")}
            rows[name] = row
            if cannot:
                row.update(state="skip", detail=f"renode: {cannot}")
            elif (elves / f.stem / f"{name}.elf").is_file():
                work.append((f, name, ex, row))
            else:
                row.update(state="missing", detail="no image")

    def play_one(item):
        f, name, ex, row = item
        row.update(_spawn(f, name, elves / f.stem, ex, engine))
        if row["state"] in BAD:
            log(f"  {row['state']:8} {f.stem}/{name}: {row['detail'][:140]}")

    done = 0
    with ThreadPoolExecutor(jobs) as pool:
        for _ in pool.map(play_one, work):
            done += 1
            if done % 50 == 0:
                log(f"{done}/{len(work)}")

    # Alone, so a busy host is not called a broken model
    for f, name, ex, row in work:
        for _ in range(retry):
            if row["state"] not in BAD:
                break
            first = row["state"], row["detail"]
            row.update(_spawn(f, name, elves / f.stem, ex, engine))
            if row["state"] not in BAD:
                row.update(state="FLAKY", detail=f"{first[0]} then "
                           f"{row['state']}: {first[1]}")
                log(f"  FLAKY    {f.stem}/{name}")
    return out


def tally(rows: dict) -> collections.Counter:
    return collections.Counter(r["state"] for r in rows.values())


def missing_models(results: dict) -> collections.Counter:
    """Unimplemented accesses by peripheral, over every example: where the
    next model pays."""
    c = collections.Counter()
    for rows in results.values():
        for r in rows.values():
            for inst, n in (r.get("backlog", {}).get("instances") or {}).items():
                c[inst] += 1 if n else 0
    return c


def changes(old: dict, new: dict) -> list[str]:
    """What moved since the last run."""
    out = []
    for suite, rows in new.items():
        for name, r in rows.items():
            was = old.get(suite, {}).get(name, {}).get("state")
            if was and was != r["state"]:
                out.append(f"{suite}/{name}: {was} -> {r['state']}")
    return out


def summary(results: dict) -> str:
    order = ("pass", "FAIL", "CRASH", "TIMEOUT", "FLAKY", "gap", "nt",
             "unchecked", "missing", "skip")
    lines = [f"{'suite':34}" + "".join(f"{s[:7]:>8}" for s in order)]
    total = collections.Counter()
    for suite, rows in sorted(results.items()):
        c = tally(rows)
        total.update(c)
        lines.append(f"{suite:34}" + "".join(f"{c[s] or '.':>8}" for s in order))
    lines.append(f"{'TOTAL':34}" + "".join(f"{total[s]:>8}" for s in order))
    return "\n".join(lines)


def versus(base: dict, other: dict, names=("qemu", "renode")) -> str:
    """Two fleet runs row by row (QEMU's and Renode's, say): every row of
    @other with its state in each, the rows that differ marked "*"."""
    width = max((len(f"{s}/{n}") for s, rows in other.items() for n in rows),
                default=10)
    lines = [f"  {'example':{width}}  {names[0]:10} {names[1]:10} detail"]
    same = differ = 0
    for suite, rows in sorted(other.items()):
        for name, r in rows.items():
            a = base.get(suite, {}).get(name, {}).get("state", "-")
            b = r.get("state", "-")
            mark = " " if a == b else "*"
            same += a == b
            differ += a != b
            lines.append(f"{mark} {suite + '/' + name:{width}}  {a:10} {b:10} "
                         f"{r.get('detail', '')[:120]}".rstrip())
    lines.append(f"{same} the same, {differ} differ")
    return "\n".join(lines)


def draft(stem: str, kit: str, machine: str, like: Path, elves: Path,
          repo: str = "", commit: str = "", jobs: int = 8) -> dict:
    """acceptance/<stem>.yaml from a sibling's: every image in @elves/<stem>
    gets the sibling's scenario, and keeps its expectations if they hold here.
    Harmony's examples are one source across a family, so most do. What does
    not hold is marked for a person to read; nothing is claimed that did not
    just run."""
    base = yaml.safe_load(like.read_text(encoding="utf-8"))
    examples = {}
    for elf in sorted((elves / stem).glob("*.elf")):
        was = base["examples"].get(elf.stem) or {}
        ex = {"should": was.get("should", "not read"),
              "steps": was.get("steps", "wait 2")}
        ex["verdict"] = was.get("verdict", "nt")
        if "expect" in was:
            ex["expect"] = was["expect"]
        # A sibling's verdict and its reason come along: a floor is no pass
        if was.get("note") or not was:
            ex["note"] = was.get("note", "no sibling to go by; ran only")
        examples[elf.stem] = ex
    suite = {"kit": kit, "machine": machine, "examples_repo": repo,
             "examples_commit": commit, "drafted_from": like.stem,
             "extra_leds": base.get("extra_leds"), "examples": examples}
    if not suite["extra_leds"]:
        del suite["extra_leds"]
    out = SUITES / f"{stem}.yaml"
    out.write_text(yaml.safe_dump(suite, sort_keys=False, width=100),
                   encoding="utf-8")
    rows = run([out], elves, jobs)[stem]
    for name, row in rows.items():
        ex = examples[name]
        if row["state"] in ("FAIL", "CRASH", "TIMEOUT", "FLAKY"):
            ex.pop("expect", None)
            ex["verdict"] = "gap"
            ex["note"] = f"draft, unread: {row['state']} {row['detail'][:160]}"
    out.write_text(
        f"# Acceptance: Microchip's examples for {kit} on the twin, drafted\n"
        f"# from {like.stem} by tools.pp_accept draft. Expectations here held\n"
        f"# when drafted; a verdict gap with \"draft, unread\" has not been read.\n\n"
        + yaml.safe_dump(suite, sort_keys=False, width=100), encoding="utf-8")
    return rows

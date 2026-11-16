# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""How far a board gets on Renode, measured against silicon
(docs/design/packs.md section 5, step R3).

    py -m tools.pp_renode check [--board ev15n46a] [--app tc ...] [--json]

The firmware/hello applications whose output a real board gave are in
golden/<device>-<revision>/: <app>-vcom.bin, what silicon printed, byte for
byte; <app>-silicon.txt, what silicon printed passing an application that
checks itself (values within ranges). Each runs on the board's Renode
platform, configured as the part captured (revision and serial number), at
32 MIPS, near the rate of QEMU's -icount shift=5 that the golden tests use
(31.25: Renode takes whole MIPS; at 31 its virtual time moved in whole
microseconds, too coarse for the ADC's flush timing). The result per
application:

- exact: the console is silicon's, byte for byte;
- passes: it passed its own checks, with the lines silicon printed;
- differs / fails: the first line that is not silicon's, or that failed;
- no exit: no PP:EXIT in the virtual time given.

This is the yardstick for porting peripheral behaviour: an application
that does not pass names what to port next.
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

import yaml

from tools.periph.cli import fields

from tools import store

from .platform import ROOT
from .run import run

GOLDEN = ROOT / "golden"
PROFILES = ROOT / "profiles"
MIPS = 32
SECONDS = 6.0
WORKERS = 4


@dataclass
class Outcome:
    app: str
    kind: str               # "vcom" (byte golden) or "checked"
    result: str             # exact, passes, differs, fails, no exit, not built
    detail: str = ""


def golden_dir(board: dict) -> Path | None:
    """The silicon captures for @board's device, if any."""
    for d in sorted(GOLDEN.glob(f"{board['device'].lower()}-*")):
        if (d / "reset.json").is_file():
            return d
    return None


def part(board: dict, gold: dict) -> tuple[int | None, list[int] | None]:
    """The DSU.DID.REVISION and serial words of the part captured."""
    prof = yaml.safe_load((PROFILES / f"{board['device'].lower()}.yaml")
                          .read_text(encoding="utf-8"))
    rev = prof.get("silicon_revisions", {}).get(gold.get("revision"))
    sn = gold.get("serial_number")
    serial = [int(sn[i:i + 8], 16) for i in range(0, 32, 8)] if sn else None
    return rev, serial


def structure(text: str) -> list[tuple[str, tuple[str, ...]]]:
    """Each line's head and field names: what an application checks, not
    the values (as tests/golden/test_mc00_silicon.py compares them)."""
    out = []
    for line in text.replace("\r", "").split("\n"):
        if not line.strip() or line.startswith(("[pp]", "    ")):
            continue
        head, kv = fields(line)
        out.append((head, tuple(k for k, _ in kv)))
        if line.startswith("PP:EXIT"):
            break
    return out


def _first_difference(got: str, want: str) -> str:
    g, w = got.split("\n"), want.split("\n")
    for i, (a, b) in enumerate(zip(g, w)):
        if a != b:
            return f"line {i + 1}: renode {a!r}, silicon {b!r}"
    return (f"line {min(len(g), len(w)) + 1}: renode "
            f"{'ends' if len(g) < len(w) else 'goes on'}")


def judge(app: str, kind: str, uart: str, exit_code: int | None,
          golden: str) -> Outcome:
    uart = uart.replace("\r\n", "\n")
    golden = golden.replace("\r\n", "\n")
    if kind == "vcom":
        if uart == golden:
            return Outcome(app, kind, "exact")
        res = "no exit" if exit_code is None else "differs"
        return Outcome(app, kind, res, _first_difference(uart, golden))
    if exit_code is None:
        return Outcome(app, kind, "no exit", (uart.strip().split("\n") or [""])[-1])
    failed = next((ln for ln in uart.split("\n") if "FAIL" in ln), "")
    if exit_code != 0 or failed:
        return Outcome(app, kind, "fails", failed or f"PP:EXIT {exit_code}")
    if structure(uart) != structure(golden):
        return Outcome(app, kind, "differs", "lines differ from silicon's "
                       "(the golden may be from another version)")
    return Outcome(app, kind, "passes")


def check(board_id: str = "ev15n46a", apps: list[str] | None = None,
          seconds: float = SECONDS) -> list[Outcome]:
    board = json.loads((store.board(board_id) / "board.json")
                       .read_text(encoding="utf-8"))
    gdir = golden_dir(board)
    if not gdir:
        raise ValueError(f"{board_id}: no silicon captures in {GOLDEN}")
    gold = json.loads((gdir / "reset.json").read_text(encoding="utf-8"))
    rev, serial = part(board, gold)
    build = (ROOT / board["demo_elf"]).parent
    cases = sorted([(p.name[:-len("-vcom.bin")], "vcom", p)
                    for p in gdir.glob("*-vcom.bin")] +
                   [(p.name[:-len("-silicon.txt")], "checked", p)
                    for p in gdir.glob("*-silicon.txt")])
    if apps:
        cases = [c for c in cases if c[0] in apps]

    def one(case) -> Outcome:
        app, kind, path = case
        elf = build / f"{app}.elf"
        if not elf.is_file():
            return Outcome(app, kind, "not built", str(elf.relative_to(ROOT)))
        # A slow host takes longer, not a different path: virtual time
        # bounds the run, and this bound is only a stuck-process guard
        res = run(elf, board_id, seconds, timeout_s=600.0, mips=MIPS,
                  revision=rev, serial=serial)
        if not res.uart and "error CS" in res.log:
            return Outcome(app, kind, "no exit", "a model does not compile: "
                           + res.log[res.log.index("error CS"):][:160])
        if res.firmware_exit is None and "Unhandled exception" in res.log:
            crash = res.log[res.log.index("Unhandled exception"):]
            return Outcome(app, kind, "no exit",
                           "Renode stopped: " + crash.splitlines()[0][:200])
        return judge(app, kind, res.uart, res.firmware_exit,
                     path.read_bytes().decode("ascii", errors="replace"))

    with ThreadPoolExecutor(WORKERS) as pool:
        return list(pool.map(one, cases))


def report(outcomes: list[Outcome]) -> str:
    good = sum(o.result in ("exact", "passes") for o in outcomes)
    width = max((len(o.app) for o in outcomes), default=3)
    lines = [f"{o.app:<{width}}  {o.kind:<7}  {o.result:<9}  {o.detail}".rstrip()
             for o in outcomes]
    lines.append(f"{good} of {len(outcomes)} as silicon")
    return "\n".join(lines)


def as_json(outcomes: list[Outcome]) -> str:
    return json.dumps([asdict(o) for o in outcomes], indent=1)


# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""py -m tools.bench: the bench layer from a shell or CI.

BENCH is a bench file (YAML), or twin:<board> for the twin of a board
(twin:ev66e56a; twin:ev15n46a@renode picks the twin's engine). Results print as text, or as JSON with --json (the
formats of tools/bench/results.py). Exit 0 when the command did what it
was asked (and a session matched), 1 when a session differs or a check
fails, 2 on a usage or instrument error.

  drivers                                  the drivers, and where they come from
  models                                   the instrument model files
  discover [--no-visa] [--no-saleae] [--no-sigrok] [--visa-backend B]
           [--sigrok-driver demo] [--sdk]  what is connected (--sdk: also
                                           Digilent, Joulescope, PPK2, probes)
  describe BENCH                           instruments, wiring, limits
  capture BENCH --net pin:PC0 [--net ...] --duration S [--rate HZ]
           [--firmware ELF] [--out FILE]   edges per net
  decode BENCH uart|spi|i2c --line rx=pin:PC0 [--set baud=115200]
           --duration S [--firmware ELF]
  measure BENCH NET QUANTITY [--duration S] [--firmware ELF]
  supply BENCH NET --volts V --amps A [--on|--off] [--yes]
  all-off BENCH                            every output off
  session BENCH PLAN [--dry-run]           a plan (YAML/JSON) on the twin,
                                           then the bench, and the diff

A change that needs a person's approval asks on the terminal; --yes is
that person saying yes in advance.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

from . import registry
from . import vocabulary as v
from .bench import Bench, BenchError
from .benchfile import BenchFileError
from .capabilities import InstrumentError
from .safety import SafetyError
from .session import Plan, Session


def _approver(args):
    if getattr(args, "yes", False):
        return lambda change: True
    if not sys.stdin.isatty():
        return None

    def ask(change):
        reply = input(f"Approve: {change.text()}? [y/N] ")
        return reply.strip().lower() in ("y", "yes")
    return ask


def open_bench(spec: str, args=None) -> Bench:
    return Bench.named(spec, approver=_approver(args) if args else None)


def _out(args, data, text: str | None = None) -> None:
    if args.json or text is None:
        print(json.dumps(data, indent=1))
    else:
        print(text)


def _run_firmware(b: Bench, firmware: str | None) -> bool:
    if not firmware:
        return False
    b.arm("target", "cli")
    b.program(firmware)
    b.reset(halt=True)
    return True


def cmd_drivers(args):
    _out(args, registry.list_drivers(), "\n".join(
        f"{d['name']:16} {d['from']:12} {','.join(d.get('capabilities', []))}"
        f"  {d.get('description') or d.get('error', '')}"
        for d in registry.list_drivers()))


def cmd_models(args):
    ms = registry.list_models()
    _out(args, ms, "\n".join(f"{m['id']:20} {m['driver']:14} "
                             f"{','.join(m['capabilities'])}  {m['name']}"
                             for m in ms))


def cmd_discover(args):
    found = registry.discover(visa=not args.no_visa, saleae=not args.no_saleae,
                              sigrok=not args.no_sigrok,
                              visa_backend=args.visa_backend,
                              sigrok_drivers=args.sigrok_driver or None,
                              sdk=args.sdk)
    _out(args, found)


def cmd_describe(args):
    with open_bench(args.bench, args) as b:
        _out(args, b.describe())


def cmd_capture(args):
    with open_bench(args.bench, args) as b:
        b.start_logic(args.net, args.duration, sample_rate_hz=args.rate)
        if _run_firmware(b, args.firmware):
            b.run()
        cap = b.fetch_logic()
    data = cap.to_json()
    if args.out:
        Path(args.out).write_text(json.dumps(data), encoding="utf-8")
    _out(args, data, "\n".join(
        f"{net}: initial {t.initial}, {len(t.edges)} edges, "
        f"{t.t_start_s:g}..{t.t_end_s:g} s" for net, t in cap.traces.items()))


def _kv(items):
    out = {}
    for it in items or []:
        k, _, val = it.partition("=")
        try:
            out[k] = yaml.safe_load(val)
        except yaml.YAMLError:
            out[k] = val
    return out


def cmd_decode(args):
    lines = _kv(args.line)
    with open_bench(args.bench, args) as b:
        b.start_logic(list(lines.values()), args.duration)
        if _run_firmware(b, args.firmware):
            b.run()
        cap = b.fetch_logic()
        fr = b.decode(args.protocol, lines, _kv(args.set), capture=cap)
    _out(args, fr.to_json(), f"{len(fr.frames)} frames, {len(fr.errors())} "
         f"flagged: {fr.text()!r}")


def cmd_measure(args):
    with open_bench(args.bench, args) as b:
        cap = None
        if args.firmware:
            b.start_logic([args.net], args.duration)
            _run_firmware(b, args.firmware)
            b.run()
            cap = b.fetch_logic()
        m = b.measure(args.net, args.quantity, capture=cap,
                      duration_s=args.duration)
    unc = f" +/- {m.uncertainty:g}" if m.uncertainty is not None else ""
    _out(args, m.to_json(), f"{m.quantity} {m.net}: {m.value:.6g}{unc} "
         f"{m.unit} ({m.method}, {m.source})")


def cmd_supply(args):
    b = open_bench(args.bench, args).open()
    try:
        b.arm(args.net, "cli")
        on = True if args.on else False if args.off else None
        res = b.set_supply(args.net, args.volts, args.amps, on=on)
        res["readback"] = b.read_supply(args.net)
        _out(args, res)
        if on:
            # The CLI exits now, and exit turns outputs off: say so
            print("note: the bench closes when this command ends, which "
                  "turns every output off", file=sys.stderr)
    finally:
        b.close()


def cmd_all_off(args):
    with open_bench(args.bench, args) as b:
        problems = b.all_off()
    _out(args, {"ok": not problems, "problems": problems},
         "all outputs off" + ("" if not problems else
                              f"; failed: {'; '.join(problems)}"))
    return 1 if problems else 0


def cmd_session(args):
    data = yaml.safe_load(Path(args.plan).read_text(encoding="utf-8"))
    plan = Plan.from_json(data)
    if args.bench.startswith("twin:"):
        s = Session(twin=Bench.named(args.bench))
    else:
        s = Session(Bench.load(args.bench, approver=_approver(args)),
                    dry_run=args.dry_run)
    res = s.run(plan)
    _out(args, res.to_json(), res.report())
    return 0 if res.ok else 1


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="py -m tools.bench",
                                description="Instruments and the twin behind "
                                            "one interface")
    p.add_argument("--json", action="store_true", help="print JSON")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("drivers")
    sub.add_parser("models")
    d = sub.add_parser("discover")
    d.add_argument("--no-visa", action="store_true")
    d.add_argument("--no-saleae", action="store_true")
    d.add_argument("--no-sigrok", action="store_true")
    d.add_argument("--visa-backend", default="")
    d.add_argument("--sigrok-driver", action="append")
    d.add_argument("--sdk", action="store_true",
                   help="also list what the vendor-SDK drivers see")
    sub.add_parser("describe").add_argument("bench")
    c = sub.add_parser("capture")
    c.add_argument("bench")
    c.add_argument("--net", action="append", required=True)
    c.add_argument("--duration", type=float, required=True)
    c.add_argument("--rate", type=float)
    c.add_argument("--firmware")
    c.add_argument("--out")
    dc = sub.add_parser("decode")
    dc.add_argument("bench")
    dc.add_argument("protocol", choices=v.PROTOCOLS)
    dc.add_argument("--line", action="append", required=True,
                    help="role=net, e.g. rx=pin:PC0")
    dc.add_argument("--set", action="append", help="setting=value")
    dc.add_argument("--duration", type=float, required=True)
    dc.add_argument("--firmware")
    m = sub.add_parser("measure")
    m.add_argument("bench")
    m.add_argument("net")
    m.add_argument("quantity", choices=sorted(v.QUANTITIES))
    m.add_argument("--duration", type=float, default=0.01)
    m.add_argument("--firmware")
    s = sub.add_parser("supply")
    s.add_argument("bench")
    s.add_argument("net")
    s.add_argument("--volts", type=float, required=True)
    s.add_argument("--amps", type=float, required=True)
    g = s.add_mutually_exclusive_group()
    g.add_argument("--on", action="store_true")
    g.add_argument("--off", action="store_true")
    s.add_argument("--yes", action="store_true",
                   help="approve the change (you are the person asked)")
    sub.add_parser("all-off").add_argument("bench")
    se = sub.add_parser("session")
    se.add_argument("bench")
    se.add_argument("plan")
    se.add_argument("--dry-run", action="store_true")
    se.add_argument("--yes", action="store_true")
    args = p.parse_args(argv)
    fn = {"drivers": cmd_drivers, "models": cmd_models,
          "discover": cmd_discover, "describe": cmd_describe,
          "capture": cmd_capture, "decode": cmd_decode,
          "measure": cmd_measure, "supply": cmd_supply,
          "all-off": cmd_all_off, "session": cmd_session}[args.cmd]
    try:
        return fn(args) or 0
    except (BenchError, BenchFileError, InstrumentError, SafetyError,
            ValueError, OSError) as e:
        print(f"pp bench: {e}", file=sys.stderr)
        return 2

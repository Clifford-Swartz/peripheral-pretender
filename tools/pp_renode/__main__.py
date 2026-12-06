# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""py -m tools.pp_renode platform|run|check|lockstep: a board on Renode."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from tools.pp_analog.launch import HostError

from .cosim import CosimError
from .platform import generate
from .run import RenodeNotFound, run


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="py -m tools.pp_renode",
                                 description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("platform", help="write the board's Renode platform")
    p.add_argument("board", help="board id (tools/pp_web/boards/<id>)")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--revision", type=int)
    p.add_argument("--carrier", help="carrier board id (e.g. ev58g97a, ac164162)")
    p.add_argument("--wing", action="append", default=[], help="Xplained Pro wing id (e.g. atoled1-xpro)")
    p.add_argument("--click", action="append", default=[], metavar="SLOT=ID")
    p.add_argument('--nvm-timing-profile', choices=['observed-nominal', 'published-max'])
    r = sub.add_parser("run", help="run an ELF on the board's platform")
    r.add_argument("elf", type=Path)
    r.add_argument("--board", default="ev15n46a")
    r.add_argument("--revision", type=int)
    r.add_argument('--nvm-timing-profile', choices=['observed-nominal', 'published-max'])
    r.add_argument("--mips", type=int)
    r.add_argument("--max-block-size", type=int)
    r.add_argument("--seconds", type=float, default=3.0,
                   help="virtual seconds to run (default 3)")
    r.add_argument("--log", action="store_true", help="print Renode's log")
    r.add_argument("--click", action="append", default=[], metavar="SLOT=ID",
                   help="a Click plugged in a socket (ext1=thermo8): those "
                        "with a Renode model")
    r.add_argument("--circuit", metavar="NETLIST",
                   help="simulate this SPICE netlist alongside, in lockstep "
                        "(as tools.pp run --circuit; needs ngspice); the "
                        "run ends at PP:EXIT")
    r.add_argument("--tick-us", type=float, default=1000.0, metavar="US",
                   help="with --circuit: how often input pads read the "
                        "circuit, in virtual microseconds (0: never)")
    r.add_argument("--wave", metavar="FILE",
                   help="with --circuit: every time point of the circuit's "
                        "nodes to FILE")
    c = sub.add_parser("check", help="run the silicon-captured applications "
                       "and compare (tools/pp_renode/check.py)")
    c.add_argument("--board", default="ev15n46a")
    c.add_argument("--app", action="append", help="only this application "
                   "(again for more)")
    c.add_argument("--seconds", type=float, default=None,
                   help="virtual seconds each (default: check.py's)")
    c.add_argument("--json", action="store_true")
    sub.add_parser("lockstep", add_help=False,
                   help="one image on pp-qemu and Renode, compared after "
                        "every instruction (tools/pp_renode/lockstep.py)")
    if argv is None:
        argv = sys.argv[1:]
    if argv[:1] == ["lockstep"]:
        from . import lockstep
        return lockstep.main(argv[1:])
    args = ap.parse_args(argv)
    if args.command == "platform":
        p_clicks = dict(c.split("=", 1) for c in args.click)
        plat = generate(args.board, args.out, revision=args.revision,
                        clicks=p_clicks or None, carrier=args.carrier, wings=args.wing or None,
                        nvm_timing_profile=args.nvm_timing_profile)
        print(f"{plat.repl} ({len(plat.pydev)} register blocks, console "
              f"{plat.console or 'none'})")
        return 0
    if args.command == "check":
        from . import check     # a checkout's: it needs the goldens and yaml
        try:
            outcomes = check.check(args.board, args.app,
                                   args.seconds or check.SECONDS)
        except RenodeNotFound as exc:
            print(f"pp_renode: {exc}", file=sys.stderr)
            return 127
        print(check.as_json(outcomes) if args.json else check.report(outcomes))
        return 0
    try:
        clicks = dict(c.split("=", 1) for c in args.click)
        res = run(args.elf, args.board, args.seconds, clicks=clicks,
                  circuit=args.circuit, tick_us=args.tick_us, wave=args.wave, revision=args.revision,
                  mips=args.mips, max_block_size=args.max_block_size, nvm_timing_profile=args.nvm_timing_profile)
    except RenodeNotFound as exc:
        print(f"pp_renode: {exc}", file=sys.stderr)
        return 127
    except (CosimError, HostError, ValueError) as exc:
        print(f"pp_renode: {exc}", file=sys.stderr)
        return 1
    sys.stdout.write(res.uart)
    if args.log:
        sys.stderr.write(res.log)
    if res.nvm_timing is not None:
        print('[pp_renode] NVM timing scenario: ' + res.nvm_timing['profile']['id'] + '; not hardware timing equivalence', file=sys.stderr)
    print(f"[pp_renode] {res.seconds:g} s on {args.board}: "
          + (f"PP:EXIT {res.firmware_exit}" if res.firmware_exit is not None
             else "no PP:EXIT"), file=sys.stderr)
    if res.analog is not None:
        a = res.analog
        for e in a.get("errors", []):
            print(f"[pp_renode] warning: circuit: {e}", file=sys.stderr)
        print(f"[pp_renode] circuit: {a.get('samples', 0)} ADC samples, "
              f"{a.get('ticks', 0)} ticks, {a.get('events', 0)} pad changes, "
              f"{a.get('steps', 0)} ngspice steps", file=sys.stderr)
        if a.get("errors") and not res.firmware_exit:
            return 126                  # as tools.pp run: EXIT_ANALOG
    return 0 if res.firmware_exit is None else res.firmware_exit


if __name__ == "__main__":
    sys.exit(main())

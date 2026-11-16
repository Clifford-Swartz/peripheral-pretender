# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""A circuit simulated alongside a Renode twin (docs/design/analog.md,
section 7): the analog host (tools/pp_analog: ngspice) serves Renode as it
serves pp-qemu, over the same protocol. Renode's end is PP_Cosim (models/),
registered on the board's PORT and told to connect before the CPU starts.

The lockstep is the protocol's: PP_Cosim asks from inside the machine (an
ADC's sampling instant, a pad change, a tick of virtual time) and waits for
the answer on the thread that runs it, so Renode's virtual time stands
still while ngspice catches up, and ngspice never steps past the last
request. Nothing here steps Renode from outside to keep them together; a
run is only cut into slices of virtual time (SLICE_S) so that it can end
at the firmware's PP:EXIT.
"""

from __future__ import annotations

import json

from tools import store

SLICE_S = 0.02          # virtual seconds between looks at the console
VDD_MV = 3300           # the pads' supply (pp-qemu's machines: vcc-mv)
# The CPU's rate in a run with a circuit, unless one is given: 31.25 ns an
# instruction, next to the 32 ns of pp-qemu's circuit runs (-icount shift=5,
# tools/pp/runner.py CIRCUIT_ICOUNT_SHIFT), as check.py runs the silicon
# captures. The firmware's own time between a timestamp and an ADC start is
# then the same on both engines to a few tens of nanoseconds; at Renode's
# default (100 MIPS) rcstep samples 0.6 us earlier and 3 readings of 80
# move by an LSB
MIPS = 32
STATS = ("samples", "ticks", "events", "late", "late_ns")


class CosimError(RuntimeError):
    """The board cannot run a circuit alongside on Renode."""


def board_json(board_id: str) -> dict:
    folder = store.board(board_id)
    if folder is None:
        raise CosimError(f"no board {board_id}")
    return json.loads((folder / "board.json").read_text(encoding="utf-8"))


def board_of_machine(machine: str) -> str | None:
    """The board a pp-qemu machine type is (board.json "machine")."""
    for board_id, folder in sorted(store.boards().items()):
        try:
            data = json.loads((folder / "board.json").read_text(
                encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data.get("machine") == machine:
            return board_id
    return None


def path(plat) -> str:
    return f"sysbus.{plat.port}.cosim"


def commands(plat, board_id: str, tcp_port: int) -> list[str]:
    """The monitor commands that put a PP_Cosim on @plat's PORT and connect
    it to the analog host listening on @tcp_port: after the platform and
    the image are loaded, before the machine starts (the host takes the
    pads' states at virtual time 0)."""
    if not plat.port:
        raise CosimError(f"{board_id}: no PORT model on Renode to put a "
                         "circuit on")
    board = board_json(board_id)
    return ['machine LoadPlatformDescriptionFromString '
            f'"cosim: Miscellaneous.PP_Cosim @ {plat.port}"',
            f'{path(plat)} Connect {tcp_port} '
            f'"{board.get("machine") or board_id}" '
            f'"{board.get("device") or "?"}" {VDD_MV}']


def stats(said: str) -> dict:
    """PP_Cosim's Stats ("samples ticks events late lateNs") as a dict:
    what the twin asked and sent; late counts what it stamped before
    something already sent (0 in a run that kept the lockstep)."""
    words = [w for w in said.split() if w.lstrip("-").isdigit()]
    return dict(zip(STATS, (int(w) for w in words[-len(STATS):])))

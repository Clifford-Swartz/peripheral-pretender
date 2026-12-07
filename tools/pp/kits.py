# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Kits as data: a board's board.json is its machine.

A kit that is a chip, its crystals, a user LED, a user switch and a debugger's
virtual COM port is not compiled into QEMU. A board.json with a "kit" block
runs on one of the generic machines of pp-qemu (mchp-kit, mchp-sam-kit,
avr8x-kit, pic24-kit), and its facts become that machine's properties:

    samd21-xpro  ->  mchp-kit,chip=atsamd21j18a-soc,xosc32k-hz=32768,...

The kit keeps its name in every tool; only the QEMU command line says what it
is. A new kit on a chip the engine has needs no new engine, and a fact the
engine does not know stops it with "Property not found" rather than being
dropped. Boards with parts of their own keep a compiled machine and have no
"kit" block.

The block names the generic machine ("qemu") and whatever board.json does not
say elsewhere ("vcom", on-board parts), as properties of that machine. LED0,
SW0 and the crystals come from the board's own lists.

Boards are read from each directory in $PP_BOARDS, then this checkout, then
the installed packs (tools/store.py).
"""

from __future__ import annotations

import functools
import json
import os

from .. import store

# board.json "crystals" -> the machines' properties
CRYSTALS = {"XOSC": "xosc-hz", "XOSC1": "xosc1-hz", "XOSC32K": "xosc32k-hz",
            "XOSCHF": "xoschf-hz", "POSC": "posc-hz", "SOSC": "sosc-hz"}


@functools.lru_cache(maxsize=None)
def _read(*_key: object) -> dict[str, dict]:
    found: dict[str, dict] = {}
    for folder in store.board_folders():
        for path in sorted(folder.glob("*/board.json")):
            board = json.loads(path.read_text(encoding="utf-8"))
            if "kit" in board and board.get("machine"):
                found.setdefault(board["machine"], board)
    return found


def kits() -> dict[str, dict]:
    """Machine name -> board.json, for every board that is data."""
    return _read(os.environ.get("PP_BOARDS", ""), os.environ.get("PP_PACKS"),
                 store.generation())


def renode_only(board: dict) -> bool:
    """Whether @board (a board.json) is a kit pp-qemu has no model of: its
    "kit" block says "engine": "renode" (playbooks/kits/<kit>.yaml
    `engine: renode`; the PIC32MM's microAptiv UC), or it lists Renode as its
    sole engine / carries no QEMU machine."""
    if not board.get("machine"):
        return True
    if board.get("engines") == ["renode"] or str(board.get("engine") or "").lower() == "renode":
        return True
    return str((board.get("kit") or {}).get("engine") or "qemu").lower() \
        == "renode"


def find(machine: str | None) -> dict | None:
    """The board of @machine ("name" or "name,prop=value"), if it is data."""
    return kits().get((machine or "").split(",")[0])


def properties(board: dict) -> list[str]:
    """The kit's facts, as property=value of its generic machine."""
    led = next(x for x in board["leds"] if x["id"] == "LED0")
    switch = next(x for x in board["buttons"] if x["action"] == "sw0")
    props = [f"chip={board['device']}-soc"]
    props += [f"{CRYSTALS[name]}={hz}"
              for name, hz in board.get("crystals", {}).items()]
    props.append(f"led0-pad={led['pin']}")
    if not led.get("active_low"):
        props.append("led0-high=on")
    props.append(f"sw0-pad={switch['pin']}")
    if switch.get("pullup"):
        props.append("sw0-pullup=on")
    props += [f"{key}={value}" for key, value in board["kit"].items()
              if key not in ("qemu", "engine")]
    return props


def expand(machine: str) -> str:
    """What QEMU gets for @machine: a kit's generic machine and its facts,
    anything else unchanged. Options after the name stay after the facts."""
    board = find(machine)
    if board is None:
        return machine
    _, _, options = machine.partition(",")
    return ",".join([board["kit"]["qemu"], *properties(board),
                     *([options] if options else [])])

# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The Rust EDA core (eda/, docs/design/eda-core.md) from Python.

The compiled module is `pp_eda_native` (built by scripts/build_eda.py into
this folder, or pip-installed from its wheel). Everything here is a thin
layer over it: dicts in and out instead of JSON text, paths resolved, one
exception type. `available()` says whether the module is there; callers
that can live without it (tools/pp_web) fall back when it is not, and
PP_EDA_NATIVE=0 makes it look absent, to exercise that fallback.

Lengths in a design are integer nanometres; a rule profile is in
millimetres, as its data file (eda/profiles/*.json) is.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROFILES = ROOT / 'eda' / 'profiles'
LIBRARY = ROOT / 'eda' / 'library' / 'kicad-footprints'

_native = None
_why = None
if os.environ.get('PP_EDA_NATIVE', '1') == '0':
    _why = 'disabled by PP_EDA_NATIVE=0'
else:
    try:
        from . import pp_eda_native as _native  # built into this folder
    except ImportError:
        try:
            import pp_eda_native as _native  # installed from the wheel
        except ImportError as e:
            _why = f'not built (py scripts/build_eda.py): {e}'


class EdaError(ValueError):
    """The core refused the input or a step failed; the message says which."""


def available() -> bool:
    return _native is not None


def why_unavailable() -> str | None:
    return _why


def _call(name, *args):
    if _native is None:
        raise EdaError(f'the EDA core is not available: {_why}')
    try:
        return getattr(_native, name)(*args)
    except ValueError as e:
        raise EdaError(str(e)) from None


def _text(value) -> str:
    return value if isinstance(value, str) else json.dumps(value)


def version() -> str:
    return _call('version')


def kicad_dialect() -> tuple[int, int]:
    """(format version written, oldest version read without a warning)"""
    return tuple(_call('kicad_dialect'))


def profile(name_or_path) -> dict:
    """A rule profile by id ('jlcpcb-2layer-1oz') or by path"""
    path = Path(name_or_path)
    if not path.suffix:
        path = PROFILES / f'{name_or_path}.json'
    return json.loads(path.read_text(encoding='utf8'))


def load_footprint(text: str) -> dict:
    """A .kicad_mod's text -> {'footprint', 'issues'}"""
    return json.loads(_call('load_footprint', text))


def save_footprint(footprint: dict) -> str:
    return _call('save_footprint', _text(footprint))


def load_board(board: str, project: str | None = None) -> dict:
    """.kicad_pcb text (and its .kicad_pro text) -> {'design', 'issues'}"""
    return json.loads(_call('load_board', board, project))


def save_board(design) -> str:
    """A design -> .kicad_pcb text in the pinned dialect"""
    return _call('save_board', _text(design))


def save_project(design, rules, file_name: str) -> str:
    """The .kicad_pro for a board: net classes, the profile's minimums"""
    return _call('save_project', _text(design), _text(rules), file_name)


def from_project(document, library_dir=None) -> dict:
    """The workspace's project graph -> {'design', 'map', 'issues'}"""
    return json.loads(_call('from_project', _text(document), str(library_dir or LIBRARY)))


def from_netlist(description, library_dir=None) -> dict:
    """A board description (eda/examples/*/board.json) -> {'design', 'issues'}"""
    return json.loads(_call('from_netlist', _text(description), str(library_dir or LIBRARY)))


def check(design, rules, copper_only: bool = False) -> dict:
    """DRC report of a design under a rule profile"""
    return json.loads(_call('check', _text(design), _text(rules), copper_only))


def erc(design) -> list:
    return json.loads(_call('erc', _text(design)))


def route(design, rules) -> dict:
    """Route what is unconnected -> {'design', 'outcome'}"""
    return json.loads(_call('route', _text(design), _text(rules)))


def save_dsn(design) -> str:
    return _call('save_dsn', _text(design))


def apply_ses(design, session: str) -> dict:
    return json.loads(_call('apply_ses', _text(design), session))


def gerbers(design, options: dict | None = None) -> dict:
    """Gerber and drill files of a design, already read back against it:
    {'F_Cu': bytes, ..., 'PTH': bytes, 'NPTH': bytes, 'verification': dict}.
    Options (millimetres): mask_expansion, silk_clearance, edge_width,
    creation_date."""
    files = dict(_call('gerbers', _text(design), json.dumps(options) if options else None))
    files['verification'] = json.loads(files.pop('verification.json'))
    return files


def export(design, fab: str, options: dict | None = None) -> dict:
    """One fabricator's packet ('jlcpcb', 'pcbway'): {file name: bytes},
    plus 'verification': the read-back result"""
    files = dict(_call('export', _text(design), fab, json.dumps(options) if options else None))
    files['verification'] = json.loads(files.pop('verification.json'))
    return files


def build_board(description, rules, library_dir=None) -> dict:
    """The whole pipeline from a board description: {file name: bytes};
    'report.json' among them has each step's numbers and every hash"""
    return dict(_call('build_board', _text(description), str(library_dir or LIBRARY), _text(rules)))


def edit_board(design, command) -> dict:
    """Atomic physical edit -> design, inverse command, changed flag."""
    return json.loads(_call("edit_board", _text(design), _text(command)))


def board_scene(design) -> dict:
    """World-space copper, drills, silk and cutouts from the DRC/CAM geometry kernel."""
    return json.loads(_call("board_scene", _text(design)))


def board_connectivity(design) -> dict:
    """Actual copper-connected pad islands, separated by net and copper layer."""
    return json.loads(_call('board_connectivity', _text(design)))

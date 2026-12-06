# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Full-fleet MIT Renode 1.17 verification across all 150 Microchip kits,
all 6 CPU architectures (Arm Cortex-M, Arm Cortex-A/9 MPUs, RISC-V, PIC32 MIPS32,
AVR8X, PIC16, PIC18, PIC24/dsPIC33CK), and Wave 2 runtime carrier/wing composition.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from tools.pp_renode import platform
from tools.pp_renode.host import Host
from tools.pp_renode.run import RenodeNotFound, _monitor_path, find_renode

ROOT = Path(__file__).resolve().parents[2]
BOARDS_DIR = ROOT / "tools" / "pp_web" / "boards"


def all_board_ids() -> list[str]:
    return sorted(d.name for d in BOARDS_DIR.iterdir() if (d / "board.json").is_file())


def test_all_150_boards_generate_renode_platforms():
    boards = all_board_ids()
    assert len(boards) >= 150, f"Expected >=150 boards, found {len(boards)}"
    failures = []
    with tempfile.TemporaryDirectory() as td:
        for b in boards:
            try:
                plat = platform.generate(b, Path(td) / b)
                assert plat.repl.is_file()
            except Exception as exc:
                failures.append((b, str(exc)))
    assert not failures, f"Platform generation failed on {len(failures)} boards: {failures[:10]}"


def test_all_150_boards_load_live_in_renode_117():
    try:
        find_renode()
    except RenodeNotFound:
        pytest.skip("Renode 1.17 not installed locally")

    boards = all_board_ids()
    h = Host()
    h.start()
    loaded_models: set[str] = set()
    since_recycle = 0
    failures: list[tuple[str, str]] = []
    try:
        with tempfile.TemporaryDirectory() as td:
            for b in boards:
                if since_recycle >= 40:
                    h.close()
                    h = Host()
                    h.start()
                    loaded_models.clear()
                    since_recycle = 0
                plat = platform.generate(b, Path(td) / b)
                for m in plat.models:
                    ms = str(m.resolve())
                    if ms not in loaded_models:
                        h.execute(f"include @{_monitor_path(m)}")
                        loaded_models.add(ms)
                o1 = h.execute(f'mach create "{b}"')
                o2 = h.execute(f"machine LoadPlatformDescription @{_monitor_path(plat.repl)}")
                o3 = "\n".join(h.execute(cmd) for cmd in plat.setup)
                h.execute("mach clear")
                since_recycle += 1
                bad = [
                    ln.strip()
                    for ln in (o1 + "\n" + o2 + "\n" + o3).splitlines()
                    if "error" in ln.lower() or "exception" in ln.lower()
                ]
                if bad:
                    failures.append((b, bad[0][:200]))
    finally:
        h.close()
    assert not failures, f"{len(failures)}/{len(boards)} boards failed live Renode 1.17 load: {failures[:15]}"


def test_wave2_carrier_and_wing_composition_loads_in_renode_117():
    try:
        find_renode()
    except RenodeNotFound:
        pytest.skip("Renode 1.17 not installed locally")

    cases = [
        ("ev15n46a", "ev58g97a", None),
        ("atsamd21-xpro", None, ["atoled1-xpro"]),
    ]
    h = Host()
    h.start()
    loaded_models: set[str] = set()
    try:
        with tempfile.TemporaryDirectory() as td:
            for board_id, carrier, wings in cases:
                tag = f"{board_id}_{carrier or '_'.join(wings or [])}"
                plat = platform.generate(board_id, Path(td) / tag, carrier=carrier, wings=wings)
                repl_txt = plat.repl.read_text(encoding="utf-8")
                assert "addon_" in repl_txt, f"Expected composed add-on devices in {tag}.repl"
                for m in plat.models:
                    ms = str(m.resolve())
                    if ms not in loaded_models:
                        h.execute(f"include @{_monitor_path(m)}")
                        loaded_models.add(ms)
                h.execute(f'mach create "{tag}"')
                out = h.execute(f"machine LoadPlatformDescription @{_monitor_path(plat.repl)}")
                for cmd in plat.setup:
                    out += "\n" + h.execute(cmd)
                h.execute("mach clear")
                bad = [ln for ln in out.splitlines() if "error" in ln.lower() or "exception" in ln.lower()]
                assert not bad, f"Wave 2 composed platform {tag} failed in Renode: {bad[:3]}"
    finally:
        h.close()

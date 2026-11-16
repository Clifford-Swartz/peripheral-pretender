# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The every-kit gate on Renode (tests/accept/test_every_kit.py's, on each
board Renode generates): the tiny image sleeps, and every register reads
its reset value. What does not hold yet is listed, with its reason, in
acceptance/known/renode.yaml; the gate fails on anything else, and on an
entry that no longer explains anything, so the list only says what is true
today. Skips without Renode."""

import re
from pathlib import Path

import pytest
import yaml

from tools.pp_accept import renode_kits, sweep

ROOT = Path(__file__).resolve().parents[2]
KNOWN = ROOT / "acceptance" / "known" / "sweep.yaml"
KNOWN_RENODE = ROOT / "acceptance" / "known" / "renode.yaml"


def _renode():
    from tools.pp_renode.run import RenodeNotFound, find_renode
    try:
        find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))


def _known() -> dict:
    return yaml.safe_load(KNOWN_RENODE.read_text(encoding="utf-8"))


def _rules() -> list[dict]:
    """acceptance/known/renode.yaml's rules, compiled as sweep's are."""
    rules = _known().get("known") or []
    for r in rules:
        r["_ip"], r["_reg"] = re.compile(r["ip"]), re.compile(r["reg"])
    return rules


@pytest.fixture(scope="module")
def slept():
    _renode()
    return renode_kits.every_kit()


@pytest.fixture(scope="module")
def registers():
    _renode()
    return renode_kits.run(kinds=("reset",))


def test_every_renode_kit_survives_a_sleep(slept):
    died, skipped = slept
    dead = _known()["dead"]
    new = {k: v for k, v in died.items() if k not in dead}
    assert not new, f"new deaths on Renode: {new}"
    alive = sorted(set(dead) - set(died) - set(skipped))
    assert not alive, f"now survive, take them off {KNOWN_RENODE.name}: {alive}"
    assert skipped == ["pykit"]         # stock CircuitPython: no hello


def test_every_renode_register_is_explained(registers):
    """QEMU's rules (the chip's own facts) and Renode's own; the platforms
    that do not load are the dead ones, listed already."""
    dead = _known()["dead"]
    rules = sweep.load_known(KNOWN) + _rules()
    left = sorted({(f.kind, f.board if f.kind == "crash" else f.ip, f.reg,
                    f.detail[:120]) for f in registers
                   if not (f.kind == "crash" and f.board in dead)
                   and not sweep.explained(f, rules)})
    assert not left, f"{len(left)} new: {left[:12]}"


def test_every_renode_rule_still_explains_something(registers):
    rules = _rules()
    used = {r["why"] for f in registers if (r := sweep.explained(f, rules))}
    assert not [r["why"] for r in rules if r["why"] not in used]


def test_the_known_list_is_well_formed():
    """Runs without Renode: each dead board says why, each rule has its
    fields, and every dead board is one Renode would generate."""
    known = _known()
    assert all(isinstance(v, str) and v for v in known["dead"].values())
    for r in known.get("known") or []:
        assert {"why", "kinds", "ip", "reg"} <= set(r)
        assert set(r["kinds"]) <= {"reset", "mask"}
    assert set(known["dead"]) <= set(renode_kits.renode_boards())


def test_renode_against_qemu_register_by_register():
    F = sweep.Finding
    renode = [F("reset", "a", "d", "oscctrl", "STATUS", "STATUS reads 0x11"),
              F("reset", "a", "d", "tcc", "PERBUF", "PERBUF reads 0xffffff"),
              F("crash", "b", "d", "", "", "no platform")]
    qemu = [F("reset", "a", "d", "tcc", "PERBUF", "PERBUF reads 0xffffff"),
            F("reset", "a", "d", "supc", "INTFLAG", "INTFLAG reads 0x101"),
            F("reset", "b", "d", "x", "Y", "on a board Renode did not load")]
    assert renode_kits.loaded(renode, ["a", "b", "c"]) == ["a", "c"]
    text = renode_kits.versus(renode, qemu)
    assert "renode only  a" in text and "STATUS reads 0x11" in text
    assert "qemu only    a" in text and "INTFLAG reads 0x101" in text
    assert "Renode did not load" not in text
    assert text.endswith("1 findings on both, 1 on Renode only, 1 on QEMU only")


def test_the_sweep_cli_takes_the_engine(monkeypatch, capsys):
    """`sweep --engine renode --versus`: Renode's sweep with Renode's write
    count, then QEMU's on the boards that loaded, without fuzz."""
    from tools.pp_accept.__main__ import main
    F = sweep.Finding
    calls = {}

    def fake_renode(boards, seed, writes, kinds, log=None):
        calls["renode"] = (boards, writes, kinds)
        return [F("reset", "a", "d", "oscctrl", "STATUS", "STATUS reads 0x11")]

    def fake_qemu(boards, seed, writes, jobs, kinds, reduce=False):
        calls["qemu"] = (boards, writes, kinds)
        return []

    monkeypatch.setattr(renode_kits, "run", fake_renode)
    monkeypatch.setattr(sweep, "run", fake_qemu)
    assert main(["sweep", "--engine", "renode", "--boards", "a",
                 "--versus"]) == 0
    assert calls["renode"] == (["a"], 2000, ("reset", "mask", "fuzz"))
    assert calls["qemu"] == (["a"], 0, ("reset", "mask"))
    out = capsys.readouterr().out
    assert "renode only  a" in out and "0 on QEMU only" in out


def test_a_bench_answer_is_read_as_a_number():
    """The monitor's answers, as the bench reads them."""
    class Fake(renode_kits.Bench):
        def __init__(self):
            self.said = []

        def ask(self, command, prompt=None):
            self.said.append(command)
            return {"sysbus ReadWord 0x40001000": "0x1234",
                    "cpu PC": "0x0000000A"}.get(command, "")

    b = Fake()
    assert b.read(0x40001000, 2) == 0x1234
    assert b.pc() == 0xA
    b.write(0x40001000, 4, 0xFF)
    b.step(1_500_000)
    assert b.said[-2:] == ["sysbus WriteDoubleWord 0x40001000 0xFF",
                           'emulation RunFor "0.001500000"']

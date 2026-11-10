# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The PIC24 CPU against the MPLAB X simulator: each instruction test image
(firmware/pic24-hello/tests/isa_*) runs on the twin and dumps its result
words on the console; they must equal the simulator's dump of the same
image (tests/golden/<test>.txt, made by harness/mdb_pic24.py).

The generated tests are current: gen_isa.py writes the same sources."""

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FW = ROOT / "firmware" / "pic24-hello"
GOLDEN = FW / "tests" / "golden"
BUILD = FW / "build" / "dm240016"
MACHINE = ("pic24-kit,chip=pic24fj256ga705-soc,led0-pad=PA08,led0-high=on,"
           "sw0-pad=PA11,sw0-pullup=on,vcom=1")
TESTS = sorted(p.stem for p in GOLDEN.glob("isa_*.txt"))
_WORDS = re.compile(r"^(?:[0-9A-F]{4} ?)+$")


def test_goldens_exist():
    assert {"isa_alu", "isa_file", "isa_shift", "isa_muldiv", "isa_bits",
            "isa_mem", "isa_irq"} <= set(TESTS)


def test_generated_sources_current(tmp_path):
    """gen_isa.py reproduces the committed isa_*.s (the goldens match
    them)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "gen_isa", FW / "tests" / "gen_isa.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    for name, (fn, seed) in gen.SUITES.items():
        g = gen.Gen(name, seed)
        fn(g)
        committed = (FW / "tests" / f"{name}.s").read_text()
        assert g.text() == committed.replace("\r\n", "\n"), name


@pytest.mark.qemu
@pytest.mark.parametrize("name", TESTS)
def test_isa_matches_simulator(kit_qemu, name):
    qemu, machines = kit_qemu(MACHINE)
    if "pic24-kit" not in machines:
        pytest.skip("QEMU build has no pic24-kit machine")
    elf = BUILD / f"{name}.elf"
    if not elf.is_file():
        pytest.skip(f"{elf} not built (make -C firmware/pic24-hello tests)")
    res = subprocess.run(
        [sys.executable, "-m", "tools.pp", "run", str(elf), "--machine",
         MACHINE, "--qemu", str(qemu), "--timeout", "30"],
        cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stdout + res.stderr
    twin = [w for line in res.stdout.splitlines()
            if _WORDS.match(line.strip()) for w in line.split()]
    gold = (GOLDEN / f"{name}.txt").read_text().split()
    assert len(twin) == len(gold), res.stdout
    bad = [(i, gold[i], twin[i]) for i in range(len(gold))
           if gold[i] != twin[i]]
    assert not bad, f"{len(bad)} words differ (index, sim, twin): {bad[:20]}"

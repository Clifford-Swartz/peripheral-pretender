# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The PIC24 CPU against the MPLAB X simulator: each instruction test image
(firmware/pic24-hello/tests/isa_*, tests/dsp/ on the dsPIC33C) runs on the
twin and dumps its result words on the console; they must equal the
simulator's dump of the same image (tests/golden/<test>.txt for the
PIC24FJ256GA705, tests/golden/<device>/<test>.txt for the others; made by
harness/mdb_pic24.py).

Where the simulator and the Programmer's Reference Manual disagree and the
twin follows the manual, DISPUTED lists the words with the manual's value
and why; anything else must match.

The generated tests are current: gen_isa.py writes the same sources."""

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FW = ROOT / "firmware" / "pic24-hello"
GOLDEN = FW / "tests" / "golden"
# device: (golden folder, firmware board, machine)
DEVICES = {
    "pic24fj256ga705": (
        GOLDEN, "dm240016",
        "pic24-kit,chip=pic24fj256ga705-soc,led0-pad=PA08,led0-high=on,"
        "sw0-pad=PA11,sw0-pullup=on,vcom=1"),
    "dspic33ck64mc105": (
        GOLDEN / "dspic33ck64mc105", "ev88g73a",
        "pic24-kit,chip=dspic33ck64mc105-soc,led0-pad=PD10,sw0-pad=PD13,"
        "vcom=1"),
    "dspic33ck256mp508": (
        GOLDEN / "dspic33ck256mp508", "dm330030",
        "pic24-kit,chip=dspic33ck256mp508-soc,led0-pad=PE06,led0-high=on,"
        "sw0-pad=PE07,sw0-pullup=on,vcom=1"),
}
CASES = [(dev, p.stem) for dev, (folder, _, _) in DEVICES.items()
         for p in sorted(folder.glob("isa_*.txt"))]
_WORDS = re.compile(r"^(?:[0-9A-F]{4} ?)+$")

# BFINS #bit4, #wid5, Wns, Wd: the PRM (DS70000157G, BFINS "Bit Field
# Insert from Wb into Wd") takes the field from Wns<0> up, as its f and
# literal forms do in the simulator too; the simulator's Wd form takes
# Wns's bits in place (no shift). The twin follows the manual. Words of
# isa_33c section 3 (the later ones carry the first result in memory).
_BFINS = "BFINS Wns, Wd: PRM shifts Wns<0> to bit4, the simulator does not"
DISPUTED = {
    ("dspic33ck64mc105", "isa_33c"): {
        14: ("FA5F", _BFINS), 16: ("A000", _BFINS), 17: ("1534", _BFINS),
        19: ("1535", _BFINS), 20: ("5535", _BFINS),
    },
}
DISPUTED[("dspic33ck256mp508", "isa_33c")] = (
    DISPUTED[("dspic33ck64mc105", "isa_33c")])


def test_goldens_exist():
    tests = {"isa_alu", "isa_file", "isa_shift", "isa_muldiv", "isa_bits",
             "isa_mem", "isa_irq"}
    for dev, (folder, _, _) in DEVICES.items():
        assert tests <= {p.stem for p in folder.glob("isa_*.txt")}, dev
    assert (GOLDEN / "dspic33ck64mc105" / "isa_33c.txt").is_file()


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


def test_disputed_words_differ_in_the_golden():
    """Each disputed word is one the simulator really reports otherwise."""
    for (dev, name), words in DISPUTED.items():
        gold = (DEVICES[dev][0] / f"{name}.txt").read_text().split()
        for i, (prm, _) in words.items():
            assert gold[i] != prm, (dev, name, i)


@pytest.mark.qemu
@pytest.mark.parametrize("dev,name", CASES)
def test_isa_matches_simulator(kit_qemu, dev, name):
    folder, board, machine = DEVICES[dev]
    qemu, machines = kit_qemu(machine)
    if "pic24-kit" not in machines:
        pytest.skip("QEMU build has no pic24-kit machine")
    elf = FW / "build" / board / f"{name}.elf"
    if not elf.is_file():
        pytest.skip(f"{elf} not built (make -C firmware/pic24-hello "
                    f"BOARD={board} tests)")
    res = subprocess.run(
        [sys.executable, "-m", "tools.pp", "run", str(elf), "--machine",
         machine, "--qemu", str(qemu), "--timeout", "30"],
        cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stdout + res.stderr
    twin = [w for line in res.stdout.splitlines()
            if _WORDS.match(line.strip()) for w in line.split()]
    gold = (folder / f"{name}.txt").read_text().split()
    assert len(twin) == len(gold), res.stdout
    disputed = DISPUTED.get((dev, name), {})
    want = [disputed[i][0] if i in disputed else g
            for i, g in enumerate(gold)]
    bad = [(i, want[i], twin[i]) for i in range(len(want))
           if want[i] != twin[i]]
    assert not bad, f"{len(bad)} words differ (index, want, twin): {bad[:20]}"

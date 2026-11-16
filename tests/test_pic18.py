# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The PIC18 target: the EDC (.PIC) reader, the CPU against the MPLAB X
simulator, the interrupt and reset model.

The instruction test image (firmware/pic18-hello/isa.s, from isa_gen.py)
leaves 1600 result bytes; golden/isa-sim.bin is what the MPLAB X v6.20
simulator leaves (py -m harness.pic18_isa sim ...). The twin must match it
byte for byte except where the simulator departs from the data sheet
(DS40002147H):

- ADDWFC, SUBWFB and SUBFWB with a carry in: the simulator folds the carry
  into the second operand first (8 bits, then 4 for DC), so 0x0F + 0x01 + C
  gives DC = 0 and 0x01 - 0x7F - !C gives OV = 1. The data sheet's
  operation is one sum, (W) + (f) + (C) and (f) - (W) - (!C), with DC the
  carry out of bit 3 and OV the signed overflow of that sum; the twin does
  that. Silicon is not checked.
- TO and PD read 0 in the simulator after a power-on reset; the data sheet
  says 1 (Table 14-4, 7.7.7). The image masks them, except where SWAPF
  STATUS moves them into the low nibble.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FW = ROOT / "firmware" / "pic18-hello"
BUILD = FW / "build" / "pic18f57q43_cnano"
PACK = Path.home() / ".mchp_packs" / "Microchip" / "PIC18F-Q_DFP" / \
    "1.31.492" / "edc" / "PIC18F57Q43.PIC"
MACHINE = ("pic18-kit,chip=pic18f57q43-soc,led0-pad=RF3,sw0-pad=RB4,"
           "vcom-tx-pad=RF0,vcom-rx-pad=RF1")

# result byte -> what the twin leaves (the simulator's value differs)
SIM_DEPARTS = {
    69: 0x02, 71: 0x02, 77: 0x1A, 79: 0x1A, 93: 0x03, 95: 0x03,   # ADDWFC
    209: 0x10, 211: 0x10, 217: 0x10, 219: 0x10, 233: 0x00,        # SUBWFB
    235: 0x00,
    353: 0x0D, 355: 0x0D,                                         # SUBFWB
    1565: 0x16,                       # SWAPF STATUS with TO = PD = 1
}


def test_edc_reader():
    if not PACK.is_file():
        pytest.skip(f"{PACK} not fetched (py scripts/fetch_packs.py)")
    sys.path.insert(0, str(ROOT / "generator"))
    from mchpgen import edc, pic18gen as picgen
    dev = edc.parse(str(PACK))
    assert dev.name == "PIC18F57Q43"
    assert dev.instruction_set == "cpu_pic18f_v6"
    assert dev.stack_depth == 127
    assert (dev.access_ram[0], dev.access_sfr[0]) == (0x500, 0x460)
    assert dev.sfr("STATUS").addr == 0x4D8
    assert dev.sfr("U1TXB").addr == 0x2A3
    assert dev.sfr("TMR0H").por_value == 0xFF
    # Simulator state (TMR0_Prescale) is not an SFR
    assert dev.sfr("TMR0_Prescale") is None
    irqs, _ = edc.pic18_interrupts(dev)
    by_name = {n: (v, f, e) for v, n, f, e, _ in irqs}
    assert by_name["TMR0"] == (31, (0x4B1, 7), (0x4A1, 7))
    assert by_name["SWINT"][0] == 0
    config = {c.name: c.addr for c in dev.configs}
    assert config["CONFIG4"] == 0x300003
    assert picgen.cpu_type(dev) == "pic18v6"


def test_edc_reader_legacy_core():
    """The PIC18F47Q10 (Curiosity HPC): the legacy core, whose .PIC lists
    no interrupts; they come from the PIRx/PIEx/IPRx fields (PIR0 at 0xEC5,
    DS40002043F 15.13)."""
    path = PACK.with_name("PIC18F47Q10.PIC")
    if not path.is_file():
        pytest.skip(f"{path} not fetched (py scripts/fetch_packs.py)")
    sys.path.insert(0, str(ROOT / "generator"))
    from mchpgen import edc, pic18gen as picgen
    dev = edc.parse(str(path))
    assert dev.instruction_set == "egg"
    assert dev.stack_depth == 31
    assert picgen.cpu_type(dev) == "pic18"
    assert not dev.vectors
    irqs, missing = edc.pic18_interrupts(dev)
    by_name = {n: (f, e, p) for _, n, f, e, p in irqs}
    assert by_name["TMR0"] == ((0xEC5, 5), (0xEBD, 5), (0xEB5, 5))
    assert "TX" in by_name and not missing


def test_device_json_is_current():
    path = ROOT / "devices" / "pic18f57q43.json"
    doc = json.loads(path.read_text())
    assert doc["architecture"] == "PIC18"
    assert doc["source"]["file"] == "PIC18F57Q43.PIC"


@pytest.mark.qemu
def test_isa_matches_the_simulator():
    from harness.pic18_isa import run_twin
    from tools.pp.qemu import QemuNotFound, find_qemu, qemu_env
    elf = BUILD / "isa.elf"
    if not elf.is_file():
        pytest.skip(f"{elf} not built (make -C firmware/pic18-hello APP=isa)")
    try:
        qemu = find_qemu(target="pic18")
    except QemuNotFound as exc:
        pytest.skip(str(exc))
    twin = run_twin(elf, MACHINE, qemu, env=qemu_env())
    sim = (FW / "golden" / "isa-sim.bin").read_bytes()
    labels = (FW / "isa-bytes.txt").read_text().splitlines()
    assert len(twin) == len(sim) == len(labels)
    wrong = [f"{i}: twin {t:02x} sim {s:02x} want "
             f"{SIM_DEPARTS.get(i, s):02x}  {labels[i]}"
             for i, (t, s) in enumerate(zip(twin, sim))
             if t != SIM_DEPARTS.get(i, s)]
    assert not wrong, "\n".join(wrong[:20])
    # The departures are real departures: the simulator's bytes differ
    assert all(sim[i] != v for i, v in SIM_DEPARTS.items())


@pytest.mark.qemu
def test_interrupts_and_resets():
    from tools.pp.qemu import QemuNotFound, find_qemu
    elf = BUILD / "irq.elf"
    if not elf.is_file():
        pytest.skip(f"{elf} not built (make -C firmware/pic18-hello APP=irq)")
    try:
        qemu = find_qemu(target="pic18")
    except QemuNotFound as exc:
        pytest.skip(str(exc))
    res = subprocess.run(
        [sys.executable, "-m", "tools.pp", "run", str(elf), "--machine",
         MACHINE, "--qemu", str(qemu), "--timeout", "20"],
        cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout
    assert res.stdout.count("ok   ") == 16

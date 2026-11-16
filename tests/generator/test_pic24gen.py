# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The PIC24/dsPIC devices, read from their EDC files (.PIC)."""

import json
from pathlib import Path

import pytest

from gen_support import ALL_EDCS, QEMU, ROOT
from mchpgen import pic24gen

GA705 = next((p for p in ALL_EDCS if p.name == "PIC24FJ256GA705.PIC"), None)


@pytest.fixture(scope="module")
def ga705():
    if GA705 is None or not GA705.exists():
        pytest.skip(f"EDC not found: {GA705}")
    return pic24gen.build(str(GA705), str(ROOT / "profiles"))


def test_ga705_facts(ga705):
    """DS30010118E: Table 4-4 (SFRs), Table 8-2 (vectors), Figure 4-1."""
    e = ga705.edc
    assert ga705.cpu == "pic24f" and ga705.core_end == 0x56
    sfr = {s.name: s for s in e.sfrs}
    assert sfr["IFS0"].addr == 0x88 and sfr["IEC0"].addr == 0x98
    assert sfr["IPC0"].addr == 0xA8 and sfr["U1MODE"].addr == 0x398
    assert sfr["CORCON"].por_value == 0x0004
    assert sfr["WREG15"].por_value == 0x0800
    assert sfr["TRISA"].por_value == 0x7F9F
    assert sfr["PR1"].por_value == 0xFFFF
    vec = {v.name: v.irq for v in e.vectors}
    assert vec["INT0"] == 0 and vec["T1"] == 3 and vec["U1RX"] == 11
    assert [t.name for t in e.traps][:5] == [
        "OscillatorFail", "AddressError", "NVMError", "StackError",
        "MathError"]
    assert e.code[1] == 0x2AF00 and e.ram == (0x800, 0x4800)
    assert e.devid == 0x750F
    pins = {pad: rp for pad, _, rp in ga705.port_pins()}
    assert pins["RB0"] == 0 and pins["RB1"] == 1 and pins["RA8"] == -1


def test_outputs_are_current():
    """The committed header and device file equal a fresh generation."""
    if not (QEMU / "include").exists():
        pytest.skip("pp-qemu checkout not found")
    stale = []
    for path in ALL_EDCS:
        if not path.exists():
            pytest.skip(f"EDC not found: {path}")
        d = pic24gen.build(str(path), str(ROOT / "profiles"))
        files = pic24gen.outputs(d, str(QEMU), str(ROOT / "devices"), None)
        stale += [p for p, c in files.items()
                  if not Path(p).exists() or
                  Path(p).read_text(encoding="utf-8") != c]
    assert not stale, ("regenerate: py generator/atdf2qemu.py --all "
                       f"--qemu-out {QEMU} --json-out devices", stale)


def test_device_json_schema(ga705):
    doc = json.loads(pic24gen.device_json(ga705))
    assert doc["schema"] == "pp-device/1"
    assert doc["device"]["architecture"] == "PIC24"
    assert {"memory", "interrupts", "signals", "registers"} <= set(doc)


def test_ga204_differs_where_the_tools_must_look():
    """PIC24FJ128GA204: CN registers right after the CPU's (0x56), a
    reserved code sector before the user's, FNOSC in CONFIG2, no GIE, U1TX
    as PPS output 3."""
    path = next((p for p in ALL_EDCS if p.name == "PIC24FJ128GA204.PIC"), None)
    if path is None or not path.exists():
        pytest.skip(f"EDC not found: {path}")
    d = pic24gen.build(str(path), str(ROOT / "profiles"))
    assert d.core_end == 0x56 and d.edc.code[1] == 0x157F8
    assert d.config_field("FNOSC") == (0x157FC, 8)
    assert not d.has_field("INTCON2", "GIE")
    assert d.edc.pps_out["U1TX"] == 3

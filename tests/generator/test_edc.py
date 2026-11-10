# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""One EDC (.PIC) reader for every family (mchpgen/edc.py): the family
special cases its docstring lists. Facts from the pack's EDC files."""

import pytest

from gen_support import PACKS
from mchpgen import edc

M = PACKS / "Microchip"
FILES = {
    "PIC16F15376": M / "PIC16F1xxxx_DFP/1.32.471/edc/PIC16F15376.PIC",
    "PIC16F17146": M / "PIC16F1xxxx_DFP/1.32.471/edc/PIC16F17146.PIC",
    "PIC18F16Q40": M / "PIC18F-Q_DFP/1.31.492/edc/PIC18F16Q40.PIC",
    "DSPIC33CK256MP508": M / "dsPIC33CK-MP_DFP/1.16.521/edc/"
                             "DSPIC33CK256MP508.PIC",
    "PIC32MX470F512H": M / "PIC32MX_DFP/1.7.380/edc/PIC32MX470F512H.PIC",
}


def parse(name: str) -> edc.Device:
    path = FILES[name]
    if not path.exists():
        pytest.skip(f"EDC file not found: {path}")
    return edc.parse(str(path))


@pytest.mark.parametrize("name, family", [
    ("PIC16F15376", "pic16"), ("PIC18F16Q40", "pic18"),
    ("DSPIC33CK256MP508", "pic24"), ("PIC32MX470F512H", "pic32")])
def test_family(name, family):
    assert parse(name).family == family


def test_multiplexed_sfrs():
    """CRCOUT, CRCSHFT and CRCXOR share 0x352-0x355 on the PIC18F16Q40,
    chosen by CRCCON0 (MuxedSFRDef): PIC18 keeps each by name, PIC16 leaves
    them out."""
    q40 = parse("PIC18F16Q40")
    at = [(s.name, s.muxed, s.joined) for s in q40.sfrs if s.addr == 0x352]
    assert at == [("CRCOUTL", True, "CRCOUT"), ("CRCSHFTL", True, "CRCOUT"),
                  ("CRCXORL", True, "CRCOUT")]
    f17146 = parse("PIC16F17146")
    assert f17146.sfr("CRCCON0") and f17146.sfr("CRCOUTL") is None
    assert not any(s.muxed for s in f17146.sfrs)


def test_reset_of_unimplemented_bits():
    """TRISE<3> is unimplemented and its POR string says 1: por_value keeps
    it, por_impl (PIC16) does not."""
    trise = parse("PIC16F15376").sfr("TRISE")
    assert (trise.access, trise.por) == ("-----nnn", "----1111")
    assert (trise.impl, trise.por_value, trise.por_impl) == (0x07, 0x0F,
                                                             0x07)


def test_dual_partition():
    """The single-partition ProgramSubspace only; DEVID is the upper half
    of the DEVID:DEVREV value."""
    mp508 = parse("DSPIC33CK256MP508")
    assert mp508.code == (0x200, 0x2BF00)
    assert mp508.span("VectorSector") == (0x4, 0x200)
    assert (mp508.devid_addr, mp508.devid) == (0xFF0000, 0x7C74)


def test_pic32_sfrs():
    """The PhysicalSpace's SFRs, their portals; DEVID<27:0>."""
    mx = parse("PIC32MX470F512H")
    u1sta = mx.sfr("U1STA")
    assert u1sta.addr == 0x1F806010 and u1sta.portals == ["CLR", "SET", "INV"]
    assert u1sta.peripheral == "UART1" and u1sta.width == 32
    assert mx.devid == 0x0580A053
    assert edc.family_name("U1STA", "1") == "UxSTA"

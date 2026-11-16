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
    chosen by CRCCON0 (MuxedSFRDef): PIC18 keeps each by name."""
    q40 = parse("PIC18F16Q40")
    at = [(s.name, s.muxed, s.joined) for s in q40.sfrs if s.addr == 0x352]
    assert at == [("CRCOUTL", True, "CRCOUT"), ("CRCSHFTL", True, "CRCOUT"),
                  ("CRCXORL", True, "CRCOUT")]


def test_pic16_multiplexed_sfrs():
    """PIC16F17146: CRCOUT, CRCSHIFT and CRCXOR share 0x1C9E-0x1CA1, chosen
    by CRCCON0 SETUP<1:0> (PIC16F17126/46 data sheet DS40002343, 19.6.1
    "Register Overlay" and 19.15 "Register Summary - CRC"). PIC16 keeps each
    by name as PIC18 does, CRCOUT (SETUP = 00, CRCCON0 resets to 0) first."""
    f17146 = parse("PIC16F17146")
    at = [(s.name, s.muxed, s.access) for s in f17146.sfrs
          if s.addr == 0x1C9E]
    assert at == [("CRCOUTL", True, "nnnnnnnn"),
                  ("CRCSHFTL", True, "rrrrrrrr"),
                  ("CRCXORL", True, "nnnnnnnn")]
    assert [(s.name, s.addr) for s in f17146.sfrs
            if s.name.startswith("CRCOUT")] == [
        ("CRCOUTL", 0x1C9E), ("CRCOUTH", 0x1C9F), ("CRCOUTU", 0x1CA0),
        ("CRCOUTT", 0x1CA1)]
    assert f17146.sfr("CRCCON0").addr == 0x1CA2


def test_reset_of_unimplemented_bits():
    """TRISE<3> is unimplemented and its POR string says 1."""
    trise = parse("PIC16F15376").sfr("TRISE")
    assert (trise.access, trise.por) == ("-----nnn", "----1111")
    assert (trise.impl, trise.por_value) == (0x07, 0x0F)


@pytest.mark.parametrize("src, name", [
    ("DOS-01631_tmr_mid0_v1_8bit_rev2.Module", "tmr_mid0_v1_8bit_rev2"),
    ("DOS-04501_opamp_v7-KV00F.Module", "opamp_v7-KV00F"),
    ("DOS-01444B_NCO_v1_a.Module", "NCO_v1_a"),
    ("DOS-04189-cla_clc_v6_RevA1.Module", "cla_clc_v6_RevA1"),
    ("DOS-02728_cmp_rr_ctrl_v1_153XX.Module.Module", "cmp_rr_ctrl_v1_153XX"),
    ("DOS-01499.Module", "DOS-01499"),
    ("", "")])
def test_pic16_module_names(src, name):
    """The IP name without the DOS document id (and its revision letter or
    "-") and ".Module": NCO, CLC and CMP as the data sheets name the
    peripherals (DS40001866B "NCO", "CLC", "CMP"), not "B_NCO_v1_a",
    "-cla_clc_v6_RevA1" or "cmp_rr_ctrl_v1_153XX.Module"."""
    assert edc.pic16_module(src) == name


def test_pic16_module_names_agree_with_pic18():
    """Where the PIC18 reader names a source, the PIC16 reader names it the
    same way."""
    for src in ("DOS-01631_tmr_mid0_v1_8bit_rev2.Module",
                "DOS-04189-cla_clc_v6_RevA1.Module",
                "DOS-04501_opamp_v7-KV00F.Module",
                "DOS-02264-pmd-mid8-v1-KV006.Module"):
        assert edc.pic16_module(src) == edc.pic18_module(src)
    f15376 = parse("PIC16F15376")
    assert f15376.sfr("NCO1CON").module == "NCO_v1_a"
    assert f15376.sfr("CM1CON0").module == "cmp_rr_ctrl_v1_153XX"
    assert parse("PIC16F17146").sfr("CLCnCON").module == "cla_clc_v6_RevA1"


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

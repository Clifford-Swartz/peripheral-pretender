# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""8-bit PIC devices from EDC files (.PIC): edc.parse() and picgen."""

import json

import pytest

from gen_support import PACKS, PROFILES
from mchpgen import cli, edc, pic16gen as picgen

EDC = (PACKS / "Microchip/PIC16F1xxxx_DFP/1.32.471/edc/PIC16F18446.PIC")


@pytest.fixture(scope="module")
def dev():
    if not EDC.exists():
        pytest.skip(f"EDC file not found: {EDC}")
    return edc.parse(str(EDC))


def test_program_space(dev):
    # DS40001985B Table 5-1: 16384 words; 4.9.2: device ID 30D4h
    assert dev.code == (0, 0x4000) and dev.devid == 0x30D4
    assert dev.arch == "16Exxx" and dev.dsid == "40001985"
    assert [c.addr for c in dev.configs] == list(range(0x8007, 0x800C))
    fields = {f.name: (n, f.shift, f.width) for n, c in enumerate(dev.configs)
              for f in c.fields}
    assert fields["RSTOSC"] == (0, 4, 3) and fields["STVREN"] == (1, 12, 1)
    assert dev.span("EEDataSector") == (0xF000, 0xF100)


def test_data_space(dev):
    status = dev.sfr("STATUS")
    assert (status.addr, status.access, status.por_value) == (3, "---rrnnn",
                                                               0x18)
    assert status.wmask == 0x07                 # TO and PD are read only
    # Stack and shadow registers in bank 63 (DS40001985B 5.9)
    assert dev.sfr("STKPTR").addr == 0x1FED
    assert dev.sfr("STATUS_SHAD").addr == 0x1FE4
    assert dev.sfr("FSR1H_SHAD").addr == 0x1FEB
    # 2048 bytes of RAM: 2032 in banks, 16 common (Table 5-4)
    assert sum(e - b for b, e in dev.banked_gpr) == 2032
    assert dev.common == (0x70, 0x80)
    pir0 = dev.sfr("PIR0")
    assert [(f.name, f.shift) for f in pir0.fields] == [
        ("INTF", 0), ("IOCIF", 4), ("TMR0IF", 5)]
    assert dev.sfr("NVMCON2").wonly == 0xFF


def test_implemented_from_access(dev):
    """edc:impl says 0xC0 for PORTC; RC0..RC7 are all there."""
    portc = dev.sfr("PORTC")
    assert portc.impl_attr == 0xC0 and portc.impl == 0xFF
    assert [f.name for f in portc.fields] == [f"RC{n}" for n in range(8)]


def test_pins(dev):
    pads = [names[0] for names in dev.pins]
    assert "RA2" in pads and "RC2" in pads and "RB4" in pads


def test_outputs(dev, tmp_path):
    sem = cli.build(str(EDC), "", str(PROFILES))
    assert isinstance(sem, picgen.PicSem)
    files = cli.outputs(sem, str(tmp_path / "q"), str(tmp_path / "d"),
                        str(tmp_path / "r.md"))
    header = files[str(tmp_path / "q" / "hw" / "pic16" /
                       "pic16f18446_device.h")]
    assert "not for submission to upstream QEMU." in header
    assert '{ 0x000e, "PORTC", 0x00, 0xff, 0xff, 0x00 },' in header
    assert '{ 0x070c, 5, "TMR0IF" },' in header
    assert ".revid = 0x2000," in header
    assert all(len(line) <= 80 for line in header.splitlines())
    doc = json.loads(files[str(tmp_path / "d" / "pic16f18446.json")])
    assert doc["schema"] == "pp-device/1" and doc["core"]["type"] == "pic16f1"
    assert {s["pad"] for s in doc["signals"]} >= {"RA2", "RC2"}


def _outputs(device: str, tmp_path) -> tuple[str, dict]:
    """(device header, devices JSON) the generator writes for @device."""
    path = EDC.parent / f"{device}.PIC"
    if not path.exists():
        pytest.skip(f"EDC file not found: {path}")
    sem = cli.build(str(path), "", str(PROFILES))
    files = cli.outputs(sem, str(tmp_path / "q"), str(tmp_path / "d"),
                        str(tmp_path / "r.md"))
    sym = device.lower()
    return (files[str(tmp_path / "q" / "hw" / "pic16" / f"{sym}_device.h")],
            json.loads(files[str(tmp_path / "d" / f"{sym}.json")]))


@pytest.mark.parametrize("device, line, name, reset", [
    # DS40001866B Register 14-34 (TRISE) and Table 4-11 note 3: bit 3
    # "Unimplemented, read as '1'"; POR ---- 1111
    ("PIC16F15376", '{ 0x0016, "TRISE", 0x0f, 0x07, 0x07, 0x00 },',
     "TRISE", 0x0F),
    # NVMADRH<7>: the EDC's POR string 10000000 on an unimplemented bit
    ("PIC16F15276", '{ 0x081b, "NVMADRH", 0x80, 0x7f, 0x7f, 0x00 },',
     "NVMADRH", 0x80),
])
def test_reset_keeps_bits_read_as_1(tmp_path, device, line, name, reset):
    header, doc = _outputs(device, tmp_path)
    assert line in header
    sfr = next(s for s in doc["sfrs"] if s["name"] == name)
    assert sfr["reset"] == reset


def test_crc_registers_pic16f17146(tmp_path):
    """CRCOUT, CRCSHIFT and CRCXOR share 0x1C9E-0x1CA1 (DS40002343 19.15):
    all three in the table, CRCOUT (the reset selection) first."""
    header, doc = _outputs("PIC16F17146", tmp_path)
    rows = [line.strip() for line in header.splitlines()
            if line.strip().startswith("{ 0x1c9e,")]
    assert rows == ['{ 0x1c9e, "CRCOUTL", 0x00, 0xff, 0xff, 0x00 },',
                    '{ 0x1c9e, "CRCSHFTL", 0x00, 0xff, 0x00, 0x00 },',
                    '{ 0x1c9e, "CRCXORL", 0x00, 0xff, 0xff, 0x00 },']
    names = {s["name"] for s in doc["sfrs"]}
    assert {f"CRC{r}{b}" for r in ("OUT", "SHFT", "XOR")
            for b in "LHUT"} <= names

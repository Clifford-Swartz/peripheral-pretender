# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""PIC32 MIPS: the SFRs from the pack's EDC file, the interrupt sources and
memory from the ATDF (mchpgen/edc.py, mchpgen/mipsgen.py)."""

import os
from pathlib import Path

import pytest

from gen_support import OVERLAYS, ROOT
from mchpgen import atdf, device, edc, mipsgen, overlay, profile

PACKS = Path(os.environ.get("PP_PACKS", Path.home() / ".mchp_packs"))
MX470 = "PIC32MX_DFP/1.7.380/atdf/PIC32MX470F512H.atdf"


def built(path: str):
    file = PACKS / "Microchip" / path
    if not file.is_file():
        pytest.skip(f"{file} not fetched")
    dev = atdf.parse(str(file))
    prof = profile.load(str(ROOT / "profiles" / f"{dev.name.lower()}.yaml"))
    return device.build(dev, overlay.load_dir(str(OVERLAYS)), prof)


@pytest.mark.parametrize("reg, tag, name", [
    ("U1MODE", "1", "UxMODE"), ("U2BRG", "2", "UxBRG"),
    ("TMR2", "2", "TMR"), ("PR1", "1", "PR"), ("T3CON", "3", "TxCON"),
    ("ANSELB", "B", "ANSEL"), ("CNSTATE", "E", "CNSTAT"),
    ("I2C2CON", "2", "I2CxCON"), ("SPI1CON2", "1", "SPIxCON2"),
    ("DCH0SSIZ", "0", "DCHxSSIZ"), ("AD1CON1", "", "AD1CON1")])
def test_family_names(reg, tag, name):
    """One name for every instance: the data sheet's x form"""
    assert edc.family_name(reg, tag) == name


def test_pic32mx470_instances():
    ds = built(MX470)
    inst = {i.name: i for i in ds.instances}
    assert [n for n in inst if n.startswith("UART")] == \
        ["UART1", "UART2", "UART3", "UART4"]
    assert {inst[f"UART{n}"].module for n in range(1, 5)} == {"UART"}
    assert [n for n in inst if n.startswith("PORT")] == \
        [f"PORT{c}" for c in "BCDEFG"]
    # DS60001185H Table 4-1: SFR addresses
    assert inst["UART1"].base == 0x1F806000
    assert inst["PORTB"].base == 0x1F886100
    assert inst["INT"].base == 0x1F881000


def test_pic32mx470_registers():
    ds = built(MX470)
    uart = {r.name: r for r in ds.ips["UART"].views[0].regs}
    # Each SFR X has XCLR, XSET and XINV at +4, +8, +0xC acting on X
    assert uart["UxSTA"].offset == 0x10
    assert uart["UxSTACLR"].alias_of == uart["UxSTA"].name
    assert "ALIAS_CLEAR" in uart["UxSTACLR"].flags
    assert "ALIAS_TOGGLE" in uart["UxSTAINV"].flags
    # Read-only bits from the EDC's access string: TRMT, URXDA
    assert not uart["UxSTA"].wmask & 0x101
    assert uart["UxRXREG"].offset == 0x30 and \
        "READ_ONLY" in uart["UxRXREG"].flags
    cfg = {r.name: r for r in ds.ips["CFG"].views[0].regs}
    assert cfg["DEVID"].reset == 0x0580A053     # EDC DeviceIDSector
    port = {r.name: r for r in ds.ips["GPIO"].views[0].regs}
    assert port["TRIS"].reset == 0xFFFF          # every pin an input


def test_pic32mx470_irqs_and_memory():
    ds = built(MX470)
    irq = {l.name: (l.index, l.vector) for l in ds.irqs}
    # DS60001185H Table 7-1
    assert irq["CORE_TIMER"] == (0, 0)
    assert irq["TIMER_2"] == (9, 8)
    assert irq["UART1_RX"] == (39, 31)
    assert irq["UART1_TX"] == (40, 31)
    assert mipsgen.boot_flash(ds) == (0x1FC00000, 0x3000)
    head = mipsgen.device_header(ds)
    assert ".cpu = \"M4K\"" in head
    assert ".config_base = PIC32MX470F512H_CONFIG_BASE" in head
    assert "#define PIC32MX470F512H_CONFIG_BASE 0x1FC02FF0" in \
        mipsgen.soc_header(ds)

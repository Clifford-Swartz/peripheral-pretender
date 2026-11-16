# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""What the classic SAM devices (SAM V71, E70, G55, PIC32CZ CA70) rest on.

Facts from the data sheets (DS60001527J, Atmel-11289F) and the ATDFs, read off
the checked-in device files, so that a generator change cannot lose them.
"""

import json

import pytest

from gen_support import ROOT


def device(name: str) -> dict:
    return json.loads((ROOT / "devices" / f"{name}.json").read_text("utf-8"))


def instance(dev: dict, name: str) -> dict:
    return next(i for i in dev["instances"] if i["name"] == name)


def register(dev: dict, ip: dict, name: str) -> dict:
    regs = [r for v in ip["views"] for r in v["registers"]
            if r["name"] == name]
    assert regs, name
    return regs[0]


@pytest.mark.parametrize("name", ["atsamv71q21b", "atsame70q21b",
                                  "pic32cz2051ca70144"])
def test_cortex_m7_parts(name):
    dev = device(name)
    assert dev["core"]["cm7_rev"] == 0x101      # r1p1, the MIDR's fields
    assert dev["core"]["fpu_present"]
    flash = next(m for m in dev["memory"] if m["name"] == "IFLASH")
    assert flash["base"] == 0x400000
    assert "XDMAC" in {i["name"] for i in dev["instances"]}


def test_the_g55_has_no_xdmac():
    names = {i["name"] for i in device("atsamg55j19")["instances"]}
    assert "XDMAC" not in names
    assert {"FLEXCOM0", "FLEXCOM7", "USART7", "SPI7", "TWI7"} <= names


def test_a_flexcom_owns_the_interrupt():
    dev = device("atsamg55j19")
    assert instance(dev, "FLEXCOM7")["irq"]["line"] == 7
    for name in ("USART7", "SPI7", "TWI7"):
        assert instance(dev, name)["irq"] is None


@pytest.mark.parametrize("ip,prefix", [("usart_11278", "US"),
                                       ("spi_11279", "SPI"),
                                       ("twi_11280", "TWI")])
def test_the_pdc_registers_sit_at_0x100_of_the_peripheral(ip, prefix):
    dev = device("atsamg55j19")
    table = dev["ips"][ip]
    assert register(dev, table, f"{prefix}_RPR")["offset"] == 0x100
    assert register(dev, table, f"{prefix}_PTCR")["offset"] == 0x120
    assert register(dev, table, f"{prefix}_PTSR")["offset"] == 0x124


def test_the_main_rc_comes_out_of_reset_at_12_mhz():
    """CKGR_MOR.MOSCRCF: the overlay's reset, and what SysTick rests on"""
    dev = device("atsame70q21b")
    assert register(dev, dev["ips"]["pmc_44006"], "CKGR_MOR")["reset"] == 0x28

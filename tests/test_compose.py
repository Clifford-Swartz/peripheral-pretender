# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Unit tests for Wave 2 board/carrier/wing/Click composition and ATDF pinmux routing."""

from __future__ import annotations

import pytest

from tools.pp.compose import (
    PadState,
    PinmuxRouter,
    SercomState,
    compose_board,
    list_carriers,
)


CNANO_JH01_PINS = {
    "I2C_SDA": "PA08",
    "I2C_SCL": "PA09",
    "SPI_MOSI": "PA04",
    "SPI_SCK": "PA05",
    "SPI_MISO": "PA06",
    "SPI_SS": "PA07",
    "CS0": "PA07",
    "CS1": "PB03",
    "CS2": "PB04",
    "UART_TX": "PB10",
    "UART_RX": "PB11",
    "AN0": "PA02",
    "AN1": "PA03",
    "PWM0": "PA10",
    "PWM1": "PA11",
    "INT0": "PA12",
    "INT1": "PA13",
    "RST0": "PA14",
    "RST1": "PA15",
    "GPIO0": "PA16",
}


def test_list_carriers_includes_core_wave2_catalog():
    carriers = list_carriers()
    for cid in ("ev58g97a", "ac164162", "atmbusadapter-xpro", "atoled1-xpro", "atio1-xpro", "dm240001-2"):
        assert cid in carriers


def test_compose_cnano_on_explorer_ev58g97a_with_clicks_and_i2c_conflict():
    # EV58G97A already has MCP9808 at I2C 0x18; plugging Thermo 8 Click (also MCP9808 @ 0x18) flags conflict!
    cb = compose_board(
        "ev29g58a",
        host_pin_map=CNANO_JH01_PINS,
        carrier="ev58g97a",
        clicks={"mb1": "thermo8", "mb2": "oledc"},
    )
    assert "EV58G97A" in cb.board_json["name"]
    assert "mb1" in cb.connectors and "mb2" in cb.connectors
    part_ids = {p.id for p in cb.parts}
    assert "ev58g97a.oled" in part_ids
    assert "ev58g97a.temp" in part_ids
    assert "ev58g97a.crypto" in part_ids
    assert "mb1.thermo8" in part_ids
    assert "mb2.oledc" in part_ids
    assert any("I2C_ADDR_CONFLICT" in c and "0x18" in c for c in cb.conflicts)


def test_compose_cnano_on_ac164162_with_xpro_adapter_and_nested_click():
    # Chain: Curiosity Nano -> AC164162 -> EXT1 -> ATMBUSADAPTER-XPRO -> ext1.mb1 -> RTC 6 Click
    cb = compose_board(
        "ev29g58a",
        host_pin_map=CNANO_JH01_PINS,
        carrier="ac164162",
        attachments={"ext1": "atmbusadapter-xpro"},
        clicks={"ext1.mb1": "rtc6"},
    )
    assert "ext1.mb1" in cb.connectors
    rtc = next(p for p in cb.parts if p.id == "ext1.mb1.rtc6")
    assert rtc.bus == "i2c"
    assert rtc.address == 0x6F
    assert rtc.pins["SDA"] == "PA08"
    assert rtc.pins["SCL"] == "PA09"
    assert cb.conflicts == []


def test_pinmux_router_real_jh01_atdf_catches_bringup_mistakes():
    router = PinmuxRouter.for_device("pic32cm5164jh01100")
    # Verify real ATDF signals loaded from devices/pic32cm5164jh01100.json:
    # PA08 function C (2) = SERCOM0 PAD[0]; PA09 function C (2) = SERCOM0 PAD[1]
    assert router.sercom_pad_for("PA08", 2) == ("SERCOM0", 0)
    assert router.sercom_pad_for("PA09", 2) == ("SERCOM0", 1)

    cb = compose_board(
        "ev29g58a",
        host_pin_map=CNANO_JH01_PINS,
        carrier="ev58g97a",
        clicks={"mb2": "oledc"},
    )
    oled = next(p for p in cb.parts if p.id == "ev58g97a.oled")
    oledc = next(p for p in cb.parts if p.id == "mb2.oledc")

    # 1. Good firmware config: SERCOM0 I2C on PA08/PA09 (PMUX C), SERCOM0 SPI? No, use SERCOM0 for I2C
    #    and check PA04/PA05/PA06 PMUX D = SERCOM0 (so test SPI separately on clean SERCOM0 SPI!)
    good_i2c_port = {
        "PA08": PadState(pmuxen=True, pmux="C"),
        "PA09": PadState(pmuxen=True, pmux="C"),
    }
    good_i2c_sercom = {"SERCOM0": SercomState(mode="I2C_MASTER", enable=True)}
    res_ok = router.check_part(oled, good_i2c_port, good_i2c_sercom, board_pullups=cb.pullups)
    assert res_ok.connected is True
    assert res_ok.instance == "SERCOM0"
    assert res_ok.errors == []

    # 2. Bug A: firmware forgot PMUXEN=1 on PA08!
    bug_pmuxen = {
        "PA08": PadState(pmuxen=False, pmux="C"),
        "PA09": PadState(pmuxen=True, pmux="C"),
    }
    res_pmuxen = router.check_part(oled, bug_pmuxen, good_i2c_sercom, board_pullups=cb.pullups)
    assert res_pmuxen.connected is False
    assert any("PMUXEN_CLEAR" in e and "PA08" in e for e in res_pmuxen.errors)

    # 3. Bug B: firmware set wrong PMUX letter (PMUX=A = EIC, not SERCOM!)
    bug_wrong_pmux = {
        "PA08": PadState(pmuxen=True, pmux="A"),
        "PA09": PadState(pmuxen=True, pmux="C"),
    }
    res_wrong = router.check_part(oled, bug_wrong_pmux, good_i2c_sercom, board_pullups=cb.pullups)
    assert res_wrong.connected is False
    assert any("WRONG_PMUX" in e and "PA08" in e for e in res_wrong.errors)

    # 4. Bug C: no board pull-up AND firmware left PINCFG.PULLEN=0 on I2C
    res_no_pu = router.check_part(oled, good_i2c_port, good_i2c_sercom, board_pullups=set())
    assert res_no_pu.connected is False
    assert any("MISSING_PULLUP" in e for e in res_no_pu.errors)

    # 5. Bug D: SPI DOPO mismatch! PA04=SERCOM0.PAD0, PA05=SERCOM0.PAD1, PA06=SERCOM0.PAD2 (PMUX D)
    #    Correct is DOPO=0 (MOSI=PAD0, SCK=PAD1), DIPO=2 (MISO=PAD2). Setting DOPO=1 breaks MOSI/SCK!
    spi_port = {
        "PA04": PadState(pmuxen=True, pmux="D"),
        "PA05": PadState(pmuxen=True, pmux="D"),
        "PA06": PadState(pmuxen=True, pmux="D"),
        "PB03": PadState(dir_out=True),
    }
    res_spi_ok = router.check_part(
        oledc, spi_port, {"SERCOM0": SercomState(mode="SPI_MASTER", enable=True, dopo=0, dipo=2)}
    )
    assert res_spi_ok.connected is True
    assert res_spi_ok.instance == "SERCOM0"

    res_spi_bad_dopo = router.check_part(
        oledc, spi_port, {"SERCOM0": SercomState(mode="SPI_MASTER", enable=True, dopo=1, dipo=2)}
    )
    assert res_spi_bad_dopo.connected is False
    assert any("ROLE_MISMATCH" in e for e in res_spi_bad_dopo.errors)

    # 6. Bug E: SPI CS not configured as output (DIR=0)
    spi_port_no_cs = {**spi_port, "PB03": PadState(dir_out=False)}
    res_no_cs = router.check_part(
        oledc, spi_port_no_cs, {"SERCOM0": SercomState(mode="SPI_MASTER", enable=True, dopo=0, dipo=2)}
    )
    assert res_no_cs.connected is False
    assert any("CS_NOT_DRIVEN" in e for e in res_no_cs.errors)


def test_attachment_kind_mismatch_raises():
    with pytest.raises(ValueError, match="requires 'xpro_ext'"):
        compose_board(
            "ev29g58a",
            host_pin_map=CNANO_JH01_PINS,
            carrier="ac164162",
            attachments={"mb1": "atoled1-xpro"},
        )

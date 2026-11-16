#
# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
#
"""The PIC32CK and PIC32CZ in the generator: overlays that reuse a sibling's,
configuration flash in place of NVM rows, the Cortex-M33 and M7."""
import json
import shutil

import pytest
import yaml

from gen_support import OVERLAYS, ROOT
from mchpgen import overlay
from mchpgen.overlay import OverlayError

DEVICES = ROOT / "devices"
CK = ("pic32ck2051gc01144", "pic32ck2051sg01144")
CZ = ("pic32cz8110ca80208", "pic32cz8110ca90208", "pic32cz4010ca91208")


def device(name):
    return json.loads((DEVICES / f"{name}.json").read_text(encoding="utf-8"))


def test_like_takes_the_siblings_rules_and_its_own_identity():
    ov = overlay.load(str(OVERLAYS / "port_03720.yaml"))
    base = overlay.load(str(OVERLAYS / "port_u2210.yaml"))
    assert (ov.ip, ov.id, ov.versions) == ("PORT", "03720", ["4a0"])
    assert set(ov.views[""].registers) == set(base.views[""].registers)
    assert ov.sha1 != base.sha1


def test_like_drops_modes_and_corrects_a_selector():
    ov = overlay.load(str(OVERLAYS / "sercom_03715.yaml"))
    assert "USART_EXT" not in ov.views and "USART_INT" in ov.views
    assert ov.mode_values == {"USART_INT": 1}


def test_like_overrides_one_register_of_a_mode():
    ov = overlay.load(str(OVERLAYS / "rtc_03608_pic32c.yaml"))
    assert ov.variant == "pic32c"
    assert ov.views["MODE2"].registers["ALARM"].sync is None
    assert ov.views["MODE2"].registers["CLOCK"].sync is not None


def test_like_keeps_no_fuse_sources_of_the_sibling():
    """Fuses are the device's: WDT U2251's are in a row the PIC32CK lacks."""
    assert overlay.load(str(OVERLAYS / "wdt_u2251.yaml")).views[""].reset_from
    assert not overlay.load(str(OVERLAYS / "wdt_03611.yaml")).views[""].reset_from


@pytest.mark.parametrize("text, message", [
    ("like: nothing.yaml\n", "no overlay"),
    ("like: port_u2210.yaml\ndrop_modes: [NONE]\n", "drop_modes"),
])
def test_like_refuses(tmp_path, text, message):
    shutil.copy(OVERLAYS / "port_u2210.yaml", tmp_path)
    path = tmp_path / "port_09999.yaml"
    path.write_text('ip: PORT\nid: "09999"\nversions: ["1"]\n' + text,
                    encoding="utf-8")
    with pytest.raises(OverlayError, match=message):
        overlay.load(str(path))


@pytest.mark.parametrize("name", CK + CZ)
def test_no_nvm_rows_at_0x00800000(name):
    assert device(name)["nvm_rows"]["base"] == 0x0A000000


@pytest.mark.parametrize("name, key, rev", [
    (CK[0], "cm33_rev", 0), (CK[1], "cm33_rev", 0), (CZ[0], "cm7_rev", 0x101),
])
def test_core(name, key, rev):
    assert device(name)["core"][key] == rev


@pytest.mark.parametrize("name, secure", [(CK[0], False), (CK[1], True)])
def test_ck_security_and_no_sau(name, secure):
    """GC: no TrustZone; SG: TrustZone with an IDAU and no SAU (the ATDFs'
    __SEC_ENABLED and __SAU_PRESENT; DS60001795H)"""
    core = device(name)["core"]
    assert (core["secure"], core["sau_regions"]) == (secure, 0)


def test_serial_is_the_unique_id_in_cal_otp():
    data = yaml.safe_load((ROOT / "profiles" / f"{CZ[0]}.yaml").read_text(
        encoding="utf-8"))
    assert data["nvm_rows"]["serial_addrs"][0] == 0x0A007000 + 0x1E0


def test_the_jh01_rtc_is_not_the_variant():
    """3a1 stays as it was: the variant lists only the PIC32CK/CZ's 3b0."""
    jh01 = {i["name"]: i for i in device("pic32cm5164jh01100")["instances"]}
    ck = {i["name"]: i for i in device(CK[0])["instances"]}
    assert jh01["RTC"]["ip_id"] == "03608"
    assert ck["RTC"]["ip_id"] == "03608_pic32c"


def test_the_ck_status_has_the_lock_bit_its_image_polls():
    """Not in the data sheet or the ATDF: see overlays/oscctrl_03718.yaml."""
    ov = overlay.load(str(OVERLAYS / "oscctrl_03718.yaml"))
    assert ov.views[""].registers["STATUS"].extra_fields == {
        "PLL0LOCK": (24, 1)}


# PIC32CM SG00/GC00: the PIC32CK's peripherals behind a Cortex-M23
CM = ("pic32cm5112sg00100", "pic32cm5112gc00100")


def ip_of(name, module):
    return next(v for v in device(name)["ips"].values()
                if v["module"] == module)


@pytest.mark.parametrize("name", CM)
def test_sercom_modes_take_the_modelled_names(name):
    """The ATDF's USART and SPI modes (mask 6) are USART_INT 1 and SPIM 3."""
    views = {v["mode"]: v["value"] for v in ip_of(name, "SERCOM")["views"]}
    assert views == {"USART_INT": 1, "SPIM": 3, "I2CS": 4, "I2CM": 5}
    inst = {i["name"]: i for i in device(name)["instances"]}
    assert inst["SERCOM4"]["ip_id"] == "03715_cm"


def test_the_ck_sercom_is_not_the_variant():
    inst = {i["name"]: i for i in device(CK[0])["instances"]}
    assert inst["SERCOM5"]["ip_id"] == "03715"


@pytest.mark.parametrize("name", CM)
def test_mclk_intflag_reads_back(name):
    """The ATDF says rw=W; the data sheet (23.4.2.3) reads CKRDY."""
    regs = {r["name"]: r for r in ip_of(name, "MCLK")["views"][0]["registers"]}
    assert regs["INTFLAG"]["access"] == "W"
    assert "WRITE_ONLY" not in regs["INTFLAG"]["flags"]
    assert regs["INTFLAG"]["reset"] == 1


@pytest.mark.parametrize("name", CM)
def test_gclk_generator_0_runs_from_the_dfll(name):
    regs = {r["name"]: r for r in ip_of(name, "GCLK")["views"][0]["registers"]}
    assert ip_of(name, "GCLK")["overlay"]["file"] == "overlays/gclk_03588.yaml"
    assert regs["GENCTRL"]["count"] == 12
    view = ip_of(name, "GCLK")["views"][0]
    assert {"key": "GENCTRL[0]", "offset": 0x20, "size": 4,
            "value": 0x105} in view["reset_overrides"]


@pytest.mark.parametrize("name, sec", [(CM[0], True), (CM[1], False)])
def test_cm_core(name, sec):
    core = device(name)["core"]
    assert (core["cm23_rev"], core["secure"]) == (0, sec)
    assert core["sau_regions"] == 0         # __SAUREGION_PRESENT 0
    assert device(name)["nvm_rows"]["base"] == 0x0A000000


@pytest.mark.parametrize("name", CM)
def test_tcc0_and_tcc1_share_a_channel(name):
    """GCLK_ID_TCC01: without it TCC0 had no clock and never counted."""
    inst = {i["name"]: i for i in device(name)["instances"]}
    assert inst["TCC0"]["gclk_core"] == inst["TCC1"]["gclk_core"] == 25
    assert inst["TCC2"]["gclk_core"] == 26

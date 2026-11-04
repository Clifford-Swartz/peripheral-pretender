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

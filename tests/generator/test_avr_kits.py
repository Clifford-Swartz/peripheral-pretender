# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The 8-bit AVR chips: one overlay for several ids, data sheet resets over the
ATDF, odd-sized blocks, and where each waveform output lands."""

import os
from pathlib import Path

import pytest

from gen_support import OVERLAYS, ROOT
from mchpgen import atdf, avrgen, device, overlay, profile

PACKS = Path(os.environ.get("PP_PACKS", Path.home() / ".mchp_packs"))


def built(path: str):
    file = PACKS / "Microchip" / path
    if not file.is_file():
        pytest.skip(f"{file} not fetched")
    dev = atdf.parse(str(file))
    prof = profile.load(str(ROOT / "profiles" / f"{dev.name.lower()}.yaml"))
    return device.build(dev, overlay.load_dir(str(OVERLAYS)), prof)


def regs(ds, ip: str) -> dict:
    return {r.name: r for r in ds.ips[ip].views[0].regs}


def test_one_overlay_serves_the_families():
    overlays = overlay.load_dir(str(OVERLAYS))
    usart = overlays[("USART", "uart_autobd_v4")]
    assert overlays[("USART", "I2108")] is usart
    assert "I2108" in usart.also_ids


def test_tiny_main_clock_resets_as_the_data_sheet_says():
    """ATtiny3216/17 data sheet 10.5.2: 0x11; the ATDF says 0x00."""
    ds = built("ATtiny_DFP/3.4.278/atdf/ATtiny3217.atdf")
    assert regs(ds, "CLKCTRL")["MCLKCTRLB"].reset == 0x11


def test_tiny_blocks_sit_back_to_back():
    ds = built("ATtiny_DFP/3.4.278/atdf/ATtiny3217.atdf")
    inst = {i.name: i for i in ds.instances}
    assert inst["FUSE"].base + inst["FUSE"].slot_size == inst["LOCKBIT"].base


@pytest.mark.parametrize("path, instance, index, pads", [
    # A number in the group and the function naming a port
    ("AVR-Dx_DFP/2.8.343/atdf/AVR128DA48.atdf", "TCA0", 0, {(0, 0), (1, 8)}),
    # "WO" with an index and TCA_ALTn
    ("ATmega_DFP/3.6.299/atdf/ATmega4809.atdf", "TCA0", 5, {(5, 45)}),
    # One bit per output in PORTMUX.CTRLC
    ("ATtiny_DFP/3.4.278/atdf/ATtiny3217.atdf", "TCA0", 3, {(0, 3), (1, 19)}),
])
def test_waveform_routes(path, instance, index, pads):
    routes = avrgen._routes(built(path))
    found = {(value, pad) for name, n, _, _, value, pad in routes
             if name == instance and n == index}
    assert pads <= found

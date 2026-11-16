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


AVR8X_ATDFS = [
    "ATmega_DFP/3.6.299/atdf/ATmega4809.atdf",
    "ATtiny_DFP/3.4.278/atdf/ATtiny1607.atdf",
    "ATtiny_DFP/3.4.278/atdf/ATtiny3217.atdf",
    "ATtiny_DFP/3.4.278/atdf/ATtiny3227.atdf",
    "ATtiny_DFP/3.4.278/atdf/ATtiny817.atdf",
    "AVR-Dx_DFP/2.8.343/atdf/AVR128DA48.atdf",
    "AVR-Dx_DFP/2.8.343/atdf/AVR128DB48.atdf",
    "AVR-Dx_DFP/2.8.343/atdf/AVR64DD32.atdf",
    "AVR-Ex_DFP/2.8.189/atdf/AVR64EA48.atdf",
    "AVR-Lx_DFP/1.4.50/atdf/AVR32LA32.atdf",
    "AVR-Sx_DFP/1.2.26/atdf/AVR32SD32.atdf",
]


@pytest.mark.parametrize("path", AVR8X_ATDFS)
def test_every_avr8x_device_has_ccp_registers(path):
    """Each data sheet protects the main clock (MCLKCTRLA/B) with IOREG and
    NVMCTRL.CTRLA with SPM; the profile's names resolve to addresses."""
    ds = built(path)
    ccp = {(addr, key): mask for addr, mask, key in avrgen._ccp_regs(ds)}
    clk = next(i for i in ds.instances if i.module == "CLKCTRL").base
    nvm = next(i for i in ds.instances if i.module == "NVMCTRL").base
    assert ccp[(clk, "IOREG")] == ccp[(clk + 1, "IOREG")] == 0xFF
    assert ccp[(nvm, "SPM")] == 0xFF
    assert ".nccp_regs = " in avrgen.device_header(ds)


def test_ccp_fields_and_bytes():
    """Only some bits: CPUINT.CTRLA IVSEL|CVT, WDT.STATUS LOCK (DS40002324
    15.5.1, 21.5.2); AVR DA NVMCTRL.CTRLB all but FLMAP (DS40002183B
    10.5.2); a 16-bit register is one entry a byte (AVR SD ERRCTRL.ESFTEST)"""
    ea = {(a, k): m for a, m, k in avrgen._ccp_regs(
        built("AVR-Ex_DFP/2.8.189/atdf/AVR64EA48.atdf"))}
    assert ea[(0x0110, "IOREG")] == 0x60 and ea[(0x0101, "IOREG")] == 0x80
    da = built("AVR-Dx_DFP/2.8.343/atdf/AVR128DA48.atdf")
    nvm = next(i for i in da.instances if i.module == "NVMCTRL").base
    da_ccp = {(a, k): m for a, m, k in avrgen._ccp_regs(da)}
    assert da_ccp[(nvm + 1, "IOREG")] == 0x87
    sd = built("AVR-Sx_DFP/1.2.26/atdf/AVR32SD32.atdf")
    reg = next(r for g in sd.device.modules["ERRCTRL"].groups.values()
               for r in g.registers if r.name == "ESFTEST")
    base = next(i for i in sd.instances if i.module == "ERRCTRL").base
    sd_ccp = {a for a, _, _ in avrgen._ccp_regs(sd)}
    assert {base + reg.offset + n for n in range(reg.size)} <= sd_ccp


def test_ccp_names_are_checked(tmp_path):
    """A register the ATDF does not have stops the generator"""
    src = ROOT / "profiles" / "avr64ea48.yaml"
    bad = tmp_path / "avr64ea48.yaml"
    bad.write_text(src.read_text() + "    - CLKCTRL.MCLKLOCK\n")
    file = PACKS / "Microchip" / "AVR-Ex_DFP/2.8.189/atdf/AVR64EA48.atdf"
    if not file.is_file():
        pytest.skip(f"{file} not fetched")
    dev = atdf.parse(str(file))
    ds = device.build(dev, overlay.load_dir(str(OVERLAYS)),
                      profile.load(str(bad)))
    with pytest.raises(ValueError, match="MCLKLOCK"):
        avrgen._ccp_regs(ds)

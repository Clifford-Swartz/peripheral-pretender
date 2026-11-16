# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""PIC16 SFRs on qemu-system-pic16 as the generated tables describe them:
bits the data sheet says read as 1, and SFRs that share an address.

Each chip is held at reset (-S) with a sleep image; the data space is read
over QMP (xp), as tests/test_pic16_cpu.py does.
"""

from __future__ import annotations

import pytest

from tests.test_pic16_cpu import DATA, Qmp
from tools.pp_accept.tiny import sleep_image

pytestmark = pytest.mark.qemu


@pytest.fixture(scope="module")
def pic16_qemu():
    from tools.pp.qemu import QemuNotFound, find_qemu
    try:
        return find_qemu(target="pic16")
    except QemuNotFound as e:
        pytest.skip(str(e))


@pytest.fixture(scope="module")
def image(tmp_path_factory):
    path = tmp_path_factory.mktemp("pic16") / "sleep.elf"
    path.write_bytes(sleep_image(None, avr=False, target="pic16"))
    return path


def machine(chip: str) -> str:
    """The Curiosity Nano of @chip, its facts as properties."""
    from tools.pp import kits
    return kits.expand(f"{chip}-cnano")


@pytest.mark.parametrize("chip, addr, value", [
    # PIC16(L)F15356/75/76/85/86 data sheet DS40001866B, Register 14-34
    # TRISE and Table 4-11 note 3: bit 3 "Unimplemented, read as '1'"; the
    # POR value ---- 1111
    ("pic16f15376", 0x16, 0x0F),
    # NVMADRH<7>, unimplemented, POR 1 in the EDC (PIC16F15276.PIC)
    ("pic16f15276", 0x81B, 0x80),
])
def test_unimplemented_bit_reads_1(pic16_qemu, image, chip, addr, value):
    q = Qmp(pic16_qemu, image, machine(chip))
    try:
        assert q.read(DATA + addr, 1)[0] == value
    finally:
        q.close()


def test_crc_registers(pic16_qemu, image, tmp_path):
    """PIC16F17146: CRCOUT, CRCSHIFT and CRCXOR share 0x1C9E-0x1CA1
    (PIC16F17126/46 data sheet DS40002343, 19.6.1 and 19.15); CRCCON0
    resets to 0, SETUP = 00: CRCOUT. The address is an SFR, not a hole."""
    log = tmp_path / "qemu.log"
    q = Qmp(pic16_qemu, image, machine("pic16f17146"),
            extra=("-d", "unimp,guest_errors", "-D", str(log)))
    try:
        for addr in range(0x1C9E, 0x1CA2):
            q.read(DATA + addr, 1)
    finally:
        q.close()
    text = log.read_text(encoding="utf-8", errors="replace")
    assert "nothing there" not in text
    for name in ("CRCOUTL", "CRCOUTH", "CRCOUTU", "CRCOUTT"):
        assert f"sfr.{name}: read 0x00, not modelled" in text

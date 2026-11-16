# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The INTFLAG bits behind each NVIC line of an instance with several
(mchpgen/irqlines.py), against the data sheets' interrupt line mapping."""

from mchpgen import irqlines


def _inst(ds_all, device, name):
    d = next(d for d in ds_all if d.device.name == device)
    return d.instance(name)


def _masks(ds_all, device, name):
    i = _inst(ds_all, device, name)
    return i.irq_masks, i.irq_masks_from


def test_line_names_settle_the_split(ds_all):
    # DS60001513 11.2.2: ADC_OTHER is OVERRUN and WINMON, ADC_RESRDY RESRDY
    assert _masks(ds_all, "ATSAML10E16A", "ADC") == ([0xFFFFFFFE, 0x1], "names")
    # DS60001507 10.2.2: TCC0_OTHER is CNT..UFS, TCC0_MCx MCx (bit 16 + x)
    masks, how = _masks(ds_all, "ATSAME54P20A", "TCC0")
    assert how == "names"
    assert masks[1:] == [1 << (16 + x) for x in range(6)]
    assert masks[0] == 0xFFFFFFFF & ~(0x3F << 16)
    # DAC_EMPTY_0/1, DAC_RESRDY_0/1; DAC_OTHER the underruns and overruns
    masks, _ = _masks(ds_all, "ATSAME54P20A", "DAC")
    assert masks == [0xFFFFFFC3, 0x4, 0x8, 0x10, 0x20]
    # PDEC_MC0/MC1 at bits 4 and 5
    assert _masks(ds_all, "ATSAME54P20A", "PDEC")[0] == [0xFFFFFFCF, 0x10, 0x20]


def test_overlays_settle_what_the_names_do_not(ds_all):
    # DS60001507 10.2.2: NVMCTRL_1 is the SmartEEPROM flags, SUPC_BODDET
    # BOD33DET
    assert _masks(ds_all, "ATSAME54P20A", "NVMCTRL") == ([0xFF, 0x700],
                                                         "overlay")
    assert _masks(ds_all, "ATSAME54P20A", "SUPC") == ([0xFFFFFFFD, 0x2],
                                                      "overlay")
    # PIC32CM SG00 data sheet 11.4: DFS/ERR/FAULTx/OVF/UFS, CNT/TRG, MC0, MC1
    masks, how = _masks(ds_all, "PIC32CM5112SG00100", "TCC0")
    assert how == "overlay"
    assert masks[1:] == [0x6, 1 << 16, 1 << 17]
    assert masks[0] & 0xFC09 == 0xFC09 and not masks[0] & 0x30006


def test_numbered_lines_keep_the_old_split(ds_all):
    """SERCOM and EIC were right: bit k on line k, the rest on OTHER (or on
    the highest numbered line)."""
    for device, name in (("ATSAME54P20A", "SERCOM0"), ("ATSAML10E16A", "EIC")):
        i = _inst(ds_all, device, name)
        assert i.irq_masks == irqlines.default_masks(i.nirqs), (device, name)
    # EXTINT_15 is bit 15 alone: INTFLAG has no bit above it
    assert _masks(ds_all, "ATSAME54P20A", "EIC")[0] == [1 << k
                                                        for k in range(16)]
    # PIC32CZ SERCOMn_6, _5, _0.._4: ERROR (bit 7) with bit 6 on _6
    assert _masks(ds_all, "PIC32CZ8110CA90208", "SERCOM0")[0] == [
        0xFFFFFFC0, 0x20, 0x1, 0x2, 0x4, 0x8, 0x10]
    # PIC32CK SERCOMn_56, _0.._4: RXBRK and up on _56
    assert _masks(ds_all, "PIC32CK2051SG01144", "SERCOM0")[0] == [
        0xFFFFFFE0, 0x1, 0x2, 0x4, 0x8, 0x10]


def test_evsys_lines_are_channel_masks(ds_all):
    """EVSYS lines are raised by channels: masks over INTSTATUS (bit n is
    channel n), from each data sheet's interrupt line mapping."""
    one_each = [1 << n for n in range(12)]
    # PIC32CM SG00/GC00 data sheet 11.4: EVSYS_EVD0..11, EVDn/OVRn
    for dev in ("PIC32CM5112SG00100", "PIC32CM5112GC00100"):
        assert _masks(ds_all, dev, "EVSYS") == (one_each, "overlay"), dev
    # DS60001749L Table 10-2: channel n = 0..11; 12-31 asynchronous only
    for dev in ("PIC32CZ8110CA80208", "PIC32CZ8110CA90208",
                "PIC32CZ4010CA91208"):
        assert _masks(ds_all, dev, "EVSYS") == (one_each, "overlay"), dev
    # DS60001615 11.2.2: EVSYS_0..7, then EVSYS_NSCHK (no channel) on LS
    assert _masks(ds_all, "PIC32CM5164LE00100", "EVSYS") == (
        one_each[:8], "overlay")
    for dev in ("PIC32CM5164LS00100", "PIC32CM5164LS00048",
                "PIC32CM5164LS60100"):
        assert _masks(ds_all, dev, "EVSYS") == (one_each[:8] + [0],
                                                "overlay"), dev
    # DS60001513 11.2.2: EVSYS_0..3, EVSYS_NSCHK; channels 4-7 none
    assert _masks(ds_all, "ATSAML10E16A", "EVSYS") == (
        one_each[:4] + [0], "overlay")
    # WBZ35x 9.2.2, PIC32WM-BZ6 10.2.2: EVSYS_0_3 and EVSYS_4_11
    for dev in ("WBZ351", "WBZ451", "PIC32WM_BZ6204"):
        assert _masks(ds_all, dev, "EVSYS") == ([0xF, 0xFF0], "overlay"), dev
    # DS60001507 10.2.2, DS60001795H Table 10-2: EVSYS_0..3, EVSYS_OTHER
    for dev in ("ATSAME54P20A", "PIC32CK2051GC01144"):
        assert _masks(ds_all, dev, "EVSYS") == (
            one_each[:4] + [0xFFFFFFF0], "names"), dev


def test_every_overlay_layout_is_used(ds_all, overlays):
    """A layout that matches no instance is a typo or a stale line name."""
    used = set()
    for d in ds_all:
        for i in d.instances:
            if i.nirqs < 2 or not i.ip or not i.ip.overlay:
                continue
            ov = i.ip.overlay
            names = {irqlines._suffix(l.name, i.name, i.module)
                     for l in d.irqs if i.irq <= l.index < i.irq + i.nirqs}
            for n, layout in enumerate(ov.irq_lines):
                if all(k in names for k in layout):
                    used.add((ov.file, n))
    for ov in overlays.values():
        for n, _ in enumerate(ov.irq_lines):
            assert (ov.file, n) in used, (ov.file, n)


def test_an_unsettled_layout_keeps_the_old_rule(ds_all):
    # PIC32CZ FCR_ECCERR/_CRC_FAULT name no INTFLAG field
    masks, how = _masks(ds_all, "PIC32CZ8110CA90208", "FCR")
    assert how == "default" and masks == irqlines.default_masks(2)

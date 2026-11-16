# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""An instance with several NVIC lines raises the line the data sheet's
interrupt line mapping gives each INTFLAG flag. The generator works the
split out of the line names (ADC_OTHER/ADC_RESRDY, TCC0_OTHER/TCC0_MC0..)
and the IP overlays (generator/mchpgen/irqlines.py); pp-qemu's generic
block raised bit k on line k, which put the SAM L10's RESRDY on ADC_OTHER
and the SAM E54's MC0 on TCC0_MC5.

Each test raises a flag through the registers, with its interrupt enabled,
and reads the NVIC's pending bits (ISPR) of the instance's lines."""

import pytest

from tools.pp_accept import sweep

NVIC_ISPR = 0xE000E200

# SAM L10 (DS60001513 11.2.2): ADC_OTHER 37 (OVERRUN, WINMON), ADC_RESRDY 38
L10_GCLK = 0x40001C00
L10_ADC = 0x42001C00
L10_ADC_GCLK = 16
L10_ADC_OTHER = 37

# SAM E54 (DS60001507 10.2.2)
E54_GCLK = 0x40001C00
E54_SUPC = 0x40001800
E54_SUPC_OTHER = 8          # BOD33RDY, B33SRDY, VREGRDY, VCORERDY; 9: BOD33DET
E54_NVMCTRL = 0x41004000
E54_NVMCTRL_0 = 29          # DONE..SUSP; 30: SEESFULL, SEESOVF, SEEWRC
E54_TCC0 = 0x41016000
E54_TCC0_GCLK = 25
E54_TCC0_OTHER = 85         # 86..91: MC0..MC5
E54_DAC = 0x43002400
E54_DAC_OTHER = 123         # 124, 125: EMPTY0, EMPTY1; 126, 127: RESRDY0, 1

# PIC32CZ CA90 (ATDF captions): OSCCTRL_FAIL 5, _XOSCRDY 6, _DFLLRDY 7,
# _OTHER 8 (the other DFLL flags), _LOCK 9; OSC32KCTRL_FAIL 10, _RDY 11
CZ_OSCCTRL = 0x44040000
CZ_OSCCTRL_FAIL = 5
CZ_OSC32KCTRL = 0x44042000
CZ_OSC32KCTRL_FAIL = 10

# PIC32CZ CA90 (ATDF captions): SERCOM0_6 55 (ERROR), _5 56 (RXBRK),
# _0.._4 57..61 (DRE, TXC, RXC, RXS, CTSIC)
CZ_SERCOM0 = 0x46000000
CZ_SERCOM0_6 = 55

# EVSYS: (EVSYS base, first line, lines). A channel's EVD/OVR raise
# PIC32CM SG00/GC00 (data sheet 11.4): EVSYS_EVD0..11, 48-59, one each
# PIC32CZ CA8x/CA9x (DS60001749L Table 10-2): EVSYS_0..11, 43-54, one each;
#   channels 12-31 are asynchronous only
# PIC32CM LE00 (DS60001615 11.2.2): EVSYS_0..7, 21-28, one each
# WBZ45x (PIC32CX-BZ3/WBZ35x 9.2.2, PIC32WM-BZ6 10.2.2 data sheets):
#   EVSYS_0_3 8 (channels 0-3), EVSYS_4_11 9 (channels 4-11)
# SAM E54 (DS60001507 10.2.2): EVSYS_0..3 36-39, EVSYS_OTHER 40 (4-11)
EVSYS = {
    "pic32cm-gc00-cpro": (0x44806000, 48, 12),
    "pic32cz-ca80-cultra": (0x44860000, 43, 12),
    "pic32cm-le00-cpro": (0x42000000, 21, 8),
    "wbz451-curiosity": (0x41006000, 8, 2),
    "same54-xpro": (0x4100E000, 36, 5),
}


def pending(q, first: int, n: int) -> list[int]:
    """The lines of first..first + n - 1 the NVIC has pending."""
    out = []
    for line in range(first, first + n):
        word = q.read(NVIC_ISPR + 4 * (line // 32), 4)
        if word >> (line % 32) & 1:
            out.append(line)
    return out


@pytest.fixture
def qtest(kit_qemu):
    started = []

    def start(machine: str):
        kit_qemu(machine)
        q = sweep.QTest(machine)
        started.append(q)
        return q
    yield start
    for q in started:
        q.proc.kill()
        q.close()


@pytest.mark.qemu
def test_l10_adc_result_ready_raises_adc_resrdy(qtest):
    q = qtest("saml10-xpro")
    q.write(L10_GCLK + 0x80 + 4 * L10_ADC_GCLK, 4, 0x40)  # PCHCTRL: GEN0 CHEN
    q.write(L10_ADC + 0x05, 1, 0x03)        # INTENSET: RESRDY, OVERRUN
    q.write(L10_ADC + 0x00, 1, 0x02)        # CTRLA.ENABLE
    q.step(50_000)                          # the analog start-up
    q.write(L10_ADC + 0x18, 1, 0x02)        # SWTRIG.START
    q.step(1_000_000)
    assert q.read(L10_ADC + 0x06, 1) == 0x01, "RESRDY alone"
    assert pending(q, L10_ADC_OTHER, 2) == [L10_ADC_OTHER + 1]
    # A second result before RESULT is read: OVERRUN, on ADC_OTHER
    q.write(L10_ADC + 0x18, 1, 0x02)
    q.step(1_000_000)
    assert q.read(L10_ADC + 0x06, 1) == 0x03, "RESRDY and OVERRUN"
    assert pending(q, L10_ADC_OTHER, 2) == [L10_ADC_OTHER, L10_ADC_OTHER + 1]


@pytest.mark.qemu
def test_e54_tcc_match_raises_its_mc_line_and_overflow_other(qtest):
    q = qtest("same54-xpro")
    q.write(E54_GCLK + 0x80 + 4 * E54_TCC0_GCLK, 4, 0x40)  # GEN0 (DFLL48M)
    q.write(E54_TCC0 + 0x40, 4, 4800)       # PER: 100 us at 48 MHz
    q.write(E54_TCC0 + 0x44, 4, 480)        # CC0: 10 us
    q.write(E54_TCC0 + 0x28, 4, 1 << 16 | 1)   # INTENSET: MC0, OVF
    q.write(E54_TCC0 + 0x00, 4, 0x02)       # CTRLA.ENABLE
    q.step(30_000)
    flags = q.read(E54_TCC0 + 0x2C, 4)
    assert flags & 1 << 16 and not flags & 1, "MC0, no OVF yet"
    assert pending(q, E54_TCC0_OTHER, 7) == [E54_TCC0_OTHER + 1]
    q.step(100_000)
    assert q.read(E54_TCC0 + 0x2C, 4) & 1, "OVF"
    assert pending(q, E54_TCC0_OTHER, 7) == [E54_TCC0_OTHER,
                                             E54_TCC0_OTHER + 1]


@pytest.mark.qemu
def test_e54_dac_buffer_0_empty_raises_dac_empty_0(qtest):
    q = qtest("same54-xpro")
    q.write(E54_DAC + 0x05, 1, 0x04)        # INTENSET: EMPTY0
    q.write(E54_DAC + 0x00, 1, 0x02)        # CTRLA.ENABLE: both buffers empty
    assert q.read(E54_DAC + 0x06, 1) & 0x0C == 0x0C
    assert pending(q, E54_DAC_OTHER, 5) == [E54_DAC_OTHER + 1]


@pytest.mark.qemu
def test_e54_supc_regulator_ready_raises_supc_other(qtest):
    q = qtest("same54-xpro")
    q.write(E54_SUPC + 0x04, 4, 1 << 8)     # INTENSET: VREGRDY
    q.write(E54_SUPC + 0x18, 4, q.read(E54_SUPC + 0x18, 4))  # VREG
    assert q.read(E54_SUPC + 0x08, 4) & 1 << 8
    assert pending(q, E54_SUPC_OTHER, 2) == [E54_SUPC_OTHER]


@pytest.mark.qemu
def test_e54_nvmctrl_programming_error_raises_nvmctrl_0(qtest):
    q = qtest("same54-xpro")
    q.write(E54_NVMCTRL + 0x0E, 2, 1 << 2)  # INTENSET: PROGE
    q.write(E54_NVMCTRL + 0x04, 2, 0x0000)  # CTRLB without the key: PROGE
    assert q.read(E54_NVMCTRL + 0x10, 2) & 1 << 2
    assert pending(q, E54_NVMCTRL_0, 2) == [E54_NVMCTRL_0]


@pytest.mark.qemu
def test_cz_dfll_ready_raises_oscctrl_dfllrdy(qtest):
    q = qtest("pic32cz-ca90-cultra")
    q.write(CZ_OSCCTRL + 0x08, 4, 1 << 8)   # INTENSET: DFLLRDY
    q.write(CZ_OSCCTRL + 0x2C, 4, 0x00)     # DFLLCTRLA: off,
    q.step(100_000)
    q.write(CZ_OSCCTRL + 0x2C, 4, 0x82)     # and on again
    q.step(1_000_000)
    assert q.read(CZ_OSCCTRL + 0x0C, 4) == 1 << 8, "DFLLRDY alone"
    assert pending(q, CZ_OSCCTRL_FAIL, 5) == [CZ_OSCCTRL_FAIL + 2]


@pytest.mark.qemu
def test_cz_xosc32k_ready_raises_osc32kctrl_rdy(qtest):
    q = qtest("pic32cz-ca90-cultra")
    q.write(CZ_OSC32KCTRL + 0x04, 4, 0x01)  # INTENSET: XOSC32KRDY
    q.write(CZ_OSC32KCTRL + 0x1C, 4,
            q.read(CZ_OSC32KCTRL + 0x1C, 4) | 0x02)   # XOSC32K.ENABLE
    q.step(1_000_000)
    assert q.read(CZ_OSC32KCTRL + 0x08, 4) & 0x01, "XOSC32KRDY"
    assert pending(q, CZ_OSC32KCTRL_FAIL, 2) == [CZ_OSC32KCTRL_FAIL + 1]


@pytest.mark.qemu
def test_cz_sercom_dre_stays_on_sercom_0(qtest):
    """PIC32CZ SERCOM lines start with _6 and _5: DRE is bit 0 and line _0,
    the third. The SoC used to reorder the lines itself; the generated
    split must keep it. (The PIC32CK has the same order from _56, but its
    Cortex-M33 shows qtest only the Non-secure NVIC.)"""
    q = qtest("pic32cz-ca90-cultra")
    q.write(CZ_SERCOM0 + 0x16, 1, 0x01)     # INTENSET: DRE
    q.write(CZ_SERCOM0 + 0x04, 4, 3 << 16)  # CTRLB: TXEN, RXEN
    q.write(CZ_SERCOM0 + 0x00, 4, 0x06)     # CTRLA: USART_INT, ENABLE
    q.step(100_000)
    assert q.read(CZ_SERCOM0 + 0x18, 1) & 0x01, "DRE"
    assert pending(q, CZ_SERCOM0_6, 7) == [CZ_SERCOM0_6 + 2]


def evsys_event_lines(q, machine: str, ch: int) -> list[int]:
    """A software event on channel @ch, resynchronized with its EVD
    interrupt enabled: the instance's lines (0..) that go pending."""
    base, first, n = EVSYS[machine]
    chan = base + 0x20 + 8 * ch
    q.write(chan, 4, 1 << 8 | 1 << 10)      # CHANNEL: PATH resync, rising
    q.write(chan + 5, 1, 0x02)              # CHINTENSET: EVD
    q.write(base + 0x04, 4, 1 << ch)        # SWEVT
    q.step(1_000)
    assert q.read(chan + 6, 1) & 0x02, f"channel {ch} EVD"
    return [line - first for line in pending(q, first, n)]


@pytest.mark.qemu
@pytest.mark.parametrize("machine, ch, want", [
    ("pic32cm-gc00-cpro", 5, [5]),          # EVSYS_EVD5, not EVSYS_EVD4
    ("pic32cm-gc00-cpro", 11, [11]),
    ("pic32cz-ca80-cultra", 5, [5]),        # EVSYS_5, not EVSYS_4
    ("pic32cz-ca80-cultra", 11, [11]),
    ("pic32cz-ca80-cultra", 12, []),        # no line: asynchronous only
    ("wbz451-curiosity", 2, [0]),           # EVSYS_0_3
    ("wbz451-curiosity", 5, [1]),           # EVSYS_4_11
    ("pic32cm-le00-cpro", 5, [5]),          # EVSYS_5 (was right)
    ("same54-xpro", 5, [4]),                # EVSYS_OTHER (was right)
])
def test_evsys_channel_raises_its_line(qtest, machine, ch, want):
    q = qtest(machine)
    assert evsys_event_lines(q, machine, ch) == want


# CHANNEL.PATH. U2504 (DS60001615L, ATDFs of the SAM D5x/E5x, L1x, WBZ):
# 0 synchronous, 1 resynchronized, 2 asynchronous. EVSYS 03601 has no
# synchronous path: 0 asynchronous, 1 resynchronized (DS60001749L PIC32CZ,
# DS60001795H PIC32CK, DS60001921A PIC32CM SG00/GC00). An asynchronous
# channel raises no interrupt and its CHINTFLAG.EVD stays zero.
EVSYS["pic32ck-gc01-cultra"] = (0x4480E000, 39, 5)


@pytest.mark.qemu
@pytest.mark.parametrize("machine, path, evd", [
    ("pic32cz-ca80-cultra", 0, False),      # asynchronous
    ("pic32cm-gc00-cpro", 0, False),        # asynchronous
    ("pic32ck-gc01-cultra", 0, False),      # asynchronous
    ("pic32cz-ca80-cultra", 1, True),       # resynchronized
    ("pic32cm-le00-cpro", 0, True),         # synchronous
    ("pic32cm-le00-cpro", 2, False),        # asynchronous
    ("same54-xpro", 0, True),               # synchronous
])
def test_evsys_path_decides_the_event_flag(qtest, machine, path, evd):
    q = qtest(machine)
    base, first, n = EVSYS[machine]
    ch = 2
    chan = base + 0x20 + 8 * ch
    q.write(chan, 4, path << 8 | 1 << 10)   # CHANNEL: PATH, EDGSEL rising
    q.write(chan + 5, 1, 0x03)              # CHINTENSET: EVD, OVR
    q.write(base + 0x04, 4, 1 << ch)        # SWEVT
    q.step(1_000)
    assert bool(q.read(chan + 6, 1) & 0x02) == evd, "CHINTFLAG.EVD"
    assert bool(pending(q, first, n)) == evd, "EVSYS line"

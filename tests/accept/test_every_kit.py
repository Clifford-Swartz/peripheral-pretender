# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Every kit, with no compiler and no image from anywhere else: it sleeps, its
registers do what the chip's tables say, and random writes cannot bring it
down. hello never sleeps and never touches most of a chip, which is how nine
kits could pass it and die on their first WFI.

The findings a person has read are in acceptance/known/sweep.yaml. Anything
else, or a rule that no longer explains anything, fails here."""

import json
from pathlib import Path

import pytest

from tools.pp_accept import fleet, sweep, tiny

ROOT = Path(__file__).resolve().parents[2]
KNOWN = ROOT / "acceptance" / "known" / "sweep.yaml"
SEED = 7                # fixed: a failure here repeats
WRITES = 4000


@pytest.fixture(scope="module")
def registers(kit_qemu):
    kit_qemu("samd21-xpro")
    kit_qemu("avr64ea48-cnano")
    return sweep.run(writes=0, jobs=8, kinds=("reset", "mask"))


@pytest.mark.qemu
def test_every_kit_survives_a_sleep(kit_qemu):
    kit_qemu("samd21-xpro")
    kit_qemu("avr64ea48-cnano")
    died, skipped = tiny.every_kit()
    assert not died
    assert skipped == ["pykit"]         # stock CircuitPython: no hello


@pytest.mark.qemu
def test_every_register_is_explained(registers):
    rules = sweep.load_known(KNOWN)
    left = sorted({(f.kind, f.ip, f.reg, f.detail) for f in registers
                   if not sweep.explained(f, rules)})
    assert not left, f"{len(left)} new: {left[:12]}"


@pytest.mark.qemu
def test_every_rule_still_explains_something(registers):
    rules = sweep.load_known(KNOWN)
    used = {r["why"] for f in registers if (r := sweep.explained(f, rules))}
    assert not [r["why"] for r in rules if r["why"] not in used]


@pytest.mark.qemu
def test_no_register_write_brings_a_kit_down(kit_qemu):
    kit_qemu("samd21-xpro")
    kit_qemu("avr64ea48-cnano")
    found = sweep.run(seed=SEED, writes=WRITES, jobs=8, kinds=("fuzz",))
    assert not found, [(f.kind, f.board, f.detail[:200]) for f in found]


@pytest.mark.qemu
@pytest.mark.parametrize("set_on, cause", [
    (0x44000508, 0x10),                 # WDTCONSET.ON: RCON.WDTO
    (0x44000E08, 0x20),                 # DMTCONSET.ON: RCON.DMTO
])
def test_a_pic32_watchdog_says_it_reset_the_part(kit_qemu, set_on, cause):
    """RCON survives the reset it reports. Fuses erased: the longest periods."""
    RCON = 0x44000A30
    kit_qemu("wbz451-curiosity")
    q = sweep.QTest("wbz451-curiosity")
    try:
        assert not q.read(RCON, 4) & cause
        q.write(set_on, 4, 0x8000)
        q.step(1200 * 10**9)            # 2^20 ms; 2^31 cycles of a slow clock
        assert q.read(RCON, 4) & cause
    finally:
        q.proc.kill()
        q.close()


@pytest.mark.qemu
@pytest.mark.parametrize("machine, syskey, rcon, rswrst, probe, value", [
    # SYSKEY reads 1 while unlocked (the BZ3 data sheet, 22.6.3.4; the BZ
    # model's for all BZ parts), 0 after a reset
    ("wbz451-curiosity", 0x440000B0, 0x44000A30, 0x44000A40, 0x440000B0, 1),
    # PMD1.AD1MD, 0 after a reset (DS60001185H table 27-1; the EDC's map)
    ("pic32mx470-curiosity", 0x1F80F230, 0x1F80F600, 0x1F80F610,
     0x1F80F240, 1),
])
def test_a_pic32_software_reset_is_a_read_of_rswrst(kit_qemu, machine, syskey,
                                                     rcon, rswrst, probe,
                                                     value):
    """Unlock, set RSWRST.SWRST, read RSWRST: the read resets the chip and
    RCON.SWR says so (PIC32 FRM DS60001118J register 7-2; PIC32CX-BZ2
    programming specification 3.1). RSWRST itself reads 0. The WBZ451's
    tables have RSWRST write-only, and its read never got to the model."""
    SWR = 0x40
    kit_qemu(machine)
    q = sweep.QTest(machine)
    try:
        assert not q.read(rcon, 4) & SWR
        for key in (0, 0xAA996655, 0x556699AA):
            q.write(syskey, 4, key)
        if probe != syskey:
            q.write(probe, 4, value)
        assert q.read(probe, 4) == value
        q.write(rswrst, 4, 1)
        assert not q.read(rcon, 4) & SWR, "the write alone reset the chip"
        assert q.read(rswrst, 4) == 0
        assert q.read(rcon, 4) & SWR
        assert q.read(probe, 4) == 0, "no reset"
    finally:
        q.proc.kill()
        q.close()


def _scs_words(machine: str, addrs: list[int]) -> dict[int, int]:
    """Words of the CPU's view at reset (the SCS is not on the system bus
    qtest reads), by the monitor's 'x'. The first command can be lost while
    the monitor starts: a harmless one goes first."""
    import re
    import subprocess

    from tools.pp import kits
    from tools.pp.qemu import find_qemu, machine_target, qemu_env

    qemu = find_qemu(target=machine_target(machine))
    cmds = "info version\n" + "".join(f"x/1wx 0x{a:x}\n" for a in addrs)
    out = subprocess.run(
        [str(qemu), "-M", kits.expand(machine), "-S", "-display", "none",
         "-serial", "null", "-monitor", "stdio"],
        input=(cmds + "quit\n").encode(), capture_output=True, timeout=60,
        env=qemu_env()).stdout.decode("utf-8", "replace")
    return {int(a, 16): int(v, 16)
            for a, v in re.findall(r"([0-9a-f]{8}): (0x[0-9a-f]{8})", out)}


SAU_TYPE, CPUID, CPUID_NS = 0xE000EDD4, 0xE000ED00, 0xE002ED00


@pytest.mark.qemu
@pytest.mark.parametrize("machine, security", [
    # No chip here has a SAU: an IDAU, or no Security Extension. The ATDFs'
    # __SAU_PRESENT / __SAUREGION_PRESENT 0; DS60001615L 11.1.1 (LE00, LS00,
    # LS60), DS60001513J 11.1.1 (L10, L11); DS60001795H table 10-1 names none
    ("pic32cm-ls00-cpro", True), ("pic32cm-ls60-cpro", True),
    ("saml11-xpro", True), ("pic32cm-sg00-cpro", True),
    ("pic32ck-sg01-cultra", True),
    ("saml10-xpro", False), ("pic32cm-le00-cpro", False),
    ("pic32cm-gc00-cpro", False),
    # GC = without TrustZone (DS60001795H product identification; the
    # ATDF's __SEC_ENABLED 0)
    ("pic32ck-gc01-cultra", False),
])
def test_armv8m_kits_have_no_sau_and_the_chips_security(kit_qemu, machine,
                                                        security):
    """SAU_TYPE.SREGION is 0; the Non-secure alias of the SCS answers only
    with the Security Extension."""
    kit_qemu(machine)
    words = _scs_words(machine, [SAU_TYPE, CPUID, CPUID_NS])
    assert words[SAU_TYPE] == 0
    assert (words[CPUID_NS] == words[CPUID]) == security


@pytest.mark.qemu
@pytest.mark.parametrize("machine, pfr1", [
    ("pic32ck-sg01-cultra", 0x210), ("pic32ck-gc01-cultra", 0x200),
])
def test_a_cortex_m33_says_whether_it_has_the_security_extension(
        kit_qemu, machine, pfr1):
    """ID_PFR1.Security (bits 7:4) is 1 with it, 0 without (Arm DDI 0553)."""
    kit_qemu(machine)
    assert _scs_words(machine, [0xE000ED44])[0xE000ED44] == pfr1


@pytest.mark.qemu
def test_an_rtc_event_years_away_is_not_in_the_past(kit_qemu):
    """The next overflow at DIV16384 of 1 kHz is 2^66 ns off; the sum wrapped,
    the timer landed in the past and fired for ever, with time standing
    still: a hang under replay. Reduced from fuzz seed 3 on the WBZ451."""
    rtc, cfgcon4, nvic_iser = 0x42010000, 0x44000040, 0xE000E108
    kit_qemu("wbz451-curiosity")
    assert sweep.play_ops("wbz451-curiosity", [
        ("w", rtc, 2, 0xAAAA, "RTC.CTRLA"), ("s", 65_200_000),
        ("w", cfgcon4, 4, 0xFFFF, "CFG.CFGCON4"),
        ("w", rtc, 2, 0, "RTC.CTRLA"), ("w", rtc, 2, 0xF0E, "RTC.CTRLA"),
        ("w", nvic_iser, 4, 0x5D74A5A1, "any write, to be answered")],
        wait_s=5) is None



# SAM L10 (DM320204): GCLK, OSC32KCTRL and FREQM (DS60001513J, the ATDF)
L10_GCLK, L10_OSC32K, L10_FREQM = 0x40001C00, 0x40001400, 0x40002C00


@pytest.mark.qemu
def test_l1x_generator_0_resets_onto_osc16m(kit_qemu):
    """GENCTRL0 resets to OSC16M, which the L1x/Lx number 5. The GCLK
    overlay's 0x106 (OSC48M or OSC16M on the parts it was written for) is
    DFLLULP here, an oscillator that is off at reset."""
    kit_qemu("saml10-xpro")
    q = sweep.QTest("saml10-xpro")
    try:
        assert q.read(L10_GCLK + 0x20, 4) == 0x105
    finally:
        q.proc.kill()
        q.close()


@pytest.mark.qemu
def test_l1x_generator_source_4_is_the_32k_crystal(kit_qemu):
    """GENCTRL.SRC 4 is XOSC32K on the L1x/Lx (they have no OSC32K). FREQM
    measures OSC16M (4 MHz) against generator 1 fed from the crystal: 255
    reference cycles hold about 31 000 of the 4 MHz."""
    kit_qemu("saml10-xpro")
    q = sweep.QTest("saml10-xpro")
    try:
        q.write(L10_OSC32K + 0x14, 2, 0x000E)          # XOSC32K: EN32K XTALEN ENABLE
        q.write(L10_GCLK + 0x24, 4, 0x0104)            # GENCTRL1: GENEN, SRC 4
        q.write(L10_GCLK + 0x28, 4, 0x0105)            # GENCTRL2: GENEN, OSC16M
        q.write(L10_GCLK + 0x80 + 4 * 4, 4, 0x42)      # FREQM_MSR <- GEN2
        q.write(L10_GCLK + 0x80 + 5 * 4, 4, 0x41)      # FREQM_REF <- GEN1
        q.write(L10_FREQM + 0x02, 2, 255)              # CFGA.REFNUM
        q.write(L10_FREQM + 0x00, 1, 0x02)             # CTRLA.ENABLE
        q.write(L10_FREQM + 0x01, 1, 0x01)             # CTRLB.START
        q.step(20_000_000)
        assert not q.read(L10_FREQM + 0x0B, 1) & 1, "FREQM still busy"
        value = q.read(L10_FREQM + 0x10, 4)
        assert 30_000 < value < 32_500, value
    finally:
        q.proc.kill()
        q.close()


class _Nvm:
    """NVMCTRL U2802 on the LE00, by qtest."""
    CTRLA, STATUS, INTFLAG, ADDR = 0x41004000, 0x41004018, 0x41004014, 0x4100401C
    ERASE, WRITE, READY, DONE = 0xA502, 0xA504, 0x4, 0x1

    def __init__(self):
        self.q = sweep.QTest("pic32cm-le00-cpro")

    def program(self, addr, word):
        for i in range(0, 64, 4):
            self.q.write(addr + i, 4, word)
        self.q.write(self.ADDR, 4, addr)
        self.q.write(self.CTRLA, 2, self.WRITE)
        self.q.step(3_000_000)

    def erase(self, addr):
        self.q.write(self.INTFLAG, 1, 0xFF)
        self.q.write(self.ADDR, 4, addr)
        self.q.write(self.CTRLA, 2, self.ERASE)

    def close(self):
        self.q.proc.kill()
        self.q.close()


@pytest.mark.qemu
def test_an_erase_past_64k_leaves_the_vector_table(kit_qemu):
    """The offset is 22 bits. At 16, an erase at 0x10000 took row 0, and the
    next interrupt found erased vectors and locked the CPU up."""
    kit_qemu("pic32cm-le00-cpro")
    nvm = _Nvm()
    try:
        # Row 0 last: a load leaves its own offset in ADDR, past the write mask
        nvm.program(0x10000, 0x12345678)
        nvm.program(0x0, 0x20001000)
        nvm.erase(0x10000)
        assert nvm.q.read(0x0, 4) == 0x20001000
        assert nvm.q.read(0x10000, 4) == 0xFFFFFFFF
    finally:
        nvm.close()


@pytest.mark.qemu
def test_data_flash_takes_its_time_and_main_flash_does_not(kit_qemu):
    """Read-while-write: code runs on through a data flash erase, READY low
    for 6 ms, DONE at the end. A main flash erase stalls the fetching CPU, so
    it sees none of that. Microchip's nvmctrl_data_flash shows the difference
    and flashes LED0 only if it saw it."""
    kit_qemu("pic32cm-le00-cpro")
    nvm = _Nvm()
    try:
        nvm.erase(0x10000)
        assert nvm.q.read(nvm.STATUS, 2) & nvm.READY
        assert nvm.q.read(nvm.INTFLAG, 1) & nvm.DONE

        nvm.erase(0x400000)
        assert not nvm.q.read(nvm.STATUS, 2) & nvm.READY
        assert not nvm.q.read(nvm.INTFLAG, 1) & nvm.DONE
        nvm.q.step(5_900_000)
        assert not nvm.q.read(nvm.STATUS, 2) & nvm.READY
        nvm.q.step(200_000)
        assert nvm.q.read(nvm.STATUS, 2) & nvm.READY
        assert nvm.q.read(nvm.INTFLAG, 1) & nvm.DONE
    finally:
        nvm.close()


def test_a_watchdog_at_zero_stays_in_the_list():
    """A kind of death the baseline may never explain."""
    rules = sweep.load_known(KNOWN)
    assert all(set(r["kinds"]) <= {"reset", "mask"} for r in rules)
    dead = sweep.Finding("crash", "b", "d", "wdt", "WDT.MR", "")
    assert sweep.explained(dead, rules) is None


def test_reduction_keeps_the_death():
    """ddmin down to the two operations that matter, with a stand-in QEMU."""
    ops = [("w", i, 4, 0, f"R{i}") for i in range(40)]

    def dies(_, trial, wait):
        return "no answer" if {3, 31} <= {op[1] for op in trial} else None

    real = sweep.play_ops
    sweep.play_ops = dies
    try:
        small = sweep.reduce_ops("m", ops, "no answer")
    finally:
        sweep.play_ops = real
    assert [op[1] for op in small] == [3, 31]


def test_fuzz_is_decided_before_it_runs():
    """A seed is the whole of a run: that is what makes it replayable."""
    device = json.loads((ROOT / "devices/atsamd21j18a.json").read_text())
    a = sweep.fuzz_ops(device, "b", 1, 500)
    assert a == sweep.fuzz_ops(device, "b", 1, 500)
    assert a != sweep.fuzz_ops(device, "b", 2, 500)


def test_a_blip_at_boot_is_not_a_toggle():
    from tools.pp_accept.scenario import ScenarioResult
    # Seen on the JH01 under load, 25 runs in 60: on, off 50 ms later, then SW0
    blip = [(1.11, True), (1.16, False), (2.17, True), (2.67, False)]
    assert ScenarioResult("m", "e", leds={"LED0": blip}).toggles("LED0") == 2
    plain = [(0.83, False), (1.88, True), (2.36, False)]
    assert ScenarioResult("m", "e", leds={"LED0": plain}).toggles("LED0") == 2


def test_a_verdict_is_checked_against_the_run():
    class Res:
        stopped = None
        uart = "hello"
        backlog = {}

    ok = {"verdict": "pass", "expect": {"uart": ["hello"]}}
    assert fleet.judge(ok, Res)[0] == "pass"
    assert fleet.judge({"verdict": "pass", "expect": {"uart": ["no"]}}, Res)[0] == "FAIL"
    # A floor: holding it says nothing new, losing it is a regression
    assert fleet.judge({"verdict": "nt", "expect": {"uart": ["hello"]}}, Res)[0] == "nt"
    assert fleet.judge({"verdict": "gap", "expect": {"uart": ["no"]}}, Res)[0] == "FAIL"
    assert fleet.judge({"verdict": "gap"}, Res)[0] == "gap"
    assert fleet.judge({"verdict": "pass"}, Res)[0] == "unchecked"
    Res.stopped = "assertion failed"
    assert fleet.judge({"verdict": "nt"}, Res)[0] == "CRASH"

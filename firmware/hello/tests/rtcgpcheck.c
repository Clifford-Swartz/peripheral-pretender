/* Exact-C0 RTC GP/compare checks derived from the retained silicon survey.
 * Valid calendar baselines; no external pins, UserRow/fuses or ALWAYSON writes.
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */
#include "check.h"
#include "pp_device_plan.h"

#define M0 (RTC_REGS->MODE0)
#define M1 (RTC_REGS->MODE1)
#define M2 (RTC_REGS->MODE2)
#define GP_BUSY (RTC_MODE0_SYNCBUSY_GP0_Msk | RTC_MODE0_SYNCBUSY_GP1_Msk)

static void sync_rtc(void)
{
    uint32_t t0 = now_us();
    while (M0.RTC_SYNCBUSY && now_us() - t0 < 20000U) {}
    if (M0.RTC_SYNCBUSY) { failures++; }
}

static void reset_rtc(unsigned int mode)
{
    M0.RTC_CTRLA &= ~RTC_MODE0_CTRLA_ENABLE_Msk;
    sync_rtc();
    M0.RTC_CTRLA = RTC_MODE0_CTRLA_SWRST_Msk;
    sync_rtc();
    M0.RTC_CTRLA = RTC_MODE0_CTRLA_MODE(mode) | RTC_MODE0_CTRLA_PRESCALER(1);
    sync_rtc();
}

static uint32_t comparison(unsigned int mode, unsigned int alternate)
{
    if (mode != 2) { return alternate ? 0x24681357U : 0x13572468U; }
    return RTC_MODE2_ALARM0_YEAR(alternate ? 2 : 1) |
           RTC_MODE2_ALARM0_MONTH(alternate ? 6 : 2) |
           RTC_MODE2_ALARM0_DAY(alternate ? 15 : 3) |
           RTC_MODE2_ALARM0_HOUR(alternate ? 12 : 4) |
           RTC_MODE2_ALARM0_MINUTE(alternate ? 30 : 5) |
           RTC_MODE2_ALARM0_SECOND(alternate ? 45 : 6);
}

static void write_compare(unsigned int mode, uint32_t value)
{
    if (mode == 0) { M0.RTC_COMP0 = value; }
    else if (mode == 1) {
        M1.RTC_COMP[0] = value & 0xFFFFU;
        sync_rtc();
        M1.RTC_COMP[1] = value >> 16;
    } else { M2.RTC_ALARM0 = value; }
    sync_rtc();
}

static uint32_t read_compare(unsigned int mode)
{
    if (mode == 0) { return M0.RTC_COMP0; }
    if (mode == 1) { return M1.RTC_COMP[0] | (uint32_t)M1.RTC_COMP[1] << 16; }
    return M2.RTC_ALARM0;
}

static void check_state(unsigned int mode, const char *phase, uint32_t gp0,
                        uint32_t gp1, uint32_t comp, uint32_t busy, uint32_t expected_busy)
{
    console_puts("rtcgpcheck");
    put_field("mode", mode, 1);
    console_putc(' ');
    console_puts(phase);
    put_checked("busy", busy & GP_BUSY, expected_busy, 8);
    put_checked("gp0", M0.RTC_GP[0], gp0, 8);
    put_checked("gp1", M0.RTC_GP[1], gp1, 8);
    put_checked("compare", read_compare(mode), comp, 8);
    end_line();
}

static void check_vectors(unsigned int mode)
{
    static const uint32_t patterns[] = {
        0, 0xFFFFFFFFU, 1, 0x80000000U, 0x0000FFFFU, 0xFFFF0000U,
        0xAAAAAAAAU, 0x55555555U, 0x01020304U, 0xFEDCBA98U,
        0x13572468U, 0x24681357U, 0x10204080U, 0x80402010U,
        0xDEADBEEFU, 0xC001D00DU
    };
    uint32_t errors = 0;
    for (unsigned int i = 0; i < sizeof(patterns) / sizeof(patterns[0]); i++) {
        uint32_t value = patterns[i], odd = value ^ 0xA5A55A5AU;
        M0.RTC_GP[0] = value;
        errors += (M0.RTC_SYNCBUSY & GP_BUSY) != GP_BUSY;
        sync_rtc();
        errors += M0.RTC_GP[0] != value;
        errors += M0.RTC_GP[1] != value;
        errors += read_compare(mode) != 0;
        M0.RTC_GP[1] = odd;
        errors += (M0.RTC_SYNCBUSY & GP_BUSY) != 0;
        sync_rtc();
        errors += M0.RTC_GP[0] != value;
        errors += M0.RTC_GP[1] != odd;
        errors += read_compare(mode) != 0;
    }
    console_puts("rtcgpcheck-vectors");
    put_field("mode", mode, 1);
    put_checked("patterns", sizeof(patterns) / sizeof(patterns[0]), 16, 2);
    put_checked("errors", errors, 0, 4);
    end_line();
}

static void check_compare_gate(unsigned int mode, unsigned int gp_enabled)
{
    uint32_t flags, t0, expected = mode == 1 ? 0x300U : 0x100U;
    reset_rtc(mode);
    if (mode == 2) {
        M2.RTC_CLOCK = RTC_MODE2_CLOCK_MONTH(1) | RTC_MODE2_CLOCK_DAY(1);
        sync_rtc();
        M2.RTC_ALARM0 = RTC_MODE2_ALARM0_MONTH(1) | RTC_MODE2_ALARM0_DAY(1) |
                        RTC_MODE2_ALARM0_SECOND(2);
        sync_rtc();
        M2.RTC_MASK0 = RTC_MODE2_MASK0_SEL(1); /* seconds */
    } else {
        M0.RTC_COUNT = 0;
        sync_rtc();
        write_compare(mode, mode == 1 ? 0x00040002U : 2U);
        if (mode == 1) { M1.RTC_PER = 0xFFFFU; sync_rtc(); }
    }
    if (gp_enabled) {
        M0.RTC_CTRLB = RTC_MODE0_CTRLB_GP0EN_Msk;
        sync_rtc();
        M0.RTC_GP[0] = 0x1234ABCDU;
        sync_rtc();
    }
    M0.RTC_INTFLAG = 0xFFFFU;
    M0.RTC_CTRLA |= RTC_MODE0_CTRLA_ENABLE_Msk;
    sync_rtc();
    t0 = now_us();
    while (now_us() - t0 < 16000U) {}
    flags = M0.RTC_INTFLAG & expected;
    M0.RTC_CTRLA &= ~RTC_MODE0_CTRLA_ENABLE_Msk;
    sync_rtc();
    console_puts("rtcgpcheck-gate");
    put_field("mode", mode, 1);
    put_field("gp_enabled", gp_enabled, 1);
    put_checked("compare_flags", flags, gp_enabled ? 0 : expected, 4);
    end_line();
}

int main(void)
{
    sys_initialize();
    systick_start();
    clock_zero();
    console_puts("PP rtcgpcheck: " BOARD_BANNER "\r\n");
    if ((DSU_REGS->DSU_DID & PP_DEVICE_PLAN_DID_MASK) != PP_DEVICE_PLAN_DID) {
        console_puts("rtcgpcheck: exact device/revision mismatch FAIL\r\n");
        failures++;
        test_exit();
        return 0;
    }
    console_puts(PP_DEVICE_PLAN_LINE "\r\n");
    OSC32KCTRL_REGS->OSC32KCTRL_RTCCTRL = OSC32KCTRL_RTCCTRL_RTCSEL_ULP1K;
    for (unsigned int mode = 0; mode < 3; mode++) {
        uint32_t busy;
        reset_rtc(mode);
        write_compare(mode, comparison(mode, 0));
        check_state(mode, "compare_written", 0, 0, comparison(mode, 0), 0, 0);
        M0.RTC_GP[1] = 0xA1B2C3D4U;
        busy = M0.RTC_SYNCBUSY;
        sync_rtc();
        check_state(mode, "gp1_no_enable", 0, 0, comparison(mode, 0), busy, 0);
        M0.RTC_CTRLB = RTC_MODE0_CTRLB_GP0EN_Msk;
        sync_rtc();
        M0.RTC_GP[0] = 0x1234ABCDU;
        busy = M0.RTC_SYNCBUSY;
        sync_rtc();
        check_state(mode, "gp0_enabled", 0x1234ABCDU, 0x1234ABCDU, 0, busy, GP_BUSY);
        M0.RTC_GP[1] = 0x89ABCDEFU;
        busy = M0.RTC_SYNCBUSY;
        sync_rtc();
        check_state(mode, "gp1_independent", 0x1234ABCDU, 0x89ABCDEFU, 0, busy, 0);
        M0.RTC_GP[0] = 0xFEDC4567U;
        busy = M0.RTC_SYNCBUSY;
        sync_rtc();
        check_state(mode, "gp0_rewrite", 0xFEDC4567U, 0xFEDC4567U, 0, busy, GP_BUSY);
        check_vectors(mode);
        M0.RTC_CTRLB = 0;
        sync_rtc();
        write_compare(mode, comparison(mode, 1));
        check_state(mode, "compare_restored", 0, 0, comparison(mode, 1), 0, 0);
        reset_rtc(mode);
        check_state(mode, "after_reset", 0, 0, 0, 0, 0);
        check_compare_gate(mode, 1);
        check_compare_gate(mode, 0);
    }
    reset_rtc(0);
    console_puts("rtcgpcheck: three views, 48 GP patterns and six compare gates checked\r\n");
    test_exit();
}

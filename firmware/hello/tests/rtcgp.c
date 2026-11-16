/* Exact-device RTC GP/compare sharing observations. Alias fields are not
 * acceptance checks until the contradictory source mapping is resolved.
 * No external pins, UserRow/fuses or ALWAYSON writes.
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */
#include "check.h"
#include "pp_device_plan.h"

#define M0 (RTC_REGS->MODE0)
#define M1 (RTC_REGS->MODE1)
#define M2 (RTC_REGS->MODE2)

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

static void observe(unsigned int mode, const char *phase, uint32_t busy)
{
    console_puts("rtcgp");
    put_field("mode", mode, 1);
    console_putc(' ');
    console_puts(phase);
    put_field("ctrlb", M0.RTC_CTRLB, 2);
    put_field("busy_at_write", busy, 8);
    put_field("gp0", M0.RTC_GP[0], 8);
    put_field("gp1", M0.RTC_GP[1], 8);
    put_field("compare", read_compare(mode), 8);
    console_puts(" observation\r\n");
}

int main(void)
{
    sys_initialize();
    systick_start();
    clock_zero();
    console_puts("PP rtcgp: " BOARD_BANNER "\r\n");
    if ((DSU_REGS->DSU_DID & PP_DEVICE_PLAN_DID_MASK) != PP_DEVICE_PLAN_DID) {
        console_puts("rtcgp: exact device/revision mismatch FAIL\r\n");
        failures++;
        test_exit();
        return 0;
    }
    console_puts(PP_DEVICE_PLAN_LINE "\r\n");
    OSC32KCTRL_REGS->OSC32KCTRL_RTCCTRL = OSC32KCTRL_RTCCTRL_RTCSEL_ULP1K;
    for (unsigned int mode = 0; mode < 3; mode++) {
        uint32_t busy;
        reset_rtc(mode);
        write_compare(mode, 0x13572468U);
        observe(mode, "compare_written", 0);
        M0.RTC_GP[1] = 0xA1B2C3D4U;
        busy = M0.RTC_SYNCBUSY;
        sync_rtc();
        observe(mode, "gp1_no_enable", busy);
        M0.RTC_CTRLB = RTC_MODE0_CTRLB_GP0EN_Msk;
        sync_rtc();
        M0.RTC_GP[0] = 0x1234ABCDU;
        busy = M0.RTC_SYNCBUSY;
        sync_rtc();
        observe(mode, "gp0_enabled", busy);
        M0.RTC_GP[1] = 0x89ABCDEFU;
        busy = M0.RTC_SYNCBUSY;
        sync_rtc();
        observe(mode, "gp1_independent", busy);
        M0.RTC_GP[0] = 0xFEDC4567U;
        busy = M0.RTC_SYNCBUSY;
        sync_rtc();
        observe(mode, "gp0_rewrite", busy);
        M0.RTC_CTRLB = 0;
        sync_rtc();
        write_compare(mode, 0x24681357U);
        observe(mode, "compare_restored", 0);
        reset_rtc(mode);
        observe(mode, "after_reset", 0);
    }
    reset_rtc(0);
    console_puts("rtcgp: observations complete; alias conformance not checked\r\n");
    test_exit();
}

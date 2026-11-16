/*
 * The SYSCTRL generation (SAM D2x): GCLK's indirect registers, RTC, TC3, EVSYS,
 * WDT and RCAUSE, from DS40001882H. Runs on the twin; no silicon has seen it.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "console.h"
#include "sys_init.h"
#include "util.h"

#define TC              (TC3_REGS->COUNT16)
#define RTC0            (RTC_REGS->MODE0)
#define GEN_32K         2U          /* generator 2: OSCULP32K at reset */

/* An 8-bit write of the ID selects what the register reads (DS 15.6.4.1) */
static uint32_t clkctrl(uint8_t id)
{
    *(volatile uint8_t *)&GCLK_REGS->GCLK_CLKCTRL = id;
    return GCLK_REGS->GCLK_CLKCTRL;
}

static uint32_t genctrl(uint8_t id)
{
    *(volatile uint8_t *)&GCLK_REGS->GCLK_GENCTRL = id;
    return GCLK_REGS->GCLK_GENCTRL;
}

static uint32_t gendiv(uint8_t id)
{
    *(volatile uint8_t *)&GCLK_REGS->GCLK_GENDIV = id;
    return GCLK_REGS->GCLK_GENDIV;
}

static void channel_on(uint32_t id, uint32_t gen)
{
    GCLK_REGS->GCLK_CLKCTRL = GCLK_CLKCTRL_ID(id) | GCLK_CLKCTRL_GEN(gen) |
                              GCLK_CLKCTRL_CLKEN_Msk;
}

static void test_gclk(void)
{
    console_puts("gclk:");
    put_checked("WDT", clkctrl(WDT_GCLK_ID), 0x0200U | WDT_GCLK_ID, 4);
    put_checked("RTC", clkctrl(RTC_GCLK_ID), RTC_GCLK_ID, 4);   /* T 15-3 */
    put_checked("GEN2", genctrl(2), 0x00010302U, 8);    /* DS 15.8.4 */
    put_checked("GEN0", genctrl(0), 0x00010700U, 8);    /* the DFLL48M */
    put_checked("DIV1", gendiv(1), 0x00000001U, 8);
    GCLK_REGS->GCLK_GENDIV = GCLK_GENDIV_ID(3U) | GCLK_GENDIV_DIV(0x123U);
    put_checked("DIV3", gendiv(3), 0x00002303U, 8);     /* 8 bits (15.8.5) */
    GCLK_REGS->GCLK_GENDIV = GCLK_GENDIV_ID(3U);
    console_puts("\r\n");
}

/* RTC at 32768 / 1024 = 32 Hz, wrapping at COMP0 = 3 with MATCHCLR */
static void test_rtc(void)
{
    uint32_t count;

    channel_on(RTC_GCLK_ID, GEN_32K);
    RTC0.RTC_CTRL = RTC_MODE0_CTRL_PRESCALER_DIV1024 |
                    RTC_MODE0_CTRL_MATCHCLR_Msk;
    RTC0.RTC_COMP = 3U;
    RTC0.RTC_CTRL |= RTC_MODE0_CTRL_ENABLE_Msk;
    delay_ms(160);
    count = RTC0.RTC_COUNT;
    console_puts("rtc:");
    put_checked("INTFLAG", RTC0.RTC_INTFLAG,
                RTC_MODE0_INTFLAG_CMP0_Msk | RTC_MODE0_INTFLAG_OVF_Msk, 2);
    put_checked("below", count < 4U, 1U, 1);
    console_puts("\r\n");
    RTC0.RTC_CTRL &= (uint16_t)~RTC_MODE0_CTRL_ENABLE_Msk;
    RTC0.RTC_CTRL = RTC_MODE0_CTRL_SWRST_Msk;
}

/* TC3 from 48 MHz / 1024, TOP = CC0 = 468: a 10 ms period */
static void test_tc(void)
{
    channel_on(TC3_GCLK_ID, 0U);
    PM_REGS->PM_APBCMASK |= PM_APBCMASK_TC3_Msk;
    TC.TC_CTRLA = TC_CTRLA_MODE_COUNT16 | TC_CTRLA_WAVEGEN_MFRQ |
                  TC_CTRLA_PRESCALER_DIV1024;
    TC.TC_CC[0] = 468U;
    TC.TC_CTRLA |= TC_CTRLA_ENABLE_Msk;
    put_checked("tc: STATUS", TC.TC_STATUS & TC_STATUS_STOP_Msk, 0U, 2);
    delay_ms(25);
    put_checked("INTFLAG", TC.TC_INTFLAG & TC_INTFLAG_OVF_Msk,
                TC_INTFLAG_OVF_Msk, 2);
    put_checked("below", TC.TC_COUNT <= 468U, 1U, 1);
    TC.TC_CTRLBSET = TC_CTRLBSET_CMD_STOP;
    put_checked("STOP", TC.TC_STATUS & TC_STATUS_STOP_Msk,
                TC_STATUS_STOP_Msk, 2);
    console_puts("\r\n");
    TC.TC_CTRLA &= (uint16_t)~TC_CTRLA_ENABLE_Msk;
    TC.TC_CTRLA = TC_CTRLA_SWRST_Msk;
}

/* RTC PER7 (32 Hz) through channel 0 into TC3, whose event counts */
static void test_evsys(void)
{
    uint32_t count, rtc;

    channel_on(EVSYS_GCLK_ID_0, 0U);
    channel_on(RTC_GCLK_ID, GEN_32K);
    PM_REGS->PM_APBCMASK |= PM_APBCMASK_EVSYS_Msk;
    EVSYS_REGS->EVSYS_USER = EVSYS_USER_USER(EVENT_ID_USER_TC3_EVU) |
                             EVSYS_USER_CHANNEL(1U);
    EVSYS_REGS->EVSYS_CHANNEL = EVSYS_CHANNEL_CHANNEL(0U) |
        EVSYS_CHANNEL_EVGEN(EVENT_ID_GEN_RTC_PER_7) |
        EVSYS_CHANNEL_PATH_RESYNCHRONIZED |
        EVSYS_CHANNEL_EDGSEL_RISING_EDGE;
    RTC0.RTC_EVCTRL = RTC_MODE0_EVCTRL_PEREO7_Msk;
    TC.TC_EVCTRL = TC_EVCTRL_TCEI_Msk | TC_EVCTRL_EVACT_COUNT;
    TC.TC_CTRLA = TC_CTRLA_MODE_COUNT16 | TC_CTRLA_ENABLE_Msk;
    RTC0.RTC_CTRL = RTC_MODE0_CTRL_PRESCALER_DIV1024 |
                    RTC_MODE0_CTRL_ENABLE_Msk;
    delay_ms(200);
    count = TC.TC_COUNT;
    rtc = RTC0.RTC_COUNT;
    console_puts("evsys:");
    /* An 8-bit write of the user selects it for reading */
    *(volatile uint8_t *)&EVSYS_REGS->EVSYS_USER = EVENT_ID_USER_TC3_EVU;
    put_checked("USER", EVSYS_REGS->EVSYS_USER & EVSYS_USER_CHANNEL_Msk,
                EVSYS_USER_CHANNEL(1U), 4);
    /* PER7 at GCLK_RTC / 2^10 is the rate of COUNT at DIV1024 (19.6.9.1) */
    put_checked("events", count >= 3U && count + 1U >= rtc && count <= rtc + 1U,
                1U, 1);
    console_puts("\r\n");
}

/* EWOFFSET 8 clocks below PER 16384 at 32768 Hz */
static void test_wdt(void)
{
    channel_on(WDT_GCLK_ID, GEN_32K);
    WDT_REGS->WDT_CONFIG = WDT_CONFIG_PER(0xBU);
    WDT_REGS->WDT_EWCTRL = WDT_EWCTRL_EWOFFSET(0U);
    WDT_REGS->WDT_CTRL = WDT_CTRL_ENABLE_Msk;
    delay_ms(2);
    put_checked("wdt: INTFLAG", WDT_REGS->WDT_INTFLAG, WDT_INTFLAG_EW_Msk, 2);
    WDT_REGS->WDT_CLEAR = WDT_CLEAR_CLEAR_KEY;
    WDT_REGS->WDT_CTRL = 0U;
    console_puts("\r\n");
}

int main(void)
{
    sys_initialize();
    systick_start();
    console_puts("PP gen2: " BOARD_BANNER "\r\n");
    put_checked("rcause", PM_REGS->PM_RCAUSE, PM_RCAUSE_POR_Msk, 2);
    console_puts("\r\n");
    test_gclk();
    test_rtc();
    test_tc();
    test_evsys();
    test_wdt();
    test_exit();
}

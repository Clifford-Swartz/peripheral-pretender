/*
 * SAM L21/L22/R34 clocks and supply against the data sheets (DS60001477C,
 * DS60001465D): DFLL48M in closed loop on XOSC32K, FDPLL96M on XOSC32K,
 * OSC16M's frequencies, each measured through a GCLK generator with TC0
 * against TC2 on XOSC32K (SysTick will not do: on the SAM L21 the CPU runs from
 * the DFLL under test); the DFLL's reference stopping; performance level flag;
 * SUPC ready flags and BOD33. PP:EXIT <failures>.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "check.h"

/* The SAM L22 has no OSC32K, and its CPU runs from the FDPLL96M */
#ifdef GCLK_GENCTRL_SRC_OSC32K_Val
#define HAS_FREE_DPLL
#endif

#define GEN_REF         2U      /* XOSC32K for the DFLL */
#define GEN_TEST        3U      /* the clock under measurement */
#define REF_HZ          32768U
#define REF_TICKS       328U    /* 10 ms of XOSC32K */
#define TOLERANCE       100U    /* 1/100: 1% */
#define WAIT_LIMIT      100000U

static void gen_set(unsigned int gen, uint32_t src, uint32_t div)
{
    GCLK_REGS->GCLK_GENCTRL[gen] = GCLK_GENCTRL_DIV(div) |
                                   GCLK_GENCTRL_SRC(src) |
                                   GCLK_GENCTRL_GENEN_Msk;
    while ((GCLK_REGS->GCLK_SYNCBUSY &
            (GCLK_SYNCBUSY_GENCTRL0_Msk << gen)) != 0U) {
    }
}

static void channel_set(unsigned int ch, unsigned int gen)
{
    GCLK_REGS->GCLK_PCHCTRL[ch] = GCLK_PCHCTRL_GEN(gen) |
                                  GCLK_PCHCTRL_CHEN_Msk;
    while ((GCLK_REGS->GCLK_PCHCTRL[ch] & GCLK_PCHCTRL_CHEN_Msk) == 0U) {
    }
}

static uint32_t wait_status(uint32_t mask)
{
    for (uint32_t i = 0; i < WAIT_LIMIT; i++) {
        if ((OSCCTRL_REGS->OSCCTRL_STATUS & mask) == mask) {
            break;
        }
    }
    return OSCCTRL_REGS->OSCCTRL_STATUS & mask;
}

static void tc_start(tc_count16_registers_t *tc)
{
    tc->TC_CTRLA = TC_CTRLA_SWRST_Msk;
    while ((tc->TC_SYNCBUSY & TC_SYNCBUSY_SWRST_Msk) != 0U) {
    }
    tc->TC_CTRLA = TC_CTRLA_MODE_COUNT16 | TC_CTRLA_ENABLE_Msk;
    while ((tc->TC_SYNCBUSY & TC_SYNCBUSY_ENABLE_Msk) != 0U) {
    }
}

static uint32_t tc_read(tc_count16_registers_t *tc)
{
    tc->TC_CTRLBSET = TC_CTRLBSET_CMD_READSYNC;
    while ((tc->TC_SYNCBUSY & TC_SYNCBUSY_CTRLB_Msk) != 0U) {
    }
    while ((tc->TC_CTRLBSET & TC_CTRLBSET_CMD_Msk) != 0U) {
    }
    return tc->TC_COUNT;
}

/* Hz of @src / @div: TC0 counts it for REF_TICKS of TC2 on XOSC32K */
static void measure(const char *name, uint32_t src, uint32_t div,
                    uint32_t expected)
{
    tc_count16_registers_t *tc = &TC0_REGS->COUNT16;
    tc_count16_registers_t *ref = &TC2_REGS->COUNT16;
    uint32_t count, hz;

    gen_set(GEN_TEST, src, div);
    tc_start(tc);
    tc_start(ref);
    while (tc_read(ref) < REF_TICKS) {
    }
    count = tc_read(tc);
    hz = count * (REF_HZ / REF_TICKS) * div;
    tc->TC_CTRLA = 0U;
    ref->TC_CTRLA = 0U;
    console_puts(name);
    put_field("Hz", hz, 8);
    if (hz + expected / TOLERANCE < expected ||
        hz > expected + expected / TOLERANCE) {
        console_puts(" FAIL");
        failures++;
    }
    console_puts("\r\n");
}

static void check(const char *name, uint32_t value, uint32_t expected)
{
    put_checked(name, value, expected, 8);
    end_line();
}

static void test_dfll(void)
{
    uint32_t locks = OSCCTRL_STATUS_DFLLLCKC_Msk | OSCCTRL_STATUS_DFLLLCKF_Msk;

    channel_set(OSCCTRL_GCLK_ID_DFLL48, GEN_REF);
    OSCCTRL_REGS->OSCCTRL_DFLLCTRL = OSCCTRL_DFLLCTRL_ENABLE_Msk;
    wait_status(OSCCTRL_STATUS_DFLLRDY_Msk);
    /* 32.768 MHz: 1000 times the reference, below the 48 MHz of open loop */
    OSCCTRL_REGS->OSCCTRL_DFLLMUL = OSCCTRL_DFLLMUL_CSTEP(7U) |
                                    OSCCTRL_DFLLMUL_FSTEP(63U) |
                                    OSCCTRL_DFLLMUL_MUL(1000U);
    wait_status(OSCCTRL_STATUS_DFLLRDY_Msk);
    OSCCTRL_REGS->OSCCTRL_DFLLCTRL = OSCCTRL_DFLLCTRL_ENABLE_Msk |
                                     OSCCTRL_DFLLCTRL_MODE_Msk;
    check("DFLL locks", wait_status(locks), locks);
    measure("dfll closed", GCLK_GENCTRL_SRC_DFLL48M_Val, 16U, 32768000U);

    /* The reference stops: DFLLRCS */
    GCLK_REGS->GCLK_PCHCTRL[OSCCTRL_GCLK_ID_DFLL48] = 0U;
    check("DFLLRCS", wait_status(OSCCTRL_STATUS_DFLLRCS_Msk),
          OSCCTRL_STATUS_DFLLRCS_Msk);

    OSCCTRL_REGS->OSCCTRL_DFLLCTRL = OSCCTRL_DFLLCTRL_ENABLE_Msk;
    wait_status(OSCCTRL_STATUS_DFLLRDY_Msk);
    measure("dfll open", GCLK_GENCTRL_SRC_DFLL48M_Val, 16U, 48000000U);
}

#ifdef HAS_FREE_DPLL
static void test_dpll(void)
{
    OSCCTRL_REGS->OSCCTRL_DPLLCTRLB = OSCCTRL_DPLLCTRLB_REFCLK(0U);
    OSCCTRL_REGS->OSCCTRL_DPLLRATIO = OSCCTRL_DPLLRATIO_LDR(1464U) |
                                      OSCCTRL_DPLLRATIO_LDRFRAC(8U);
    OSCCTRL_REGS->OSCCTRL_DPLLCTRLA = OSCCTRL_DPLLCTRLA_ENABLE_Msk;
    while (OSCCTRL_REGS->OSCCTRL_DPLLSYNCBUSY != 0U) {
    }
    check("DPLL LOCK", OSCCTRL_REGS->OSCCTRL_DPLLSTATUS &
          OSCCTRL_DPLLSTATUS_LOCK_Msk, OSCCTRL_DPLLSTATUS_LOCK_Msk);
    /* 32768 * (1464 + 1 + 8 / 16) */
    measure("dpll", GCLK_GENCTRL_SRC_DPLL96M_Val, 16U, 48021504U);
    OSCCTRL_REGS->OSCCTRL_DPLLCTRLA = 0U;
}

static void test_osc16m(void)
{
    for (uint32_t fsel = 0; fsel < 4U; fsel++) {
        OSCCTRL_REGS->OSCCTRL_OSC16MCTRL = OSCCTRL_OSC16MCTRL_FSEL(fsel) |
                                           OSCCTRL_OSC16MCTRL_ENABLE_Msk;
        wait_status(OSCCTRL_STATUS_OSC16MRDY_Msk);
        measure("osc16m", GCLK_GENCTRL_SRC_OSC16M_Val, 4U,
                (fsel + 1U) * 4000000U);
        OSCCTRL_REGS->OSCCTRL_OSC16MCTRL = 0U;
    }
}
#endif

static void test_supc(void)
{
    uint32_t ready = SUPC_STATUS_VREGRDY_Msk | SUPC_STATUS_VCORERDY_Msk;

    check("VREG reset", SUPC_REGS->SUPC_VREG, SUPC_VREG_ENABLE_Msk);
    check("regulator ready", SUPC_REGS->SUPC_STATUS & ready, ready);
    /* The factory user row enables BOD33 (data sheet, NVM user row) */
    check("BOD33RDY", SUPC_REGS->SUPC_STATUS & SUPC_STATUS_BOD33RDY_Msk,
          SUPC_STATUS_BOD33RDY_Msk);
    check("BOD33 LEVEL", (SUPC_REGS->SUPC_BOD33 & SUPC_BOD33_LEVEL_Msk) >>
          SUPC_BOD33_LEVEL_Pos, 6U);
    SUPC_REGS->SUPC_BOD33 &= ~SUPC_BOD33_ENABLE_Msk;
    check("B33SRDY", SUPC_REGS->SUPC_STATUS & SUPC_STATUS_B33SRDY_Msk,
          SUPC_STATUS_B33SRDY_Msk);
    check("BOD33 off", SUPC_REGS->SUPC_STATUS & SUPC_STATUS_BOD33RDY_Msk, 0U);
}

int main(void)
{
    sys_initialize();
    console_puts("l2xclk: " BOARD_BANNER "\r\n");

    check("RCAUSE POR", RSTC_REGS->RSTC_RCAUSE, RSTC_RCAUSE_POR_Msk);
    check("PLRDY", PM_REGS->PM_INTFLAG & PM_INTFLAG_PLRDY_Msk,
          PM_INTFLAG_PLRDY_Msk);

    OSC32KCTRL_REGS->OSC32KCTRL_XOSC32K = OSC32KCTRL_XOSC32K_ENABLE_Msk |
                                          OSC32KCTRL_XOSC32K_XTALEN_Msk |
                                          OSC32KCTRL_XOSC32K_EN32K_Msk;
    while ((OSC32KCTRL_REGS->OSC32KCTRL_STATUS &
            OSC32KCTRL_STATUS_XOSC32KRDY_Msk) == 0U) {
    }
    gen_set(GEN_REF, GCLK_GENCTRL_SRC_XOSC32K_Val, 1U);
    channel_set(TC0_GCLK_ID, GEN_TEST);
    channel_set(TC2_GCLK_ID, GEN_REF);

    test_dfll();
#ifdef HAS_FREE_DPLL
    test_dpll();
    test_osc16m();
#endif
    test_supc();
    test_exit();
}

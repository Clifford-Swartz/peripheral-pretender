/* PWM-to-RC demonstration on EV10N93A R2.
 * PA14 / TCC0 WO[4]: 100 Hz, fixed 75% duty cycle.
 * Wire PA14 through 10 kohm to a 10 uF capacitor to ground. Measure the
 * capacitor voltage: approximately 2.475 V at VDD = 3.3 V.
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */
#include "console.h"
#include "sys_init.h"
#include "util.h"

#ifndef _PIC32CM1216MC00032_H_
#error "pwm_rc is for BOARD=pic32cm_mc00_cnano"
#endif

#define T TCC0_REGS
#define PERIOD 480000U

int main(void)
{

    sys_initialize();
    systick_start();
    console_puts("PWM RC: PA14, TCC0 WO4, 100 Hz; 10k + 10uF\r\n");
    MCLK_REGS->MCLK_APBCMASK |= MCLK_APBCMASK_TCC0_Msk;
    GCLK_REGS->GCLK_PCHCTRL[TCC0_GCLK_ID] =
        GCLK_PCHCTRL_GEN_GCLK0 | GCLK_PCHCTRL_CHEN_Msk;
    while (!(GCLK_REGS->GCLK_PCHCTRL[TCC0_GCLK_ID] & GCLK_PCHCTRL_CHEN_Msk)) {
    }
    T->TCC_CTRLA = TCC_CTRLA_SWRST_Msk;
    while (T->TCC_SYNCBUSY) {
    }
    T->TCC_WAVE = TCC_WAVE_WAVEGEN_NPWM;
    T->TCC_PER = PERIOD - 1;
    T->TCC_CC[0] = PERIOD * 3 / 4;
    while (T->TCC_SYNCBUSY) {
    }
    PORT_REGS->GROUP[0].PORT_PMUX[7] =
        (PORT_REGS->GROUP[0].PORT_PMUX[7] & 0xF0U) |
        MUX_PA14F_TCC0_WO4;
    PORT_REGS->GROUP[0].PORT_PINCFG[14] = PORT_PINCFG_PMUXEN_Msk;
    T->TCC_CTRLA = TCC_CTRLA_ENABLE_Msk;
    while (T->TCC_SYNCBUSY) {
    }
    console_puts("PWM duty = 75% (fixed)\r\n");
    for (;;) {
        delay_ms(1000);
    }
}

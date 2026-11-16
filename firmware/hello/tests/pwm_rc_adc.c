/* EV10N93A R2: PA14 (TCC0 WO4) -> 10k -> PA02 (ADC0 AIN0),
 * with 10uF from PA02 to GND. 3.3V operation, common ground.
 * This exact ELF can run on the board; it uses no simulator registers.
 * Copyright (c) 2026 Clifford Swartz. MIT License. */
#include "adc0.h"
#ifndef _PIC32CM1216MC00032_H_
#error "Use BOARD=pic32cm_mc00_cnano"
#endif
#define PERIOD 480000U
#define T TCC0_REGS

int main(void)
{
    static const unsigned duties[] = {25, 50, 75};
    sys_initialize();
    systick_start();
    adc0_init(0U, 2U); /* PA02, ADC0 AIN0, function B */
    (void)adc_read(0U, ADC_REFCTRL_REFSEL_INTVCC2);
    MCLK_REGS->MCLK_APBCMASK |= MCLK_APBCMASK_TCC0_Msk;
    GCLK_REGS->GCLK_PCHCTRL[TCC0_GCLK_ID] = GCLK_PCHCTRL_GEN_GCLK0 | GCLK_PCHCTRL_CHEN_Msk;
    while (!(GCLK_REGS->GCLK_PCHCTRL[TCC0_GCLK_ID] & GCLK_PCHCTRL_CHEN_Msk)) {}
    T->TCC_CTRLA = TCC_CTRLA_SWRST_Msk;
    while (T->TCC_SYNCBUSY) {}
    T->TCC_WAVE = TCC_WAVE_WAVEGEN_NPWM;
    T->TCC_PER = PERIOD - 1U;
    PORT_REGS->GROUP[0].PORT_PMUX[7] =
        (PORT_REGS->GROUP[0].PORT_PMUX[7] & 0xF0U) | MUX_PA14F_TCC0_WO4;
    PORT_REGS->GROUP[0].PORT_PINCFG[14] = PORT_PINCFG_PMUXEN_Msk;
    console_puts("PP PWM_RC_ADC v1 PA14->10k->PA02,10uF->GND,100Hz\r\n");
    for (unsigned stage = 0; stage < 3; stage++) {
        T->TCC_CTRLA = 0;
        while (T->TCC_SYNCBUSY) {}
        T->TCC_COUNT = 0;
        T->TCC_CC[0] = PERIOD * duties[stage] / 100U;
        while (T->TCC_SYNCBUSY) {}
        T->TCC_CTRLA = TCC_CTRLA_ENABLE_Msk;
        while (T->TCC_SYNCBUSY) {}
        delay_ms(1200); /* >11 time constants including the modeled pad */
        for (unsigned n = 0; n < 40; n++) {
            uint16_t code = adc_read(0U, ADC_REFCTRL_REFSEL_INTVCC2);
            console_puts("pwm_adc duty="); console_put_dec(duties[stage]);
            console_puts(" sample="); console_put_dec(n);
            console_puts(" code="); console_put_dec(code);
            console_puts("\r\n");
            if (code == 0xFFFFU) failures++;
            delay_ms(1);
            delay_us(253);
        }
    }
    test_exit();
}

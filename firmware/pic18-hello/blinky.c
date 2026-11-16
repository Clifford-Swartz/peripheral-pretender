/*
 * Blinky demo for the web board view: LED0 blinks at 2 Hz, at 8 Hz while
 * SW0 is held, and each press is reported on the VCOM port. Runs forever.
 * Time comes from a 1 ms Timer0 interrupt (the vectored interrupt
 * controller, or the high priority vector of a K40/Q10): Fosc/4 = 16 MHz,
 * prescaler 1:64, 8-bit period 250 counts (DS40002147H 24.5).
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "console.h"

static volatile uint16_t ticks;

#ifdef PIC18_LEGACY_IRQ
/* High/low priority interrupts: one vector at 0x08 with IPEN = 0 */
void __interrupt(high_priority) isr(void)
{
    if (TMR0_IF && TMR0_IE) {
        TMR0_IF = 0;
        ticks++;
    }
}
#else
void __interrupt(irq(TMR0_IRQ), base(8)) tmr0_isr(void)
{
    TMR0_IF = 0;
    ticks++;
}

void __interrupt(irq(default), base(8)) default_isr(void)
{
}
#endif

static uint16_t now_ms(void)
{
    uint16_t t;

    IRQ_DISABLE();
    t = ticks;
    IRQ_ENABLE();
    return t;
}

void main(void)
{
    uint16_t last = 0, presses = 0;
    uint8_t was = 0;

    console_init();
    LED0_INIT();
    SW0_INIT();

    TMR0H = 249;                /* 250 counts */
    T0CON1 = 0x46;              /* Fosc/4, synchronous, 1:64 */
    T0CON0 = 0x80;              /* on, 8-bit, postscaler 1:1 */
    TMR0_IF = 0;
    TMR0_IE = 1;
    IRQ_ENABLE();

    console_puts("PP blinky: " BOARD_BANNER "\r\n");
    console_puts("LED0 blinks at 2 Hz; hold SW0 for 8 Hz\r\n");
    for (;;) {
        uint8_t pressed = SW0_PRESSED();
        uint16_t t = now_ms();

        if (pressed && !was) {
            presses++;
            console_puts("SW0 pressed count=0x");
            console_hex2(presses >> 8);
            console_hex2(presses & 0xFF);
            console_puts("\r\n");
        }
        was = pressed;
        if ((uint16_t)(t - last) >= (pressed ? 62U : 250U)) {
            last = t;
            LED0_TOGGLE();
        }
    }
}

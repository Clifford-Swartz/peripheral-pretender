/*
 * Blinky demo for the web board view: LED0 blinks at 2 Hz, at 8 Hz while
 * SW0 is held, and each press is reported on the console. Runs forever.
 * Time comes from Timer1 (1 ms at FCY), so the demo also exercises the
 * interrupt controller and the vector table.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "board.h"

static volatile uint16_t ticks;

void __attribute__((interrupt, no_auto_psv)) _T1Interrupt(void)
{
    IFS0bits.T1IF = 0;
    ticks++;
}

static uint16_t now_ms(void)
{
    uint16_t t;

    IEC0bits.T1IE = 0;
    t = ticks;
    IEC0bits.T1IE = 1;
    return t;
}

int main(void)
{
    uint16_t last = 0, presses = 0;
    int was = 0;

    console_init();
    LED0_OFF();
    LED0_INIT();
    SW0_INIT();

    PR1 = FCY / 1000 - 1;               /* 1 ms, prescaler 1:1 */
    TMR1 = 0;
    IPC0bits.T1IP = 4;
    IFS0bits.T1IF = 0;
    IEC0bits.T1IE = 1;
    T1CON = 0x8000;                     /* TON, FCY */

    console_puts("PP blinky: " BOARD_BANNER "\r\n");
    console_puts("LED0 blinks at 2 Hz; hold SW0 for 8 Hz\r\n");
    for (;;) {
        int pressed = SW0_PRESSED();
        uint16_t t = now_ms();

        if (pressed && !was) {
            presses++;
            console_puts("SW0 pressed count=0x");
            console_hex4(presses);
            console_puts("\r\n");
        }
        was = pressed;
        if ((uint16_t)(t - last) >= (pressed ? 62 : 250)) {
            last = t;
            LED0_TOGGLE();
        }
    }
}

/*
 * Blinky demo for the web board view: LED0 blinks at 2 Hz, at 8 Hz while
 * SW0 is held, and each press is reported on the VCOM port. Runs forever.
 * Time comes from Timer0 (8-bit, FOSC/4 / 32 = 250 kHz, period TMR0H + 1 =
 * 250: 1 ms) and its interrupt, so the demo also exercises the interrupt
 * vector, PIE0/PIR0 and the shadow registers.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "board.h"
#include "console.h"

static volatile uint16_t ticks;

void __interrupt() isr(void)
{
    if (PIR0bits.TMR0IF) {
        PIR0bits.TMR0IF = 0;
        ticks++;
    }
}

static uint16_t now_ms(void)
{
    uint16_t t;

    INTCONbits.GIE = 0;
    t = ticks;
    INTCONbits.GIE = 1;
    return t;
}

void main(void)
{
    uint16_t last = 0, presses = 0;
    uint8_t was = 0;

    console_init();
    LED0_OFF();
    LED0_ANSEL &= (uint8_t)~LED0_MASK;
    LED0_TRIS &= (uint8_t)~LED0_MASK;
    SW0_ANSEL &= (uint8_t)~SW0_MASK;
    SW0_TRIS |= SW0_MASK;
    SW0_WPU |= SW0_MASK;

    T0CON1 = 0x45;                  /* FOSC/4, synchronous, 1:32 */
    TMR0H = 249;                    /* 250 counts: 1 ms */
    TMR0L = 0;
    T0CON0 = 0x80;                  /* on, 8-bit, 1:1 */
    PIR0bits.TMR0IF = 0;
    PIE0bits.TMR0IE = 1;
    INTCONbits.GIE = 1;

    console_puts("PP blinky: " BOARD_BANNER "\r\n");
    console_puts("LED0 blinks at 2 Hz; hold SW0 for 8 Hz\r\n");
    for (;;) {
        uint8_t pressed = !(SW0_PORT & SW0_MASK);
        uint16_t t = now_ms();

        if (pressed && !was) {
            presses++;
            console_puts("SW0 pressed count=0x");
            console_hex2((uint8_t)(presses >> 8));
            console_hex2((uint8_t)presses);
            console_puts("\r\n");
        }
        was = pressed;
        if ((uint16_t)(t - last) >= (pressed ? 62U : 250U)) {
            last = t;
            LED0_LAT ^= LED0_MASK;
        }
    }
}

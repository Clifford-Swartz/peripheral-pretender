/*
 * Blinky demo for the web board view: LED0 blinks at 2 Hz, at 8 Hz while
 * SW0 is held, and each press is reported on the serial port. Runs
 * forever. Time comes from Timer2's period interrupt (10 ms at PBCLK), in
 * multi-vector mode, so the demo also exercises the interrupt controller
 * and the core's EIC interrupt path. Between ticks the core waits in idle
 * (WAIT with OSCCON.SLPEN clear), as low-power firmware would; SW0 is
 * sampled at each tick. A slower tick keeps a web session's virtual time
 * close to the host's on a busy machine.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include <sys/attribs.h>
#include "board.h"
#include "console.h"

static volatile uint32_t ticks;            /* 10 ms each */

void __ISR(_TIMER_2_VECTOR, IPL4SOFT) timer2_isr(void)
{
    IFS0CLR = _IFS0_T2IF_MASK;
    ticks++;
}

static uint32_t now_ticks(void)
{
    return ticks;
}

int main(void)
{
    uint32_t last = 0, presses = 0;
    int was = 0;

    console_init();
    LED0_OFF();
    LED0_ANSELCLR = LED0_MASK;
    LED0_TRISCLR = LED0_MASK;
    SW0_ANSELCLR = SW0_MASK;
    SW0_TRISSET = SW0_MASK;

    /* Timer2: PBCLK / 64, period 10 ms (DS60001185H chapter 14) */
    T2CON = 0;
    TMR2 = 0;
    PR2 = PBCLK_HZ / 64 / 100 - 1;
    T2CONSET = 6 << _T2CON_TCKPS_POSITION;
    IPC2CLR = _IPC2_T2IP_MASK | _IPC2_T2IS_MASK;
    IPC2SET = 4 << _IPC2_T2IP_POSITION;
    IFS0CLR = _IFS0_T2IF_MASK;
    IEC0SET = _IEC0_T2IE_MASK;
    INTCONSET = _INTCON_MVEC_MASK;
    __builtin_enable_interrupts();
    T2CONSET = _T2CON_ON_MASK;

    console_puts("PP blinky: " BOARD_BANNER "\r\n");
    console_puts("LED0 blinks at 2 Hz; hold SW0 for 8 Hz\r\n");
    for (;;) {
        uint32_t t = now_ticks();
        int pressed;

        while (now_ticks() == t) {
            _wait();
        }
        t = now_ticks();
        pressed = !(SW0_PORT & SW0_MASK);

        if (pressed && !was) {
            presses++;
            console_puts("SW0 pressed count=0x");
            console_hex(presses, 4);
            console_puts("\r\n");
        }
        was = pressed;
        if (t - last >= (pressed ? 6U : 25U)) {
            last = t;
            LED0_LATINV = LED0_MASK;
        }
    }
}

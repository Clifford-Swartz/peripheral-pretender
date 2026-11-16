/*
 * Blinky demo for the web board view: LED0 blinks at 2 Hz, at 8 Hz while
 * SW0 is held, and each press is reported on the VCOM port. Runs forever.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "console.h"
#include "sys_init.h"
#include "util.h"

/* SW0_INIT, SW0_PRESSED (sys_init.h): to ground, no external pull-up */

int main(void)
{
    uint32_t ms = 0, presses = 0;
    int was = 0;

    sys_initialize();
    systick_start();
    console_puts("PP blinky: " BOARD_BANNER "\r\n");
    console_puts("LED0 blinks at 2 Hz; hold SW0 for 8 Hz\r\n");

    LED0_OFF();
    LED0_INIT();
    SW0_INIT();

    for (;;) {
        int now = SW0_PRESSED();

        if (now && !was) {
            presses++;
            console_puts("SW0 pressed");
            put_field("count", presses, 4);
            console_puts("\r\n");
        }
        was = now;
        if (++ms >= (now ? 62U : 250U)) {
            ms = 0;
            LED0_TOGGLE();
        }
        delay_ms(1);
    }
}

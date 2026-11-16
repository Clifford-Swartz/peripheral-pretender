/*
 * hello for a kit of the table (BOARD=...): the banner, the identity
 * registers, three blinks of LED0 and "PP:EXIT 0" on the virtual COM port.
 * The AVR64EA48 Curiosity Nano keeps hello.c, its first-light image with a
 * golden transcript.
 *
 * Runs at the reset clock, so it needs no protected writes.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "board.h"
#include <util/delay.h>

static void field(const char *name, uint8_t v)
{
    console_putc(' ');
    console_puts(name);
    console_puts("=0x");
    console_hex2(v);
}

int main(void)
{
    console_init();
    LED0_OFF();
    LED0_PORT.DIRSET = LED0_bm;

    console_puts("\r\nPP avr-hello: " BOARD_BANNER "\r\n");
    console_puts("id:");
    field("sig0", SIGROW.DEVICEID0);
    field("sig1", SIGROW.DEVICEID1);
    field("sig2", SIGROW.DEVICEID2);
    field("rev", SYSCFG.REVID);
    console_puts("\r\nclock:");
    field("mclkctrla", CLKCTRL.MCLKCTRLA);
    field("mclkctrlb", CLKCTRL.MCLKCTRLB);
    console_puts("\r\n");

    for (uint8_t i = 0; i < 6; i++) {
        LED0_PORT.OUTTGL = LED0_bm;
        _delay_ms(150);
    }
    console_puts("PP:EXIT 0\r\n");
    console_flush();
    for (;;) {
    }
}

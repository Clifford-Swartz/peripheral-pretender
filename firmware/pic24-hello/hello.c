/*
 * hello for a PIC24/dsPIC kit: the banner, the identity words (DEVID,
 * DEVREV by table read), the clock registers, three blinks of LED0 and
 * "PP:EXIT 0" on the console.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "board.h"

static uint16_t table_read(uint16_t page, uint16_t addr)
{
    uint16_t v;

    TBLPAG = page;
    v = __builtin_tblrdl(addr);
    return v;
}

static void field(const char *name, uint16_t v)
{
    console_putc(' ');
    console_puts(name);
    console_puts("=0x");
    console_hex4(v);
}

int main(void)
{
    console_init();
    LED0_OFF();
    LED0_INIT();

    console_puts("\r\nPP pic24-hello: " BOARD_BANNER "\r\n");
    console_puts("id:");
    field("devid", table_read(0xff, 0x0000));
    field("devrev", table_read(0xff, 0x0002));
    console_puts("\r\nclock:");
    field("osccon", OSCCON);
    field("clkdiv", CLKDIV);
    field("rcon", RCON);
    console_puts("\r\n");

    for (int i = 0; i < 6; i++) {
        LED0_TOGGLE();
        delay_ms(150);
    }
    console_puts("PP:EXIT 0\r\n");
    console_flush();
    for (;;) {
    }
}

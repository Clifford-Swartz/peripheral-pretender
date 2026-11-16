/*
 * hello for a PIC18 kit (BOARD=...): the banner, the identity words, the
 * clock registers, three blinks of LED0 and "PP:EXIT 0" on the virtual COM
 * port, the PIC18 counterpart of firmware/hello and firmware/avr-hello.
 *
 * The device ID word sits at 0x3FFFFE and the revision ID at 0x3FFFFC
 * (DS40002147H 8.4); table reads fetch them.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "console.h"

/*
 * XC8 keeps TBLPTRU:TBLPTRH at its constant data page between string
 * reads: put them back.
 */
static uint8_t table_read(uint32_t addr)
{
    uint8_t u = TBLPTRU, h = TBLPTRH;

    TBLPTRU = (uint8_t)(addr >> 16);
    TBLPTRH = (uint8_t)(addr >> 8);
    TBLPTRL = (uint8_t)addr;
    asm("TBLRD*");
    TBLPTRU = u;
    TBLPTRH = h;
    return TABLAT;
}

static void field(const char *name, uint8_t v)
{
    console_putc(' ');
    console_puts(name);
    console_puts("=0x");
    console_hex2(v);
}

void main(void)
{
    console_init();
    LED0_INIT();

    console_puts("\r\nPP pic18-hello: " BOARD_BANNER "\r\n");
    console_puts("id:");
    field("devid_h", table_read(0x3FFFFFUL));
    field("devid_l", table_read(0x3FFFFEUL));
    field("revid_h", table_read(0x3FFFFDUL));
    field("revid_l", table_read(0x3FFFFCUL));
    console_puts("\r\nclock:");
    field("osccon2", OSCCON2);
    field("oscfrq", OSCFRQ);
    console_puts("\r\n");

    for (uint8_t i = 0; i < 6; i++) {
        LED0_TOGGLE();
        __delay_ms(150);
    }
    console_puts("PP:EXIT 0\r\n");
    console_flush();
    for (;;) {
    }
}

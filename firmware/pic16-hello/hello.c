/*
 * hello for a PIC16 Curiosity Nano: the banner, the identity words, the
 * clock, three blinks of LED0 and "PP:EXIT 0" on the virtual COM port.
 *
 * The device and revision IDs are read through NVMREG (NVMCON1.NVMREGS,
 * addresses 0x8006 and 0x8005: DS40001985B 4.9 and 6.4.1).
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "board.h"
#include "console.h"

static uint16_t nvm_read(uint16_t addr, uint8_t regs)
{
    NVMCON1 = regs ? 0x40 : 0x00;           /* NVMREGS */
    NVMADRH = (uint8_t)(addr >> 8);
    NVMADRL = (uint8_t)addr;
    NVMCON1bits.RD = 1;
    return (uint16_t)NVMDATH << 8 | NVMDATL;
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
    uint16_t devid = nvm_read(0x0006, 1);
    uint16_t revid = nvm_read(0x0005, 1);

    console_init();
    LED0_OFF();
    LED0_ANSEL &= (uint8_t)~LED0_MASK;
    LED0_TRIS &= (uint8_t)~LED0_MASK;

    console_puts("\r\nPP pic16-hello: " BOARD_BANNER "\r\n");
    console_puts("id:");
    field("devid_h", (uint8_t)(devid >> 8));
    field("devid_l", (uint8_t)devid);
    field("rev_h", (uint8_t)(revid >> 8));
    field("rev_l", (uint8_t)revid);
    console_puts("\r\nclock:");
    field("oscfrq", OSCFRQ);
    field("oscstat", OSCSTAT);
    console_puts("\r\n");

    for (uint8_t i = 0; i < 6; i++) {
        LED0_LAT ^= LED0_MASK;
        __delay_ms(150);
    }
    console_puts("PP:EXIT 0\r\n");
    console_flush();
    for (;;) {
    }
}

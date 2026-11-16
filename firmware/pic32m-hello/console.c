/*
 * pic32m-hello console: the board's UART at 115200 8N1, polled.
 *
 * DS60001185H chapter 20: with BRGH = 1 the baud rate is PBCLK / (4 *
 * (UxBRG + 1)); UTXEN starts the transmitter, UTXBF says the buffer is
 * full, TRMT that the last bit has left.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "board.h"
#include "console.h"

#define BAUD    115200UL

void console_init(void)
{
    CONSOLE_PPS();
    CONSOLE_MODE = 0;
    CONSOLE_BRG = (PBCLK_HZ + 2 * BAUD) / (4 * BAUD) - 1;
    CONSOLE_STA = _U1STA_UTXEN_MASK | _U1STA_URXEN_MASK;
    CONSOLE_MODE = _U1MODE_ON_MASK | _U1MODE_BRGH_MASK;
}

void console_putc(char c)
{
    while (CONSOLE_STA & _U1STA_UTXBF_MASK) {
    }
    CONSOLE_TXREG = (uint8_t)c;
}

void console_puts(const char *s)
{
    while (*s) {
        console_putc(*s++);
    }
}

void console_hex(uint32_t v, unsigned digits)
{
    static const char hex[] = "0123456789ABCDEF";

    while (digits--) {
        console_putc(hex[(v >> (4 * digits)) & 0xF]);
    }
}

void console_field(const char *name, uint32_t v)
{
    console_putc(' ');
    console_puts(name);
    console_puts("=0x");
    console_hex(v, 8);
}

void console_flush(void)
{
    while (!(CONSOLE_STA & _U1STA_TRMT_MASK)) {
    }
}

void console_exit(unsigned code)
{
    console_puts("PP:EXIT ");
    console_putc('0' + code % 10);
    console_puts("\r\n");
    console_flush();
    for (;;) {
    }
}

void delay_ms(unsigned ms)
{
    uint32_t start = _CP0_GET_COUNT();
    uint32_t ticks = ms * (SYSCLK_HZ / 2000);

    while (_CP0_GET_COUNT() - start < ticks) {
    }
}

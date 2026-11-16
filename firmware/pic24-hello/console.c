/*
 * The console: the board's UART at 115200 8N1 (polled), and a busy delay.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "board.h"

#ifdef CONSOLE_UART_V2
/*
 * The dsPIC33C's UART (dsPIC33CK64MC105 family data sheet, UxMODE,
 * UxMODEH, UxSTA, UxSTAH): the baud clock is FP = FOSC / 2 = FCY
 * (BCLKSEL 00), divided by 4 with BRGH (BCLKMOD 0).
 */
void console_init(void)
{
    BOARD_PINS_INIT();
    CONSOLE_BRG = (FCY / 4 / 115200) - 1;   /* BRGH = 1: 4 clocks a bit */
    CONSOLE_MODE = 0x80b0;                  /* UARTEN, BRGH, UTXEN, URXEN */
}

void console_putc(char c)
{
    while (CONSOLE_STAH & 0x0010) {         /* UTXBF */
    }
    CONSOLE_TXREG = (uint8_t)c;
}

#define CONSOLE_TRMT 0x0080
#else
void console_init(void)
{
    BOARD_PINS_INIT();
    CONSOLE_BRG = (FCY / 4 / 115200) - 1;   /* BRGH = 1: 4 clocks a bit */
    CONSOLE_MODE = 0x8008;                  /* UARTEN, BRGH */
    CONSOLE_STA = 0x0400;                   /* UTXEN */
}

void console_putc(char c)
{
    while (CONSOLE_STA & 0x0200) {          /* UTXBF */
    }
    CONSOLE_TXREG = (uint8_t)c;
}

#define CONSOLE_TRMT 0x0100
#endif

void console_puts(const char *s)
{
    while (*s) {
        console_putc(*s++);
    }
}

void console_hex4(uint16_t v)
{
    static const char hex[] = "0123456789ABCDEF";

    for (int i = 12; i >= 0; i -= 4) {
        console_putc(hex[(v >> i) & 0xF]);
    }
}

void console_flush(void)
{
    while (!(CONSOLE_STA & CONSOLE_TRMT)) {
    }
}

/* About 1 ms per count at FCY: the loop is 4 cycles a turn */
void delay_ms(uint16_t ms)
{
    while (ms--) {
        __builtin_nop();
        for (volatile uint16_t i = 0; i < FCY / 1000 / 12; i++) {
        }
    }
}

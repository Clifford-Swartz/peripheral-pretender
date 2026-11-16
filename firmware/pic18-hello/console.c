/*
 * Virtual COM port output for pic18-hello: the board's UART at 115200 8N1
 * from Fosc = 64 MHz, high-speed baud generator: 64 MHz / (4 * (138 + 1))
 * = 115108 baud (DS40002147H Table 34-2). An EUSART (VCOM_EUSART) gets the
 * same rate with BRG16 = BRGH = 1 (DS40002043F Table 29-3).
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "console.h"

#define BRG_115200  ((uint16_t)(_XTAL_FREQ / (4UL * 115200UL) - 1UL))

void console_init(void)
{
    VCOM_PINS();
    VCOM_BRGL = BRG_115200 & 0xFF;
    VCOM_BRGH = BRG_115200 >> 8;
#ifdef VCOM_EUSART
    VCOM_BAUDCON = 0x08;        /* BRG16 */
    VCOM_TXSTA = 0x24;          /* TXEN, BRGH, asynchronous */
    VCOM_RCSTA = 0x90;          /* SPEN, CREN */
#else
    VCOM_CON0 = 0xB0;           /* BRGS, TXEN, RXEN, asynchronous 8-bit */
    VCOM_CON1 = 0x80;           /* ON */
#endif
}

void console_putc(char c)
{
    while (!VCOM_TX_READY()) {
    }
    VCOM_TXB = (uint8_t)c;
}

void console_puts(const char *s)
{
    while (*s) {
        console_putc(*s++);
    }
}

void console_hex2(uint8_t v)
{
    static const char digits[] = "0123456789ABCDEF";

    console_putc(digits[v >> 4]);
    console_putc(digits[v & 0x0F]);
}

void console_flush(void)
{
    while (!VCOM_TX_DONE()) {
    }
}

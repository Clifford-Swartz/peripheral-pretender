/*
 * Virtual COM port output (115200 8N1, board.h names the USART) for avr-hello.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "board.h"

/* The AVR LA's flags live in INTFLAGS */
#ifdef USART_ENABLE_bm
#define TX_FLAGS        INTFLAGS
#define TX_DRE_bm       USART_DRE_bm
#define TX_DONE_bm      USART_TXC_bm
#else
#define TX_FLAGS        STATUS
#define TX_DRE_bm       USART_DREIF_bm
#define TX_DONE_bm      USART_TXCIF_bm
#endif

/* USART1 normal mode: BAUD = 64 * f / (16 * baud) */
#define BAUD_VALUE(b)   ((uint16_t)((4UL * F_CPU + (b) / 2U) / (b)))

void console_init(void)
{
#ifdef VCOM_ROUTE
    VCOM_ROUTE();
#endif
    VCOM_TX_PORT.DIRSET = VCOM_TX_bm;
    VCOM_USART.BAUD = BAUD_VALUE(115200UL);
    VCOM_USART.CTRLB = USART_TXEN_bm;
#ifdef USART_ENABLE_bm
    VCOM_USART.CTRLA |= USART_ENABLE_bm;            /* AVR LA */
#endif
}

void console_putc(char c)
{
    while (!(VCOM_USART.TX_FLAGS & TX_DRE_bm)) {
    }
    VCOM_USART.TXDATAL = (uint8_t)c;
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

/* Wait until the last character has left the shift register */
void console_flush(void)
{
    while (!(VCOM_USART.TX_FLAGS & TX_DONE_bm)) {
    }
}

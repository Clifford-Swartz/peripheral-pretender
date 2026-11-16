/*
 * EDBG VCOM console on the board's SERCOM (VCOM_USART). A board with another
 * UART says how in board.h: VCOM_TX_READY(), VCOM_TX_DONE(), VCOM_PUT(),
 * VCOM_TX_IRQ_ON() and VCOM_TX_IRQ_OFF().
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include <stddef.h>

#include "console.h"
#include "sys_init.h"

#ifndef VCOM_TX_READY
#define VCOM_TX_READY() \
    ((VCOM_USART->SERCOM_INTFLAG & SERCOM_USART_INT_INTFLAG_DRE_Msk) != 0U)
#define VCOM_TX_DONE() \
    ((VCOM_USART->SERCOM_INTFLAG & SERCOM_USART_INT_INTFLAG_TXC_Msk) != 0U)
#define VCOM_PUT(c)         (VCOM_USART->SERCOM_DATA = (uint8_t)(c))
#define VCOM_TX_IRQ_ON() \
    (VCOM_USART->SERCOM_INTENSET = SERCOM_USART_INT_INTENSET_DRE_Msk)
#define VCOM_TX_IRQ_OFF() \
    (VCOM_USART->SERCOM_INTENCLR = SERCOM_USART_INT_INTENCLR_DRE_Msk)
#endif

/* Rest of the text VCOM_Handler still has to send; NULL when idle. */
static const char *volatile irq_text;

void console_putc(char c)
{
    while (!VCOM_TX_READY()) {
    }
    VCOM_PUT(c);
}

void console_puts(const char *s)
{
    while (*s != '\0') {
        console_putc(*s++);
    }
}

void console_put_hex(uint32_t value, unsigned int digits)
{
    static const char hex[] = "0123456789ABCDEF";

    while (digits > 0U) {
        digits--;
        console_putc(hex[(value >> (4U * digits)) & 0xFU]);
    }
}

void console_put_dec(uint32_t value)
{
    char buf[10];
    unsigned int n = 0;

    do {
        buf[n++] = (char)('0' + value % 10U);
        value /= 10U;
    } while (value != 0U);
    while (n > 0U) {
        console_putc(buf[--n]);
    }
}

void console_flush(void)
{
    while (!VCOM_TX_DONE()) {
    }
}

void console_irq_write(const char *s)
{
    irq_text = s;
    VCOM_TX_IRQ_ON();
}

bool console_irq_busy(void)
{
    return irq_text != NULL;
}

const char *console_irq_cancel(void)
{
    const char *rest;

    VCOM_TX_IRQ_OFF();
    rest = irq_text;
    irq_text = NULL;
    return rest;
}

/*
 * IRQ13.  The line is level-triggered (INTFLAG & INTENSET), so it stays
 * pending while DRE is set and the handler runs again for the next byte.
 * On silicon it can also be entered while DATA is still full; that entry
 * just returns.
 */
void VCOM_Handler(void)
{
    const char *p = irq_text;

    if (!VCOM_TX_READY()) {
        return;
    }
    if (p != NULL && *p != '\0') {
        VCOM_PUT(*p++);
    }
    if (p == NULL || *p == '\0') {
        VCOM_TX_IRQ_OFF();
        p = NULL;
    }
    irq_text = p;
}

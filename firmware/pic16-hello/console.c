/*
 * Virtual COM port output (115200 8N1 on the EUSART board.h names, routed
 * by its PPS settings) for pic16-hello.
 *
 * EUSART asynchronous mode with BRG16 = 1 and BRGH = 1: the baud rate is
 * FOSC / (4 * (SPnBRG + 1)) (PIC16(L)F18426/46 data sheet DS40001985B,
 * EUSART baud rate formulas). Characters go out when the shift register
 * is empty (TXnSTA.TRMT): TXnIF sits in a different PIR on each part.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "board.h"
#include "console.h"

#define CAT_(a, b, c)   a##b##c
#define CAT(a, b, c)    CAT_(a, b, c)
#define V_TXSTA         CAT(TX, VCOM_EUSART, STA)
#define V_TXSTAbits     CAT(TX, VCOM_EUSART, STAbits)
#define V_RCSTA         CAT(RC, VCOM_EUSART, STA)
#define V_BAUDCONbits   CAT(BAUD, VCOM_EUSART, CONbits)
#define V_SPBRGL        CAT(SP, VCOM_EUSART, BRGL)
#define V_SPBRGH        CAT(SP, VCOM_EUSART, BRGH)
#define V_TXREG         CAT(TX, VCOM_EUSART, REG)

#define VCOM_BRG ((uint16_t)((_XTAL_FREQ + 2UL * 115200UL) / \
                             (4UL * 115200UL) - 1U))

void console_init(void)
{
    VCOM_ROUTE();
    VCOM_TX_TRIS &= (uint8_t)~VCOM_TX_MASK;
    VCOM_RX_ANSEL &= (uint8_t)~VCOM_RX_MASK;
    V_BAUDCONbits.BRG16 = 1;
    V_SPBRGL = (uint8_t)VCOM_BRG;
    V_SPBRGH = (uint8_t)(VCOM_BRG >> 8);
    V_TXSTA = 0x24;                 /* TXEN, BRGH */
    V_RCSTA = 0x90;                 /* SPEN, CREN */
}

void console_putc(char c)
{
    while (!V_TXSTAbits.TRMT) {
    }
    V_TXREG = (uint8_t)c;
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
    while (!V_TXSTAbits.TRMT) {
    }
}

/* UART RX/TX acceptance. Copyright (c) 2026 Clifford Swartz. MIT License. */
#include "console.h"
#include "sys_init.h"
int main(void)
{
    sys_initialize();
    console_puts("UART ready: " BOARD_BANNER "\r\n");
    for (;;) {
        if (VCOM_USART->SERCOM_INTFLAG & SERCOM_USART_INT_INTFLAG_RXC_Msk) {
            char c = (char)VCOM_USART->SERCOM_DATA;
            console_putc(c);
        }
    }
}

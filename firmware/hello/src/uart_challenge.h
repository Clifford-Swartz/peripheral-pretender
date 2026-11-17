/* Explicit startup gate for reviewed UART self-tests. No flash commands.
 * Requires idle SysTick, polling VCOM, and normal board startup first.
 * This proves response to a fresh host challenge, not debug-register state. */
#ifndef PP_UART_CHALLENGE_H
#define PP_UART_CHALLENGE_H
#include "check.h"

static int pp_challenge_byte(unsigned *waited_ms, unsigned *errors)
{
    while (!(VCOM_USART->SERCOM_INTFLAG & SERCOM_USART_INT_INTFLAG_RXC_Msk)) {
        if (systick_ms_elapsed() && ++*waited_ms >= 30000U) return -1;
    }
    *errors |= VCOM_USART->SERCOM_STATUS &
        (SERCOM_USART_INT_STATUS_FERR_Msk | SERCOM_USART_INT_STATUS_PERR_Msk | SERCOM_USART_INT_STATUS_BUFOVF_Msk);
    return VCOM_USART->SERCOM_DATA & 0xFFU;
}
static void pp_uart_challenge(const char *echo_prefix)
{
    uint32_t ctrl=SysTick->CTRL, load=SysTick->LOAD;
    if (ctrl & (SysTick_CTRL_ENABLE_Msk | SysTick_CTRL_TICKINT_Msk)) {
        console_puts("uart-challenge: SysTick must be idle FAIL\r\n");failures++;test_exit();
    }
    systick_start();
    console_puts("uart-challenge: awaiting 32 hex bytes and newline\r\n");console_flush();
    char nonce[33];unsigned bad=0, errors=0, waited_ms=0;
    for(unsigned n=0;n<32;n++) {
        int c=pp_challenge_byte(&waited_ms,&errors);
        if(c<0){console_puts("uart-challenge: timeout FAIL\r\n");failures++;test_exit();}
        bad+=!((c>='0'&&c<='9')||(c>='a'&&c<='f'));nonce[n]=(char)c;
    }
    nonce[32]=0;bad+=pp_challenge_byte(&waited_ms,&errors)!='\n';
    SysTick->CTRL=0;SysTick->LOAD=load;SysTick->VAL=0;SysTick->CTRL=ctrl;
    put_checked("challenge-errors",bad,0,2);put_checked("uart-errors",errors,0,2);
    put_checked("systick-restored",SysTick->LOAD==load && (SysTick->CTRL&7U)==(ctrl&7U),1,1);console_puts("\r\n");
    if(failures)test_exit();
    console_puts(echo_prefix);console_puts(nonce);console_puts("\r\n");console_flush();
}
#endif

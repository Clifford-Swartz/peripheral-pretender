/* Fresh UART challenge proves execution after a host-controlled release.
 * No NVM commands or debug-register accesses; normal board startup and VCOM.
 * Cortex-M0+ core debug registers cannot be read through the processor.
 * This does not attest physical probe removal or a cleared C_DEBUGEN bit. */
#include "check.h"
#include "pp_device_plan.h"

static uint32_t rx_errors;
volatile uint32_t release_progress;

static int receive(void)
{
    unsigned ms=0;
    while (!(VCOM_USART->SERCOM_INTFLAG & SERCOM_USART_INT_INTFLAG_RXC_Msk)) {
        if (systick_ms_elapsed() && ++ms>=30000U) return -1;
    }
    rx_errors |= VCOM_USART->SERCOM_STATUS &
        (SERCOM_USART_INT_STATUS_FERR_Msk | SERCOM_USART_INT_STATUS_PERR_Msk | SERCOM_USART_INT_STATUS_BUFOVF_Msk);
    return VCOM_USART->SERCOM_DATA & 0xFFU;
}
int main(void)
{
    sys_initialize(); systick_start(); console_puts("PP releaseprobe: " BOARD_BANNER "\r\n");
    put_checked("did",DSU_REGS->DSU_DID,PP_DEVICE_PLAN_DID,8);console_puts("\r\n");
    if (failures) test_exit();
    console_puts(PP_DEVICE_PLAN_LINE "\r\n");
    console_puts("release-ready: awaiting 32 hex bytes and newline\r\n");console_flush();
    char token[33]; unsigned bad=0;
    for(unsigned n=0;n<32;n++) {
        int c=receive();
        if(c<0){console_puts("release challenge timeout FAIL\r\n");failures++;test_exit();}
        bad+=!((c>='0' && c<='9') || (c>='a' && c<='f'));token[n]=(char)c;
    }
    token[32]=0;bad+=receive()!='\n';
    put_checked("challenge-errors",bad,0,2);put_checked("uart-errors",rx_errors,0,2);console_puts("\r\n");
    if(failures)test_exit();
    console_puts("release-echo nonce=");console_puts(token);console_puts("\r\n");
    for(unsigned sample=0;sample<3;sample++) {
        uint32_t before=release_progress;unsigned ms=0;
        while(ms<10){release_progress++;if(systick_ms_elapsed())ms++;}
        console_puts("release-progress sample=");console_put_dec(sample);
        console_puts(" delta=");console_put_dec(release_progress-before);console_puts("\r\n");
        if(release_progress==before)failures++;
    }
    console_puts("releaseprobe: fresh challenge and three progress intervals complete\r\n");test_exit();
}

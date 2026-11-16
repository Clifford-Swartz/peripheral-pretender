/* Reduced TCC synchronization/direction reproduction; no IO pad dependencies. */
#include "check.h"

#define T TCC0_REGS
static void wait_sync(void)
{
    for (unsigned ms = 0; T->TCC_SYNCBUSY && ms < 100; ms++) delay_ms(1);
    put_checked("sync", T->TCC_SYNCBUSY, 0, 8);
}
int main(void)
{
    sys_initialize();
    systick_start();
    console_puts("PP tccsync: " BOARD_BANNER "\r\n");
    MCLK_REGS->MCLK_APBCMASK |= MCLK_APBCMASK_TCC0_Msk;
    GCLK_REGS->GCLK_GENCTRL[1] = GCLK_GENCTRL_SRC_OSC48M |
        GCLK_GENCTRL_DIV(250U) | GCLK_GENCTRL_GENEN_Msk;
    while (GCLK_REGS->GCLK_SYNCBUSY) {}
    GCLK_REGS->GCLK_PCHCTRL[TCC0_GCLK_ID] = GCLK_PCHCTRL_GEN_GCLK1 | GCLK_PCHCTRL_CHEN_Msk;
    T->TCC_CTRLA = TCC_CTRLA_SWRST_Msk;
    wait_sync();
    T->TCC_CTRLA = TCC_CTRLA_PRESCALER_DIV1024;
    T->TCC_WAVE = TCC_WAVE_WAVEGEN_DSBOTTOM;
    T->TCC_PER = 9;
    T->TCC_CC[0] = 3;
    wait_sync();
    T->TCC_CTRLA |= TCC_CTRLA_ENABLE_Msk;
    wait_sync();
    console_puts("dual-start\r\n");
    for (unsigned i = 0; i < 20; i++) {
        delay_ms(6);
        T->TCC_CTRLBSET = TCC_CTRLBSET_CMD_READSYNC;
        wait_sync();
        put_field("count", T->TCC_COUNT, 8);
        put_field("dir", T->TCC_CTRLBSET & TCC_CTRLBSET_DIR_Msk, 1);
        console_puts("\r\n");
    }
    T->TCC_CTRLA = TCC_CTRLA_SWRST_Msk;
    wait_sync();
    T->TCC_CTRLA = TCC_CTRLA_PRESCALER_DIV1024;
    T->TCC_WAVE = TCC_WAVE_WAVEGEN_NPWM;
    T->TCC_PER = 9;
    T->TCC_CC[0] = 6;
    T->TCC_CTRLBSET = TCC_CTRLBSET_LUPD_Msk;
    wait_sync();
    T->TCC_CTRLA |= TCC_CTRLA_ENABLE_Msk;
    wait_sync();
    T->TCC_CCBUF[0] = 2;
    delay_ms(120);
    put_checked("locked-busy", T->TCC_SYNCBUSY, TCC_SYNCBUSY_CC0_Msk, 8);
    T->TCC_CTRLBSET = TCC_CTRLBSET_CMD_UPDATE;
    delay_ms(20);
    put_field("update-busy", T->TCC_SYNCBUSY, 8);
    put_field("update-ctrlb", T->TCC_CTRLBSET, 2);
    put_field("cc0", T->TCC_CC[0], 8);
    console_puts("\r\n");
#ifdef PP_TCC_BUFFER_COMMAND_WAIT
    put_checked("pending-command", T->TCC_CTRLBSET & TCC_CTRLBSET_CMD_Msk,
        TCC_CTRLBSET_CMD_UPDATE, 2);
    put_checked("pending-buffer", T->TCC_SYNCBUSY, TCC_SYNCBUSY_CC0_Msk, 8);
#else
    put_checked("completed-command", T->TCC_CTRLBSET & TCC_CTRLBSET_CMD_Msk, 0, 2);
#endif
    T->TCC_CTRLBCLR = TCC_CTRLBCLR_LUPD_Msk;
    wait_sync();
    put_checked("released-cc0", T->TCC_CC[0], 2, 8);
    console_puts("\r\n");
    test_exit();
}

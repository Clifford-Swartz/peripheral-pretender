/* Isolate the CCL IO path from filters, sequencing and the full matrix. */
#include "scope.h"
int main(void)
{
    sys_initialize();systick_start();
    console_puts("PP cclpins: " BOARD_BANNER "\r\n");
    MCLK_REGS->MCLK_APBCMASK |= MCLK_APBCMASK_CCL_Msk;
    GCLK_REGS->GCLK_PCHCTRL[CCL_GCLK_ID] = GCLK_PCHCTRL_GEN_GCLK0 | GCLK_PCHCTRL_CHEN_Msk;
    scope_pmux(0,7,8,0);
    for(unsigned pad=4;pad<=16;pad+=12) {
        scope_pmux(0,pad,8,PORT_PINCFG_PULLEN_Msk);
        CCL_REGS->CCL_CTRL=CCL_CTRL_SWRST_Msk;
        CCL_REGS->CCL_LUTCTRL[0]=CCL_LUTCTRL_INSEL0_IO | CCL_LUTCTRL_TRUTH(0xAA) | CCL_LUTCTRL_ENABLE_Msk;
        CCL_REGS->CCL_CTRL=CCL_CTRL_ENABLE_Msk;
        for(unsigned value=0;value<2;value++) {
            scope_pull(0,pad,value);delay_ms(1);
            put_field("pad",pad,2);put_field("value",value,1);
            put_field("in",PORT_REGS->GROUP[0].PORT_IN,8);
            put_field("lut",CCL_REGS->CCL_LUTCTRL[0],8);
            console_puts("\r\n");
        }
        scope_release(0,pad);
    }
    CCL_REGS->CCL_CTRL=CCL_CTRL_SWRST_Msk;
    scope_pmux(0,8,8,PORT_PINCFG_PULLEN_Msk);
    scope_pmux(0,9,8,PORT_PINCFG_PULLEN_Msk);
    scope_pmux(0,10,8,PORT_PINCFG_PULLEN_Msk);
    scope_pmux(0,11,8,0);
    CCL_REGS->CCL_LUTCTRL[1]=CCL_LUTCTRL_INSEL0_IO | CCL_LUTCTRL_TRUTH(0xAA) | CCL_LUTCTRL_ENABLE_Msk;
    CCL_REGS->CCL_CTRL=CCL_CTRL_ENABLE_Msk;
    for(unsigned value=0;value<8;value++) {
        scope_pull(0,8,value&1);scope_pull(0,9,value&2);scope_pull(0,10,value&4);delay_ms(1);
        put_field("lut1-value",value,1);put_field("in",PORT_REGS->GROUP[0].PORT_IN,8);
        console_puts("\r\n");
    }
    CCL_REGS->CCL_CTRL=CCL_CTRL_SWRST_Msk;
    test_exit();
}

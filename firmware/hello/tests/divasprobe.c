#include "divas_helpers.h"
int main(void)
{
    sys_initialize();console_puts("PP divasprobe: " BOARD_BANNER "\r\n");
    put_checked("did",DSU_REGS->DSU_DID,0x11060202U,8);end_line();
    if(DSU_REGS->DSU_DID!=0x11060202U)test_exit();
    console_puts("reset");put_field("ctrl",A->DIVAS_CTRLA,2);put_field("status",A->DIVAS_STATUS,2);
    put_field("dividend",A->DIVAS_DIVIDEND,8);put_field("divisor",A->DIVAS_DIVISOR,8);put_field("result",A->DIVAS_RESULT,8);put_field("rem",A->DIVAS_REM,8);put_field("sqr",A->DIVAS_SQRNUM,8);console_puts("\r\n");
    for(unsigned bus=0;bus<2;bus++) {
        divas_registers_t *d=bus?I:A;
        d->DIVAS_CTRLA=0;d->DIVAS_DIVIDEND=100;d->DIVAS_DIVISOR=7;wait_ready(d);
        console_puts("alias-div");put_field("io",bus,1);put_field("dividend",d->DIVAS_DIVIDEND,8);put_field("divisor",d->DIVAS_DIVISOR,8);put_field("sqr",d->DIVAS_SQRNUM,8);put_field("result",d->DIVAS_RESULT,8);console_puts("\r\n");
        d->DIVAS_SQRNUM=81;wait_ready(d);
        console_puts("alias-sqrt");put_field("io",bus,1);put_field("dividend",d->DIVAS_DIVIDEND,8);put_field("divisor",d->DIVAS_DIVISOR,8);put_field("sqr",d->DIVAS_SQRNUM,8);put_field("result",d->DIVAS_RESULT,8);put_field("rem",d->DIVAS_REM,8);console_puts("\r\n");
        for(unsigned dlz=0;dlz<2;dlz++)for(unsigned wide=0;wide<2;wide++) {
            uint32_t out[9];d->DIVAS_CTRLA=dlz?DIVAS_CTRLA_DLZ_Msk:0;
            trace(out,d,wide?0xFFFFFFFFU:100U,3U);wait_ready(d);
            console_puts("trace");put_field("io",bus,1);put_field("dlz",dlz,1);put_field("wide",wide,1);
            for(unsigned j=0;j<8;j++)put_field("status",out[j],1);
            put_field("result",out[8],8);put_field("final",d->DIVAS_RESULT,8);console_puts("\r\n");
        }
        for(unsigned sign=0;sign<2;sign++)for(unsigned width=1;width<=4;width*=2) {
            d->DIVAS_CTRLA=sign;
            d->DIVAS_DIVIDEND=0x12345678U;d->DIVAS_DIVISOR=0x1000U;wait_ready(d);
            if(width==1)*(volatile uint8_t*)&d->DIVAS_DIVIDEND=0x81;
            else if(width==2)store16(&d->DIVAS_DIVIDEND,0x8001);
            else d->DIVAS_DIVIDEND=0xFFFF8001U;
            if(width==1)*(volatile uint8_t*)&d->DIVAS_DIVISOR=3;
            else if(width==2)store16(&d->DIVAS_DIVISOR,3);
            else d->DIVAS_DIVISOR=3;
            wait_ready(d);console_puts("width");put_field("io",bus,1);put_field("sign",sign,1);put_field("bytes",width,1);
            put_field("dividend",d->DIVAS_DIVIDEND,8);put_field("divisor",d->DIVAS_DIVISOR,8);put_field("result",d->DIVAS_RESULT,8);put_field("rem",d->DIVAS_REM,8);console_puts("\r\n");
        }
        for(unsigned which=0;which<5;which++) {
            d->DIVAS_CTRLA=DIVAS_CTRLA_DLZ_Msk;faults=0;expected_fault=1;
            if(which==3)clobber_ctrl(d);else clobber(d,which==0?8:which==1?12:which==2?24:16,7U);
            expected_fault=0;wait_ready(d);console_puts("protected");put_field("io",bus,1);put_field("which",which,1);put_field("faults",faults,1);
            put_field("ctrl",d->DIVAS_CTRLA,2);put_field("dividend",d->DIVAS_DIVIDEND,8);put_field("divisor",d->DIVAS_DIVISOR,8);put_field("result",d->DIVAS_RESULT,8);put_field("sqr",d->DIVAS_SQRNUM,8);console_puts("\r\n");
        }
        for(unsigned seed=0;seed<3;seed++) {
            A->DIVAS_SQRNUM=seed==0?0:seed==1?256:81;wait_ready(A);
            d->DIVAS_CTRLA=DIVAS_CTRLA_DLZ_Msk;faults=0;expected_fault=1;clobber(d,24,7);expected_fault=0;wait_ready(d);
            console_puts("restart");put_field("io",bus,1);put_field("seed",seed,1);put_field("faults",faults,1);put_field("sqr",d->DIVAS_SQRNUM,8);put_field("result",d->DIVAS_RESULT,8);put_field("rem",d->DIVAS_REM,8);console_puts("\r\n");
        }
    }
    A->DIVAS_CTRLA=0;A->DIVAS_DIVIDEND=0xA5A5U;A->DIVAS_DIVISOR=0;wait_ready(A);
    console_puts("dbz");put_field("flag",A->DIVAS_STATUS,2);put_field("result",A->DIVAS_RESULT,8);put_field("rem",A->DIVAS_REM,8);
    A->DIVAS_STATUS=0;put_field("write0",A->DIVAS_STATUS,2);A->DIVAS_STATUS=DIVAS_STATUS_DBZ_Msk;put_field("write1",A->DIVAS_STATUS,2);console_puts("\r\n");
    test_exit();
}

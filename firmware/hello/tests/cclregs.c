/* Exact C0 register contract. No pin mux, security or permanent-lock writes. */
#include "check.h"
#include "pp_device_plan.h"
#ifndef PP_CCL_REGISTER_HEADER
#define PP_CCL_REGISTER_HEADER "pp_ccl_register_plan.h"
#endif
#include PP_CCL_REGISTER_HEADER
#define C CCL_REGS
#define LIMIT 200000U
static uint32_t observed[PP_CCL_REGISTER_OBSERVATIONS];
static unsigned channel(uint32_t v)
{
    GCLK_REGS->GCLK_PCHCTRL[CCL_GCLK_ID]=0;unsigned i;
    for(i=0;i<LIMIT&&(GCLK_REGS->GCLK_PCHCTRL[CCL_GCLK_ID]&GCLK_PCHCTRL_CHEN_Msk);i++){}
    if(i==LIMIT)return 0;
    GCLK_REGS->GCLK_PCHCTRL[CCL_GCLK_ID]=v;
    for(i=0;i<LIMIT&&GCLK_REGS->GCLK_PCHCTRL[CCL_GCLK_ID]!=v;i++){}
    return i<LIMIT;
}
static uint32_t read_ccl(unsigned off,unsigned width)
{
    uintptr_t p=CCL_BASE_ADDRESS+off;
    return width==1?*(volatile uint8_t*)p:width==2?*(volatile uint16_t*)p:*(volatile uint32_t*)p;
}
static void write_ccl(unsigned off,unsigned width,uint32_t value)
{
    uintptr_t p=CCL_BASE_ADDRESS+off;
    if(width==1)*(volatile uint8_t*)p=value;
    else if(width==2)*(volatile uint16_t*)p=value;
    else *(volatile uint32_t*)p=value;
}
int main(void)
{
    sys_initialize();systick_start();console_puts("PP " PP_CCL_REGISTER_APP ": " BOARD_BANNER "\r\n");
    if((DSU_REGS->DSU_DID&PP_DEVICE_PLAN_DID_MASK)!=PP_DEVICE_PLAN_DID){console_puts("cclregs: exact device/revision mismatch FAIL\r\n");failures++;test_exit();return 0;}
    console_puts(PP_DEVICE_PLAN_LINE "\r\n" PP_CCL_REGISTER_LINE "\r\n");
    uint32_t old_ch=GCLK_REGS->GCLK_PCHCTRL[CCL_GCLK_ID],old_bus=MCLK_REGS->MCLK_APBCMASK;
    uint32_t old_pac[4]={PAC_REGS->PAC_STATUSA,PAC_REGS->PAC_STATUSB,PAC_REGS->PAC_STATUSC,PAC_REGS->PAC_STATUSD};
    uint32_t old_flags[5]={PAC_REGS->PAC_INTFLAGAHB,PAC_REGS->PAC_INTFLAGA,PAC_REGS->PAC_INTFLAGB,PAC_REGS->PAC_INTFLAGC,PAC_REGS->PAC_INTFLAGD},old_irq=NVIC_GetPendingIRQ(PAC_IRQn);
    if((old_ch&GCLK_PCHCTRL_WRTLOCK_Msk)||((old_pac[2]|old_flags[3])&PP_CCL_PAC_BIT)||PAC_REGS->PAC_INTENSET){console_puts("cclregs: clock/PAC state already owned FAIL\r\n");failures++;test_exit();return 0;}
    MCLK_REGS->MCLK_APBCMASK=old_bus|MCLK_APBCMASK_CCL_Msk;
    unsigned idle=C->CCL_CTRL==0;
    for(unsigned n=0;n<4;n++)idle&=C->CCL_LUTCTRL[n]==0;
    for(unsigned n=0;n<2;n++)idle&=C->CCL_SEQCTRL[n]==0;
    if(!idle){MCLK_REGS->MCLK_APBCMASK=old_bus;console_puts("cclregs: CCL already owned FAIL\r\n");failures++;test_exit();return 0;}
    unsigned setup=channel(GCLK_PCHCTRL_GEN(0)|GCLK_PCHCTRL_CHEN_Msk),count=0,bad=0;
    console_puts(PP_CCL_REGISTER_APP "-setup");put_checked("bounded",setup,1,1);console_puts("\r\n");
    if(setup)for(unsigned n=0;n<sizeof(pp_ccl_ops)/sizeof(pp_ccl_ops[0]);n++){
        unsigned kind=pp_ccl_ops[n].kind;uint32_t got=0;
        if(kind==0)write_ccl(pp_ccl_ops[n].offset,pp_ccl_ops[n].width,pp_ccl_ops[n].value);
        else if(kind==1||kind==4||kind==5){
            got=(kind==1?read_ccl(pp_ccl_ops[n].offset,pp_ccl_ops[n].width):kind==4?PAC_REGS->PAC_STATUSC:PAC_REGS->PAC_INTFLAGC)&pp_ccl_ops[n].mask;
            if(count<PP_CCL_REGISTER_OBSERVATIONS)observed[count]=got;else bad++;
            count++;bad+=got!=pp_ccl_ops[n].value;
        }else if(kind==2||kind==3)PAC_REGS->PAC_WRCTRL=PAC_WRCTRL_PERID(CCL_INSTANCE_ID)|(kind==2?PAC_WRCTRL_KEY_SET:PAC_WRCTRL_KEY_CLR);
        else if(kind==6)PAC_REGS->PAC_INTFLAGC=PP_CCL_PAC_BIT;
        else bad++;
    }
    /* Always release owned reversible protection before reset/clock cleanup. */
    if(PAC_REGS->PAC_STATUSC&PP_CCL_PAC_BIT)PAC_REGS->PAC_WRCTRL=PAC_WRCTRL_PERID(CCL_INSTANCE_ID)|PAC_WRCTRL_KEY_CLR;
    C->CCL_CTRL=CCL_CTRL_SWRST_Msk;PAC_REGS->PAC_INTFLAGC=PP_CCL_PAC_BIT;
    unsigned restored=C->CCL_CTRL!=0;
    for(unsigned n=0;n<4;n++)restored+=C->CCL_LUTCTRL[n]!=0;
    for(unsigned n=0;n<2;n++)restored+=C->CCL_SEQCTRL[n]!=0;
    restored+=!channel(old_ch);MCLK_REGS->MCLK_APBCMASK=old_bus;
    uint32_t now_pac[4]={PAC_REGS->PAC_STATUSA,PAC_REGS->PAC_STATUSB,PAC_REGS->PAC_STATUSC,PAC_REGS->PAC_STATUSD};
    uint32_t now_flags[5]={PAC_REGS->PAC_INTFLAGAHB,PAC_REGS->PAC_INTFLAGA,PAC_REGS->PAC_INTFLAGB,PAC_REGS->PAC_INTFLAGC,PAC_REGS->PAC_INTFLAGD};
    for(unsigned n=0;n<4;n++)restored+=now_pac[n]!=old_pac[n];
    for(unsigned n=0;n<5;n++)restored+=now_flags[n]!=old_flags[n];
    restored+=MCLK_REGS->MCLK_APBCMASK!=old_bus||NVIC_GetPendingIRQ(PAC_IRQn)!=old_irq||PAC_REGS->PAC_INTENSET!=0;
    for(unsigned base=0;base<count&&base<PP_CCL_REGISTER_OBSERVATIONS;base+=16){
        console_puts("reg-frame");put_field("base",base,4);console_puts(" words=");
        for(unsigned i=base;i<base+16&&i<count&&i<PP_CCL_REGISTER_OBSERVATIONS;i++)console_put_hex(observed[i],8);
        console_puts("\r\n");
    }
    console_puts(PP_CCL_REGISTER_APP "-result");put_checked("observations",count,PP_CCL_REGISTER_OBSERVATIONS,4);put_checked("errors",bad,0,4);put_checked("restore-errors",restored,0,3);console_puts("\r\n");
    console_puts(PP_CCL_REGISTER_SUMMARY "\r\n");test_exit();return 0;
}

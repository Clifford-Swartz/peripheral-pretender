/* Exact JH01 C0 TC software-reset holdout, DS60001632H34.6.2.2.
 * All eight timers, COUNT8/COUNT16, both DBGRUN values and two repeats.
 * Timers are disabled and synchronized before each SWRST. DBGCTRL must
 * survive while other touched state resets. No NVM commands or pin routing. */
#include "check.h"
#include "pp_device_plan.h"
_Static_assert(PP_DEVICE_PLAN_DID==0x11060202U && PP_DEVICE_PLAN_DID_MASK==0xFFFFFFFFU && PP_DEVICE_PLAN_REVISION==2U,"Exact C0 identity required");
static tc_registers_t *const timers[]={TC0_REGS,TC1_REGS,TC2_REGS,TC3_REGS,TC4_REGS,TC5_REGS,TC6_REGS,TC7_REGS};
static const unsigned channels[]={TC0_GCLK_ID,TC2_GCLK_ID,TC4_GCLK_ID,TC5_GCLK_ID,TC6_GCLK_ID,TC7_GCLK_ID};
#define OWNED_MASK (MCLK_APBCMASK_TC0_Msk|MCLK_APBCMASK_TC1_Msk|MCLK_APBCMASK_TC2_Msk|MCLK_APBCMASK_TC3_Msk|MCLK_APBCMASK_TC4_Msk)
#define OWNED_DMASK (MCLK_APBDMASK_TC5_Msk|MCLK_APBDMASK_TC6_Msk|MCLK_APBDMASK_TC7_Msk)
static void stop(const char *why){console_puts(why);console_puts(" FAIL\r\n");failures++;test_exit();}
static void sync(tc_registers_t *t)
{
    uint32_t start=SysTick->VAL;
    while(t->COUNT16.TC_SYNCBUSY || (t->COUNT16.TC_CTRLA&TC_CTRLA_SWRST_Msk))
        if(((start-SysTick->VAL)&0xFFFFFFU)>=4800000U)stop("timer synchronization");
}
static void reset_disabled(tc_registers_t *t)
{
    t->COUNT16.TC_CTRLA &= ~TC_CTRLA_ENABLE_Msk;sync(t);
    if(t->COUNT16.TC_CTRLA&TC_CTRLA_ENABLE_Msk)stop("timer disable before reset");
    t->COUNT16.TC_CTRLA=TC_CTRLA_SWRST_Msk;sync(t);
}
static void field(const char *name,uint32_t value){console_puts(" ");console_puts(name);console_puts("=");console_put_dec(value);}
static void clock_channel(unsigned id,uint32_t value)
{
    GCLK_REGS->GCLK_PCHCTRL[id]=value;
    uint32_t start=SysTick->VAL;
    while(GCLK_REGS->GCLK_PCHCTRL[id]!=value)
        if(((start-SysTick->VAL)&0xFFFFFFU)>=4800000U)stop("timer clock routing");
}
int main(void)
{
    sys_initialize();console_puts("PP tcrst: " BOARD_BANNER "\r\n");
    if(DSU_REGS->DSU_DID!=PP_DEVICE_PLAN_DID)stop("exact identity");
    console_puts(PP_DEVICE_PLAN_LINE "\r\n");
    SysTick->CTRL=0;SysTick->LOAD=0xFFFFFFU;SysTick->VAL=0;
    SysTick->CTRL=SysTick_CTRL_CLKSOURCE_Msk|SysTick_CTRL_ENABLE_Msk;
    uint32_t saved_apbd=MCLK_REGS->MCLK_APBDMASK;
    uint32_t saved_apbc=MCLK_REGS->MCLK_APBCMASK, saved_channel[6], saved_enable=NVIC->ISER[0];
    for(unsigned n=0;n<6;n++){
        saved_channel[n]=GCLK_REGS->GCLK_PCHCTRL[channels[n]];
        if(saved_channel[n])stop("owned timer clock precondition");
    }
    MCLK_REGS->MCLK_APBCMASK |= OWNED_MASK;MCLK_REGS->MCLK_APBDMASK |= OWNED_DMASK;
    for(unsigned n=0;n<8;n++)
        if(timers[n]->COUNT16.TC_CTRLA || timers[n]->COUNT16.TC_DBGCTRL || timers[n]->COUNT16.TC_INTENSET)
            stop("owned timer state precondition");
    for(unsigned n=0;n<6;n++){
        clock_channel(channels[n],GCLK_PCHCTRL_GEN_GCLK0|GCLK_PCHCTRL_CHEN_Msk);
    }
    unsigned observations=0,errors=0;
    for(unsigned n=0;n<8;n++)for(unsigned mode=0;mode<2;mode++)for(unsigned debug=0;debug<2;debug++)for(unsigned rep=0;rep<2;rep++){
        tc_registers_t *t=timers[n];
        t->COUNT16.TC_DBGCTRL=debug;
        t->COUNT16.TC_CTRLA=(mode?TC_CTRLA_MODE_COUNT8:TC_CTRLA_MODE_COUNT16)|TC_CTRLA_PRESCALER_DIV64;sync(t);
        t->COUNT16.TC_CTRLA |= TC_CTRLA_ENABLE_Msk;sync(t);
        t->COUNT16.TC_CTRLA &= ~TC_CTRLA_ENABLE_Msk;sync(t);
        unsigned disabled=!(t->COUNT16.TC_CTRLA&TC_CTRLA_ENABLE_Msk);
        if(!disabled)stop("timer disable control");
        if(mode){t->COUNT8.TC_COUNT=0x5AU;t->COUNT8.TC_CC[0]=0xA5U;t->COUNT8.TC_PER=0xE7U;}
        else {t->COUNT16.TC_COUNT=0x125AU;t->COUNT16.TC_CC[0]=0x14A5U;}
        sync(t);t->COUNT16.TC_CTRLBSET=TC_CTRLBSET_DIR_Msk;sync(t);
        t->COUNT16.TC_INTFLAG=TC_INTFLAG_Msk;
        t->COUNT16.TC_INTENSET=TC_INTENSET_MC0_Msk;
        unsigned before=t->COUNT16.TC_DBGCTRL;
        reset_disabled(t);
        unsigned after=t->COUNT16.TC_DBGCTRL,ctrl=t->COUNT16.TC_CTRLA,count=t->COUNT16.TC_COUNT;
        unsigned cc=t->COUNT16.TC_CC[0],enable=t->COUNT16.TC_INTENSET,flags=t->COUNT16.TC_INTFLAG;
        unsigned ctrlb=t->COUNT16.TC_CTRLBSET,busy=t->COUNT16.TC_SYNCBUSY;
        unsigned bad=!disabled || before!=debug || after!=debug || ctrl || count || cc || enable || flags || ctrlb || busy;
        errors+=bad;observations++;
        console_puts("tc-reset");field("id",n);field("mode",mode?8:16);field("debug",debug);field("rep",rep);
        field("disabled",disabled);field("before",before);field("after",after);field("ctrl",ctrl);field("count",count);
        field("cc",cc);field("enable",enable);field("flags",flags);field("ctrlb",ctrlb);field("busy",busy);field("errors",bad);
        console_puts("\r\n");
        t->COUNT16.TC_DBGCTRL=0;
    }
    for(unsigned n=0;n<8;n++){
        reset_disabled(timers[n]);timers[n]->COUNT16.TC_DBGCTRL=0;
        errors+=timers[n]->COUNT16.TC_CTRLA || timers[n]->COUNT16.TC_DBGCTRL || timers[n]->COUNT16.TC_INTENSET;
    }
    for(unsigned n=0;n<6;n++){
        clock_channel(channels[n],saved_channel[n]);
        errors+=GCLK_REGS->GCLK_PCHCTRL[channels[n]]!=saved_channel[n];
    }
    MCLK_REGS->MCLK_APBCMASK=saved_apbc;MCLK_REGS->MCLK_APBDMASK=saved_apbd;
    errors+=MCLK_REGS->MCLK_APBDMASK!=saved_apbd || MCLK_REGS->MCLK_APBCMASK!=saved_apbc || NVIC->ISER[0]!=saved_enable;
    put_checked("reset-control-restore-errors",errors,0,4);put_checked("observations",observations,64,4);console_puts("\r\n");
    console_puts("tcrst: 64 eight-instance disabled-reset cases checked; no NVM commands\r\n");test_exit();
}

/* Exact reviewed internal DAC/AC/CCL integration, no external analog drive.
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE). */
#include "check.h"
#include "pp_device_plan.h"
#ifndef PP_ANALOG_LOGIC_HEADER
#define PP_ANALOG_LOGIC_HEADER "pp_analog_logic_plan.h"
#endif
#include PP_ANALOG_LOGIC_HEADER
#define A AC_REGS
#define D DAC_REGS
#define C CCL_REGS
#define LIMIT 50000U
_Static_assert(CPU_CLOCK_HZ == 48000000U, "Reviewed settling setup requires48MHz");
static const unsigned int clocks[3]={PP_LOGIC_AC_CLOCK,PP_LOGIC_DAC_CLOCK,PP_LOGIC_CCL_CLOCK};
static const uint32_t busmask=PP_LOGIC_AC_BUS_MASK|PP_LOGIC_DAC_BUS_MASK|PP_LOGIC_CCL_BUS_MASK;
static uint32_t prior_clock[3],prior_bus;
static struct { uint8_t pmux,pincfg;uint32_t dir,out; } prior_pin[3];
static unsigned int pins_saved;
static unsigned int ac_sync(void)
{ for(unsigned int n=0;n<LIMIT;n++) if(!A->AC_SYNCBUSY) return 1;return 0; }
static unsigned int dac_sync(void)
{ for(unsigned int n=0;n<LIMIT;n++) if(!D->DAC_SYNCBUSY) return 1;return 0; }
static unsigned int ready(void)
{ for(unsigned int n=0;n<LIMIT;n++) if((A->AC_STATUSB&15U)==15U) return 1;return 0; }
static void pins_prepare(void)
{
    for(unsigned int n=0;n<3;n++) {
        unsigned int g=pp_logic_outputs[n].group,p=pp_logic_outputs[n].pin,s=(p&1U)*4U;
        uint32_t bit=1U<<p;
        prior_pin[n].pmux=PORT_REGS->GROUP[g].PORT_PMUX[p/2];
        prior_pin[n].pincfg=PORT_REGS->GROUP[g].PORT_PINCFG[p];
        prior_pin[n].dir=PORT_REGS->GROUP[g].PORT_DIR&bit;prior_pin[n].out=PORT_REGS->GROUP[g].PORT_OUT&bit;
        PORT_REGS->GROUP[g].PORT_DIRCLR=bit;
        PORT_REGS->GROUP[g].PORT_PMUX[p/2]=(prior_pin[n].pmux&~(15U<<s))|(pp_logic_outputs[n].pmux<<s);
        PORT_REGS->GROUP[g].PORT_PINCFG[p]=PORT_PINCFG_PMUXEN_Msk|PORT_PINCFG_INEN_Msk;
    }
    pins_saved=1;
}
static unsigned int output(unsigned int lut)
{
    unsigned int n=pp_logic_observer[lut];
    return (PORT_REGS->GROUP[pp_logic_outputs[n].group].PORT_IN>>pp_logic_outputs[n].pin)&1U;
}
static void route(unsigned int lut,unsigned int input,unsigned int inverse)
{
    static const uint8_t truth[3]={0xAA,0xCC,0xF0};
    C->CCL_CTRL=CCL_CTRL_SWRST_Msk;
    C->CCL_LUTCTRL[lut]=(5U<<(8U+input*4U))|((uint32_t)(truth[input]^(inverse?255U:0U))<<24)|CCL_LUTCTRL_ENABLE_Msk;
    if(lut==3) C->CCL_LUTCTRL[2]=(2U<<8)|(0xAAU<<24)|CCL_LUTCTRL_ENABLE_Msk;
    C->CCL_CTRL=CCL_CTRL_ENABLE_Msk;
}
#ifndef PP_CCL_AC_TEST
static void check_route(unsigned int code,unsigned int lut,unsigned int input,unsigned int inverse)
{
    route(lut,input,inverse);unsigned int ac_bad=0,ccl_bad=0,ready_bad=0,first=16,first_state=0,first_output=0;
    for(unsigned int pattern=0;pattern<16;pattern++) {
        for(unsigned int n=0;n<4;n++) A->AC_SCALER[n]=(pattern&(1U<<n))?47U:7U;
        delay_us(50);uint32_t states=A->AC_STATUSA&15U;unsigned int observed=output(lut),want=((pattern>>lut)&1U)^inverse;
        unsigned int r=(A->AC_STATUSB&15U)!=15U;
        if((states!=pattern || observed!=want || r) && first==16) {first=pattern;first_state=states;first_output=observed;}
        ac_bad+=states!=pattern;ccl_bad+=observed!=want;ready_bad+=r;
    }
    console_puts("aclogic_route");put_field("dac",code,3);put_field("lut",lut,1);put_field("input",input,1);put_field("inverse",inverse,1);
    put_checked("ac_errors",ac_bad,0,2);put_checked("ccl_errors",ccl_bad,0,2);put_checked("ready_errors",ready_bad,0,2);
    put_field("first_bad",first,2);put_field("first_ac",first_state,1);put_field("first_out",first_output,1);end_line();
}
#endif
#ifdef PP_CCL_AC_TEST
static unsigned int ccl_ac_clock(unsigned id,uint32_t value)
{
    GCLK_REGS->GCLK_PCHCTRL[id]&=~GCLK_PCHCTRL_CHEN_Msk;
    unsigned i;for(i=0;i<LIMIT&&(GCLK_REGS->GCLK_PCHCTRL[id]&GCLK_PCHCTRL_CHEN_Msk);i++){}
    if(i==LIMIT)return 0;
    GCLK_REGS->GCLK_PCHCTRL[id]=value;
    for(i=0;i<LIMIT&&GCLK_REGS->GCLK_PCHCTRL[id]!=value;i++){}return i<LIMIT;
}
#endif
static unsigned int cleanup(void)
{
    unsigned int bad=0;
    C->CCL_CTRL=CCL_CTRL_SWRST_Msk;
    A->AC_CTRLA=0;(void)ac_sync();
    for(unsigned int n=0;n<4;n++) A->AC_COMPCTRL[n]=0;
    (void)ac_sync();A->AC_CTRLA=AC_CTRLA_SWRST_Msk;bad+=!ac_sync();
    D->DAC_CTRLA=DAC_CTRLA_SWRST_Msk;bad+=!dac_sync();
    bad+=A->AC_CTRLA!=0 || D->DAC_CTRLA!=0 || C->CCL_CTRL!=0;
    bad+=A->AC_INTENSET!=0 || D->DAC_INTENSET!=0 || A->AC_INTFLAG!=0 || D->DAC_INTFLAG!=0;
    if(pins_saved) for(unsigned int n=0;n<3;n++) {
        unsigned int g=pp_logic_outputs[n].group,p=pp_logic_outputs[n].pin;uint32_t bit=1U<<p;
        PORT_REGS->GROUP[g].PORT_PINCFG[p]=0;
        PORT_REGS->GROUP[g].PORT_PMUX[p/2]=prior_pin[n].pmux;
        if(prior_pin[n].out) PORT_REGS->GROUP[g].PORT_OUTSET=bit;else PORT_REGS->GROUP[g].PORT_OUTCLR=bit;
        if(prior_pin[n].dir) PORT_REGS->GROUP[g].PORT_DIRSET=bit;else PORT_REGS->GROUP[g].PORT_DIRCLR=bit;
        PORT_REGS->GROUP[g].PORT_PINCFG[p]=prior_pin[n].pincfg;
        bad+=PORT_REGS->GROUP[g].PORT_PMUX[p/2]!=prior_pin[n].pmux || PORT_REGS->GROUP[g].PORT_PINCFG[p]!=prior_pin[n].pincfg;
        bad+=(PORT_REGS->GROUP[g].PORT_DIR&bit)!=prior_pin[n].dir || (PORT_REGS->GROUP[g].PORT_OUT&bit)!=prior_pin[n].out;
    }
    for(unsigned int n=0;n<3;n++) {
#ifdef PP_CCL_AC_TEST
        unsigned int bounded=ccl_ac_clock(clocks[n],prior_clock[n]);uint32_t immediate=GCLK_REGS->GCLK_PCHCTRL[clocks[n]];
        console_puts("cclac_clock_restore");put_field("channel",clocks[n],2);put_field("immediate",immediate,8);put_field("expected",prior_clock[n],8);
        put_checked("bounded",bounded,1,1);console_puts("\r\n");bad+=!bounded;
#else
        GCLK_REGS->GCLK_PCHCTRL[clocks[n]]=prior_clock[n];uint32_t immediate=GCLK_REGS->GCLK_PCHCTRL[clocks[n]];
        unsigned int count;for(count=0;count<LIMIT;count++) if(GCLK_REGS->GCLK_PCHCTRL[clocks[n]]==prior_clock[n]) break;
        console_puts("aclogic_clock_restore");put_field("channel",clocks[n],2);put_field("immediate",immediate,8);put_field("expected",prior_clock[n],8);
        put_checked("bounded",count<LIMIT,1,1);end_line();bad+=count==LIMIT;
#endif
    }
    MCLK_REGS->MCLK_APBCMASK=prior_bus;bad+=MCLK_REGS->MCLK_APBCMASK!=prior_bus;
    return bad;
}
#ifdef PP_CCL_AC_TEST
#include "ccl_ac_cases.h"
#endif
int main(void)
{
    sys_initialize();systick_start();console_puts("PP " PP_ANALOG_LOGIC_APP ": " BOARD_BANNER "\r\n");
    if((DSU_REGS->DSU_DID&PP_DEVICE_PLAN_DID_MASK)!=PP_DEVICE_PLAN_DID) {
        console_puts("aclogic: exact device/revision mismatch FAIL\r\n");failures++;test_exit();return 0;
    }
    console_puts(PP_DEVICE_PLAN_LINE "\r\n" PP_ANALOG_LOGIC_LINE "\r\n");
#ifdef PP_CCL_AC_TEST
    if(!ccl_ac_snapshot()){console_puts("cclac: PAC preconditions FAIL\r\n");failures++;test_exit();return 0;}
#endif
    prior_bus=MCLK_REGS->MCLK_APBCMASK;unsigned int locked=0;
    for(unsigned int n=0;n<3;n++) {prior_clock[n]=GCLK_REGS->GCLK_PCHCTRL[clocks[n]];locked|=prior_clock[n]&GCLK_PCHCTRL_WRTLOCK_Msk;}
    if(locked || (PAC_REGS->PAC_STATUSC&busmask)) {
        console_puts("aclogic: refused protected clock/controller FAIL\r\n");failures++;test_exit();return 0;
    }
    MCLK_REGS->MCLK_APBCMASK=prior_bus|busmask;
    if(A->AC_CTRLA || D->DAC_CTRLA || C->CCL_CTRL || A->AC_INTENSET || D->DAC_INTENSET) {
        MCLK_REGS->MCLK_APBCMASK=prior_bus;console_puts("aclogic: idle controller preconditions failed FAIL\r\n");failures++;test_exit();return 0;
    }
    unsigned int setup=1;
    for(unsigned int n=0;n<3;n++) {
#ifdef PP_CCL_AC_TEST
        setup&=ccl_ac_clock(clocks[n],GCLK_PCHCTRL_CHEN_Msk);
#else
        GCLK_REGS->GCLK_PCHCTRL[clocks[n]]=GCLK_PCHCTRL_CHEN_Msk;
        unsigned int waited;for(waited=0;waited<LIMIT;waited++) if(GCLK_REGS->GCLK_PCHCTRL[clocks[n]]&GCLK_PCHCTRL_CHEN_Msk) break;
        setup&=waited<LIMIT;
#endif
    }
    pins_prepare();D->DAC_CTRLA=DAC_CTRLA_SWRST_Msk;setup&=dac_sync();
    D->DAC_CTRLB=DAC_CTRLB_REFSEL(1)|DAC_CTRLB_IOEN_Msk;
    D->DAC_CTRLA=DAC_CTRLA_ENABLE_Msk;setup&=dac_sync();
    unsigned int waited;for(waited=0;waited<LIMIT;waited++) if(D->DAC_STATUS&DAC_STATUS_READY_Msk) break;setup&=waited<LIMIT;
    A->AC_CTRLA=AC_CTRLA_SWRST_Msk;setup&=ac_sync();A->AC_CTRLA=AC_CTRLA_ENABLE_Msk;setup&=ac_sync();
    for(unsigned int n=0;n<4;n++) {A->AC_SCALER[n]=7;A->AC_COMPCTRL[n]=AC_COMPCTRL_MUXPOS(4)|AC_COMPCTRL_MUXNEG(7)|AC_COMPCTRL_SPEED(3)|AC_COMPCTRL_OUT(1)|AC_COMPCTRL_ENABLE_Msk;}
    setup&=ac_sync();setup&=ready();
#ifdef PP_CCL_AC_TEST
    console_puts("cclac-setup");put_checked("bounded",setup,1,1);console_puts("\r\n");
    if(setup)ccl_ac_tests();
    unsigned int restore_errors=cleanup();console_puts("cclac-cleanup");put_checked("sync-errors",ccl_ac_sync_errors,0,3);put_checked("restore-errors",restore_errors,0,3);put_checked("pac-errors",ccl_ac_pac_restored(),0,3);console_puts("\r\n");
    console_puts(PP_CCL_AC_SUMMARY "\r\n");test_exit();return 0;
#else
    console_puts("aclogic_setup");put_checked("ready",setup,1,1);end_line();
    if(setup) for(unsigned int drive=0;drive<2;drive++) {
        unsigned int code=drive?640U:384U;D->DAC_DATA=code;
        console_puts("aclogic_dac");put_field("code",code,3);put_checked("synchronized",dac_sync(),1,1);end_line();delay_us(50);
        for(unsigned int lut=0;lut<4;lut++) for(unsigned int input=0;input<3;input++) for(unsigned int inverse=0;inverse<2;inverse++) check_route(code,lut,input,inverse);
    }
    unsigned int restore_errors=cleanup();console_puts("aclogic_cleanup");put_checked("restore_errors",restore_errors,0,2);end_line();
    console_puts("aclogic: 768 internal DAC/AC/CCL observations and restoration checked\r\n");test_exit();return 0;
#endif
}

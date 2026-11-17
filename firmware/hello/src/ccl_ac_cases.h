/* Internal DAC/scaler stimulus; no AC input/CMP pad remux or external drive. */
#ifndef PP_CCL_AC_CASES_H
#define PP_CCL_AC_CASES_H
static uint32_t ccl_ac_values[PP_CCL_AC_VALUES],ccl_ac_pac_status[4],ccl_ac_pac_flags[5];
static unsigned ccl_ac_count,ccl_ac_bad,ccl_ac_sync_errors;
static uint32_t ccl_ac_status(unsigned n){return n==0?PAC_REGS->PAC_STATUSA:n==1?PAC_REGS->PAC_STATUSB:n==2?PAC_REGS->PAC_STATUSC:PAC_REGS->PAC_STATUSD;}
static uint32_t ccl_ac_flags(unsigned n){return n==0?PAC_REGS->PAC_INTFLAGAHB:n==1?PAC_REGS->PAC_INTFLAGA:n==2?PAC_REGS->PAC_INTFLAGB:n==3?PAC_REGS->PAC_INTFLAGC:PAC_REGS->PAC_INTFLAGD;}
static unsigned ccl_ac_snapshot(void)
{
    for(unsigned n=0;n<4;n++)ccl_ac_pac_status[n]=ccl_ac_status(n);
    for(unsigned n=0;n<5;n++)ccl_ac_pac_flags[n]=ccl_ac_flags(n);
    return !PAC_REGS->PAC_INTENSET&&!(ccl_ac_pac_flags[3]&busmask);
}
static unsigned ccl_ac_pac_restored(void)
{
    unsigned bad=0;for(unsigned n=0;n<4;n++)bad+=ccl_ac_status(n)!=ccl_ac_pac_status[n];
    for(unsigned n=0;n<5;n++)bad+=ccl_ac_flags(n)!=ccl_ac_pac_flags[n];return bad;
}
static void ccl_ac_settle(void){delay_us(PP_CCL_AC_SETTLE_US);}
static uint32_t ccl_ac_config(unsigned out)
{
    return AC_COMPCTRL_MUXPOS(4)|AC_COMPCTRL_MUXNEG(7)|AC_COMPCTRL_SPEED(3)|AC_COMPCTRL_OUT(out)|AC_COMPCTRL_ENABLE_Msk;
}
static void ccl_ac_source(unsigned n,unsigned out)
{
    A->AC_COMPCTRL[n]&=~AC_COMPCTRL_ENABLE_Msk;ccl_ac_sync_errors+=!ac_sync();
    A->AC_COMPCTRL[n]=ccl_ac_config(out);ccl_ac_sync_errors+=!ac_sync();
    ccl_ac_sync_errors+=!ready();ccl_ac_settle();
}
static void ccl_ac_pattern(unsigned pattern)
{
    for(unsigned n=0;n<4;n++)A->AC_SCALER[n]=(pattern&(1U<<n))?PP_CCL_AC_HIGH:PP_CCL_AC_LOW;
    ccl_ac_settle();
}
static void ccl_ac_capture(unsigned n)
{
    /* Observe CCL first. AC status reads must not heal a stale internal tap. */
    unsigned seen=output(n),states=A->AC_STATUSA&15U,ready_bits=A->AC_STATUSB&15U;
    uint32_t cfg=A->AC_COMPCTRL[n];
    uint32_t value=states|(ready_bits<<4)|(seen<<8)|((!!(cfg&AC_COMPCTRL_ENABLE_Msk))<<9)|
        (((cfg&AC_COMPCTRL_OUT_Msk)>>AC_COMPCTRL_OUT_Pos)<<10)|((!!(A->AC_CTRLA&AC_CTRLA_ENABLE_Msk))<<12)|
        ((!!(C->CCL_CTRL&CCL_CTRL_ENABLE_Msk))<<13)|((!!(C->CCL_LUTCTRL[n]&CCL_LUTCTRL_ENABLE_Msk))<<14)|
        ((!!(D->DAC_STATUS&DAC_STATUS_READY_Msk))<<15)|((uint32_t)D->DAC_CTRLB<<16);
    if(ccl_ac_count<PP_CCL_AC_VALUES){
        ccl_ac_values[ccl_ac_count]=value;
        ccl_ac_bad+=(value&ccl_ac_expect[ccl_ac_count].mask)!=ccl_ac_expect[ccl_ac_count].value;
    }else ccl_ac_bad++;
    ccl_ac_count++;
}
static void ccl_ac_controls(unsigned n,unsigned x,unsigned inverse,unsigned out,unsigned code,unsigned initial)
{
    unsigned high=code==320?(1U<<n):15U,low=high&~(1U<<n);
    unsigned start=initial?high:low,changed=initial?low:high;
    ccl_ac_pattern(start);route(n,x,inverse);ccl_ac_settle();ccl_ac_capture(n);
    A->AC_COMPCTRL[n]&=~AC_COMPCTRL_ENABLE_Msk;ccl_ac_sync_errors+=!ac_sync();ccl_ac_settle();ccl_ac_capture(n);
    ccl_ac_pattern(changed);ccl_ac_capture(n);
    A->AC_COMPCTRL[n]|=AC_COMPCTRL_ENABLE_Msk;ccl_ac_sync_errors+=!ac_sync();ccl_ac_sync_errors+=!ready();ccl_ac_settle();ccl_ac_capture(n);
    ccl_ac_pattern(start);ccl_ac_capture(n);
    C->CCL_LUTCTRL[n]&=~CCL_LUTCTRL_ENABLE_Msk;ccl_ac_settle();ccl_ac_capture(n);
    C->CCL_LUTCTRL[n]|=CCL_LUTCTRL_ENABLE_Msk;ccl_ac_settle();ccl_ac_capture(n);
    C->CCL_CTRL=0;ccl_ac_settle();ccl_ac_capture(n);
    C->CCL_CTRL=CCL_CTRL_ENABLE_Msk;ccl_ac_settle();ccl_ac_capture(n);
    ccl_ac_source(n,0);ccl_ac_capture(n);
    ccl_ac_source(n,out);ccl_ac_capture(n);
    A->AC_CTRLA=0;ccl_ac_sync_errors+=!ac_sync();ccl_ac_settle();ccl_ac_capture(n);
    A->AC_CTRLA=AC_CTRLA_ENABLE_Msk;ccl_ac_sync_errors+=!ac_sync();ccl_ac_sync_errors+=!ready();ccl_ac_settle();ccl_ac_capture(n);
    C->CCL_CTRL=CCL_CTRL_SWRST_Msk;ccl_ac_settle();ccl_ac_capture(n);
}
static void ccl_ac_tests(void)
{
    for(unsigned k=0;k<sizeof(ccl_ac_cases)/sizeof(ccl_ac_cases[0]);k++){
        unsigned n=ccl_ac_cases[k].n,x=ccl_ac_cases[k].x,inverse=ccl_ac_cases[k].invert,out=ccl_ac_cases[k].out,code=ccl_ac_cases[k].code;
        D->DAC_DATA=code;ccl_ac_sync_errors+=!dac_sync();ccl_ac_settle();
        /* Each comparator's own ENABLE protects configuration independently. */
        for(unsigned s=0;s<4;s++){
            A->AC_COMPCTRL[s]&=~AC_COMPCTRL_ENABLE_Msk;ccl_ac_sync_errors+=!ac_sync();
            A->AC_COMPCTRL[s]=ccl_ac_config(out);ccl_ac_sync_errors+=!ac_sync();
        }
        ccl_ac_sync_errors+=!ready();ccl_ac_settle();
        /* DATA is write-only. VSCALE=VDD/2 distinguishes the two DAC codes. */
        route(n,x,inverse);for(unsigned s=0;s<4;s++)A->AC_SCALER[s]=PP_CCL_AC_MIDPOINT;
        ccl_ac_settle();ccl_ac_capture(n);
        if(ccl_ac_cases[k].kind==0){
            route(n,x,inverse);ccl_ac_settle();
            for(unsigned pattern=0;pattern<16;pattern++){ccl_ac_pattern(pattern);ccl_ac_capture(n);}
        }else ccl_ac_controls(n,x,inverse,out,code,ccl_ac_cases[k].initial);
    }
    for(unsigned base=0;base<ccl_ac_count&&base<PP_CCL_AC_VALUES;base+=16){
        console_puts("ac-frame");put_field("base",base,4);console_puts(" words=");
        for(unsigned i=base;i<base+16&&i<ccl_ac_count&&i<PP_CCL_AC_VALUES;i++)console_put_hex(ccl_ac_values[i],8);
        console_puts("\r\n");
    }
    console_puts("cclac-result");put_checked("values",ccl_ac_count,PP_CCL_AC_VALUES,4);put_checked("errors",ccl_ac_bad,0,4);console_puts("\r\n");
}
#endif

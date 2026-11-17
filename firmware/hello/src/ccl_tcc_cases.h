/* Static internal TCC sources; only the reviewed CCL output pads are muxed. */
#ifndef PP_CCL_TCC_CASES_H
#define PP_CCL_TCC_CASES_H
static uint32_t tt_values[PP_CCL_TCC_VALUES],tt_status[4],tt_flags_saved[5];
static unsigned tt_count,tt_bad;
static uint32_t tt_access_counts[3][15],tt_first_access[4]={0xFFFFFFFF,0xFFFFFFFF,0xFFFFFFFF,0xFFFFFFFF};
static unsigned tt_case_index,tt_source_index,tt_access_errors;
static const unsigned tt_pac_ids[3]={TCC0_INSTANCE_ID,TCC1_INSTANCE_ID,TCC2_INSTANCE_ID};
static uint32_t tt_pac_status(unsigned n){return n==0?PAC_REGS->PAC_STATUSA:n==1?PAC_REGS->PAC_STATUSB:n==2?PAC_REGS->PAC_STATUSC:PAC_REGS->PAC_STATUSD;}
static uint32_t tt_pac_flag(unsigned n){return n==0?PAC_REGS->PAC_INTFLAGAHB:n==1?PAC_REGS->PAC_INTFLAGA:n==2?PAC_REGS->PAC_INTFLAGB:n==3?PAC_REGS->PAC_INTFLAGC:PAC_REGS->PAC_INTFLAGD;}
static unsigned tt_pac_restored(void)
{
    unsigned bad=0;for(unsigned n=0;n<4;n++)bad+=tt_pac_status(n)!=tt_status[n];
    for(unsigned n=0;n<5;n++)bad+=tt_pac_flag(n)!=tt_flags_saved[n];return bad;
}
static void tt_watch(unsigned stage)
{
    uint32_t flags=PAC_REGS->PAC_INTFLAGC,owned=0;
    for(unsigned s=0;s<3;s++){
        uint32_t bit=1U<<(tt_pac_ids[s]-64U);
        if((flags&bit)&&!(tt_flags_saved[3]&bit)){
            tt_access_counts[s][stage]++;tt_access_errors++;owned|=bit;
            if(tt_first_access[0]==0xFFFFFFFFU){tt_first_access[0]=tt_case_index;tt_first_access[1]=tt_source_index;tt_first_access[2]=stage;tt_first_access[3]=flags;}
        }
    }
    /* Only newly observed errors of the three owned TCCs are W1C-cleared.
     * Every clear is counted, serialized and checked against the contract. */
    if(owned)PAC_REGS->PAC_INTFLAGC=owned;
}
static void tt_access_report(void)
{
    console_puts("tt-access counts=");for(unsigned s=0;s<3;s++)for(unsigned k=0;k<15;k++)console_put_hex(tt_access_counts[s][k],8);console_puts("\r\n");
    console_puts("tt-access first=");for(unsigned k=0;k<4;k++)console_put_hex(tt_first_access[k],8);
    console_puts(" before=");for(unsigned k=0;k<4;k++)console_put_hex(tt_status[k],8);for(unsigned k=0;k<5;k++)console_put_hex(tt_flags_saved[k],8);
    console_puts(" after=");for(unsigned k=0;k<4;k++)console_put_hex(tt_pac_status(k),8);for(unsigned k=0;k<5;k++)console_put_hex(tt_pac_flag(k),8);console_puts("\r\n");
}
static void tt_emit(uint32_t value)
{
    if(tt_count<PP_CCL_TCC_VALUES){tt_values[tt_count]=value;tt_bad+=value!=tt_expect[tt_count];}
    else tt_bad++;
    tt_count++;
}
static void tt_config(unsigned s,unsigned compare,unsigned matrix,unsigned pol,unsigned pge,unsigned pgv,unsigned inv,unsigned dt,unsigned swap)
{
    tt_source_index=s;tcc_registers_t *t=logic_tcc[s];t->TCC_CTRLA&=~TCC_CTRLA_ENABLE_Msk;sync_errors+=!wait_tcc(s);tt_watch(0);
    t->TCC_CTRLA=TCC_CTRLA_SWRST_Msk;sync_errors+=!wait_tcc(s);tt_watch(1);
    t->TCC_WAVE=TCC_WAVE_WAVEGEN_NPWM|(pol<<16)|(swap<<24);sync_errors+=!wait_tcc(s);tt_watch(2);
    t->TCC_WEXCTRL=TCC_WEXCTRL_OTMX(matrix)|(dt<<8)|(dt?(TCC_WEXCTRL_DTLS(5)|TCC_WEXCTRL_DTHS(3)):0);
    tt_watch(3);t->TCC_DRVCTRL=inv<<16;tt_watch(4);t->TCC_PER=127;sync_errors+=!wait_tcc(s);tt_watch(5);
    for(unsigned c=0;c<logic_tcc_cc[s];c++)t->TCC_CC[c]=(compare&(1U<<c))?255:0;
    sync_errors+=!wait_tcc(s);tt_watch(6);t->TCC_PATT=pge|(pgv<<8);sync_errors+=!wait_tcc(s);tt_watch(7);
    t->TCC_CTRLA=TCC_CTRLA_ENABLE_Msk;sync_errors+=!wait_tcc(s);tt_watch(8);
}
static void tt_route(unsigned n,unsigned x,unsigned invert)
{
    static const uint8_t truth[3]={0xAA,0xCC,0xF0};unsigned in[3]={0,0,0};in[x]=8;
    C->CCL_CTRL=CCL_CTRL_SWRST_Msk;C->CCL_LUTCTRL[n]=lut(in[0],in[1],in[2],truth[x]^(invert?255U:0U));
    if(n==3)C->CCL_LUTCTRL[2]=lut(2,0,0,0xAA);
    C->CCL_CTRL=CCL_CTRL_ENABLE_Msk;pause_us(PP_CCL_TCC_SETTLE);
}
static unsigned tt_levels(unsigned n,unsigned source)
{
    unsigned value=output(n); /* Read the CCL pad before source registers. */
    return value|((!!(logic_tcc[source]->TCC_CTRLA&TCC_CTRLA_ENABLE_Msk))<<1)|
        ((!!(C->CCL_CTRL&CCL_CTRL_ENABLE_Msk))<<2)|((!!(C->CCL_LUTCTRL[n]&EN))<<3);
}
static void tt_capture(unsigned n,unsigned source)
{
    tt_source_index=source;uint32_t value=tt_levels(n,source),cmp[3];tt_watch(14);
    for(unsigned s=0;s<3;s++)cmp[s]=(logic_tcc[s]->TCC_STATUS>>24)&15U;
    tt_watch(9);tcc_registers_t *t=logic_tcc[source];uint32_t wex=t->TCC_WEXCTRL;tt_watch(10);
    uint32_t wave=t->TCC_WAVE;tt_watch(11);
    value|=(cmp[source]<<4)|((wex&3U)<<8)|(((wave>>16)&15U)<<10)|(((wave>>24)&15U)<<14)|(((wex>>8)&15U)<<18)|
        (((cmp[0]&1U)|((cmp[1]&1U)<<1)|((cmp[2]&1U)<<2))<<22);
    tt_emit(value);uint32_t patt=t->TCC_PATT;tt_watch(12);uint32_t drv=t->TCC_DRVCTRL;tt_watch(13);tt_emit(patt|(((drv>>16)&255U)<<16));
}
static void tt_controls(unsigned n,unsigned x,unsigned invert,unsigned source)
{
    uint32_t bits=tt_levels(n,source);
    C->CCL_LUTCTRL[n]&=~EN;pause_us(PP_CCL_TCC_SETTLE);bits|=tt_levels(n,source)<<4;
    C->CCL_LUTCTRL[n]|=EN;pause_us(PP_CCL_TCC_SETTLE);bits|=tt_levels(n,source)<<8;
    C->CCL_CTRL=0;pause_us(PP_CCL_TCC_SETTLE);bits|=tt_levels(n,source)<<12;
    C->CCL_CTRL=CCL_CTRL_ENABLE_Msk;pause_us(PP_CCL_TCC_SETTLE);bits|=tt_levels(n,source)<<16;
    C->CCL_CTRL=CCL_CTRL_SWRST_Msk;pause_us(PP_CCL_TCC_SETTLE);bits|=tt_levels(n,source)<<20;
    tt_route(n,x,invert);bits|=tt_levels(n,source)<<24;tt_emit(bits);
}
static void tt_tests(void)
{
    for(unsigned n=0;n<4;n++)tt_status[n]=tt_pac_status(n);
    for(unsigned n=0;n<5;n++)tt_flags_saved[n]=tt_pac_flag(n);
    if(PAC_REGS->PAC_INTENSET||(tt_flags_saved[3]&logic_pac[2])){console_puts("ccltcc: PAC preconditions FAIL\r\n");failures++;return;}
    for(unsigned k=0;k<sizeof(tt_cases)/sizeof(tt_cases[0]);k++){
        tt_case_index=k;unsigned n=tt_cases[k].n,source=n%3;C->CCL_CTRL=CCL_CTRL_SWRST_Msk;
        for(unsigned s=0;s<3;s++)if(s!=source)tt_config(s,tt_cases[k].background?((1U<<logic_tcc_cc[s])-1U):0,0,0,0,0,0,0,0);
        tt_config(source,tt_cases[k].compare,tt_cases[k].matrix,tt_cases[k].polarity,tt_cases[k].pge,tt_cases[k].pgv,
            tt_cases[k].inversion,tt_cases[k].deadtime,tt_cases[k].swap);
        tt_route(n,tt_cases[k].x,tt_cases[k].invert);tt_capture(n,source);
        if(tt_cases[k].group==6)tt_controls(n,tt_cases[k].x,tt_cases[k].invert,source);
    }
    for(unsigned base=0;base<tt_count&&base<PP_CCL_TCC_VALUES;base+=16){
        console_puts("tt-frame");put_field("base",base,4);console_puts(" words=");
        for(unsigned i=base;i<base+16&&i<tt_count&&i<PP_CCL_TCC_VALUES;i++)console_put_hex(tt_values[i],8);
        console_puts("\r\n");
    }
    unsigned access_bad=0;for(unsigned s=0;s<3;s++)for(unsigned k=0;k<15;k++)access_bad+=tt_access_counts[s][k]!=tt_access_expected[s][k];
    console_puts("ccltcc-result");put_checked("values",tt_count,PP_CCL_TCC_VALUES,4);put_field("access-observations",tt_access_errors,8);put_checked("errors",tt_bad,0,4);put_checked("access-errors",access_bad,0,3);console_puts("\r\n");
}
#endif

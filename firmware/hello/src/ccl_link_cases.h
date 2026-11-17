/* Exact C0 routing experiment; included after ccllogic's owned setup/helpers.
 * Only PA07, PA11 and PA25 are observed. No external stimulus or lock writes.
 * TC4 and SysTick remain periodic until stopped, avoiding check/WFI races. */
#ifndef PP_CCL_LINK_CASES_H
#define PP_CCL_LINK_CASES_H
static volatile unsigned link_primary,link_deadman;
static unsigned link_irq_errors,link_wait_errors,link_count,link_bad;
static uint32_t link_values[PP_CCL_LINK_VALUES],link_pac_status[4],link_pac_flags[5];
static unsigned link_tc_priority,link_tick_priority;

void TC4_Handler(void)
{
    if(TC4_REGS->COUNT16.TC_INTFLAG&TC_INTFLAG_MC0_Msk){
        TC4_REGS->COUNT16.TC_INTFLAG=TC_INTFLAG_MC0_Msk;link_primary=1;
    }else link_irq_errors++;
}
void SysTick_Handler(void){link_deadman=1;}

static uint32_t link_pac_status_read(unsigned n)
{
    return n==0?PAC_REGS->PAC_STATUSA:n==1?PAC_REGS->PAC_STATUSB:n==2?PAC_REGS->PAC_STATUSC:PAC_REGS->PAC_STATUSD;
}
static uint32_t link_pac_flag_read(unsigned n)
{
    return n==0?PAC_REGS->PAC_INTFLAGAHB:n==1?PAC_REGS->PAC_INTFLAGA:n==2?PAC_REGS->PAC_INTFLAGB:n==3?PAC_REGS->PAC_INTFLAGC:PAC_REGS->PAC_INTFLAGD;
}
static unsigned link_pac_restored(void)
{
    unsigned bad=0;for(unsigned n=0;n<4;n++)bad+=link_pac_status_read(n)!=link_pac_status[n];
    for(unsigned n=0;n<5;n++)bad+=link_pac_flag_read(n)!=link_pac_flags[n];
    return bad;
}
static unsigned link_wait(unsigned us,unsigned skip_primary)
{
    tc_count16_registers_t *t=&TC4_REGS->COUNT16;
    __disable_irq();SysTick->CTRL=0;NVIC_DisableIRQ(TC4_IRQn);
    t->TC_INTENCLR=0xFF;t->TC_CTRLA&=~TC_CTRLA_ENABLE_Msk;sync_errors+=!wait_tc(4);
    t->TC_CTRLA=TC_CTRLA_SWRST_Msk;sync_errors+=!wait_tc(4);
    t->TC_CTRLA=TC_CTRLA_PRESCALER_DIV1024|TC_CTRLA_MODE_COUNT16;
    t->TC_WAVE=TC_WAVE_WAVEGEN_MFRQ;t->TC_CC[0]=(us*48U+1023U)/1024U;t->TC_CC[1]=0;sync_errors+=!wait_tc(4);
    t->TC_INTFLAG=0xFF;NVIC_ClearPendingIRQ(TC4_IRQn);SCB->ICSR=SCB_ICSR_PENDSTCLR_Msk;
    link_primary=link_deadman=0;
    NVIC_SetPriority(TC4_IRQn,2);NVIC_SetPriority(SysTick_IRQn,3);
    if(!skip_primary){t->TC_INTENSET=TC_INTENSET_MC0_Msk;NVIC_EnableIRQ(TC4_IRQn);t->TC_CTRLA|=TC_CTRLA_ENABLE_Msk;sync_errors+=!wait_tc(4);}
    SysTick->LOAD=CPU_CLOCK_HZ/20U-1U;SysTick->VAL=0;
    SysTick->CTRL=SysTick_CTRL_CLKSOURCE_Msk|SysTick_CTRL_ENABLE_Msk|SysTick_CTRL_TICKINT_Msk;
    __enable_irq();
    while(!link_primary&&!link_deadman)__WFI();
    __disable_irq();SysTick->CTRL=0;NVIC_DisableIRQ(TC4_IRQn);t->TC_INTENCLR=0xFF;
    t->TC_CTRLA&=~TC_CTRLA_ENABLE_Msk;sync_errors+=!wait_tc(4);t->TC_INTFLAG=0xFF;
    NVIC_ClearPendingIRQ(TC4_IRQn);SCB->ICSR=SCB_ICSR_PENDSTCLR_Msk;
    unsigned good=skip_primary?link_deadman&&!link_primary:link_primary&&!link_deadman;
    NVIC_SetPriority(TC4_IRQn,link_tc_priority);NVIC_SetPriority(SysTick_IRQn,link_tick_priority);
    scope_start();__enable_irq();return good;
}
static void link_settle(void){link_wait_errors+=!link_wait(2000,0);}
static void link_emit(uint32_t v)
{
    if(link_count<PP_CCL_LINK_VALUES){link_values[link_count]=v;link_bad+=v<link_expect[link_count].lo||v>link_expect[link_count].hi;}
    else link_bad++;
    link_count++;
}
static uint32_t link_pass(unsigned x,unsigned invert)
{
    unsigned t=0;for(unsigned v=0;v<8;v++)if(((v>>x)&1U)^invert)t|=1U<<v;
    return t;
}
static uint32_t link_select(unsigned x,unsigned selector,unsigned invert)
{
    unsigned in[3]={0,0,0};in[x]=selector;return lut(in[0],in[1],in[2],link_pass(x,invert));
}
static void link_observer(unsigned n){if(n==3)C->CCL_LUTCTRL[2]=lut(2,0,0,0xAA);}
static void link_reset(void){C->CCL_CTRL=CCL_CTRL_SWRST_Msk;pause_us(10);}
static unsigned link_plane(void){return output(0)|(output(1)<<1)|(output(2)<<2);}
static unsigned link_qplane(void){return output(0)|(output(2)<<1);}
static void link_take(unsigned n,uint32_t *bits,unsigned k){pause_us(10);*bits|=output(n)<<k;}

static void link_basic(unsigned n,unsigned x,unsigned invert,unsigned selector)
{
    unsigned source=(n+1)%4;uint32_t bits=0;tc_set(source,0);pause_us(40);link_reset();
    C->CCL_LUTCTRL[source]=lut(6,0,0,0xAA);C->CCL_LUTCTRL[n]=link_select(x,selector,invert);link_observer(n);
    C->CCL_CTRL=CCL_CTRL_ENABLE_Msk;link_take(n,&bits,0);
    tc_set(source,1);pause_us(40);link_take(n,&bits,1);
    C->CCL_LUTCTRL[source]&=~EN;link_take(n,&bits,2);
    C->CCL_LUTCTRL[source]|=EN;link_take(n,&bits,3);
    tc_set(source,0);pause_us(40);link_take(n,&bits,4);
    C->CCL_LUTCTRL[n]&=~EN;link_take(n,&bits,5);
    C->CCL_LUTCTRL[n]|=EN;link_take(n,&bits,6);
    C->CCL_CTRL=0;link_take(n,&bits,7);C->CCL_CTRL=CCL_CTRL_ENABLE_Msk;link_take(n,&bits,8);
    link_reset();link_take(n,&bits,9);link_emit(bits);
}
static void link_loop(unsigned drive,unsigned broken,unsigned x)
{
    for(unsigned n=0;n<4;n++)tc_set(n,n==drive);pause_us(40);link_reset();
    for(unsigned n=0;n<4;n++){
        unsigned y=(x+1)%3,in[3]={0,0,0},truth=0;in[x]=2;in[y]=6;
        for(unsigned v=0;v<8;v++)if(((v>>x)|(v>>y))&1U)truth|=1U<<v;
        C->CCL_LUTCTRL[n]=lut(in[0],in[1],in[2],truth);
    }
    C->CCL_CTRL=CCL_CTRL_ENABLE_Msk;pause_us(40);uint32_t bits=link_plane();
    C->CCL_LUTCTRL[broken]&=~EN;pause_us(40);bits|=link_plane()<<3;
    tc_set(drive,0);pause_us(40);bits|=link_plane()<<6;
    tc_set(drive,1);C->CCL_LUTCTRL[broken]|=EN;pause_us(40);bits|=link_plane()<<9;
    C->CCL_CTRL=0;pause_us(40);bits|=link_plane()<<12;
    C->CCL_CTRL=CCL_CTRL_ENABLE_Msk;pause_us(40);bits|=link_plane()<<15;
    link_reset();bits|=link_plane()<<18;link_emit(bits);
}
static void link_source(unsigned n,unsigned x,unsigned invert,unsigned filter,unsigned edge)
{
    unsigned source=(n+1)%4;tc_set(source,0);pause_us(40);link_reset();
    C->CCL_LUTCTRL[source]=lut(6,0,0,0xAA)|CCL_LUTCTRL_FILTSEL(filter)|(edge?CCL_LUTCTRL_EDGESEL_Msk:0);
    C->CCL_LUTCTRL[n]=link_select(x,2,invert);link_observer(n);C->CCL_CTRL=CCL_CTRL_ENABLE_Msk;link_settle();
}
static void link_filter(unsigned n,unsigned x,unsigned invert,unsigned filter)
{
    link_source(n,x,invert,filter,0);uint32_t bits=output(n),t=scope_now();
    tc_set((n+1)%4,1);pause_us(40);unsigned elapsed=SCOPE_US(scope_since(t));bits|=output(n)<<1;
    link_settle();bits|=output(n)<<2;tc_set((n+1)%4,0);link_settle();bits|=output(n)<<3;
    link_emit(bits);link_emit(elapsed);
}
static void link_edge(unsigned n,unsigned x,unsigned invert)
{
    link_source(n,x,invert,1,1);unsigned o=n==3?2:n;uint32_t mask=1U<<logic_outputs[o].pin,t=scope_now();
    tc_set((n+1)%4,1);unsigned prep=SCOPE_US(scope_since(t));ScopeEdge e[8];
    unsigned count=scope_record(&PORT_REGS->GROUP[logic_outputs[o].group].PORT_IN,mask,t,SCOPE_CYC(3000),e,8);
    unsigned code=count-1;for(unsigned k=0;k<3&&k<count;k++)code|=(e[k].v!=0)<<(4+k);
    link_emit(code);link_emit(count>=3?SCOPE_US(e[2].t-e[1].t):0);link_emit(count>=2?SCOPE_US(e[1].t):0);link_emit(prep);
}
static void link_sequential(unsigned pair,unsigned x,unsigned invert,unsigned mode)
{
    unsigned even=pair*2,odd=even+1,n=(even+3)%4;uint32_t bits=0;
    tc_set(even,0);tc_set(odd,0);pause_us(40);link_reset();C->CCL_SEQCTRL[pair]=mode;
    C->CCL_LUTCTRL[even]=lut(6,0,0,0xAA);C->CCL_LUTCTRL[odd]=lut(6,0,0,0xAA);
    C->CCL_LUTCTRL[n]=link_select(x,2,invert);link_observer(n);C->CCL_CTRL=CCL_CTRL_ENABLE_Msk;
    static const uint8_t gated[]={0,1,3,1,2,3},valid[]={0,1,0,2,0,1};
    const uint8_t *steps=mode==1||mode==3?gated:valid;
    for(unsigned k=0;k<6;k++){
        /* Gate goes low before D changes; avoid unintended transparent/sample windows. */
        if(mode==1||mode==3){tc_set(odd,(steps[k]>>1)&1U);pause_us(40);}
        tc_set(even,steps[k]&1U);tc_set(odd,(steps[k]>>1)&1U);link_settle();bits|=output(n)<<k;
    }
    C->CCL_LUTCTRL[even]&=~EN;link_settle();bits|=output(n)<<6;
    C->CCL_LUTCTRL[even]|=EN;link_settle();bits|=output(n)<<7;
    C->CCL_CTRL=0;link_settle();bits|=output(n)<<8;
    C->CCL_CTRL=CCL_CTRL_ENABLE_Msk;link_settle();bits|=output(n)<<9;
    link_reset();bits|=output(n)<<10;link_emit(bits);
}
static void link_pair_setup(unsigned pair,unsigned x,unsigned filter,unsigned even_feedback)
{
    for(unsigned n=0;n<4;n++)tc_set(n,0);
    tcc_set(0,0);tcc_set(1,0);pause_us(40);link_reset();
    C->CCL_SEQCTRL[0]=1;C->CCL_SEQCTRL[1]=1;
    for(unsigned p=0;p<2;p++){
        unsigned e=p*2,o=e+1;
        C->CCL_LUTCTRL[e]=lut(6,0,0,0xAA)|CCL_LUTCTRL_FILTSEL(p==pair?filter:0);
        C->CCL_LUTCTRL[o]=lut(0,0,8,0xF0);
    }
    if(even_feedback){
        unsigned y=(x+1)%3,z=(x+2)%3,in[3]={0,0,0},truth=0;in[x]=1;in[y]=6;in[z]=7;
        for(unsigned v=0;v<8;v++)if((((v>>x)|(v>>y))&1U)&&!((v>>z)&1U))truth|=1U<<v;
        /* LUT-local ENABLE protects its config even with global CCL off. */
        C->CCL_LUTCTRL[pair*2]&=~EN;
        C->CCL_LUTCTRL[pair*2]=lut(in[0],in[1],in[2],truth)|CCL_LUTCTRL_FILTSEL(filter);
    }
    C->CCL_CTRL=CCL_CTRL_ENABLE_Msk;link_settle();
}
static void link_qtake(uint32_t *bits,unsigned k){link_settle();*bits|=link_qplane()<<(2*k);}
static void link_feedback_even(unsigned pair,unsigned x,unsigned filter)
{
    unsigned e=pair*2,o=e+1,other=2*(1-pair),gate=o%3,ogate=(other+1)%3;uint32_t bits=0;
    link_pair_setup(pair,x,filter,1);bits=link_qplane();
    tc_set(e,1);tcc_set(gate,1);link_qtake(&bits,1);
    tcc_set(gate,0);pause_us(40);tc_set(e,0);tc_set(o,1);link_qtake(&bits,2);
    tc_set(o,0);link_qtake(&bits,3);
    tcc_set(gate,1);link_qtake(&bits,4);
    tc_set(other,1);tcc_set(ogate,1);link_qtake(&bits,5);
    tcc_set(ogate,0);pause_us(40);tc_set(other,0);
    C->CCL_LUTCTRL[e]&=~EN;link_qtake(&bits,6);
    C->CCL_LUTCTRL[e]|=EN;link_qtake(&bits,7);
    link_reset();bits|=link_qplane()<<16;link_emit(bits);
}
static void link_feedback_odd(unsigned pair,unsigned x,unsigned filter)
{
    unsigned e=pair*2,o=e+1,other=2*(1-pair),gate=o%3,ogate=(other+1)%3;uint32_t bits=0;
    link_pair_setup(pair,x,filter,0);bits=link_qplane();
    tc_set(e,1);tcc_set(gate,1);link_qtake(&bits,1);
    tcc_set(gate,0);pause_us(40);tc_set(e,0);link_qtake(&bits,2);
    sync_errors+=!channel(CCL_GCLK_ID,GCLK_PCHCTRL_GEN(PP_CCL_LOGIC_SLOW));
    C->CCL_LUTCTRL[o]&=~EN;C->CCL_LUTCTRL[o]=link_select(x,1,0);pause_us(40);
    bits|=link_qplane()<<6;unsigned raw=pair==0?output(1):0;
    sync_errors+=!channel(CCL_GCLK_ID,GCLK_PCHCTRL_GEN(PP_CCL_LOGIC_SLOW)|GCLK_PCHCTRL_CHEN_Msk);link_qtake(&bits,4);
    tc_set(other,1);tcc_set(ogate,1);link_qtake(&bits,5);
    tcc_set(ogate,0);pause_us(40);tc_set(other,0);tc_set(e,1);link_qtake(&bits,6);
    C->CCL_LUTCTRL[o]&=~EN;C->CCL_LUTCTRL[o]=lut(0,0,8,0xF0);tcc_set(gate,1);link_qtake(&bits,7);
    C->CCL_LUTCTRL[e]&=~EN;link_qtake(&bits,8);
    link_reset();bits|=link_qplane()<<18;link_emit(bits);if(pair==0)link_emit(raw);
}
static void link_tests(void)
{
    for(unsigned n=0;n<4;n++)link_pac_status[n]=link_pac_status_read(n);
    for(unsigned n=0;n<5;n++)link_pac_flags[n]=link_pac_flag_read(n);
    unsigned ready=__get_PRIMASK()==0&&!(SCB->SCR&SCB_SCR_SLEEPDEEP_Msk)&&!NVIC_GetEnableIRQ(TC4_IRQn)&&
        !NVIC_GetPendingIRQ(TC4_IRQn)&&!(SCB->ICSR&SCB_ICSR_PENDSTSET_Msk)&&!(SysTick->CTRL&SysTick_CTRL_TICKINT_Msk)&&
        !PAC_REGS->PAC_INTENSET&&!(link_pac_flags[3]&(1U<<22));
    if(!ready){console_puts("link-guards preconditions FAIL\r\n");failures++;return;}
    link_tc_priority=NVIC_GetPriority(TC4_IRQn);link_tick_priority=NVIC_GetPriority(SysTick_IRQn);
    unsigned primary=link_wait(1000,0),timeout=link_wait(1000,1);
    console_puts("link-guards");put_checked("primary",primary,1,1);put_checked("timeout",timeout,1,1);console_puts("\r\n");
    if(!primary||!timeout)return;
    sync_errors+=!channel(CCL_GCLK_ID,GCLK_PCHCTRL_GEN(PP_CCL_LOGIC_SLOW)|GCLK_PCHCTRL_CHEN_Msk);
    for(unsigned k=0;k<sizeof(link_cases)/sizeof(link_cases[0]);k++){
        unsigned a=link_cases[k].a,b=link_cases[k].b,c=link_cases[k].c,d=link_cases[k].d;
        switch(link_cases[k].kind){
        case 0:link_basic(a,b,c,d);break;case 1:link_loop(a,b,c);break;
        case 2:link_filter(a,b,c,d);break;case 3:link_edge(a,b,c);break;
        case 4:link_sequential(a,b,c,d);break;case 5:link_feedback_even(a,b,d);break;case 6:link_feedback_odd(a,b,d);break;
        default:link_bad++;break;
        }
    }
    for(unsigned base=0;base<link_count&&base<PP_CCL_LINK_VALUES;base+=16){
        console_puts("link-frame");put_field("base",base,4);console_puts(" words=");
        for(unsigned i=base;i<base+16&&i<link_count&&i<PP_CCL_LINK_VALUES;i++)console_put_hex(link_values[i],8);
        console_puts("\r\n");
    }
    console_puts("ccllink-result");put_checked("values",link_count,PP_CCL_LINK_VALUES,4);put_checked("errors",link_bad,0,4);put_checked("wait-errors",link_wait_errors,0,3);console_puts("\r\n");
    link_irq_errors+=NVIC_GetEnableIRQ(TC4_IRQn)||NVIC_GetPendingIRQ(TC4_IRQn)||(SCB->ICSR&SCB_ICSR_PENDSTSET_Msk)||
        NVIC_GetPriority(TC4_IRQn)!=link_tc_priority||NVIC_GetPriority(SysTick_IRQn)!=link_tick_priority||__get_PRIMASK()!=0;
}
#endif

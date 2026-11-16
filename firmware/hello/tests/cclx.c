/* Reviewed C0 extended CCL inputs: no TC pin mux or external wiring.
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE). */
#include "scope.h"
#include "pp_device_plan.h"
#include "pp_ccl_extended_plan.h"
/* cclx retains the documented ALT2 failure experiment. cclevent runs
 * only the independently verified timer/event subset through this body. */
#ifndef PP_CCL_CASE
#define PP_CCL_CASE "cclx"
#endif
#ifndef PP_CCL_ALT2_DIAGNOSTIC
#define PP_CCL_ALT2_DIAGNOSTIC 1
#endif
#if PP_CCL_ALT2_DIAGNOSTIC
#define PP_CCL_SUMMARY "2304 timer observations, 24 TC4 dynamic routes, 48 slow ALT2 holds, 384 async levels, 192 event pulses and 48 disabled controls checked"
#if !PP_CCL_TC4_OBSERVER_PRESENT
#error ALT2 diagnostic needs a generated reviewed free TC4 WO0 observation pad
#endif
#else
#define PP_CCL_SUMMARY "1536 timer observations, 384 async levels, 192 event pulses and 48 disabled controls checked"
#endif
#define C CCL_REGS
#define E EIC_REGS
#define V EVSYS_REGS
#define LIMIT 200000U
#define CYCLE_US 977U
_Static_assert(CPU_CLOCK_HZ==48000000U,"Reviewed scope needs48MHz");
static uint32_t old_bus[4],old_gen,old_channel[sizeof(pp_ccl_channels)],old_ev_channel,old_port_ev;
static struct {unsigned int group,pin;uint8_t mux,cfg;uint32_t dir,out;} pins[5+PP_CCL_ALT2_DIAGNOSTIC];
static int levels[8]={-1,-1,-1,-1,-1,-1,-1,-1};
static uint32_t bus_read(unsigned int n)
{switch(n){case 0:return MCLK_REGS->MCLK_APBAMASK;case 1:return MCLK_REGS->MCLK_APBBMASK;case 2:return MCLK_REGS->MCLK_APBCMASK;default:return MCLK_REGS->MCLK_APBDMASK;}}
static void bus_write(unsigned int n,uint32_t v)
{switch(n){case 0:MCLK_REGS->MCLK_APBAMASK=v;break;case 1:MCLK_REGS->MCLK_APBBMASK=v;break;case 2:MCLK_REGS->MCLK_APBCMASK=v;break;default:MCLK_REGS->MCLK_APBDMASK=v;}}
static unsigned int wait_gclk(void)
{for(unsigned int n=0;n<LIMIT;n++)if(!GCLK_REGS->GCLK_SYNCBUSY)return 1;return 0;}
static unsigned int wait_eic(void)
{for(unsigned int n=0;n<LIMIT;n++)if(!E->EIC_SYNCBUSY)return 1;return 0;}
static unsigned int wait_tc(unsigned int i)
{for(unsigned int n=0;n<LIMIT;n++)if(!pp_ccl_timers[i]->COUNT8.TC_SYNCBUSY)return 1;return 0;}
static void pause_us(unsigned int us)
{uint32_t t=scope_now();scope_wait_until(t,SCOPE_CYC(us));}
static unsigned int set_channel(unsigned int id,uint32_t value)
{
    GCLK_REGS->GCLK_PCHCTRL[id]=0;
    unsigned int n;for(n=0;n<LIMIT;n++)if(!(GCLK_REGS->GCLK_PCHCTRL[id]&GCLK_PCHCTRL_CHEN_Msk))break;
    if(n==LIMIT)return 0;
    GCLK_REGS->GCLK_PCHCTRL[id]=value;
    for(n=0;n<LIMIT;n++)if(GCLK_REGS->GCLK_PCHCTRL[id]==value)break;
    return n<LIMIT;
}
static void pin_setup(unsigned int index,unsigned int group,unsigned int pin,unsigned int mux,unsigned int cfg,unsigned int drive)
{
    pins[index].group=group;pins[index].pin=pin;pins[index].mux=PORT_REGS->GROUP[group].PORT_PMUX[pin/2];pins[index].cfg=PORT_REGS->GROUP[group].PORT_PINCFG[pin];
    pins[index].dir=PORT_REGS->GROUP[group].PORT_DIR&(1U<<pin);pins[index].out=PORT_REGS->GROUP[group].PORT_OUT&(1U<<pin);
    PORT_REGS->GROUP[group].PORT_DIRCLR=1U<<pin;PORT_REGS->GROUP[group].PORT_OUTCLR=1U<<pin;
    unsigned int shift=(pin&1U)*4U;
    PORT_REGS->GROUP[group].PORT_PMUX[pin/2]=(pins[index].mux&~(15U<<shift))|(mux<<shift);
    PORT_REGS->GROUP[group].PORT_PINCFG[pin]=cfg;
    if(drive)PORT_REGS->GROUP[group].PORT_DIRSET=1U<<pin;
}
static void pull(unsigned int high)
{if(high)PORT_REGS->GROUP[PP_CCL_INPUT_GROUP].PORT_OUTSET=1U<<PP_CCL_INPUT_PIN;else PORT_REGS->GROUP[PP_CCL_INPUT_GROUP].PORT_OUTCLR=1U<<PP_CCL_INPUT_PIN;}
static unsigned int monitor(void){return (PORT_REGS->GROUP[0].PORT_IN>>PP_CCL_MONITOR_PIN)&1U;}
static unsigned int output(unsigned int lut)
{unsigned int n=pp_ccl_observers[lut];return (PORT_REGS->GROUP[pp_ccl_outputs[n].group].PORT_IN>>pp_ccl_outputs[n].pin)&1U;}
static void route(unsigned int lut,unsigned int input,unsigned int source,unsigned int inverse,unsigned int enable,unsigned int invert_event)
{
    static const uint8_t truth[3]={0xAA,0xCC,0xF0};C->CCL_CTRL=CCL_CTRL_SWRST_Msk;
    for(unsigned int n=0;n<4;n++)V->EVSYS_USER[pp_ccl_users[n]]=0;
    uint32_t v=(source<<(8U+4U*input))|((uint32_t)(truth[input]^(inverse?255U:0U))<<24)|CCL_LUTCTRL_ENABLE_Msk;
    if(enable)v|=CCL_LUTCTRL_LUTEI_Msk;
    if(invert_event)v|=CCL_LUTCTRL_INVEI_Msk;
    C->CCL_LUTCTRL[lut]=v;
    if(lut==3)C->CCL_LUTCTRL[2]=(2U<<8)|(0xAAU<<24)|CCL_LUTCTRL_ENABLE_Msk;
    if(source==3 || source==11)V->EVSYS_USER[pp_ccl_users[lut]]=1;
    C->CCL_CTRL=CCL_CTRL_ENABLE_Msk;
}
static unsigned int timer_level(unsigned int m,unsigned int value)
{
    if(levels[m]==(int)value)return 1;
    tc_count8_registers_t *t=&pp_ccl_timers[m]->COUNT8;t->TC_CTRLA=TC_CTRLA_SWRST_Msk;if(!wait_tc(m))return 0;
    t->TC_CTRLA=TC_CTRLA_MODE_COUNT8;t->TC_WAVE=TC_WAVE_WAVEGEN_NPWM;t->TC_PER=0x7F;t->TC_CC[0]=(value&1U)?0xFFU:0U;t->TC_CC[1]=(value&2U)?0xFFU:0U;
    t->TC_CTRLA|=TC_CTRLA_ENABLE_Msk;if(!wait_tc(m))return 0;levels[m]=value;return 1;
}
static void timer_case(unsigned int kind,unsigned int lut,unsigned int input,unsigned int inverse)
{
    unsigned int source=kind==0?lut:kind==1?lut+1:lut+4,code=kind==0?6:kind==1?7:10;
    route(lut,input,code,inverse,0,0);unsigned int bad=0,sync=0,first=32,actual=0,hot=0,cold=0;
    for(unsigned int k=0;k<32;k++){
        unsigned int vector=k<16?1U<<k:(~(1U<<(k-16)))&65535U;
        for(unsigned int n=0;n<8;n++)sync+=!timer_level(n,(vector>>(2*n))&3U);
        pause_us(50);unsigned int observed=output(lut),want=((vector>>(2*source))&1U)^inverse;
        if(k<16)hot|=(observed^inverse)<<k;else cold|=(observed^inverse)<<(k-16);
        if(observed!=want){bad++;if(first==32){first=k;actual=observed;}}
    }
    console_puts(PP_CCL_CASE "_timer");put_field("source",code,1);put_field("lut",lut,1);put_field("input",input,1);put_field("inverse",inverse,1);
    put_checked("sync_errors",sync,0,2);put_checked("selector",(C->CCL_LUTCTRL[lut]>>(8+4*input))&15U,code,1);
    put_checked("level_errors",bad,0,2);put_field("onehot",hot,4);put_field("onecold",cold,4);put_field("first_bad",first,2);put_field("actual",actual,1);end_line();
}
static void async_case(unsigned int lut,unsigned int input,unsigned int inverse,unsigned int invert_event,unsigned int enabled)
{
    static const unsigned int states[4]={0,1,1,0};route(lut,input,11,inverse,enabled,invert_event);
    unsigned int seen=0,want=0,pinseen=0,mons=0;
    for(unsigned int n=0;n<4;n++){
        pull(states[n]);pause_us(2*CYCLE_US);seen|=output(lut)<<n;mons|=monitor()<<n;
        pinseen|=((PORT_REGS->GROUP[PP_CCL_INPUT_GROUP].PORT_IN>>PP_CCL_INPUT_PIN)&1U)<<n;
        /* Observed C0: ASYNCEVENT bypasses the LUTEI edge-detector gate. */
        want|=(states[n]^invert_event^inverse)<<n;
    }
    console_puts(PP_CCL_CASE "_async");put_field("lut",lut,1);put_field("input",input,1);put_field("inverse",inverse,1);put_field("invei",invert_event,1);put_field("enabled",enabled,1);
    put_checked("pins",pinseen,6,1);put_checked("monitor",mons,6,1);put_checked("levels",seen,want,1);end_line();
}
#if PP_CCL_ALT2_DIAGNOSTIC
/* Independent pad waveform plus ALTTC positive control. Activity is checked,
 * not calibrated timer frequency. Test ALT2 both before and after enabling
 * the TC4 WO0 pad mux, without touching any loaded board signal. */
static void timer_dynamic_case(unsigned int alternate,unsigned int input,unsigned int inverse,unsigned int pad_mux)
{
    unsigned int lut=alternate?0:3,source=alternate?10:7;
    PORT_REGS->GROUP[PP_CCL_TC4_OBSERVER_GROUP].PORT_PINCFG[PP_CCL_TC4_OBSERVER_PIN]=PORT_PINCFG_INEN_Msk|(pad_mux?PORT_PINCFG_PMUXEN_Msk:0);
    route(lut,input,source,inverse,0,0);tc_count8_registers_t *t=&pp_ccl_timers[4]->COUNT8;
    t->TC_CTRLA=TC_CTRLA_SWRST_Msk;unsigned int sync=wait_tc(4);
    t->TC_CTRLA=TC_CTRLA_MODE_COUNT8|TC_CTRLA_PRESCALER_DIV1024;t->TC_WAVE=TC_WAVE_WAVEGEN_NPWM;
    t->TC_PER=31;t->TC_CC[0]=16;t->TC_CC[1]=0;t->TC_CTRLA|=TC_CTRLA_ENABLE_Msk;sync&=wait_tc(4);levels[4]=-1;
    pause_us(2000);unsigned int observer=pp_ccl_observers[lut],group=pp_ccl_outputs[observer].group;
    uint32_t ccl_mask=1U<<pp_ccl_outputs[observer].pin,pad_mask=1U<<PP_CCL_TC4_OBSERVER_PIN;
    _Static_assert(PP_CCL_TC4_OBSERVER_GROUP==0,"This paired waveform scope uses PA observers");
    ScopeEdge edges[96];uint32_t start=scope_now();
    unsigned int n=scope_record(&PORT_REGS->GROUP[group].PORT_IN,ccl_mask|(pad_mux?pad_mask:0),start,SCOPE_CYC(10000),edges,96),ccl_edges=0,pad_edges=0;
    for(unsigned int k=1;k<n;k++){ccl_edges+=((edges[k].v^edges[k-1].v)&ccl_mask)!=0;pad_edges+=((edges[k].v^edges[k-1].v)&pad_mask)!=0;}
    console_puts(PP_CCL_CASE "_tc4_dynamic");put_field("source",source,1);put_field("lut",lut,1);put_field("input",input,1);put_field("inverse",inverse,1);put_field("pad_mux",pad_mux,1);
    put_checked("sync",sync,1,1);put_field("ccl_edges",ccl_edges,2);put_field("pad_edges",pad_edges,2);
    put_checked("ccl_active",ccl_edges>=10 && ccl_edges<=50,1,1);
    if(pad_mux)put_checked("pad_active",pad_edges>=10 && pad_edges<=50,1,1);
    put_checked("capture_bounded",n<96,1,1);end_line();
}
#endif
static void alt2_slow_hold(unsigned int lut,unsigned int input,unsigned int inverse)
{
    route(lut,input,10,inverse,0,0);unsigned int seen=0,sync=0;
    for(unsigned int level=0;level<2;level++){
        for(unsigned int n=0;n<8;n++)sync+=!timer_level(n,level?3:0);
        pause_us(6*CYCLE_US);seen|=output(lut)<<level;
    }
    console_puts(PP_CCL_CASE "_alt2_slow");put_field("lut",lut,1);put_field("input",input,1);put_field("inverse",inverse,1);
    put_checked("sync_errors",sync,0,2);put_checked("levels",seen,inverse?1:2,1);end_line();
}
static void event_case(unsigned int lut,unsigned int input,unsigned int inverse,unsigned int invert_event,unsigned int enabled)
{
    static const unsigned int phases[4]={0,137,509,887};unsigned int count=enabled?4:1,bad=0,mons=0,counts=0,wrong=0;uint32_t latency[4]={0},width[4]={0};
    for(unsigned int k=0;k<count;k++){
        pull(invert_event);route(lut,input,3,inverse,enabled,invert_event);pause_us(2*CYCLE_US);
        unsigned int observer=pp_ccl_observers[lut],group=pp_ccl_outputs[observer].group,pin=pp_ccl_outputs[observer].pin;uint32_t mask=1U<<pin;
        volatile uint32_t *set=invert_event?&PORT_REGS->GROUP[PP_CCL_INPUT_GROUP].PORT_OUTCLR:&PORT_REGS->GROUP[PP_CCL_INPUT_GROUP].PORT_OUTSET;
        unsigned int at=100+phases[k];ScopeStim stimulus={SCOPE_CYC(at),set,1U<<PP_CCL_INPUT_PIN};ScopeEdge edges[8];uint32_t t=scope_now();
        unsigned int n=scope_record_stim(&PORT_REGS->GROUP[group].PORT_IN,mask,t,SCOPE_CYC(at+5*CYCLE_US),edges,8,&stimulus,1);
        counts|=(n&15U)<<(k*4);mons+=monitor()!=(1U^invert_event);
        if(enabled){
            if(n!=3 || ((edges[0].v!=0)!=inverse) || ((edges[1].v!=0)==inverse) || ((edges[2].v!=0)!=inverse))bad++;
            if(n>=3){latency[k]=SCOPE_US(edges[1].t)-at;width[k]=SCOPE_US(edges[2].t-edges[1].t);if(latency[k]>5*CYCLE_US || width[k]<CYCLE_US-100 || width[k]>CYCLE_US+100)bad++;}
        }else if(n!=1 || ((edges[0].v!=0)!=inverse))bad++;
        set=invert_event?&PORT_REGS->GROUP[PP_CCL_INPUT_GROUP].PORT_OUTSET:&PORT_REGS->GROUP[PP_CCL_INPUT_GROUP].PORT_OUTCLR;
        stimulus=(ScopeStim){SCOPE_CYC(100),set,1U<<PP_CCL_INPUT_PIN};t=scope_now();
        unsigned int m=scope_record_stim(&PORT_REGS->GROUP[group].PORT_IN,mask,t,SCOPE_CYC(100+2*CYCLE_US),edges,8,&stimulus,1);
        wrong|=(m&15U)<<(k*4);if(m!=1 || ((edges[0].v!=0)!=inverse))bad++;mons+=monitor()!=invert_event;
    }
    console_puts(enabled?PP_CCL_CASE "_event":PP_CCL_CASE "_event_disabled");put_field("lut",lut,1);put_field("input",input,1);put_field("inverse",inverse,1);put_field("invei",invert_event,1);
    put_checked("errors",bad,0,2);put_checked("monitor_errors",mons,0,2);put_checked("edges",counts,enabled?0x3333U:1U,4);put_checked("wrong_edge",wrong,enabled?0x1111U:1U,4);
    for(unsigned int k=0;k<count;k++){put_field(k==0?"lat0":k==1?"lat1":k==2?"lat2":"lat3",latency[k],4);put_field(k==0?"width0":k==1?"width1":k==2?"width2":"width3",width[k],4);}end_line();
}
static unsigned int cleanup(void)
{
    unsigned int bad=0;C->CCL_CTRL=CCL_CTRL_SWRST_Msk;
    for(unsigned int n=0;n<4;n++)V->EVSYS_USER[pp_ccl_users[n]]=0;
    V->EVSYS_USER[PP_CCL_MONITOR_USER]=0;V->EVSYS_CHANNEL[0]=old_ev_channel;PORT_REGS->GROUP[0].PORT_EVCTRL=old_port_ev;
    E->EIC_CTRLA=EIC_CTRLA_SWRST_Msk;bad+=!wait_eic();
    for(unsigned int n=0;n<8;n++){pp_ccl_timers[n]->COUNT8.TC_CTRLA=TC_CTRLA_SWRST_Msk;bad+=!wait_tc(n);bad+=pp_ccl_timers[n]->COUNT8.TC_CTRLA!=0;}
    for(unsigned int n=0;n<5+PP_CCL_ALT2_DIAGNOSTIC;n++){
        unsigned int g=pins[n].group,p=pins[n].pin;uint32_t mask=1U<<p;
        unsigned int shift=(p&1U)*4U;uint8_t lanes=(uint8_t)(15U<<shift);
        PORT_REGS->GROUP[g].PORT_PINCFG[p]=0;PORT_REGS->GROUP[g].PORT_PMUX[p/2]=(PORT_REGS->GROUP[g].PORT_PMUX[p/2]&~lanes)|(pins[n].mux&lanes);
        if(pins[n].out)PORT_REGS->GROUP[g].PORT_OUTSET=mask;else PORT_REGS->GROUP[g].PORT_OUTCLR=mask;
        if(pins[n].dir)PORT_REGS->GROUP[g].PORT_DIRSET=mask;else PORT_REGS->GROUP[g].PORT_DIRCLR=mask;
        PORT_REGS->GROUP[g].PORT_PINCFG[p]=pins[n].cfg;
        bad+=(PORT_REGS->GROUP[g].PORT_PMUX[p/2]&lanes)!=(pins[n].mux&lanes) || PORT_REGS->GROUP[g].PORT_PINCFG[p]!=pins[n].cfg;
        bad+=(PORT_REGS->GROUP[g].PORT_DIR&mask)!=pins[n].dir || (PORT_REGS->GROUP[g].PORT_OUT&mask)!=pins[n].out;
    }
    for(unsigned int n=0;n<sizeof(pp_ccl_channels);n++)bad+=!set_channel(pp_ccl_channels[n],old_channel[n]);
    GCLK_REGS->GCLK_GENCTRL[PP_CCL_SLOW_GENERATOR]=old_gen;bad+=!wait_gclk();
    for(unsigned int n=0;n<4;n++)if(pp_ccl_bus_masks[n]){bus_write(n,old_bus[n]);bad+=bus_read(n)!=old_bus[n];}
    return bad;
}
int main(void)
{
    sys_initialize();systick_start();console_puts("PP " PP_CCL_CASE ": " BOARD_BANNER "\r\n");
    if((DSU_REGS->DSU_DID&PP_DEVICE_PLAN_DID_MASK)!=PP_DEVICE_PLAN_DID){console_puts(PP_CCL_CASE ": exact device/revision mismatch FAIL\r\n");failures++;test_exit();return 0;}
    console_puts(PP_DEVICE_PLAN_LINE "\r\n" PP_CCL_EXTENDED_LINE "\r\n");
    uint32_t protected=(PAC_REGS->PAC_STATUSA&pp_ccl_pac_masks[0])|(PAC_REGS->PAC_STATUSB&pp_ccl_pac_masks[1])|(PAC_REGS->PAC_STATUSC&pp_ccl_pac_masks[2])|(PAC_REGS->PAC_STATUSD&pp_ccl_pac_masks[3]);
    old_gen=GCLK_REGS->GCLK_GENCTRL[PP_CCL_SLOW_GENERATOR];unsigned int locked=0;
    for(unsigned int n=0;n<sizeof(pp_ccl_channels);n++){old_channel[n]=GCLK_REGS->GCLK_PCHCTRL[pp_ccl_channels[n]];locked|=old_channel[n]&GCLK_PCHCTRL_WRTLOCK_Msk;}
    if(protected || locked || (old_gen&GCLK_GENCTRL_GENEN_Msk)){console_puts(PP_CCL_CASE ": protection/spare-clock preconditions failed FAIL\r\n");failures++;test_exit();return 0;}
    for(unsigned int n=0;n<4;n++){old_bus[n]=bus_read(n);if(pp_ccl_bus_masks[n])bus_write(n,old_bus[n]|pp_ccl_bus_masks[n]);}
    unsigned int idle=C->CCL_CTRL==0 && E->EIC_CTRLA==0 && E->EIC_INTENSET==0;
    for(unsigned int n=0;n<8;n++)idle&=pp_ccl_timers[n]->COUNT8.TC_CTRLA==0;
    for(unsigned int n=0;n<4;n++)idle&=V->EVSYS_USER[pp_ccl_users[n]]==0;
    old_ev_channel=V->EVSYS_CHANNEL[0];old_port_ev=PORT_REGS->GROUP[0].PORT_EVCTRL;
    idle&=old_ev_channel==EVSYS_CHANNEL_RESETVALUE && old_port_ev==PORT_EVCTRL_RESETVALUE && V->EVSYS_USER[PP_CCL_MONITOR_USER]==0;
    if(!idle){for(unsigned int n=0;n<4;n++)if(pp_ccl_bus_masks[n])bus_write(n,old_bus[n]);console_puts(PP_CCL_CASE ": idle preconditions failed FAIL\r\n");failures++;test_exit();return 0;}
    unsigned int setup=1;GCLK_REGS->GCLK_GENCTRL[PP_CCL_SLOW_GENERATOR]=GCLK_GENCTRL_SRC_OSCULP32K|GCLK_GENCTRL_DIV(32)|GCLK_GENCTRL_GENEN_Msk;setup&=wait_gclk();
    for(unsigned int n=0;n<sizeof(pp_ccl_channels);n++){unsigned int id=pp_ccl_channels[n];setup&=set_channel(id,GCLK_PCHCTRL_GEN(0)|GCLK_PCHCTRL_CHEN_Msk);}
    for(unsigned int n=0;n<3;n++)pin_setup(n,pp_ccl_outputs[n].group,pp_ccl_outputs[n].pin,pp_ccl_outputs[n].pmux,PORT_PINCFG_PMUXEN_Msk|PORT_PINCFG_INEN_Msk,0);
    pin_setup(3,PP_CCL_INPUT_GROUP,PP_CCL_INPUT_PIN,0,PORT_PINCFG_PMUXEN_Msk|PORT_PINCFG_INEN_Msk|PORT_PINCFG_PULLEN_Msk,0);
    pin_setup(4,0,PP_CCL_MONITOR_PIN,0,PORT_PINCFG_INEN_Msk,1);
#if PP_CCL_ALT2_DIAGNOSTIC
    pin_setup(5,PP_CCL_TC4_OBSERVER_GROUP,PP_CCL_TC4_OBSERVER_PIN,PP_CCL_TC4_OBSERVER_PMUX,PORT_PINCFG_INEN_Msk,0);
#endif
    V->EVSYS_CHANNEL[0]=EVSYS_CHANNEL_EVGEN(PP_CCL_EVENT_GENERATOR)|EVSYS_CHANNEL_PATH_ASYNCHRONOUS;
    V->EVSYS_USER[PP_CCL_MONITOR_USER]=1;
    PORT_REGS->GROUP[0].PORT_EVCTRL=PORT_EVCTRL_PID0(PP_CCL_MONITOR_PIN)|PORT_EVCTRL_EVACT0(PORT_EVCTRL_EVACT0_OUT_Val)|PORT_EVCTRL_PORTEI0_Msk;
    E->EIC_CTRLA=EIC_CTRLA_SWRST_Msk;setup&=wait_eic();E->EIC_ASYNCH=1U<<PP_CCL_INPUT_EXTINT;E->EIC_EVCTRL=1U<<PP_CCL_INPUT_EXTINT;
    PP_CCL_EIC_CONFIG=PP_CCL_EIC_HIGH;E->EIC_CTRLA=EIC_CTRLA_ENABLE_Msk;setup&=wait_eic();
    scope_start();console_puts(PP_CCL_CASE "_setup");put_checked("bounded",setup,1,1);end_line();
    if(setup){
        for(unsigned int kind=0;kind<(PP_CCL_ALT2_DIAGNOSTIC?3U:2U);kind++)for(unsigned int lut=0;lut<4;lut++)for(unsigned int input=0;input<3;input++)for(unsigned int inverse=0;inverse<2;inverse++)timer_case(kind,lut,input,inverse);
#if PP_CCL_ALT2_DIAGNOSTIC
        for(unsigned int pad_mux=0;pad_mux<2;pad_mux++)for(unsigned int alternate=0;alternate<2;alternate++)for(unsigned int input=0;input<3;input++)for(unsigned int inverse=0;inverse<2;inverse++)timer_dynamic_case(alternate,input,inverse,pad_mux);
        PORT_REGS->GROUP[PP_CCL_TC4_OBSERVER_GROUP].PORT_PINCFG[PP_CCL_TC4_OBSERVER_PIN]=PORT_PINCFG_INEN_Msk;
#endif
        C->CCL_CTRL=CCL_CTRL_SWRST_Msk;
        console_puts(PP_CCL_CASE "_slow_clock");put_checked("bounded",set_channel(CCL_GCLK_ID,GCLK_PCHCTRL_GEN(PP_CCL_SLOW_GENERATOR)|GCLK_PCHCTRL_CHEN_Msk),1,1);end_line();
        if(PP_CCL_ALT2_DIAGNOSTIC)
            for(unsigned int lut=0;lut<4;lut++)for(unsigned int input=0;input<3;input++)for(unsigned int inverse=0;inverse<2;inverse++)alt2_slow_hold(lut,input,inverse);
        for(unsigned int lut=0;lut<4;lut++)for(unsigned int input=0;input<3;input++)for(unsigned int inverse=0;inverse<2;inverse++)for(unsigned int invei=0;invei<2;invei++)for(unsigned int enabled=0;enabled<2;enabled++)async_case(lut,input,inverse,invei,enabled);
        for(unsigned int lut=0;lut<4;lut++)for(unsigned int input=0;input<3;input++)for(unsigned int inverse=0;inverse<2;inverse++)for(unsigned int invei=0;invei<2;invei++){event_case(lut,input,inverse,invei,1);event_case(lut,input,inverse,invei,0);}
    }
    unsigned int errors=cleanup();systick_start();console_puts(PP_CCL_CASE "_cleanup");put_checked("restore_errors",errors,0,2);end_line();
    console_puts(PP_CCL_CASE ": " PP_CCL_SUMMARY "\r\n");test_exit();return 0;
}

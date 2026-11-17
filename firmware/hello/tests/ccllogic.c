/* Exact reviewed C0: every truth table on all four LUTs; both sequencer pairs.
 * All stimulus is internal. LUT3 is observed through LINK into LUT2.
 * No ALT2, loaded input pads, security or persistent locks are used. */
#include "scope.h"
#include "pp_device_plan.h"
#ifndef PP_CCL_LOGIC_HEADER
#define PP_CCL_LOGIC_HEADER "pp_ccl_logic_plan.h"
#endif
#include PP_CCL_LOGIC_HEADER
#define C CCL_REGS
#define LIMIT 200000U
#define EN CCL_LUTCTRL_ENABLE_Msk
static uint32_t old_bus[4],old_ch[sizeof(logic_channels)],old_gen,old_core;
static struct { uint8_t mux,cfg;uint32_t dir,out; } saved_pin[3];
#ifndef PP_CCL_TCC_TEST
static int tc_level[5]={-1,-1,-1,-1,-1},tcc_level[3]={-1,-1,-1};
#endif
#if !defined(PP_CCL_LINK_TEST) && !defined(PP_CCL_TCC_TEST)
static uint8_t observed[4][256];
#endif
static unsigned sync_errors;
static unsigned wait_tc(unsigned n){unsigned i;for(i=0;i<LIMIT&&logic_tc[n]->COUNT8.TC_SYNCBUSY;i++){}return i<LIMIT;}
static unsigned wait_tcc(unsigned n){unsigned i;for(i=0;i<LIMIT&&logic_tcc[n]->TCC_SYNCBUSY;i++){}return i<LIMIT;}
static unsigned wait_gclk(void){unsigned i;for(i=0;i<LIMIT&&GCLK_REGS->GCLK_SYNCBUSY;i++){}return i<LIMIT;}
static void pause_us(unsigned us){uint32_t t=scope_now();scope_wait_until(t,SCOPE_CYC(us));}
static uint32_t bus_read(unsigned n){return n==0?MCLK_REGS->MCLK_APBAMASK:n==1?MCLK_REGS->MCLK_APBBMASK:n==2?MCLK_REGS->MCLK_APBCMASK:MCLK_REGS->MCLK_APBDMASK;}
static void bus_write(unsigned n,uint32_t v){if(n==0)MCLK_REGS->MCLK_APBAMASK=v;else if(n==1)MCLK_REGS->MCLK_APBBMASK=v;else if(n==2)MCLK_REGS->MCLK_APBCMASK=v;else MCLK_REGS->MCLK_APBDMASK=v;}
static unsigned channel(unsigned id,uint32_t v){
#if defined(PP_CCL_LINK_TEST) || defined(PP_CCL_TCC_TEST)
    GCLK_REGS->GCLK_PCHCTRL[id]&=~GCLK_PCHCTRL_CHEN_Msk;
#else
    GCLK_REGS->GCLK_PCHCTRL[id]=0;
#endif
    unsigned i;for(i=0;i<LIMIT&&(GCLK_REGS->GCLK_PCHCTRL[id]&GCLK_PCHCTRL_CHEN_Msk);i++){}if(i==LIMIT)return 0;GCLK_REGS->GCLK_PCHCTRL[id]=v;for(i=0;i<LIMIT&&GCLK_REGS->GCLK_PCHCTRL[id]!=v;i++){}return i<LIMIT;}
static unsigned output(unsigned lut){unsigned o=lut==3?2:lut;return (PORT_REGS->GROUP[logic_outputs[o].group].PORT_IN>>logic_outputs[o].pin)&1U;}
#ifndef PP_CCL_TCC_TEST
static void tc_set(unsigned n,unsigned high){if(tc_level[n]==(int)high)return;tc_count8_registers_t *t=&logic_tc[n]->COUNT8;t->TC_CTRLA&=~TC_CTRLA_ENABLE_Msk;sync_errors+=!wait_tc(n);t->TC_CTRLA=TC_CTRLA_SWRST_Msk;sync_errors+=!wait_tc(n);t->TC_CTRLA=TC_CTRLA_MODE_COUNT8;t->TC_WAVE=TC_WAVE_WAVEGEN_NPWM;t->TC_PER=0x7F;t->TC_CC[0]=high?0xFF:0;t->TC_CC[1]=0;t->TC_CTRLA|=TC_CTRLA_ENABLE_Msk;sync_errors+=!wait_tc(n);tc_level[n]=high;}
static void tcc_set(unsigned n,unsigned high){if(tcc_level[n]==(int)high)return;tcc_registers_t *t=logic_tcc[n];t->TCC_CTRLA&=~TCC_CTRLA_ENABLE_Msk;sync_errors+=!wait_tcc(n);t->TCC_CTRLA=TCC_CTRLA_SWRST_Msk;sync_errors+=!wait_tcc(n);t->TCC_WAVE=TCC_WAVE_WAVEGEN_NPWM;t->TCC_PER=0x7F;for(unsigned c=0;c<logic_tcc_cc[n];c++)t->TCC_CC[c]=(c==2U%logic_tcc_cc[n]&&high)?0xFF:0;t->TCC_CTRLA=TCC_CTRLA_ENABLE_Msk;sync_errors+=!wait_tcc(n);tcc_level[n]=high;}
#endif
static uint32_t lut(unsigned a,unsigned b,unsigned c,unsigned truth){return (a<<8)|(b<<12)|(c<<16)|(truth<<24)|EN;}
#if !defined(PP_CCL_LINK_TEST) && !defined(PP_CCL_TCC_TEST)
static void route(unsigned n,unsigned truth,unsigned masked){C->CCL_CTRL=CCL_CTRL_SWRST_Msk;C->CCL_LUTCTRL[n]=masked?lut(0,0,0,truth):lut(6,7,8,truth);if(n==3)C->CCL_LUTCTRL[2]=lut(2,0,0,0xAA);C->CCL_CTRL=CCL_CTRL_ENABLE_Msk;pause_us(10);}
static void truth_tables(void)
{
    for(unsigned n=0;n<4;n++){
        for(unsigned v=0;v<8;v++){
            tc_set(n,v&1U);tc_set(n+1,(v>>1)&1U);tcc_set(n%3,(v>>2)&1U);pause_us(40);
            for(unsigned t=0;t<256;t++){route(n,t,0);observed[n][t]|=output(n)<<v;}
        }
        unsigned bad=0;
        for(unsigned t=0;t<256;t++)bad+=observed[n][t]!=t;
        for(unsigned block=0;block<16;block++){
            console_puts("logic-table");put_field("lut",n,1);put_field("base",block*16,2);console_puts(" bytes=");
            for(unsigned t=0;t<16;t++)console_put_hex(observed[n][block*16+t],2);
            console_puts("\r\n");
        }
        unsigned control=0;static const uint8_t masked[4]={0,1,0xFE,0xFF};
        for(unsigned k=0;k<4;k++){route(n,masked[k],1);control|=output(n)<<k;}
        C->CCL_LUTCTRL[n]&=~EN;pause_us(10);control|=output(n)<<4;
        C->CCL_CTRL=0;pause_us(10);control|=output(n)<<5;
        console_puts("logic-truth");put_field("lut",n,1);put_checked("tables",256,256,3);put_checked("errors",bad,0,3);put_checked("controls",control,0x0A,2);console_puts("\r\n");
    }
}
static unsigned seq_vectors(unsigned pair,unsigned mode,const uint8_t *steps,unsigned count)
{
    unsigned even=pair*2,odd=even+1,bits=0;tc_set(even,0);tc_set(odd,0);pause_us(40);
    C->CCL_CTRL=CCL_CTRL_SWRST_Msk;C->CCL_SEQCTRL[pair]=mode;C->CCL_LUTCTRL[even]=lut(6,0,0,0xAA);C->CCL_LUTCTRL[odd]=lut(6,0,0,0xAA);C->CCL_CTRL=CCL_CTRL_ENABLE_Msk;
    for(unsigned i=0;i<count;i++){tc_set(even,steps[i]&1U);tc_set(odd,(steps[i]>>1)&1U);pause_us(4000);bits|=output(even)<<i;}
    return bits;
}
static void sequencers(void)
{
    static const uint8_t gated[]={1,3,1,0,2,0,3,1},valid[]={0,1,0,2,0,1};
    sync_errors+=!channel(CCL_GCLK_ID,GCLK_PCHCTRL_GEN(PP_CCL_LOGIC_SLOW)|GCLK_PCHCTRL_CHEN_Msk);
    for(unsigned p=0;p<2;p++)for(unsigned mode=1;mode<=4;mode++){
        unsigned bits=seq_vectors(p,mode,mode==1||mode==3?gated:valid,mode==1||mode==3?8:6);
        unsigned even=p*2,odd=even+1;tc_set(even,1);tc_set(odd,mode==1||mode==3);pause_us(4000);
        unsigned set=output(even),feedback=0;
        if(mode==2||mode==4){tc_set(even,0);pause_us(4000);} /* hold Q=1 with J/S=K/R=0 */
        C->CCL_LUTCTRL[odd]&=~EN;C->CCL_LUTCTRL[odd]=lut(1,0,0,0xAA);
        if(mode==1||mode==3){tc_set(even,0);pause_us(4000);feedback=output(even);tc_set(even,1);pause_us(4000);feedback|=output(even)<<1;}
        else {pause_us(4000);feedback=output(even);} /* feedback K/R clears Q; no forbidden RS state */
        C->CCL_LUTCTRL[odd]&=~EN;C->CCL_LUTCTRL[odd]=lut(6,0,0,0xAA);
        tc_set(even,1);tc_set(odd,mode==1||mode==3);pause_us(4000);unsigned restored=output(even);
        C->CCL_LUTCTRL[even]&=~EN;pause_us(4000);unsigned cleared=output(even);
        console_puts("logic-seq");put_field("pair",p,1);put_field("mode",mode,1);put_checked("bits",bits,mode==1||mode==3?0xCE:0x26,2);put_checked("set",set,1,1);put_checked("feedback",feedback,0,1);put_checked("restored",restored,1,1);put_checked("even-off",cleared,0,1);console_puts("\r\n");
    }
    for(unsigned p=0;p<2;p++){
        unsigned even=p*2,odd=even+1;tc_set(even,1);tc_set(odd,1);pause_us(40);
        C->CCL_CTRL=CCL_CTRL_SWRST_Msk;C->CCL_SEQCTRL[p]=2;C->CCL_LUTCTRL[even]=lut(6,0,0,0xAA);C->CCL_LUTCTRL[odd]=lut(6,0,0,0xAA);C->CCL_CTRL=CCL_CTRL_ENABLE_Msk;
        unsigned o=even;uint32_t mask=1U<<logic_outputs[o].pin;ScopeEdge edges[24];uint32_t t=scope_now();
        unsigned n=scope_record(&PORT_REGS->GROUP[logic_outputs[o].group].PORT_IN,mask,t,SCOPE_CYC(10000),edges,24);
        unsigned min=100000,max=0;for(unsigned i=2;i<n;i++){unsigned us=SCOPE_US(edges[i].t-edges[i-1].t);if(us<min)min=us;if(us>max)max=us;}
        console_puts("logic-jk");put_field("pair",p,1);put_dec_range("edges",n-1,9,12);put_dec_range("period-min",min,877,1077);put_dec_range("period-max",max,877,1077);console_puts("\r\n");
    }
}
#endif
static unsigned cleanup(void)
{
    unsigned bad=0;C->CCL_CTRL=CCL_CTRL_SWRST_Msk;bad+=C->CCL_CTRL!=0;
    for(unsigned n=0;n<4;n++)bad+=C->CCL_LUTCTRL[n]!=0;
    for(unsigned n=0;n<2;n++)bad+=C->CCL_SEQCTRL[n]!=0;
    for(unsigned n=0;n<5;n++){logic_tc[n]->COUNT8.TC_CTRLA&=~TC_CTRLA_ENABLE_Msk;bad+=!wait_tc(n);logic_tc[n]->COUNT8.TC_CTRLA=TC_CTRLA_SWRST_Msk;bad+=!wait_tc(n);bad+=logic_tc[n]->COUNT8.TC_CTRLA!=0;}
    for(unsigned n=0;n<3;n++){logic_tcc[n]->TCC_CTRLA&=~TCC_CTRLA_ENABLE_Msk;bad+=!wait_tcc(n);logic_tcc[n]->TCC_CTRLA=TCC_CTRLA_SWRST_Msk;bad+=!wait_tcc(n);bad+=logic_tcc[n]->TCC_CTRLA!=0;}
    for(unsigned n=0;n<3;n++){
        unsigned g=logic_outputs[n].group,p=logic_outputs[n].pin,shift=(p&1U)*4;uint32_t bit=1U<<p,lanes=15U<<shift;
        PORT_REGS->GROUP[g].PORT_PINCFG[p]=0;PORT_REGS->GROUP[g].PORT_PMUX[p/2]=(PORT_REGS->GROUP[g].PORT_PMUX[p/2]&~lanes)|(saved_pin[n].mux&lanes);
        if(saved_pin[n].dir)PORT_REGS->GROUP[g].PORT_DIRSET=bit;else PORT_REGS->GROUP[g].PORT_DIRCLR=bit;
        if(saved_pin[n].out)PORT_REGS->GROUP[g].PORT_OUTSET=bit;else PORT_REGS->GROUP[g].PORT_OUTCLR=bit;
        PORT_REGS->GROUP[g].PORT_PINCFG[p]=saved_pin[n].cfg;
        bad+=(PORT_REGS->GROUP[g].PORT_PMUX[p/2]&lanes)!=(saved_pin[n].mux&lanes)||PORT_REGS->GROUP[g].PORT_PINCFG[p]!=saved_pin[n].cfg;
        bad+=(PORT_REGS->GROUP[g].PORT_DIR&bit)!=saved_pin[n].dir||(PORT_REGS->GROUP[g].PORT_OUT&bit)!=saved_pin[n].out;
    }
    for(unsigned n=0;n<sizeof(logic_channels);n++)bad+=!channel(logic_channels[n],old_ch[n]);
    GCLK_REGS->GCLK_GENCTRL[PP_CCL_LOGIC_SLOW]=0;bad+=!wait_gclk();GCLK_REGS->GCLK_GENCTRL[PP_CCL_LOGIC_SLOW]=old_gen;bad+=!wait_gclk();
    bad+=GCLK_REGS->GCLK_GENCTRL[PP_CCL_LOGIC_SLOW]!=old_gen||GCLK_REGS->GCLK_GENCTRL[0]!=old_core;
    for(unsigned n=0;n<4;n++)if(logic_buses[n]){bus_write(n,old_bus[n]);bad+=bus_read(n)!=old_bus[n];}
    return bad;
}
#ifdef PP_CCL_LINK_TEST
#include "ccl_link_cases.h"
#endif
#ifdef PP_CCL_TCC_TEST
#include "ccl_tcc_cases.h"
#endif
int main(void)
{
    sys_initialize();console_puts("PP " PP_CCL_LOGIC_APP ": " BOARD_BANNER "\r\n");
    if((DSU_REGS->DSU_DID&PP_DEVICE_PLAN_DID_MASK)!=PP_DEVICE_PLAN_DID){console_puts("ccllogic: exact device/revision mismatch FAIL\r\n");failures++;test_exit();}
    console_puts(PP_DEVICE_PLAN_LINE "\r\n" PP_CCL_LOGIC_LINE "\r\n");
    uint32_t protected=(PAC_REGS->PAC_STATUSA&logic_pac[0])|(PAC_REGS->PAC_STATUSB&logic_pac[1])|(PAC_REGS->PAC_STATUSC&logic_pac[2])|(PAC_REGS->PAC_STATUSD&logic_pac[3]);
    old_gen=GCLK_REGS->GCLK_GENCTRL[PP_CCL_LOGIC_SLOW];old_core=GCLK_REGS->GCLK_GENCTRL[0];unsigned locked=0;
    for(unsigned n=0;n<sizeof(logic_channels);n++){old_ch[n]=GCLK_REGS->GCLK_PCHCTRL[logic_channels[n]];locked|=old_ch[n]&GCLK_PCHCTRL_WRTLOCK_Msk;}
    if(protected||locked||(old_gen&GCLK_GENCTRL_GENEN_Msk)){console_puts("ccllogic: protection/clock preconditions FAIL\r\n");failures++;test_exit();}
    for(unsigned n=0;n<4;n++){old_bus[n]=bus_read(n);if(logic_buses[n])bus_write(n,old_bus[n]|logic_buses[n]);}
    unsigned idle=C->CCL_CTRL==0;for(unsigned n=0;n<5;n++)idle&=logic_tc[n]->COUNT8.TC_CTRLA==0&&logic_tc[n]->COUNT8.TC_INTENSET==0;
    for(unsigned n=0;n<3;n++)idle&=logic_tcc[n]->TCC_CTRLA==0&&logic_tcc[n]->TCC_INTENSET==0;
    if(!idle){for(unsigned n=0;n<4;n++)if(logic_buses[n])bus_write(n,old_bus[n]);console_puts("ccllogic: owned peripherals not idle FAIL\r\n");failures++;test_exit();}
    unsigned setup=1;GCLK_REGS->GCLK_GENCTRL[PP_CCL_LOGIC_SLOW]=GCLK_GENCTRL_SRC_OSCULP32K|GCLK_GENCTRL_DIV(PP_CCL_LOGIC_DIVIDER)|GCLK_GENCTRL_GENEN_Msk;setup&=wait_gclk();
    for(unsigned n=0;n<sizeof(logic_channels);n++)setup&=channel(logic_channels[n],GCLK_PCHCTRL_GEN(0)|GCLK_PCHCTRL_CHEN_Msk);
    for(unsigned n=0;n<3;n++){
        unsigned g=logic_outputs[n].group,p=logic_outputs[n].pin,shift=(p&1U)*4;uint32_t bit=1U<<p;
        saved_pin[n].mux=PORT_REGS->GROUP[g].PORT_PMUX[p/2];saved_pin[n].cfg=PORT_REGS->GROUP[g].PORT_PINCFG[p];saved_pin[n].dir=PORT_REGS->GROUP[g].PORT_DIR&bit;saved_pin[n].out=PORT_REGS->GROUP[g].PORT_OUT&bit;
        PORT_REGS->GROUP[g].PORT_DIRCLR=bit;PORT_REGS->GROUP[g].PORT_PMUX[p/2]=(saved_pin[n].mux&~(15U<<shift))|(logic_outputs[n].pmux<<shift);PORT_REGS->GROUP[g].PORT_PINCFG[p]=PORT_PINCFG_PMUXEN_Msk|PORT_PINCFG_INEN_Msk;
    }
    scope_start();console_puts(PP_CCL_LOGIC_APP "-setup");put_checked("bounded",setup,1,1);console_puts("\r\n");
#ifdef PP_CCL_LINK_TEST
    if(setup)link_tests();
    unsigned restored=cleanup();systick_start();console_puts("ccllink-cleanup");put_checked("sync-errors",sync_errors,0,3);put_checked("restore-errors",restored,0,3);put_checked("irq-errors",link_irq_errors,0,3);put_checked("pac-errors",link_pac_restored(),0,3);console_puts("\r\n");
    console_puts(PP_CCL_LINK_SUMMARY "\r\n");test_exit();return 0;
#elif defined(PP_CCL_TCC_TEST)
    if(setup)tt_tests();
    unsigned restored=cleanup();systick_start();tt_access_report();console_puts("ccltcc-cleanup");put_checked("sync-errors",sync_errors,0,3);put_checked("restore-errors",restored,0,3);put_checked("pac-errors",tt_pac_restored(),0,3);console_puts("\r\n");
    console_puts(PP_CCL_TCC_SUMMARY "\r\n");test_exit();return 0;
#else
    if(setup){truth_tables();sequencers();}
    unsigned restored=cleanup();systick_start();console_puts("ccllogic-cleanup");put_checked("sync-errors",sync_errors,0,3);put_checked("restore-errors",restored,0,3);console_puts("\r\n");
    console_puts("ccllogic: 8192 truth observations, 24 controls, 56 defined sequencer states and two JK pulse trains checked\r\n");test_exit();return 0;
#endif
}

/* Internal SERCOM -> CCL observations, buffered while VCOM is unmuxed.
 * No source SERCOM function may drive a physical pin during collection. */
#include "scope.h"
#include "pp_device_plan.h"
#include "pp_ccl_serial_plan.h"
#define C CCL_REGS
#define LIMIT 200000U
static uint32_t values[sizeof(ss_cases)/sizeof(ss_cases[0])*3];
static unsigned errors,timeouts,restore_errors,pin_errors;
static uint32_t buses[4],channels[sizeof(ss_channels)],status[4],flags[5];
static struct {uint32_t a,b;uint16_t baud;uint8_t irq;} source_saved[4];
static struct {uint8_t mux,cfg;uint32_t dir,out;} pins[3];
static uint32_t bus(unsigned n){return n==0?MCLK_REGS->MCLK_APBAMASK:n==1?MCLK_REGS->MCLK_APBBMASK:n==2?MCLK_REGS->MCLK_APBCMASK:MCLK_REGS->MCLK_APBDMASK;}
static void set_bus(unsigned n,uint32_t v){if(n==0)MCLK_REGS->MCLK_APBAMASK=v;else if(n==1)MCLK_REGS->MCLK_APBBMASK=v;else if(n==2)MCLK_REGS->MCLK_APBCMASK=v;else MCLK_REGS->MCLK_APBDMASK=v;}
static uint32_t pac_status(unsigned n){return n==0?PAC_REGS->PAC_STATUSA:n==1?PAC_REGS->PAC_STATUSB:n==2?PAC_REGS->PAC_STATUSC:PAC_REGS->PAC_STATUSD;}
static uint32_t pac_flags(unsigned n){return n==0?PAC_REGS->PAC_INTFLAGAHB:n==1?PAC_REGS->PAC_INTFLAGA:n==2?PAC_REGS->PAC_INTFLAGB:n==3?PAC_REGS->PAC_INTFLAGC:PAC_REGS->PAC_INTFLAGD;}
static unsigned sync_s(unsigned n){unsigned i;for(i=0;i<LIMIT&&ss_sources[n]->USART_INT.SERCOM_SYNCBUSY;i++){}return i<LIMIT;}
static unsigned clock_set(unsigned id,uint32_t v){
    GCLK_REGS->GCLK_PCHCTRL[id]&=~GCLK_PCHCTRL_CHEN_Msk;unsigned i;
    for(i=0;i<LIMIT&&(GCLK_REGS->GCLK_PCHCTRL[id]&GCLK_PCHCTRL_CHEN_Msk);i++){}if(i==LIMIT)return 0;
    GCLK_REGS->GCLK_PCHCTRL[id]=v;for(i=0;i<LIMIT&&GCLK_REGS->GCLK_PCHCTRL[id]!=v;i++){}return i<LIMIT;
}
static void pause(unsigned us){uint32_t t=scope_now();scope_wait_until(t,SCOPE_CYC(us));}
static unsigned output(unsigned n){unsigned o=n==3?2:n;return (PORT_REGS->GROUP[ss_outputs[o].group].PORT_IN>>ss_outputs[o].pin)&1U;}
static uint32_t lut(unsigned a,unsigned b,unsigned c,unsigned truth){return (a<<8)|(b<<12)|(c<<16)|(truth<<24)|CCL_LUTCTRL_ENABLE_Msk;}
static void route(unsigned n,unsigned x,unsigned invert){
    static const uint8_t truth[3]={0xAA,0xCC,0xF0};unsigned in[3]={0,0,0};in[x]=9;
    C->CCL_CTRL=CCL_CTRL_SWRST_Msk;C->CCL_LUTCTRL[n]=lut(in[0],in[1],in[2],truth[x]^(invert?255U:0U));
    if(n==3)C->CCL_LUTCTRL[2]=lut(2,0,0,0xAA);
    C->CCL_CTRL=CCL_CTRL_ENABLE_Msk;pause(3);
}
static unsigned source_pads_unmuxed(void){
    unsigned bad=0;
    for(unsigned k=0;k<sizeof(ss_source_pads)/sizeof(ss_source_pads[0]);k++){
        unsigned g=ss_source_pads[k].group,p=ss_source_pads[k].pin;
        bad+=(PORT_REGS->GROUP[g].PORT_PINCFG[p]&PORT_PINCFG_PMUXEN_Msk)&&
            ((PORT_REGS->GROUP[g].PORT_PMUX[p/2]>>((p&1U)*4))&15U)==ss_source_pads[k].pmux;
    }
    return !bad;
}
SCOPE_RAM static uint32_t sample(volatile uint16_t *data,unsigned value,unsigned n,unsigned cells,unsigned period,unsigned first){
    unsigned o=n==3?2:n,g=ss_outputs[o].group,p=ss_outputs[o].pin;
    uint32_t bits=output(n)<<16,t=scope_now();*data=(uint16_t)value;
    for(unsigned k=0;k<cells;k++){
        scope_wait_until(t,first+k*period);bits|=((PORT_REGS->GROUP[g].PORT_IN>>p)&1U)<<k;
    }
    scope_wait_until(t,(cells+2)*period);bits|=output(n)<<17;return bits;
}
int main(void){
    sys_initialize();console_puts("PP cclserial: " BOARD_BANNER "\r\n");
    if((DSU_REGS->DSU_DID&PP_DEVICE_PLAN_DID_MASK)!=PP_DEVICE_PLAN_DID){console_puts("cclserial: identity FAIL\r\n");failures++;test_exit();}
    console_puts(PP_DEVICE_PLAN_LINE "\r\n" PP_CCL_SERIAL_LINE "\r\n");console_flush();
    unsigned setup=C->CCL_CTRL==0;
    for(unsigned n=0;n<4;n++){status[n]=pac_status(n);setup&=!(status[n]&ss_pac[n]);buses[n]=bus(n);}
    for(unsigned n=0;n<5;n++)flags[n]=pac_flags(n);
    for(unsigned n=0;n<sizeof(ss_channels);n++){channels[n]=GCLK_REGS->GCLK_PCHCTRL[ss_channels[n]];setup&=!(channels[n]&GCLK_PCHCTRL_WRTLOCK_Msk);}
    if(!setup){console_puts("cclserial: protection/clock/CCL preconditions FAIL\r\n");failures++;test_exit();}
    for(unsigned n=0;n<4;n++)if(ss_buses[n])set_bus(n,buses[n]|ss_buses[n]);
    for(unsigned n=0;n<4;n++){
        sercom_usart_int_registers_t *s=&ss_sources[n]->USART_INT;
        source_saved[n].a=s->SERCOM_CTRLA;source_saved[n].b=s->SERCOM_CTRLB;source_saved[n].baud=s->SERCOM_BAUD;source_saved[n].irq=s->SERCOM_INTENSET;
        if(n!=1)setup&=s->SERCOM_CTRLA==0&&s->SERCOM_INTENSET==0;
        else setup&=!(s->SERCOM_INTFLAG&SERCOM_USART_INT_INTFLAG_RXC_Msk);
    }
    if(!setup){for(unsigned n=0;n<4;n++)if(ss_buses[n])set_bus(n,buses[n]);console_puts("cclserial: source preconditions FAIL\r\n");failures++;test_exit();}
    console_puts("cclserial-setup bounded=0x1\r\nserial-stimulus-begin\r\n");console_flush();
    uint32_t irq_mask=__get_PRIMASK();__disable_irq();
    uint8_t vcom_cfg[2]={PORT_REGS->GROUP[0].PORT_PINCFG[0],PORT_REGS->GROUP[0].PORT_PINCFG[1]};
    uint32_t vcom_dir=PORT_REGS->GROUP[0].PORT_DIR&1U,vcom_out=PORT_REGS->GROUP[0].PORT_OUT&1U;
    /* PA00 feeds the probe's receiver: hold its UART idle level as GPIO
     * while the internal source is exercised. PA01 remains an input. */
    PORT_REGS->GROUP[0].PORT_OUTSET=1U;PORT_REGS->GROUP[0].PORT_DIRSET=1U;
    PORT_REGS->GROUP[0].PORT_PINCFG[0]=0;PORT_REGS->GROUP[0].PORT_PINCFG[1]=0;
    for(unsigned n=0;n<4;n++)ss_sources[n]->USART_INT.SERCOM_INTENCLR=0xFF;
    for(unsigned n=0;n<sizeof(ss_channels);n++)timeouts+=!clock_set(ss_channels[n],GCLK_PCHCTRL_GEN(0)|GCLK_PCHCTRL_CHEN_Msk);
    for(unsigned n=0;n<3;n++){
        unsigned g=ss_outputs[n].group,p=ss_outputs[n].pin,shift=(p&1U)*4;uint32_t bit=1U<<p;
        pins[n].mux=PORT_REGS->GROUP[g].PORT_PMUX[p/2];pins[n].cfg=PORT_REGS->GROUP[g].PORT_PINCFG[p];pins[n].dir=PORT_REGS->GROUP[g].PORT_DIR&bit;pins[n].out=PORT_REGS->GROUP[g].PORT_OUT&bit;
        PORT_REGS->GROUP[g].PORT_DIRCLR=bit;PORT_REGS->GROUP[g].PORT_PMUX[p/2]=(pins[n].mux&~(15U<<shift))|(ss_outputs[n].pmux<<shift);
        PORT_REGS->GROUP[g].PORT_PINCFG[p]=PORT_PINCFG_PMUXEN_Msk|PORT_PINCFG_INEN_Msk;
    }
    scope_start();unsigned count=0;
    for(unsigned k=0;k<sizeof(ss_cases)/sizeof(ss_cases[0]);k++){
        unsigned n=ss_cases[k].n;sercom_usart_int_registers_t *s=&ss_sources[n]->USART_INT;
        s->SERCOM_CTRLA&=~SERCOM_USART_INT_CTRLA_ENABLE_Msk;timeouts+=!sync_s(n);
        s->SERCOM_CTRLA=SERCOM_USART_INT_CTRLA_SWRST_Msk;timeouts+=!sync_s(n);
        s->SERCOM_CTRLA=ss_cases[k].ctrla&~SERCOM_USART_INT_CTRLA_ENABLE_Msk;
        if(ss_cases[k].mode==3)ss_sources[n]->SPIM.SERCOM_BAUD=(uint8_t)ss_cases[k].baud;
        else s->SERCOM_BAUD=ss_cases[k].baud;
        s->SERCOM_CTRLB=ss_cases[k].ctrlb;timeouts+=!sync_s(n);
        s->SERCOM_CTRLA=ss_cases[k].ctrla;timeouts+=!sync_s(n);
        route(n,ss_cases[k].x,ss_cases[k].invert);
        if(!source_pads_unmuxed()){pin_errors++;break;}
        unsigned baud=ss_cases[k].mode==3?ss_sources[n]->SPIM.SERCOM_BAUD:s->SERCOM_BAUD;
        errors+=baud!=ss_cases[k].baud;
        uint32_t bits=sample((volatile uint16_t *)&s->SERCOM_DATA,ss_cases[k].value,n,ss_cases[k].cells,ss_cases[k].period,ss_cases[k].first);
        bits|=baud<<18;
        unsigned i;for(i=0;i<LIMIT&&!(s->SERCOM_INTFLAG&SERCOM_USART_INT_INTFLAG_TXC_Msk);i++){}timeouts+=i==LIMIT;
        values[count++]=bits;values[count++]=s->SERCOM_CTRLA;values[count++]=s->SERCOM_CTRLB;
        errors+=((bits^ss_cases[k].expected)&ss_cases[k].mask)!=0;
        errors+=s->SERCOM_CTRLA!=ss_cases[k].ctrla||s->SERCOM_CTRLB!=ss_cases[k].ctrlb;
    }
    C->CCL_CTRL=CCL_CTRL_SWRST_Msk;
    for(unsigned n=0;n<4;n++){
        sercom_usart_int_registers_t *s=&ss_sources[n]->USART_INT;
        s->SERCOM_CTRLA=SERCOM_USART_INT_CTRLA_SWRST_Msk;restore_errors+=!sync_s(n);
        s->SERCOM_CTRLA=source_saved[n].a&~SERCOM_USART_INT_CTRLA_ENABLE_Msk;s->SERCOM_BAUD=source_saved[n].baud;s->SERCOM_CTRLB=source_saved[n].b;restore_errors+=!sync_s(n);
        s->SERCOM_CTRLA=source_saved[n].a;restore_errors+=!sync_s(n);s->SERCOM_INTENSET=source_saved[n].irq;
        restore_errors+=s->SERCOM_CTRLA!=source_saved[n].a||s->SERCOM_CTRLB!=source_saved[n].b||s->SERCOM_BAUD!=source_saved[n].baud||s->SERCOM_INTENSET!=source_saved[n].irq;
    }
    for(unsigned n=0;n<3;n++){
        unsigned g=ss_outputs[n].group,p=ss_outputs[n].pin,shift=(p&1U)*4;uint32_t bit=1U<<p;
        PORT_REGS->GROUP[g].PORT_PINCFG[p]=0;PORT_REGS->GROUP[g].PORT_PMUX[p/2]=(PORT_REGS->GROUP[g].PORT_PMUX[p/2]&~(15U<<shift))|(pins[n].mux&(15U<<shift));
        if(pins[n].dir)PORT_REGS->GROUP[g].PORT_DIRSET=bit;else PORT_REGS->GROUP[g].PORT_DIRCLR=bit;
        if(pins[n].out)PORT_REGS->GROUP[g].PORT_OUTSET=bit;else PORT_REGS->GROUP[g].PORT_OUTCLR=bit;
        PORT_REGS->GROUP[g].PORT_PINCFG[p]=pins[n].cfg;
        restore_errors+=PORT_REGS->GROUP[g].PORT_PINCFG[p]!=pins[n].cfg||PORT_REGS->GROUP[g].PORT_PMUX[p/2]!=pins[n].mux;
    }
    for(unsigned n=0;n<sizeof(ss_channels);n++)restore_errors+=!clock_set(ss_channels[n],channels[n]);
    for(unsigned n=0;n<4;n++)if(ss_buses[n]){set_bus(n,buses[n]);restore_errors+=bus(n)!=buses[n];}
    PORT_REGS->GROUP[0].PORT_PINCFG[0]=vcom_cfg[0];PORT_REGS->GROUP[0].PORT_PINCFG[1]=vcom_cfg[1];
    if(vcom_dir)PORT_REGS->GROUP[0].PORT_DIRSET=1U;else PORT_REGS->GROUP[0].PORT_DIRCLR=1U;
    if(vcom_out)PORT_REGS->GROUP[0].PORT_OUTSET=1U;else PORT_REGS->GROUP[0].PORT_OUTCLR=1U;
    restore_errors+=PORT_REGS->GROUP[0].PORT_PINCFG[0]!=vcom_cfg[0]||PORT_REGS->GROUP[0].PORT_PINCFG[1]!=vcom_cfg[1];
    restore_errors+=(PORT_REGS->GROUP[0].PORT_DIR&1U)!=vcom_dir||(PORT_REGS->GROUP[0].PORT_OUT&1U)!=vcom_out;
    __set_PRIMASK(irq_mask);systick_start();console_puts("\r\nserial-stimulus-end\r\n");
    for(unsigned base=0;base<count;base+=16){console_puts("ss-frame");put_field("base",base,4);console_puts(" words=");for(unsigned i=base;i<base+16&&i<count;i++)console_put_hex(values[i],8);console_puts("\r\n");}
    console_puts("cclserial-result");put_checked("values",count,sizeof(values)/sizeof(values[0]),4);put_checked("errors",errors,0,4);put_checked("timeouts",timeouts,0,4);put_checked("pin-errors",pin_errors,0,3);console_puts("\r\n");
    unsigned pac_bad=0;for(unsigned n=0;n<4;n++)pac_bad+=pac_status(n)!=status[n];for(unsigned n=0;n<5;n++)pac_bad+=pac_flags(n)!=flags[n];
    console_puts("cclserial-cleanup");put_checked("restore-errors",restore_errors,0,3);put_checked("pac-errors",pac_bad,0,3);console_puts("\r\n");
    console_puts(PP_CCL_SERIAL_SUMMARY "\r\n");test_exit();return 0;
}

/* Exact-C0 SRAM ECC through autonomous DSU/DMA masters. No NVM writes.
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE). */
#include "check.h"
#include "pp_device_plan.h"
#include "pp_mcram_plan.h"
#include "pp_ram_master_plan.h"
#define M MCRAMC_REGS
#define D DSU_REGS
#define DM DMAC_REGS
#define ENABLE MCRAMC_CTRLA_ENABLE_Msk
#define FLTEN MCRAMC_FLTCTRL_FLTEN_Msk
#define PAC_RAM (1U<<MCRAMC_INSTANCE_ID)
#define PAC_DSU (1U<<(DSU_INSTANCE_ID-32U))
#define DSU_ERRORS (DSU_STATUSA_BERR_Msk|DSU_STATUSA_FAIL_Msk|DSU_STATUSA_PERR_Msk)
static volatile uint32_t source[4] __attribute__((aligned(16)));
static volatile uint32_t dest[6] __attribute__((aligned(16)));
static volatile uint32_t desc[48] __attribute__((aligned(16)));
static volatile uint32_t wb[48] __attribute__((aligned(16)));
static const uint32_t golden[4]={0x01234567U,0xA5C35A96U,0xDEADBEEFU,0x87654321U};
static volatile unsigned guarded,cpu_faults;
extern const char master_r8[],master_r8_end[],master_r32[],master_r32_end[],master_w8[],master_w8_end[],master_w32[],master_w32_end[];
extern const char master_w16[],master_w16_end[];
__attribute__((naked,noinline)) static uint32_t gr8(uint32_t a __attribute__((unused)))
{ __asm volatile(".global master_r8\nmaster_r8: ldrb r0,[r0]\n.global master_r8_end\nmaster_r8_end: bx lr\n"); }
__attribute__((naked,noinline)) static uint32_t gr32(uint32_t a __attribute__((unused)))
{ __asm volatile(".global master_r32\nmaster_r32: ldr r0,[r0]\n.global master_r32_end\nmaster_r32_end: bx lr\n"); }
__attribute__((naked,noinline)) static void gw8(uint32_t a __attribute__((unused)),uint32_t v __attribute__((unused)))
{ __asm volatile(".global master_w8\nmaster_w8: strb r1,[r0]\n.global master_w8_end\nmaster_w8_end: bx lr\n"); }
__attribute__((naked,noinline)) static void gw32(uint32_t a __attribute__((unused)),uint32_t v __attribute__((unused)))
{ __asm volatile(".global master_w32\nmaster_w32: str r1,[r0]\n.global master_w32_end\nmaster_w32_end: bx lr\n"); }
__attribute__((naked,noinline)) static void gw16(uint32_t a __attribute__((unused)),uint32_t v __attribute__((unused)))
{ __asm volatile(".global master_w16\nmaster_w16: strh r1,[r0]\n.global master_w16_end\nmaster_w16_end: bx lr\n"); }
#define R8(x) gr8((uint32_t)(uintptr_t)&(x))
#define R32(x) gr32((uint32_t)(uintptr_t)&(x))
#define W8(x,v) gw8((uint32_t)(uintptr_t)&(x),(v))
#define W32(x,v) gw32((uint32_t)(uintptr_t)&(x),(v))
void master_hardfault(uint32_t *frame);
void master_hardfault(uint32_t *frame)
{
    const char *insn[5]={master_r8,master_r32,master_w8,master_w32,master_w16};
    const char *resume[5]={master_r8_end,master_r32_end,master_w8_end,master_w32_end,master_w16_end};
    for (unsigned int n=0;guarded && n<5;n++) if(frame[6]==(uint32_t)insn[n]) {
        cpu_faults++;frame[0]=0;frame[6]=(uint32_t)resume[n];return;
    }
    console_puts("unexpected master CPU fault");put_field("pc",frame[6],8);
    console_puts(" FAIL\r\nPP:EXIT 1\r\n");for(;;){}
}
__attribute__((naked)) void HardFault_Handler(void) { __asm volatile("mrs r0,msp\nb master_hardfault\n"); }
static void inject_off(void) { M->MCRAMC_FLTCTRL &= ~FLTEN;(void)M->MCRAMC_FLTCTRL; }
static void decoder(unsigned int on) { M->MCRAMC_CTRLA=on?ENABLE:0;(void)M->MCRAMC_FLTCTRL; }
static void poison(volatile uint32_t *word,unsigned int mode,unsigned int first,unsigned int second)
{
    uint32_t address=(uint32_t)(uintptr_t)word;
    if (address<PP_RAM_BASE || address>PP_RAM_BASE+PP_RAM_BYTES-4U || (address&3)) {
        console_puts("rammasters: refused non-scratch injection FAIL\r\n");failures++;test_exit();for(;;){}
    }
    uint32_t original=*word;
    inject_off();M->MCRAMC_INTSTA=3;
    M->MCRAMC_FLTADR=address-PP_RAM_BASE;
    M->MCRAMC_FLTPTR=MCRAMC_FLTPTR_FLT1PTR(first)|MCRAMC_FLTPTR_FLT2PTR(second);
    M->MCRAMC_FLTCTRL=MCRAMC_FLTCTRL_FLTMD(mode)|FLTEN;(void)M->MCRAMC_FLTCTRL;
    *word=original;inject_off();
}
static void initialize(void)
{
    inject_off();decoder(0);
    for(unsigned int n=0;n<4;n++) source[n]=golden[n];
    for(unsigned int n=0;n<6;n++) dest[n]=0xA5A5A5A5U;
    dest[0]=0xC001C0DEU;dest[5]=0x13579BDFU;
    for(unsigned int n=0;n<48;n++) { desc[n]=0;wb[n]=0xCCCCCCCCU; }
    decoder(1);M->MCRAMC_INTSTA=3;cpu_faults=0;
}
static uint32_t crc_prefix(unsigned int bytes)
{
    const uint8_t *p=(const uint8_t *)golden;uint32_t crc=0xFFFFFFFFU;
    for(unsigned int n=0;n<bytes;n++) { crc^=p[n];for(unsigned int b=0;b<8;b++) crc=(crc>>1)^((0U-(crc&1U))&0xEDB88320U); }
    return crc;
}
static void dsu_case(unsigned int kind,unsigned int index)
{
    static const uint8_t bits[8][2]={{0,0},{0,0},{31,0},{32,0},{38,0},{0,1},{31,38},{32,33}};
    initialize();unsigned int mode=kind==0?0:kind<5?1:2;
    if(mode) poison(&source[index],mode,bits[kind][0],bits[kind][1]);
    D->DSU_STATUSA=DSU_STATUSA_DONE_Msk|DSU_ERRORS;
    D->DSU_ADDR=(uint32_t)source;D->DSU_LENGTH=16;D->DSU_DATA=0xFFFFFFFFU;
    guarded=1;W8(D->DSU_CTRL,DSU_CTRL_CRC_Msk);
    unsigned int count;uint32_t status=0;
    for(count=0;count<20000U;count++) { status=R8(D->DSU_STATUSA);if(status&(DSU_STATUSA_DONE_Msk|DSU_ERRORS)) break; }
    uint32_t crc=R32(D->DSU_DATA),addr=R32(D->DSU_ADDR),length=R32(D->DSU_LENGTH);
    guarded=0;uint32_t flags=M->MCRAMC_INTSTA,cap=M->MCRAMC_ERRCADR,syn=M->MCRAMC_ERRCSYN;
    decoder(0);uint32_t raw=source[index];for(unsigned int n=0;n<4;n++) source[n]=golden[n];decoder(1);
    console_puts("ram_dsu");put_field("kind",kind,1);put_field("index",index,1);
    put_checked("bounded",count<20000U,1,1);put_checked("cpu_faults",cpu_faults,0,2);
    put_checked("berr",(status&DSU_STATUSA_BERR_Msk)!=0,mode==2,1);
    put_checked("ram_flags",flags,mode==0?0:mode==1?1:2,1);
    put_checked("crc",crc,crc_prefix(mode==2?index*4:16),8);
    if(mode) put_checked("capture",cap,(uint32_t)&source[index]-PP_RAM_BASE,8);
    put_field("syn",syn,4);put_checked("status",status,mode==2?5:1,2);
    put_checked("addr",addr,(uint32_t)source+(mode==2?index*4:16),8);
    put_checked("left",length,mode==2?16-index*4:0,8);put_field("raw",raw,8);end_line();
    D->DSU_STATUSA=DSU_STATUSA_DONE_Msk|DSU_ERRORS;M->MCRAMC_INTSTA=3;
}
static void dma_prepare(unsigned int width)
{
    DM->DMAC_CTRL=0;DM->DMAC_CTRL=1;
    desc[0]=((16U>>width)<<16)|1U|(width<<8)|0xC00U|8U;
    desc[1]=(uint32_t)source+16;desc[2]=(uint32_t)&dest[1]+16;desc[3]=0;
    DM->DMAC_BASEADDR=(uint32_t)desc;DM->DMAC_WRBADDR=(uint32_t)wb;
    DM->DMAC_CTRL=0xF02U;DM->DMAC_CHID=0;DM->DMAC_CHCTRLB=0;DM->DMAC_CHINTENCLR=7;DM->DMAC_CHINTFLAG=7;
}
static void dma_case(unsigned int endpoint,unsigned int width,unsigned int mode,unsigned int word)
{
    /* endpoints:0 source,1 destination,2 descriptor,3 writeback. Last two are initial observations. */
    initialize();dma_prepare(width);
    volatile uint32_t *target=endpoint==0?&source[word]:endpoint==1?&dest[1+word]:endpoint==2?&desc[word]:&wb[word];
    if(mode) poison(target,mode,0,1);
    guarded=1;W8(DM->DMAC_CHCTRLA,2);W32(DM->DMAC_SWTRIGCTRL,1);
    unsigned int count;uint32_t flags=0,enable=0,state=0;
    for(count=0;count<20000U;count++) {
        flags=R8(DM->DMAC_CHINTFLAG);enable=R8(DM->DMAC_CHCTRLA);if((flags&3U) && !(enable&2U)) break;
    }
    flags=R8(DM->DMAC_CHINTFLAG);enable=R8(DM->DMAC_CHCTRLA);state=R8(DM->DMAC_CHSTATUS);
    uint32_t active=R32(DM->DMAC_ACTIVE);
    uint32_t ramflags=M->MCRAMC_INTSTA,cap=M->MCRAMC_ERRCADR,syn=M->MCRAMC_ERRCSYN;
    decoder(0);uint32_t remaining=wb[0]>>16;unsigned int bad=0;
    unsigned int error=mode==2 && endpoint==0;
    unsigned int copied=error?word*4:endpoint==2 && mode==2?0:16;
    for(unsigned int n=0;n<16;n++) {
        uint8_t want=n<copied?((const uint8_t *)golden)[n]:0xA5U;
        if(((volatile uint8_t *)&dest[1])[n]!=want) bad++;
    }
    uint32_t raw=*target;
    W8(DM->DMAC_CHCTRLA,0);W32(DM->DMAC_CTRL,0);guarded=0;
    for(unsigned int n=0;n<4;n++) source[n]=golden[n];
    for(unsigned int n=0;n<6;n++) dest[n]=n==0?0xC001C0DEU:n==5?0x13579BDFU:0xA5A5A5A5U;
    for(unsigned int n=0;n<48;n++) { desc[n]=0;wb[n]=0; }decoder(1);
    console_puts(endpoint<2?"ram_dma_data":"ram_dma_meta");
    put_field("endpoint",endpoint,1);put_field("width",width,1);put_field("mode",mode,1);put_field("word",word,1);
    put_checked("bounded",count<20000U,1,1);put_checked("cpu_faults",cpu_faults,0,2);
    if(endpoint<2) {
        put_checked("flags",flags,error?1:2,1);put_checked("enabled",enable&2U,0,1);
        /* C0 source DED retains the fetched writeback descriptor, even after
         * preceding destination bytes committed. ACTIVE.ABUSY stays latched. */
        put_checked("remaining",remaining,error?16U>>width:0,4);put_checked("data_errors",bad,0,2);
        put_checked("ram_flags",ramflags,mode==0 || (endpoint==1 && width==2)?0:mode==1?1:2,1);
        put_checked("active_busy",(active&DMAC_ACTIVE_ABUSY_Msk)!=0,error,1);
    } else {
        unsigned int fetch_error=endpoint==2 && mode==2;
        put_checked("flags",flags,fetch_error?1:2,1);put_checked("enabled",enable&2U,0,1);
        put_checked("remaining",remaining,fetch_error?0xCCCC:0,4);put_checked("data_errors",bad,0,2);
        put_checked("ram_flags",ramflags,endpoint==3?0:mode,1);
    }
    put_checked("state",state,0,1);put_field("capture",cap,8);put_field("syn",syn,4);put_field("raw",raw,8);end_line();
    M->MCRAMC_INTSTA=3;
}
static void cpu_rmw_case(unsigned int width,unsigned int mode,unsigned int pattern,unsigned int vector)
{
    static const uint8_t bits[3][2]={{0,1},{31,38},{32,33}};
    initialize();dest[2]=pattern?0x76543210U:0xA5A5A5A5U;
    uint32_t want=dest[2];if(mode==2 && width<2) {
        for(unsigned int n=0;n<2;n++) if(bits[vector][n]<32) want^=1U<<bits[vector][n];
    }
    if(width==0) want=(want&0xFFFF00FFU)|0x5A00U;
    else if(width==1) want=(want&0xFFFFU)|0xBEEF0000U;
    else want=0x2468ACE0U;
    if(mode) poison(&dest[2],mode,bits[vector][0],bits[vector][1]);
    guarded=1;
    if(width==0) gw8((uint32_t)(uintptr_t)&dest[2]+1U,0x5AU);
    else if(width==1) gw16((uint32_t)(uintptr_t)&dest[2]+2U,0xBEEFU);
    else gw32((uint32_t)(uintptr_t)&dest[2],0x2468ACE0U);
    guarded=0;unsigned int write_faults=cpu_faults;uint32_t flags=M->MCRAMC_INTSTA,syn=M->MCRAMC_ERRCSYN;
    decoder(0);uint32_t raw=dest[2];decoder(1);M->MCRAMC_INTSTA=3;
    guarded=1;uint32_t readback=gr32((uint32_t)(uintptr_t)&dest[2]);guarded=0;
    uint32_t after=M->MCRAMC_INTSTA,after_syn=M->MCRAMC_ERRCSYN,after_par=M->MCRAMC_ERRCPAR;dest[2]=0xA5A5A5A5U;
    console_puts("ram_cpu_rmw");put_field("pattern",pattern,1);put_field("width",width,1);put_field("mode",mode,1);put_field("vector",vector,1);
    unsigned int retained_error=mode==2 && width<2;
    put_checked("write_faults",write_faults,0,2);put_checked("cpu_faults",cpu_faults,retained_error,2);put_checked("ram_flags",flags,width==2?0:mode,1);
    put_field("syn",syn,4);put_checked("raw",raw,want,8);put_checked("readback",readback,retained_error?0:want,8);
    put_checked("after_flags",after,retained_error?2:0,1);
    if(retained_error) put_checked("after_syn",after_syn,0x8060U,4);else put_field("after_syn",after_syn,4);
    put_field("after_parity",after_par,2);end_line();
    M->MCRAMC_INTSTA=3;
}
int main(void)
{
    sys_initialize();systick_start();console_puts("PP rammasters: " BOARD_BANNER "\r\n");
    if((D->DSU_DID&PP_DEVICE_PLAN_DID_MASK)!=PP_DEVICE_PLAN_DID) {
        console_puts("rammasters: exact device/revision mismatch FAIL\r\n");failures++;test_exit();return 0;
    }
    console_puts(PP_DEVICE_PLAN_LINE "\r\n" PP_RAM_PLAN_LINE "\r\n" PP_RAM_MASTER_LINE "\r\n");
    uint32_t dsustatus=D->DSU_STATUSA,dsuaddr=D->DSU_ADDR,dsulen=D->DSU_LENGTH,dsudata=D->DSU_DATA;
    uint32_t protected=PAC_REGS->PAC_STATUSB&PAC_DSU;
    uint32_t ramptr=M->MCRAMC_FLTPTR,ramadr=M->MCRAMC_FLTADR;
    uint32_t dmabase=DM->DMAC_BASEADDR,dmawb=DM->DMAC_WRBADDR;
    if((dsustatus&(DSU_ERRORS|DSU_STATUSA_CRSTEXT_Msk)) || M->MCRAMC_CTRLA!=ENABLE || M->MCRAMC_FLTCTRL ||
        M->MCRAMC_INTSTA || M->MCRAMC_INTENSET || DM->DMAC_CTRL || (PAC_REGS->PAC_STATUSA&PAC_RAM) ||
        (PAC_REGS->PAC_INTFLAGA&PAC_RAM) || (PAC_REGS->PAC_INTFLAGB&PAC_DSU) || PAC_REGS->PAC_INTENSET) {
        console_puts("rammasters: controller/protection preconditions failed FAIL\r\n");failures++;test_exit();return 0;
    }
    NVIC_DisableIRQ(MCRAMC_IRQn);NVIC_DisableIRQ(DMAC_IRQn);
    if(protected) PAC_REGS->PAC_WRCTRL=PAC_WRCTRL_PERID(DSU_INSTANCE_ID)|PAC_WRCTRL_KEY_CLR;
    for(unsigned int kind=0;kind<8;kind++) {
        if(kind<5) dsu_case(kind,1);else for(unsigned int n=0;n<4;n++) dsu_case(kind,n);
    }
    dsu_case(0,0);
    for(unsigned int endpoint=0;endpoint<2;endpoint++) for(unsigned int width=0;width<3;width++) for(unsigned int mode=0;mode<3;mode++) dma_case(endpoint,width,mode,1);
    for(unsigned int width=0;width<3;width++) for(unsigned int word=0;word<4;word++) if(word!=1) dma_case(0,width,2,word);
    for(unsigned int endpoint=2;endpoint<4;endpoint++) for(unsigned int word=0;word<4;word++) for(unsigned int mode=1;mode<3;mode++) dma_case(endpoint,2,mode,word);
    dma_case(0,2,0,0);
    for(unsigned int pattern=0;pattern<2;pattern++) for(unsigned int width=0;width<3;width++) for(unsigned int mode=0;mode<3;mode++) cpu_rmw_case(width,mode,pattern,0);
    for(unsigned int pattern=0;pattern<2;pattern++) for(unsigned int width=0;width<2;width++) for(unsigned int vector=1;vector<3;vector++) cpu_rmw_case(width,2,pattern,vector);
    inject_off();decoder(1);M->MCRAMC_CTRLA=MCRAMC_CTRLA_SWRST_Msk;(void)M->MCRAMC_FLTCTRL;
    M->MCRAMC_FLTPTR=ramptr;M->MCRAMC_FLTADR=ramadr;(void)M->MCRAMC_FLTCTRL;
    DM->DMAC_CTRL=0;DM->DMAC_CTRL=1;DM->DMAC_BASEADDR=dmabase;DM->DMAC_WRBADDR=dmawb;
    D->DSU_ADDR=dsuaddr;D->DSU_LENGTH=dsulen;D->DSU_DATA=dsudata;
    if(!(dsustatus&DSU_STATUSA_DONE_Msk)) D->DSU_STATUSA=DSU_STATUSA_DONE_Msk;
    if(protected) PAC_REGS->PAC_WRCTRL=PAC_WRCTRL_PERID(DSU_INSTANCE_ID)|PAC_WRCTRL_KEY_SET;
    PAC_REGS->PAC_INTFLAGA=PAC_RAM;NVIC_ClearPendingIRQ(MCRAMC_IRQn);NVIC_ClearPendingIRQ(DMAC_IRQn);
    console_puts("ram_master_cleanup");put_checked("decoder",M->MCRAMC_CTRLA,ENABLE,1);put_checked("injection",M->MCRAMC_FLTCTRL,0,4);
    put_checked("ram_flags",M->MCRAMC_INTSTA,0,1);put_checked("dma",DM->DMAC_CTRL,0,4);
    put_checked("dsu_status",D->DSU_STATUSA,dsustatus,2);put_checked("dsu_protect",PAC_REGS->PAC_STATUSB&PAC_DSU,protected,1);end_line();
    console_puts("rammasters: 18 DSU, 28 DMA data, 16 metadata and 26 CPU RMW cases checked\r\n");test_exit();return 0;
}

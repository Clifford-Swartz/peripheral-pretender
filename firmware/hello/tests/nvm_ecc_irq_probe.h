#ifndef PP_NVM_ECC_IRQ_PROBE_H
#define PP_NVM_ECC_IRQ_PROBE_H
/* Shared exact-C0 ECC counter/capture and IRQ6 probe, DS60001632H26.5.10,
 * 26.6.4-6,26.6.12-18. One owned row: DF+0xC00 or the last main row.
 * Each wrapper selects only its array erase/write commands plus PBC.
 * No UserRow/security/lock/fuse or ECC-disable writes. The two poisoned
 * pages are erased at completion. Main tests the DF-observed rule as an
 * independent hypothesis; model main rules are not inherited from DF. */
#include "check.h"
#include "pp_device_plan.h"
#define N NVMCTRL_REGS
#if PP_ECC_ARRAY_MAIN
#define CASE_NAME "nvmmainirq"
#define ROW (FLASH_ADDR+FLASH_SIZE-256U)
#define ARRAY_BASE FLASH_ADDR
#define ERASE_COMMAND 2U
#define WRITE_COMMAND 4U
#else
#define CASE_NAME "nvmeccirq"
#define ROW (DATAFLASH_ADDR+0xC00U)
#define ARRAY_BASE DATAFLASH_ADDR
#define ERASE_COMMAND 0x1AU
#define WRITE_COMMAND 0x1CU
#endif
#define SCRATCH_OFFSET (ROW-ARRAY_BASE)
_Static_assert(FLASH_SIZE==0x80000U,"Exact C0 512KiB geometry required");
#define LO 0xA5A5A5A5U
#define HI 0x12345678U
#define SERR NVMCTRL_INTFLAG_SERR_Msk
#define DERR NVMCTRL_INTFLAG_DERR_Msk
#define CAP NVMCTRL_INTFLAG_FLTCAP_Msk
#define ALL (3U|SERR|DERR|CAP)
#define IRQBIT (1U<<NVMCTRL_IRQn)
#define RAM __attribute__((section(".ramfunc"),noinline,long_call))
#define LIMIT 4800000U
#define ELAPSED(start) (((start)-SysTick->VAL)&0xFFFFFFU)
enum {FLAGS,STATUS,ENABLE,PENDING,HITS,COUNT,ADDRESS,SYNDROME,PARITY,IRQFLAGS,IRQENABLE,IPSR,FIELDS};
static uint32_t vectors[48] __attribute__((aligned(512)));
static uint32_t observed[8][FIELDS];
static volatile unsigned hits,irq_flags,irq_enable,irq_ipsr,faults,expected_fault;
volatile unsigned nvmeccirq_timeout,nvmeccirq_unexpected_pc;
extern const char eccirq_insn[],eccirq_resume[];
__attribute__((naked,noinline)) static uint32_t read_probe(uint32_t addr __attribute__((unused)))
{
    __asm volatile(".global eccirq_insn\neccirq_insn: ldr r0,[r0]\n"
                   ".global eccirq_resume\neccirq_resume: bx lr\n");
}
RAM void eccirq_hardfault(uint32_t *frame)
{
    if(!expected_fault || frame[6]!=(uint32_t)eccirq_insn) {
        nvmeccirq_unexpected_pc=frame[6];for(;;)__NOP();
    }
    faults++;frame[0]=0;frame[6]=(uint32_t)eccirq_resume;
}
__attribute__((naked,section(".ramfunc"))) void HardFault_Handler(void)
{__asm volatile("mrs r0,msp\nb eccirq_hardfault\n");}
RAM void NVMCTRL_Handler(void)
{
    irq_flags=N->NVMCTRL_INTFLAG;irq_enable=N->NVMCTRL_INTENSET;irq_ipsr=__get_IPSR();hits++;
    N->NVMCTRL_INTENCLR=ALL;NVIC->ICPR[0]=IRQBIT;__DSB();__ISB();
}
RAM static void plain(unsigned cmd)
{
    uint32_t start=SysTick->VAL;N->NVMCTRL_CTRLA=0xA500U|cmd;
    while(!(N->NVMCTRL_INTFLAG&1U))if(ELAPSED(start)>=LIMIT) {
        nvmeccirq_timeout=1;for(;;)__NOP();
    }
}
static void stop(const char *why)
{console_puts(why);console_puts(" FAIL\r\n");failures++;test_exit();}
static void command(unsigned cmd)
{
    uint32_t at=N->NVMCTRL_ADDR*2U;
    if((cmd!=ERASE_COMMAND && cmd!=WRITE_COMMAND && cmd!=0x44U) ||
       at<SCRATCH_OFFSET || at>=SCRATCH_OFFSET+256U)
        stop(CASE_NAME ": refused command/address");
    plain(cmd);
}
static void clear(void) {N->NVMCTRL_STATUS=0x1CU;N->NVMCTRL_INTFLAG=ALL&~1U;}
static void inject(unsigned mode,uint32_t address)
{
    N->NVMCTRL_FLTCTRL=NVMCTRL_FLTCTRL_FLTRST_Msk;
    if(mode) {
        N->NVMCTRL_FFLTADR=address;
        N->NVMCTRL_FFLTPTR=NVMCTRL_FFLTPTR_FLT1PTR(3)|NVMCTRL_FFLTPTR_FLT2PTR(5);
        N->NVMCTRL_FLTCTRL=NVMCTRL_FLTCTRL_FLTMD(mode)|NVMCTRL_FLTCTRL_FLTEN_Msk;
    }
}
static void erase(void)
{
    inject(0,0);clear();N->NVMCTRL_ADDR=SCRATCH_OFFSET/2U;command(ERASE_COMMAND);command(0x44);
}
static void seed(unsigned page,unsigned mode)
{
    uint32_t address=ROW+page*64U;
    N->NVMCTRL_ADDR=(address-ARRAY_BASE)/2U;command(0x44);
    inject(mode,address);*(volatile uint32_t*)address=LO;*(volatile uint32_t*)(address+4)=HI;
    N->NVMCTRL_ADDR=(address-ARRAY_BASE)/2U;command(WRITE_COMMAND);
    inject(0,0);clear();
}
static uint32_t mask_value(unsigned code)
{return (code&3U)|((code&4U)?SERR:0U)|((code&8U)?DERR:0U)|((code&16U)?CAP:0U);}
static uint32_t read(unsigned address,unsigned ded)
{expected_fault=ded;uint32_t value=read_probe(address);expected_fault=0;return value;}
static void snapshot(uint32_t *v)
{
    v[FLAGS]=N->NVMCTRL_INTFLAG;v[STATUS]=N->NVMCTRL_STATUS;v[ENABLE]=N->NVMCTRL_INTENSET;
    v[PENDING]=!!(NVIC->ISPR[0]&IRQBIT);v[HITS]=hits;v[COUNT]=N->NVMCTRL_ECCCTRL>>8;
    v[ADDRESS]=N->NVMCTRL_FFLTCAP;v[SYNDROME]=N->NVMCTRL_FFLTSYN;v[PARITY]=N->NVMCTRL_FFLTPAR;
    v[IRQFLAGS]=irq_flags;v[IRQENABLE]=irq_enable;v[IPSR]=irq_ipsr;
}
static void arm(unsigned mask)
{
    N->NVMCTRL_INTENCLR=ALL;NVIC->ICPR[0]=IRQBIT;N->NVMCTRL_INTENSET=mask;__DSB();__ISB();
}
static unsigned deliver(unsigned wanted)
{
    unsigned old=hits;uint32_t start=SysTick->VAL;__enable_irq();
    if(wanted)while(hits==old && ELAPSED(start)<LIMIT) {}
    uint32_t settle=SysTick->VAL;while(ELAPSED(settle)<256U) {}
    __disable_irq();return hits!=old+wanted;
}
static unsigned checked_snapshot(unsigned stage,unsigned flags,unsigned status,unsigned enabled,unsigned pending,
                                 unsigned total,unsigned count,unsigned address,unsigned syn,unsigned par,
                                 unsigned last_flags,unsigned last_enable,unsigned ipsr)
{
    snapshot(observed[stage]);uint32_t *v=observed[stage];
    return v[FLAGS]!=flags || v[STATUS]!=status || v[ENABLE]!=enabled || N->NVMCTRL_INTENCLR!=enabled ||
        v[PENDING]!=pending || v[HITS]!=total || v[COUNT]!=count || v[ADDRESS]!=address ||
        v[SYNDROME]!=syn || v[PARITY]!=par || v[IRQFLAGS]!=last_flags || v[IRQENABLE]!=last_enable || v[IPSR]!=ipsr;
}
static void decimal(const char *name,unsigned value)
{console_puts(" ");console_puts(name);console_puts("=");console_put_dec(value);}
static void packet(void)
{
    static const char alphabet[]="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    const unsigned char *bytes=(const unsigned char*)observed;char out[5]={0};
    /* 8x12x4 bytes is divisible by3: canonical base64 needs no padding. */
    for(unsigned i=0;i<sizeof(observed);i+=3) {
        unsigned value=((unsigned)bytes[i]<<16)|((unsigned)bytes[i+1]<<8)|bytes[i+2];
        out[0]=alphabet[value>>18];out[1]=alphabet[(value>>12)&63];
        out[2]=alphabet[(value>>6)&63];out[3]=alphabet[value&63];console_puts(out);
    }
}
int main(void)
{
    sys_initialize();console_puts("PP " CASE_NAME ": " BOARD_BANNER "\r\n");
    if((DSU_REGS->DSU_DID&PP_DEVICE_PLAN_DID_MASK)!=PP_DEVICE_PLAN_DID)stop(CASE_NAME ": exact identity mismatch");
    console_puts(PP_DEVICE_PLAN_LINE "\r\n");
    if(PP_ECC_ARRAY_MAIN && !(N->NVMCTRL_LOCK&0x8000U))stop(CASE_NAME ": owned main region is locked");
    uint32_t primask=__get_PRIMASK(),vtor=SCB->VTOR,enabled=NVIC->ISER[0],priority=NVIC_GetPriority(NVMCTRL_IRQn);
    if(primask || __get_CONTROL() || __get_IPSR() || NVIC->ISPR[0] || N->NVMCTRL_INTENSET ||
       N->NVMCTRL_ECCCTRL || N->NVMCTRL_FLTCTRL || N->NVMCTRL_FFLTPTR || N->NVMCTRL_FFLTADR ||
       N->NVMCTRL_FFLTCAP || N->NVMCTRL_FFLTSYN || N->NVMCTRL_FFLTPAR ||
       N->NVMCTRL_INTFLAG!=1U || (N->NVMCTRL_STATUS&0x1CU) || vtor>FLASH_ADDR+FLASH_SIZE-sizeof(vectors))
        stop(CASE_NAME ": clean core/ECC preconditions");
    __disable_irq();NVIC->ICER[0]=0xFFFFFFFFU;
    for(unsigned i=0;i<48;i++)vectors[i]=((const uint32_t*)vtor)[i];
    vectors[3]=(uint32_t)HardFault_Handler;vectors[16+NVMCTRL_IRQn]=(uint32_t)NVMCTRL_Handler;
    SCB->VTOR=(uint32_t)vectors;__DSB();__ISB();NVIC_SetPriority(NVMCTRL_IRQn,0);NVIC->ISER[0]=IRQBIT;
    uint32_t ctrl=N->NVMCTRL_CTRLB;
    N->NVMCTRL_CTRLB=(ctrl&~NVMCTRL_CTRLB_CACHEDIS_Msk)|NVMCTRL_CTRLB_CACHEDIS(1)|NVMCTRL_CTRLB_MANW_Msk;
    SysTick->CTRL=0;SysTick->LOAD=0xFFFFFFU;SysTick->VAL=0;
    SysTick->CTRL=SysTick_CTRL_CLKSOURCE_Msk|SysTick_CTRL_ENABLE_Msk;
    erase();seed(0,0);seed(1,6);seed(2,7);
    unsigned all_bad=0,groups=0,interrupts=0,total_faults=0;
    const unsigned clears[5]={2U,SERR,DERR,CAP,1U};
    for(unsigned stimulus=0;stimulus<10;stimulus++)for(unsigned code=0;code<32;code++) {
        arm(0);clear();unsigned ded=stimulus==3 || stimulus==5 || stimulus==7;
        unsigned ecc=stimulus>=2,poison=stimulus>=4 && stimulus<=8,error=stimulus==1 || stimulus==6 || stimulus==7;
        unsigned address=ecc?(poison?ROW+(ded?128U:64U):ROW):0U;
        inject(ecc?(poison?2U:ded?5U:4U):0U,address);
        unsigned count=ecc && !ded && stimulus<8?0U:2U;N->NVMCTRL_ECCCTRL=NVMCTRL_ECCCTRL_SECCNT(count);
        hits=irq_flags=irq_enable=irq_ipsr=faults=0;
        unsigned bad=0;
        if(ecc)bad+=read(address,ded)!=(ded?0U:LO);
        if(error)N->NVMCTRL_CTRLA=0x0044U;
        /* Independent C0 reduction: new SERR and the captured SERR-kind bit
         * use pre-read SECCNT, including DED. Address/parity still capture. */
        unsigned flags=1U|(error?2U:0U)|(ecc && !count?SERR:0U)|(ded?DERR:0U)|(poison?CAP:0U);
        unsigned kind=(!count?1U:0U)|(ded?2U:0U);
        unsigned status=error?4U:0U,syn=ecc?(kind<<16)|(ded?0x60U:0x23U):0U;
        if(ecc && !ded && count)count--;
        unsigned par=ecc?(ded?0x00EC008CU:0x00AF008CU):0U;
        bad+=faults!=ded;
        bad+=checked_snapshot(0,flags,status,0,0,0,count,address,syn,par,0,0,0);
        unsigned mask=mask_value(code),total=0,last_flags=0,last_enable=0,ipsr=0;
        unsigned wanted=!!(flags&mask);arm(mask);
        bad+=checked_snapshot(1,flags,status,mask,wanted,0,count,address,syn,par,0,0,0);
        bad+=deliver(wanted);total+=wanted;
        if(wanted) {last_flags=flags;last_enable=mask;ipsr=22;}
        bad+=checked_snapshot(2,flags,status,wanted?0:mask,0,total,count,address,syn,par,last_flags,last_enable,ipsr);
        for(unsigned step=0;step<5;step++) {
            arm(0);N->NVMCTRL_INTFLAG=clears[step];if(step<4)flags &= ~clears[step];
            wanted=!!(flags&mask);arm(mask);bad+=deliver(wanted);total+=wanted;
            if(wanted) {last_flags=flags;last_enable=mask;ipsr=22;}
            bad+=checked_snapshot(3+step,flags,status,wanted?0:mask,0,total,count,address,syn,par,last_flags,last_enable,ipsr);
        }
        bad+=faults!=ded || !(N->NVMCTRL_CTRLB&NVMCTRL_CTRLB_MANW_Msk) || (N->NVMCTRL_ECCCTRL&3U);
        console_puts("eccirq-group");decimal("id",groups);decimal("stimulus",stimulus);decimal("mask",code);
        decimal("controls",bad);decimal("faults",faults);console_puts("\r\neccirq-data64 ");packet();
        console_puts("\r\n");all_bad+=bad;groups++;interrupts+=hits;total_faults+=faults;
    }
    arm(0);clear();unsigned counter_cases=0,counter_reads=0;
    for(unsigned initial=0;initial<256;initial++) {
        inject(4,ROW);clear();N->NVMCTRL_ECCCTRL=NVMCTRL_ECCCTRL_SECCNT(initial);faults=0;
        unsigned bad=0,remaining=initial;
        for(unsigned step=0;step<initial+2;step++) {
            unsigned was=remaining;if(remaining)remaining--;
            bad+=read(ROW,0)!=LO || (N->NVMCTRL_ECCCTRL>>8)!=remaining || N->NVMCTRL_INTFLAG!=(1U|(step>=initial?SERR:0U)) ||
                N->NVMCTRL_FFLTCAP!=ROW || N->NVMCTRL_FFLTSYN!=(step>=initial?0x10023U:0x23U) || N->NVMCTRL_FFLTPAR!=0x00AF008CU;
            bad+=was==1 && (N->NVMCTRL_INTFLAG&SERR);counter_reads++;
        }
        N->NVMCTRL_ECCCTRL=NVMCTRL_ECCCTRL_SECCNT(initial);remaining=initial;if(remaining)remaining--;
        bad+=read(ROW,0)!=LO || (N->NVMCTRL_ECCCTRL>>8)!=remaining || N->NVMCTRL_INTFLAG!=(1U|SERR);
        unsigned ded_syn=remaining?0x20060U:0x30060U;
        N->NVMCTRL_FLTCTRL=NVMCTRL_FLTCTRL_FLTMD(5)|NVMCTRL_FLTCTRL_FLTEN_Msk;
        bad+=read(ROW,1)!=0 || faults!=1 || (N->NVMCTRL_ECCCTRL>>8)!=remaining || N->NVMCTRL_INTFLAG!=(1U|SERR|DERR) ||
            N->NVMCTRL_FFLTSYN!=ded_syn || N->NVMCTRL_FFLTPAR!=0x00EC008CU;
        N->NVMCTRL_FLTCTRL=NVMCTRL_FLTCTRL_FLTMD(4)|NVMCTRL_FLTCTRL_FLTEN_Msk;if(remaining)remaining--;
        bad+=read(ROW,0)!=LO || (N->NVMCTRL_ECCCTRL>>8)!=remaining || N->NVMCTRL_FFLTSYN!=ded_syn || N->NVMCTRL_FFLTPAR!=0x00EC008CU;
        N->NVMCTRL_INTFLAG=SERR;bad+=N->NVMCTRL_INTFLAG!=(1U|DERR) || N->NVMCTRL_FFLTSYN!=ded_syn;
        N->NVMCTRL_INTFLAG=DERR;if(remaining)remaining--;
        bad+=read(ROW,0)!=LO || (N->NVMCTRL_ECCCTRL>>8)!=remaining || N->NVMCTRL_INTFLAG!=(1U|(initial<=2?SERR:0U)) ||
            N->NVMCTRL_FFLTCAP!=ROW || N->NVMCTRL_FFLTSYN!=(initial<=2?0x10023U:0x23U) || N->NVMCTRL_FFLTPAR!=0x00AF008CU || faults!=1;
        console_puts("eccirq-counter");decimal("initial",initial);decimal("transitions",initial+2);decimal("controls",bad);
        decimal("remaining",remaining);decimal("flags",N->NVMCTRL_INTFLAG);decimal("faults",faults);console_puts("\r\n");
        all_bad+=bad;counter_cases++;total_faults+=faults;
    }
    arm(0);inject(0,0);clear();N->NVMCTRL_ECCCTRL=0;erase();
    for(unsigned w=0;w<64;w++)all_bad+=*(volatile uint32_t*)(ROW+4U*w)!=0xFFFFFFFFU;
    N->NVMCTRL_CTRLB=ctrl;NVIC->ICER[0]=0xFFFFFFFFU;NVIC->ICPR[0]=IRQBIT;
    SCB->VTOR=vtor;__DSB();__ISB();NVIC_SetPriority(NVMCTRL_IRQn,priority);NVIC->ISER[0]=enabled;
    all_bad+=N->NVMCTRL_CTRLB!=ctrl || N->NVMCTRL_ECCCTRL || N->NVMCTRL_FLTCTRL || N->NVMCTRL_FFLTPTR ||
        N->NVMCTRL_FFLTADR || N->NVMCTRL_FFLTCAP || N->NVMCTRL_FFLTSYN || N->NVMCTRL_FFLTPAR || N->NVMCTRL_INTENSET ||
        N->NVMCTRL_INTFLAG!=1U || (N->NVMCTRL_STATUS&0x1EU) || NVIC->ISER[0]!=enabled || NVIC->ISPR[0] || SCB->VTOR!=vtor ||
        nvmeccirq_timeout || nvmeccirq_unexpected_pc;
    __set_PRIMASK(primask);
    put_checked("data-state-restore-errors",all_bad,0,4);put_checked("mask-cases",groups,320,4);put_checked("counter-cases",counter_cases,256,4);
    decimal("counter-reads",counter_reads);decimal("handler-entries",interrupts);decimal("recovered-faults",total_faults);console_puts("\r\n");
    console_puts(CASE_NAME ": 320 flag/mask cases and 256 counter/capture sequences complete\r\n");test_exit();
}

#endif

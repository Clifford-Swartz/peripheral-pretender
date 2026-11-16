/* Independent exact-C0 alignment controls: SRAM before/after decoder access,
 * including a1KiB boundary, and PORT read/OUTTGL side effects. No NVM commands.
 * PA04/PA10/PA20/PA28 are reviewed unloaded EV29G58A pads. Their DIR bits
 * must remain inputs; only their output latches are used and restored.
 */
#include "check.h"
#include "pp_device_plan.h"
#define SENTINEL 0xDEADFA17U
#define SCRATCH_BYTES 2056U
#define FREE_PADS ((1U<<4)|(1U<<10)|(1U<<20)|(1U<<28))
static volatile uint8_t scratch[SCRATCH_BYTES] __attribute__((aligned(2048)));
static volatile unsigned guarded,faults,active;
static volatile uint32_t expected_pc,resume_pc,fault_pc;
static unsigned total,bad_cases;
extern const char align_r8[],align_r8_end[],align_r16[],align_r16_end[],align_r32[],align_r32_end[];
extern const char align_w8[],align_w8_end[],align_w16[],align_w16_end[],align_w32[],align_w32_end[];
#define READER(name,insn) \
__attribute__((naked,noinline)) static uint32_t name(uint32_t a __attribute__((unused))) \
{__asm volatile(".global align_" #name "\nalign_" #name ": " insn " r0,[r0]\n.global align_" #name "_end\nalign_" #name "_end: bx lr\n" ::: "memory");}
#define WRITER(name,insn) \
__attribute__((naked,noinline)) static void name(uint32_t a __attribute__((unused)),uint32_t v __attribute__((unused))) \
{__asm volatile(".global align_" #name "\nalign_" #name ": " insn " r1,[r0]\n.global align_" #name "_end\nalign_" #name "_end: bx lr\n" ::: "memory");}
READER(r8,"ldrb") READER(r16,"ldrh") READER(r32,"ldr")
WRITER(w8,"strb") WRITER(w16,"strh") WRITER(w32,"str")
void align_hardfault(uint32_t *frame);
void align_hardfault(uint32_t *frame)
{
    if(guarded && frame[6]==expected_pc) {
        faults++;active=__get_IPSR();fault_pc=frame[6];
        frame[0]=SENTINEL;frame[6]=resume_pc;return;
    }
    console_puts("corealign: unexpected HardFault");put_field("pc",frame[6],8);
    console_puts(" FAIL\r\nPP:EXIT 1\r\n");for(;;){}
}
__attribute__((naked)) void HardFault_Handler(void)
{__asm volatile("mrs r0,msp\nb align_hardfault\n");}
static void stop(const char *why)
{console_puts(why);console_puts(" FAIL\r\n");failures++;test_exit();}
static unsigned pattern(unsigned i) {return (i*13U+0x31U)^(i>>3);}
static uint32_t value_for(unsigned phase,unsigned width,unsigned offset)
{return 0xA57C39E2U^(offset*0x01030507U)^(phase<<20)^(width<<4);}
static uint32_t access(unsigned write,unsigned width,uint32_t address,uint32_t value)
{
    const char *pc[6]={align_r8,align_r16,align_r32,align_w8,align_w16,align_w32};
    const char *end[6]={align_r8_end,align_r16_end,align_r32_end,align_w8_end,align_w16_end,align_w32_end};
    unsigned index=(width==1?0U:width==2?1U:2U)+3U*write;
    expected_pc=(uint32_t)pc[index];resume_pc=(uint32_t)end[index];faults=active=fault_pc=0;
    guarded=1;uint32_t result=0;
    if(write) {if(width==1)w8(address,value);else if(width==2)w16(address,value);else w32(address,value);}
    else {if(width==1)result=r8(address);else if(width==2)result=r16(address);else result=r32(address);}
    guarded=0;return result;
}
static void decimal(const char *name,unsigned value)
{console_puts(" ");console_puts(name);console_puts("=");console_put_dec(value);}
static void report(unsigned region,unsigned phase,unsigned write,unsigned width,unsigned offset,uint32_t result,uint32_t expected,unsigned canary)
{
    unsigned trap=(offset&(width-1U))!=0;
    unsigned errors=(faults!=trap?1U:0U)|(!write && result!=expected?2U:0U)|(canary?4U:0U)|
        (trap && (fault_pc!=expected_pc || active!=3U)?8U:0U);
    console_puts("align-case");decimal("region",region);decimal("phase",phase);decimal("write",write);decimal("width",width);decimal("offset",offset);
    decimal("faults",faults);decimal("active",active);decimal("canary",canary);decimal("errors",errors);
    put_field("pc",fault_pc,8);put_field("value",result,8);put_field("expected",expected,8);console_puts("\r\n");
    total++;if(errors){bad_cases++;failures++;}
}
static void ram_case(unsigned phase,unsigned write,unsigned width,unsigned offset)
{
    if(offset+width>SCRATCH_BYTES)stop("corealign: refused scratch range");
    for(unsigned i=0;i<SCRATCH_BYTES;i++)scratch[i]=(uint8_t)pattern(i);
    unsigned trap=(offset&(width-1U))!=0;uint32_t expected=trap?SENTINEL:0;
    if(!trap)for(unsigned i=0;i<width;i++)expected|=(pattern(offset+i)&255U)<<(8U*i);
    uint32_t value=value_for(phase,width,offset);
    uint32_t result=access(write,width,(uint32_t)(uintptr_t)(scratch+offset),value);
    unsigned canary=0;
    for(unsigned i=0;i<SCRATCH_BYTES;i++) {
        unsigned wanted=pattern(i)&255U;
        if(write && !trap && i>=offset && i<offset+width)wanted=(value>>(8U*(i-offset)))&255U;
        canary+=scratch[i]!=wanted;
    }
    report(0,phase,write,width,offset,result,expected,canary);
}
static void port_case(unsigned write,unsigned width,unsigned offset,uint32_t dir)
{
    static const unsigned pads[4]={4,10,20,28};
    if(offset>=4 || (PORT_REGS->GROUP[0].PORT_DIR&FREE_PADS))stop("corealign: refused driven pad");
    uint32_t before=PORT_REGS->GROUP[0].PORT_OUT,bit=1U<<pads[offset],value=bit>>(8U*offset);
    unsigned trap=(offset&(width-1U))!=0;
    uint32_t address=(uint32_t)(uintptr_t)(write?&PORT_REGS->GROUP[0].PORT_OUTTGL:&PORT_REGS->GROUP[0].PORT_OUT)+offset;
    uint32_t result=access(write,width,address,value),after=PORT_REGS->GROUP[0].PORT_OUT;
    unsigned canary=after!=(before^(write && !trap?bit:0U)) || PORT_REGS->GROUP[0].PORT_DIR!=dir;
    uint32_t expected=trap?SENTINEL:before>>(8U*offset);
    if(width<4)expected&=(1U<<(width*8U))-1U;
    if(trap)expected=SENTINEL;
    PORT_REGS->GROUP[0].PORT_OUT=before;
    report(1,0,write,width,offset,result,expected,canary);
}
int main(void)
{
    sys_initialize();systick_start();console_puts("PP corealign: " BOARD_BANNER "\r\n");
    if((DSU_REGS->DSU_DID&PP_DEVICE_PLAN_DID_MASK)!=PP_DEVICE_PLAN_DID)stop("corealign: exact device/revision mismatch");
    console_puts(PP_DEVICE_PLAN_LINE "\r\n");
    if(__get_CONTROL() || __get_IPSR())stop("corealign: thread context");
    /* No MCRAMC read/write before phase0: its model hooks SRAM on access. */
    static const unsigned offsets[16]={0,1,2,3,4,5,6,7,1020,1021,1022,1023,1024,1025,1026,1027};
    uint32_t ctr=0;
    for(unsigned phase=0;phase<2;phase++) {
        if(phase) {
            ctr=MCRAMC_REGS->MCRAMC_CTRLA;
            if(ctr!=MCRAMC_CTRLA_RESETVALUE || MCRAMC_REGS->MCRAMC_FLTCTRL || MCRAMC_REGS->MCRAMC_INTENSET)stop("corealign: SRAM decoder preconditions");
            MCRAMC_REGS->MCRAMC_CTRLA=MCRAMC_CTRLA_ENABLE_Msk;
            if(MCRAMC_REGS->MCRAMC_CTRLA!=MCRAMC_CTRLA_ENABLE_Msk)stop("corealign: SRAM decoder did not enable");
        }
        for(unsigned write=0;write<2;write++)for(unsigned width=1;width<=4;width*=2)
            for(unsigned i=0;i<16;i++)ram_case(phase,write,width,offsets[i]);
    }
    put_checked("sram-errors",MCRAMC_REGS->MCRAMC_INTSTA,0,2);console_puts("\r\n");
    MCRAMC_REGS->MCRAMC_CTRLA=ctr;
    uint32_t dir=PORT_REGS->GROUP[0].PORT_DIR,output=PORT_REGS->GROUP[0].PORT_OUT;
    if(dir&FREE_PADS)stop("corealign: PORT fixture preconditions");
    for(unsigned write=0;write<2;write++)for(unsigned width=1;width<=4;width*=2)
        for(unsigned offset=0;offset<4;offset++)port_case(write,width,offset,dir);
    put_checked("port-dir-restore",PORT_REGS->GROUP[0].PORT_DIR,dir,8);
    put_checked("port-out-restore",PORT_REGS->GROUP[0].PORT_OUT,output,8);
    put_checked("ram-ctrl-restore",MCRAMC_REGS->MCRAMC_CTRLA,ctr,2);
    put_checked("ccr-align-trap",SCB->CCR&8U,8,1);put_field("bad-cases",bad_cases,4);put_checked("cases",total,216,4);console_puts("\r\n");
    console_puts("corealign: 216 load/store cases checked; no NVM commands\r\n");test_exit();
}

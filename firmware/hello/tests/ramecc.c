/* MCRAMC03727 initialized scratch-only ECC test, DS60001632H45.
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE). */
#include "check.h"
#include "pp_device_plan.h"
#include "pp_mcram_plan.h"
#define M MCRAMC_REGS
#define ENABLE MCRAMC_CTRLA_ENABLE_Msk
#define FLTEN MCRAMC_FLTCTRL_FLTEN_Msk
#define PAC_BIT (1U << MCRAMC_INSTANCE_ID)
static volatile uint32_t scratch[3];
static volatile unsigned expected_fault,faults,irq_count,irq_flags;
extern const char ram_load_insn[],ram_load_resume[],ram_store_insn[],ram_store_resume[];
__attribute__((naked,noinline)) static uint32_t fault_read(uint32_t address __attribute__((unused)))
{
    __asm volatile(".global ram_load_insn\nram_load_insn: ldr r0, [r0]\n.global ram_load_resume\nram_load_resume: bx lr\n");
}
__attribute__((naked,noinline)) static void fault_write(uint32_t address __attribute__((unused)),uint32_t value __attribute__((unused)))
{
    __asm volatile(".global ram_store_insn\nram_store_insn: str r1, [r0]\n.global ram_store_resume\nram_store_resume: bx lr\n");
}
void ram_hardfault(uint32_t *frame);
void ram_hardfault(uint32_t *frame)
{
    if (!expected_fault || (frame[6]!=(uint32_t)ram_load_insn && frame[6]!=(uint32_t)ram_store_insn)) {
        console_puts("unexpected SRAM test HardFault");put_field("pc",frame[6],8);
        console_puts(" FAIL\r\nPP:EXIT 1\r\n");for(;;){}
    }
    faults++;frame[0]=0;
    frame[6]=frame[6]==(uint32_t)ram_load_insn?(uint32_t)ram_load_resume:(uint32_t)ram_store_resume;
}
__attribute__((naked)) void HardFault_Handler(void) { __asm volatile("mrs r0, msp\nb ram_hardfault\n"); }
void MCRAMC_Handler(void)
{
    irq_count++;irq_flags=M->MCRAMC_INTSTA;
    M->MCRAMC_INTENCLR=3U; /* main checks capture/flags before clearing */
}
static void inject_off(void)
{
    M->MCRAMC_FLTCTRL &= ~FLTEN;
    (void)M->MCRAMC_FLTCTRL;
}
static void decoder(unsigned int on)
{
    M->MCRAMC_CTRLA=on?ENABLE:0;
    (void)M->MCRAMC_FLTCTRL; /* documented configuration completion read */
}
static uint32_t offset(void) { return (uint32_t)(uintptr_t)&scratch[1]-PP_RAM_BASE; }
static void inject(unsigned int mode,unsigned int first,unsigned int second)
{
    inject_off();M->MCRAMC_INTSTA=3;
    M->MCRAMC_FLTADR=offset();
    M->MCRAMC_FLTPTR=MCRAMC_FLTPTR_FLT1PTR(first)|MCRAMC_FLTPTR_FLT2PTR(second);
    M->MCRAMC_FLTCTRL=MCRAMC_FLTCTRL_FLTMD(mode)|FLTEN;
    (void)M->MCRAMC_FLTCTRL;
}
static uint8_t syndrome(unsigned int bit)
{
    static const uint8_t s[32]={0x61,0x51,0x19,0x45,0x43,0x31,0x29,0x13,0x62,0x52,0x4A,0x46,
        0x32,0x2A,0x23,0x1A,0x2C,0x64,0x26,0x25,0x34,0x16,0x15,0x54,0x0B,0x58,0x1C,0x4C,0x38,0x0E,0x0D,0x49};
    return bit<32?s[bit]:(1U<<(bit-32));
}
static uint8_t linear_parity(uint32_t data)
{
    uint8_t parity=0;
    for (unsigned int b=0;b<32;b++) if (data & (1U<<b)) parity^=syndrome(b);
    return parity;
}
static void check_single(void)
{
    /* First two patterns supplied the retained parity observation. The four
     * additional patterns independently check the inferred affine constant. */
    static const uint32_t values[6]={0xA5A5A5A5U,0x12345678U,0,0xFFFFFFFFU,0x01234567U,0xDEADBEEFU};
    for (unsigned int v=0;v<6;v++) {
        unsigned int bad=0;
        for (unsigned int p=0;p<39;p++) {
            inject(1,p,0);scratch[1]=values[v];inject_off();decoder(0);
            uint32_t raw=scratch[1],want=values[v]^(p<32?(1U<<p):0);
            decoder(1);uint32_t got=scratch[1];
            uint32_t flags=M->MCRAMC_INTSTA,addr=M->MCRAMC_ERRCADR,syn=M->MCRAMC_ERRCSYN,par=M->MCRAMC_ERRCPAR;
            decoder(0);uint32_t scrubbed=scratch[1];decoder(1);
            if (raw!=want || got!=values[v] || scrubbed!=values[v] || flags!=1 || addr!=offset() ||
                syn!=(0x4000U|syndrome(p)) || par!=(linear_parity(values[v])^0x1FU)) {
                if (bad<3) {
                    console_puts("ram_sec_bad");put_field("pattern",v,1);put_field("bit",p,2);put_field("raw",raw,8);
                    put_field("got",got,8);put_field("scrub",scrubbed,8);put_field("flags",flags,1);put_field("addr",addr,8);put_field("syn",syn,4);put_field("par",par,2);console_puts("\r\n");
                }
                bad++;
            }
            if (p<2 || p==32) {
                console_puts("ram_parity_observation");put_field("pattern",v,1);put_field("bit",p,2);
                put_field("parity",par,2);put_field("linear",linear_parity(raw),2);console_puts("\r\n");
            }
            M->MCRAMC_INTSTA=3;
        }
        console_puts("ram_sec");put_field("pattern",v,1);put_checked("vectors",39,39,2);put_checked("errors",bad,0,2);end_line();
    }
}
static void check_protected(void)
{
    inject(1,0,0);faults=0;expected_fault=1;
    fault_write((uint32_t)&M->MCRAMC_FLTPTR,5U);
    fault_write((uint32_t)&M->MCRAMC_FLTADR,offset()+4U);
    fault_write((uint32_t)&M->MCRAMC_FLTCTRL,MCRAMC_FLTCTRL_FLTMD(2)|FLTEN);
    expected_fault=0;
    console_puts("ram_protected");put_checked("faults",faults,0,1);
    put_checked("pointer",M->MCRAMC_FLTPTR,0,8);put_checked("address",M->MCRAMC_FLTADR,offset(),8);
    put_checked("mode",M->MCRAMC_FLTCTRL,MCRAMC_FLTCTRL_FLTMD(1)|FLTEN,4);
    put_checked("pac_error",(PAC_REGS->PAC_INTFLAGA & PAC_BIT)!=0,1,1);end_line();inject_off();
}
static void check_double(void)
{
    static const uint8_t pairs[8][2]={{0,1},{2,17},{7,31},{0,32},{31,38},{32,33},{34,38},{12,25}};
    static const uint32_t values[3]={0xC35A6996U,0,0x76543210U};
    for (unsigned int pattern=0;pattern<3;pattern++) for (unsigned int n=0;n<8;n++) {
        unsigned int first=pairs[n][0],second=pairs[n][1];
        inject(2,first,second);scratch[1]=values[pattern];inject_off();
        decoder(0);uint32_t raw=scratch[1];decoder(1);
        uint32_t expected_parity=linear_parity(values[pattern])^0x1FU;
        if (first>=32) expected_parity^=1U<<(first-32);
        if (second>=32) expected_parity^=1U<<(second-32);
        faults=0;expected_fault=1;(void)fault_read((uint32_t)&scratch[1]);expected_fault=0;
        console_puts("ram_ded");put_field("pattern",pattern,1);put_field("vector",n,1);put_checked("fault",faults,1,1);
        put_checked("flags",M->MCRAMC_INTSTA,2,1);put_checked("addr",M->MCRAMC_ERRCADR,offset(),8);
        put_checked("syn",M->MCRAMC_ERRCSYN,0x8000U|(syndrome(first)^syndrome(second)),4);
        put_checked("parity",M->MCRAMC_ERRCPAR,expected_parity,2);put_field("raw_parity",linear_parity(raw)^0x1FU,2);end_line();
        scratch[1]=values[pattern];M->MCRAMC_INTSTA=3;
    }
}
static void check_narrow(void)
{
    for (unsigned int lane=0;lane<6;lane++) {
        inject(1,0,0);scratch[1]=0x76543210U;inject_off();
        uint32_t value,want;
        if (lane<4) {
            value=((volatile uint8_t *)&scratch[1])[lane];want=(0x76543210U>>(8U*lane))&0xFFU;
        } else {
            value=((volatile uint16_t *)&scratch[1])[lane-4];want=(0x76543210U>>(16U*(lane-4)))&0xFFFFU;
        }
        console_puts("ram_narrow");put_field("lane",lane,1);put_checked("value",value,want,4);
        put_checked("flags",M->MCRAMC_INTSTA,1,1);put_checked("syn",M->MCRAMC_ERRCSYN,0x4061,4);end_line();
        M->MCRAMC_INTSTA=3;
    }
}
static void check_irq_and_pac(void)
{
    inject(1,0,0);scratch[1]=0xA5A5A5A5U;inject_off();irq_count=irq_flags=0;
    NVIC_ClearPendingIRQ(MCRAMC_IRQn);M->MCRAMC_INTENSET=1;NVIC_EnableIRQ(MCRAMC_IRQn);
    uint32_t value=scratch[1];delay_ms(1);NVIC_DisableIRQ(MCRAMC_IRQn);
    console_puts("ram_irq");put_checked("value",value,0xA5A5A5A5U,8);put_checked("count",irq_count,1,1);put_checked("flags",irq_flags,1,1);end_line();
    PAC_REGS->PAC_WRCTRL=PAC_WRCTRL_PERID(MCRAMC_INSTANCE_ID)|PAC_WRCTRL_KEY_SET;
    M->MCRAMC_INTSTA=1; /* DS80001000H2.7.1: INTSTA unexpectedly PAC protected */
    console_puts("ram_pac_erratum");put_checked("flag",M->MCRAMC_INTSTA,1,1);
    put_checked("pac_error",(PAC_REGS->PAC_INTFLAGA & PAC_BIT)!=0,1,1);end_line();
    PAC_REGS->PAC_WRCTRL=PAC_WRCTRL_PERID(MCRAMC_INSTANCE_ID)|PAC_WRCTRL_KEY_CLR;
    uint32_t addr=M->MCRAMC_ERRCADR,par=M->MCRAMC_ERRCPAR,syn=M->MCRAMC_ERRCSYN;
    M->MCRAMC_INTSTA=3;
    console_puts("ram_capture_retained");put_checked("flags",M->MCRAMC_INTSTA,0,1);
    put_checked("addr",M->MCRAMC_ERRCADR,addr,8);put_checked("parity",M->MCRAMC_ERRCPAR,par,2);
    put_checked("syndrome",M->MCRAMC_ERRCSYN,syn,4);end_line();
}
int main(void)
{
    sys_initialize();systick_start();console_puts("PP ramecc: " BOARD_BANNER "\r\n");
    if ((DSU_REGS->DSU_DID & PP_DEVICE_PLAN_DID_MASK)!=PP_DEVICE_PLAN_DID) {
        console_puts("ramecc: exact device/revision mismatch FAIL\r\n");failures++;test_exit();return 0;
    }
    console_puts(PP_DEVICE_PLAN_LINE "\r\n" PP_RAM_PLAN_LINE "\r\n");
    uint32_t target=(uint32_t)(uintptr_t)&scratch[1];
    if (target<PP_RAM_BASE || target>PP_RAM_BASE+PP_RAM_BYTES-4 || (target&3) ||
        M->MCRAMC_CTRLA!=ENABLE || M->MCRAMC_FLTCTRL || M->MCRAMC_INTSTA || M->MCRAMC_INTENSET ||
        (PAC_REGS->PAC_STATUSA & PAC_BIT) || (PAC_REGS->PAC_INTFLAGA & PAC_BIT)) {
        console_puts("ramecc: scratch/controller preconditions failed FAIL\r\n");failures++;test_exit();return 0;
    }
    uint32_t ptr=M->MCRAMC_FLTPTR,adr=M->MCRAMC_FLTADR;
    NVIC_DisableIRQ(MCRAMC_IRQn);scratch[0]=0xC001C0DEU;scratch[1]=0;scratch[2]=0x13579BDFU;
    check_single();check_protected();check_double();check_narrow();check_irq_and_pac();
    inject_off();decoder(1);M->MCRAMC_INTENCLR=3;M->MCRAMC_INTSTA=3;
    M->MCRAMC_FLTCTRL=0;M->MCRAMC_FLTPTR=ptr;M->MCRAMC_FLTADR=adr;(void)M->MCRAMC_FLTCTRL;
    scratch[1]=0;M->MCRAMC_CTRLA=MCRAMC_CTRLA_SWRST_Msk;
    (void)M->MCRAMC_FLTCTRL;
    console_puts("ram_swrst");put_checked("control",M->MCRAMC_CTRLA,ENABLE,1);
    put_checked("addr",M->MCRAMC_ERRCADR,0,8);put_checked("parity",M->MCRAMC_ERRCPAR,0,2);
    put_checked("syndrome",M->MCRAMC_ERRCSYN,0,4);end_line();
    M->MCRAMC_FLTPTR=ptr;M->MCRAMC_FLTADR=adr;(void)M->MCRAMC_FLTCTRL;
    PAC_REGS->PAC_INTFLAGA=PAC_BIT;NVIC_ClearPendingIRQ(MCRAMC_IRQn);
    console_puts("ram_cleanup");put_checked("guard0",scratch[0],0xC001C0DEU,8);put_checked("guard2",scratch[2],0x13579BDFU,8);
    put_checked("decoder",M->MCRAMC_CTRLA,ENABLE,1);put_checked("injection",M->MCRAMC_FLTCTRL,0,4);
    put_checked("flags",M->MCRAMC_INTSTA,0,1);put_checked("interrupts",M->MCRAMC_INTENSET,0,1);
    put_checked("pac",PAC_REGS->PAC_STATUSA & PAC_BIT,0,8);put_checked("pacflag",PAC_REGS->PAC_INTFLAGA & PAC_BIT,0,8);end_line();
    scratch[0]=scratch[1]=scratch[2]=0;
    console_puts("ramecc: 234 SEC, 24 DED, six narrow reads, protection, IRQ, capture and cleanup checked\r\n");
    test_exit();return 0;
}

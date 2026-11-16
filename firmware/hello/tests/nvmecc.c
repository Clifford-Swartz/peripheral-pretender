/* JH01 data-flash ECC: DS60001632H 26.5.10, safe data-row-only tests. */
#include "check.h"
#define N NVMCTRL_REGS
#define ROW (DATAFLASH_ADDR + 0xC00U)
#define LO 0xA5A5A5A5U
#define HI 0x12345678U
#define FLAGS (NVMCTRL_INTFLAG_SERR_Msk | NVMCTRL_INTFLAG_DERR_Msk | NVMCTRL_INTFLAG_FLTCAP_Msk)
static volatile unsigned expected_fault, faults;
static volatile unsigned irq_count, irq_flags;
extern const char ecc_probe_insn[], ecc_probe_resume[];
extern const char ecc_write_insn[], ecc_write_resume[];
__attribute__((naked,noinline)) static uint32_t read_probe(uint32_t address __attribute__((unused)))
{
    __asm volatile(".global ecc_probe_insn\necc_probe_insn: ldr r0, [r0]\n"
                   ".global ecc_probe_resume\necc_probe_resume: bx lr\n");
}
__attribute__((naked,noinline)) static void write_probe(uint32_t address __attribute__((unused)),uint32_t value __attribute__((unused)))
{
    __asm volatile(".global ecc_write_insn\necc_write_insn: str r1, [r0]\n"
                   ".global ecc_write_resume\necc_write_resume: bx lr\n");
}
void hardfault_c(uint32_t *frame);
void hardfault_c(uint32_t *frame)
{
    if(!expected_fault || (frame[6] != (uint32_t)ecc_probe_insn && frame[6] != (uint32_t)ecc_write_insn)) {
        console_puts("unexpected HardFault");put_field("pc",frame[6],8);
        console_puts(" FAIL\r\nPP:EXIT 1\r\n");for(;;){}
    }
    faults++;frame[0]=0;frame[6]=frame[6]==(uint32_t)ecc_probe_insn?(uint32_t)ecc_probe_resume:(uint32_t)ecc_write_resume;
}
void NVMCTRL_Handler(void)
{
    irq_count++;irq_flags=N->NVMCTRL_INTFLAG;
    N->NVMCTRL_INTENCLR=0xFFFFFFFFU;
    N->NVMCTRL_INTFLAG=FLAGS;
}
__attribute__((naked)) void HardFault_Handler(void)
{
    __asm volatile("mrs r0, msp\nb hardfault_c\n");
}
static void ready(void)
{
    unsigned left=100;
    while(!(N->NVMCTRL_INTFLAG & NVMCTRL_INTFLAG_READY_Msk) && left--) delay_ms(1);
    if(!(N->NVMCTRL_INTFLAG & NVMCTRL_INTFLAG_READY_Msk)) {
        console_puts("NVM ready timeout FAIL\r\n");failures++;test_exit();
    }
}
static void cmd(unsigned code)
{
    /* Never issue main flash, user-row, security, persistent lock or arbitrary commands. */
    if(code!=0x1AU && code!=0x1CU && code!=0x44U) {
        console_puts("refused command FAIL\r\n");failures++;test_exit();
    }
    N->NVMCTRL_CTRLA=0xA500U|code;ready();
}
static void clear(void) { N->NVMCTRL_INTFLAG=FLAGS; }
static void inject(unsigned mode,unsigned first,unsigned second)
{
    N->NVMCTRL_FLTCTRL=NVMCTRL_FLTCTRL_FLTRST_Msk;
    clear();
    N->NVMCTRL_FFLTADR=ROW;
    N->NVMCTRL_FFLTPTR=NVMCTRL_FFLTPTR_FLT1PTR(first)|NVMCTRL_FFLTPTR_FLT2PTR(second);
    N->NVMCTRL_FLTCTRL=NVMCTRL_FLTCTRL_FLTMD(mode)|NVMCTRL_FLTCTRL_FLTEN_Msk;
}
static void erase(void)
{
    N->NVMCTRL_FLTCTRL=NVMCTRL_FLTCTRL_FLTRST_Msk;clear();
    N->NVMCTRL_ADDR=(ROW-DATAFLASH_ADDR)/2U;cmd(0x1A);cmd(0x44);
}
static void load(void)
{
    *(volatile uint32_t*)ROW=LO;
    *(volatile uint32_t*)(ROW+4)=HI;
}
static void line(void) { console_puts("\r\n"); }
static uint8_t syndrome(unsigned pointer)
{
    static const uint8_t s[64]={
        0x23,0x43,0x83,0x3D,0x45,0x85,0x89,0x49,0x46,0x86,0x07,0x7A,0x8A,0x0B,0x13,0x92,
        0x8C,0x0D,0x0E,0xF4,0x15,0x16,0x26,0x25,0x19,0x1A,0x1C,0xE9,0x2A,0x2C,0x4C,0x4A,
        0x32,0x34,0x38,0xD3,0x54,0x58,0x98,0x94,0x64,0x68,0x70,0xA7,0xA8,0xB0,0x31,0x29,
        0xC8,0xD0,0xE0,0x4F,0x51,0x61,0x62,0x52,0x91,0xA1,0xC1,0x9E,0xA2,0xC2,0xC4,0xA4};
    if(!pointer)return 1;
    if(!(pointer&(pointer-1))) {
        unsigned bit=1;while(pointer>1){pointer>>=1;bit++;}return 1U<<bit;
    }
    unsigned index=0;for(unsigned p=1;p<pointer;p++)if(p&(p-1))index++;
    return s[index];
}
int main(void)
{
    sys_initialize();systick_start();console_puts("PP nvmecc: " BOARD_BANNER "\r\n");
    put_checked("silicon-revision",(DSU_REGS->DSU_DID>>8)&15U,2,1);line();
    put_checked("reset-ecc",N->NVMCTRL_ECCCTRL,0,4);line();
    NVIC_DisableIRQ(NVMCTRL_IRQn);
    N->NVMCTRL_INTENSET=0xFFFFFFFFU;put_checked("interrupt-mask",N->NVMCTRL_INTENSET,NVMCTRL_INTENSET_Msk,8);
    N->NVMCTRL_INTENCLR=0xFFFFFFFFU;line();
    N->NVMCTRL_CTRLB = (N->NVMCTRL_CTRLB & ~NVMCTRL_CTRLB_CACHEDIS_Msk) |
        NVMCTRL_CTRLB_MANW_Msk | NVMCTRL_CTRLB_CACHEDIS(1U); /* both caches disabled */
    erase();inject(2,0,0);load();
    put_checked("parity-example",N->NVMCTRL_FFLTPAR,0x008C0000,8);cmd(0x1C);line();
    unsigned bad=0;
    for(unsigned p=0;p<72;p++) {
        inject(4,p,0);
        uint32_t lo=*(volatile uint32_t*)ROW,hi=*(volatile uint32_t*)(ROW+4);
        unsigned ecc_bit=p==0 || !(p&(p-1));
        uint32_t expected_par=ecc_bit ? (0x008C0000U|(0x8CU^syndrome(p))) : ((uint32_t)(0x8CU^syndrome(p))<<16|0x8CU);
        /* C0: injection modes update captures but do not raise FLTCAP. */
        if(lo!=LO || hi!=HI || (N->NVMCTRL_INTFLAG&FLAGS)!=NVMCTRL_INTFLAG_SERR_Msk ||
            N->NVMCTRL_FFLTCAP!=ROW || N->NVMCTRL_FFLTSYN!=(0x10000U|syndrome(p)) ||
            N->NVMCTRL_FFLTPAR!=expected_par) {
            if(bad<3){put_field("bad-pointer",p,2);put_field("flags",N->NVMCTRL_INTFLAG,8);put_field("syn",N->NVMCTRL_FFLTSYN,8);put_field("par",N->NVMCTRL_FFLTPAR,8);put_field("cap",N->NVMCTRL_FFLTCAP,8);line();}bad++;
        }
    }
    put_checked("single-bit-cases",bad,0,2);line();
    inject(4,3,0);N->NVMCTRL_ECCCTRL=NVMCTRL_ECCCTRL_SECCNT(2);
    for(unsigned i=0;i<3;i++) {
        clear();(void)*(volatile uint32_t*)ROW;
        put_checked("counter",(N->NVMCTRL_ECCCTRL&NVMCTRL_ECCCTRL_SECCNT_Msk)>>NVMCTRL_ECCCTRL_SECCNT_Pos,i?0:1,2);
        put_checked("serr",N->NVMCTRL_INTFLAG&NVMCTRL_INTFLAG_SERR_Msk,i==2?NVMCTRL_INTFLAG_SERR_Msk:0,4);
    }line();
    inject(4,3,0);N->NVMCTRL_ECCCTRL=0;irq_count=irq_flags=0;
    NVIC_ClearPendingIRQ(NVMCTRL_IRQn);NVIC_EnableIRQ(NVMCTRL_IRQn);
    N->NVMCTRL_INTENSET=NVMCTRL_INTENSET_SERR_Msk;
    put_checked("narrow8",*(volatile uint8_t*)(ROW+1),0xA5,2);
    delay_ms(1);NVIC_DisableIRQ(NVMCTRL_IRQn);
    put_checked("irq",irq_count,1,1);put_checked("irq-serr",irq_flags&NVMCTRL_INTFLAG_SERR_Msk,NVMCTRL_INTFLAG_SERR_Msk,4);
    put_checked("narrow16",*(volatile uint16_t*)(ROW+2),0xA5A5,4);line();
    inject(4,3,0);faults=0;expected_fault=1;
    write_probe((uint32_t)&N->NVMCTRL_FFLTPTR,0);
    write_probe((uint32_t)&N->NVMCTRL_FFLTADR,0);
    write_probe((uint32_t)&N->NVMCTRL_FLTCTRL,NVMCTRL_FLTCTRL_FLTMD(6)|NVMCTRL_FLTCTRL_FLTEN_Msk);
    /* C0 ignores protected pointer/address writes without a CPU fault;
     * FLTMD remains writable while FLTEN is set. Record the measured rule. */
    expected_fault=0;put_checked("protected-faults",faults,0,1);
    put_checked("protected-ptr",N->NVMCTRL_FFLTPTR,3,8);put_checked("protected-addr",N->NVMCTRL_FFLTADR,ROW,8);
    put_checked("enabled-mode-write",N->NVMCTRL_FLTCTRL,NVMCTRL_FLTCTRL_FLTMD(6)|NVMCTRL_FLTCTRL_FLTEN_Msk,4);line();
    inject(5,3,5);faults=0;expected_fault=1;(void)read_probe(ROW);expected_fault=0;
    put_checked("double-fault",faults,1,1);
    put_checked("double-flags",N->NVMCTRL_INTFLAG&FLAGS,NVMCTRL_INTFLAG_SERR_Msk|NVMCTRL_INTFLAG_DERR_Msk,8);
    put_checked("double-syn",N->NVMCTRL_FFLTSYN&0xFFU,0x60,2);
    put_checked("double-kind",(N->NVMCTRL_FFLTSYN>>16)&2U,2,1);line();
    erase();inject(6,3,0);load();put_checked("write-parity",N->NVMCTRL_FFLTPAR,0x008C0000,8);cmd(0x1C);
    put_checked("write-corrected",*(volatile uint32_t*)ROW,LO,8);
    put_checked("write-syn",N->NVMCTRL_FFLTSYN,0x10023,8);
    put_checked("write-par",N->NVMCTRL_FFLTPAR,0x00AF008C,8);line();
    inject(2,0,0);(void)*(volatile uint32_t*)ROW;
    put_checked("capture-only-flags",N->NVMCTRL_INTFLAG&FLAGS,NVMCTRL_INTFLAG_SERR_Msk|NVMCTRL_INTFLAG_FLTCAP_Msk,8);
    put_checked("capture-only-syn",N->NVMCTRL_FFLTSYN,0x10023,8);line();
    N->NVMCTRL_FLTCTRL=NVMCTRL_FLTCTRL_FLTRST_Msk;clear();
    N->NVMCTRL_ECCCTRL=NVMCTRL_ECCCTRL_ECCDFDIS_Msk;
    N->NVMCTRL_ECCCTRL=0;
    put_checked("disable-sticky",N->NVMCTRL_ECCCTRL&3U,2,1);
    put_checked("uncorrected",*(volatile uint32_t*)ROW,LO^1U,8);
    put_checked("disabled-flags",N->NVMCTRL_INTFLAG&FLAGS,0,4);line();
    erase();test_exit();
}

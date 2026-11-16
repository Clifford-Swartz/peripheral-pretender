/* Exact JH01 C0 firmware robustness under nominal/maximum timing scenarios.
 * Modifies only DF row 0 and the last main row, erasing before/after use.
 * Valid commands: ER/WP, DFER/DFWP and PBC. The two literal negative probes
 * are missing-key PBC and keyed reserved 0x03; no security/lock/user-row writes.
 * A short deadline reports busy, then drains the same command before any
 * subsequent command or flash access. It does not attempt to cancel NVM. */
#include "check.h"
#define N NVMCTRL_REGS
#define T (TC0_REGS->COUNT32)
#define MAIN_ROW (FLASH_ADDR + FLASH_SIZE - 256U)
#define DF_ROW DATAFLASH_ADDR
#define RAM __attribute__((section(".ramfunc"), noinline, long_call))
#define DEADLINE 4800000U
#define SHORT_LIMIT 48U
static unsigned main_array;

struct sample { uint32_t sys, tc, bracket, busy, ready, timer_ok, expired, early_ready, early, early_tc; };

RAM static unsigned tc_wait(void)
{
    uint32_t start=SysTick->VAL;
    while (T.TC_SYNCBUSY || (T.TC_CTRLBSET & TC_CTRLBSET_CMD_Msk))
        if (((start-SysTick->VAL)&0xFFFFFFU)>=DEADLINE) return 0;
    return 1;
}
RAM static uint32_t counter(unsigned *ok)
{
    T.TC_CTRLBSET=TC_CTRLBSET_CMD_READSYNC; *ok &= tc_wait(); return T.TC_COUNT;
}
RAM static unsigned ready_until(uint32_t start, uint32_t budget)
{
    for (;;) {
        if (N->NVMCTRL_INTFLAG & NVMCTRL_INTFLAG_READY_Msk) return 1;
        if (((start-SysTick->VAL)&0xFFFFFFU)>=budget) return 0;
    }
}
RAM static void timed(unsigned cmd, unsigned short_deadline, struct sample *s)
{
    uint32_t mask=__get_PRIMASK(); __disable_irq(); unsigned ok=1;
    uint32_t before=SysTick->VAL, first=counter(&ok), start=SysTick->VAL;
    N->NVMCTRL_CTRLA=0xA500U|cmd;
    s->busy=!(N->NVMCTRL_INTFLAG & NVMCTRL_INTFLAG_READY_Msk);
    s->expired=0; s->early_ready=0; s->early=0; s->early_tc=0;
    if (short_deadline) {
        s->expired=!ready_until(start,SHORT_LIMIT);
        s->early=(start-SysTick->VAL)&0xFFFFFFU;
        s->early_ready=!!(N->NVMCTRL_INTFLAG & NVMCTRL_INTFLAG_READY_Msk);
        s->early_tc=counter(&ok)-first;
    }
    s->ready=ready_until(start,DEADLINE);
    uint32_t end=SysTick->VAL, last=counter(&ok), after=SysTick->VAL;
    s->sys=(start-end)&0xFFFFFFU; s->tc=last-first;
    s->bracket=((before-start)&0xFFFFFFU)+((end-after)&0xFFFFFFU); s->timer_ok=ok;
    __set_PRIMASK(mask);
}
static void command(unsigned cmd, unsigned short_deadline, struct sample *s)
{
    uint32_t address=N->NVMCTRL_ADDR*2U;
    unsigned allowed=cmd==0x44U || (main_array ?
        ((cmd==2U || cmd==4U) && address>=MAIN_ROW && address<MAIN_ROW+64U) :
        ((cmd==0x1AU || cmd==0x1CU) && address<64U));
    if (!allowed) {console_puts("refused NVM command FAIL\r\n");failures++;test_exit();}
    timed(cmd,short_deadline,s);
    if (!s->ready || !s->timer_ok) {console_puts("NVM/timer drain deadline FAIL\r\n");failures++;test_exit();}
}
static void field(const char *name,uint32_t value)
{
    console_puts(" ");console_puts(name);console_puts("=");console_put_dec(value);
}
static const char *const modes[]={"payload","ones","clear"};
static void observation(const char *op,unsigned mode,unsigned rep,unsigned short_deadline,const struct sample *s)
{
    console_puts("robust-observe op=");console_puts(op);console_puts(" array=");console_puts(main_array?"main":"df");
    console_puts(" mode=");console_puts(modes[mode]);field("rep",rep);field("sys",s->sys);field("tc",s->tc);field("bracket",s->bracket);
    field("busy",s->busy);field("ready",s->ready);field("deadline-enabled",short_deadline);field("expired",s->expired);
    field("early-ready",s->early_ready);field("early-cyc",s->early);field("early-tc",s->early_tc);console_puts("\r\n");
}
static unsigned check_deadline(const struct sample *s)
{
    return !s->busy || !s->expired || s->early_ready || !s->early || s->early>=s->sys || s->early_tc>=s->tc;
}
static unsigned error_probe(unsigned reserved)
{
    N->NVMCTRL_STATUS=0x1EU;N->NVMCTRL_INTFLAG=NVMCTRL_INTFLAG_ERROR_Msk;
    if (reserved) N->NVMCTRL_CTRLA=0xA503U; /* reserved, never a program/erase */
    else N->NVMCTRL_CTRLA=0x0044U;        /* safe PBC with missing key */
    uint32_t status=N->NVMCTRL_STATUS & 0x1EU;
    uint32_t flags=N->NVMCTRL_INTFLAG & (NVMCTRL_INTFLAG_READY_Msk|NVMCTRL_INTFLAG_ERROR_Msk);
    unsigned bad=status!=NVMCTRL_STATUS_PROGE_Msk;
    bad+=flags!=
        (NVMCTRL_INTFLAG_READY_Msk|NVMCTRL_INTFLAG_ERROR_Msk);
    N->NVMCTRL_STATUS=0x1EU;N->NVMCTRL_INTFLAG=NVMCTRL_INTFLAG_ERROR_Msk;
    struct sample clear;command(0x44,0,&clear);
    uint32_t recovered=N->NVMCTRL_STATUS & 0x1EU, error=N->NVMCTRL_INTFLAG & NVMCTRL_INTFLAG_ERROR_Msk;
    bad+=recovered!=0 || error!=0;
    console_puts("robust-error array=");console_puts(main_array?"main":"df");console_puts(" kind=");console_puts(reserved?"reserved":"badkey");
    field("status",status);field("flags",flags);field("recovered-status",recovered);field("recovered-error",error);console_puts("\r\n");
    return bad;
}
int main(void)
{
    sys_initialize();console_puts("PP nvmrobust: " BOARD_BANNER "\r\n");
    uint32_t did=DSU_REGS->DSU_DID;put_checked("did",did,0x11060202U,8);console_puts("\r\n");
    if (did!=0x11060202U) test_exit();
    SysTick->CTRL=0;SysTick->LOAD=0xFFFFFFU;SysTick->VAL=0;
    SysTick->CTRL=SysTick_CTRL_CLKSOURCE_Msk|SysTick_CTRL_ENABLE_Msk;
    MCLK_REGS->MCLK_APBCMASK |= MCLK_APBCMASK_TC0_Msk|MCLK_APBCMASK_TC1_Msk;
    GCLK_REGS->GCLK_PCHCTRL[TC0_GCLK_ID]=GCLK_PCHCTRL_GEN_GCLK0|GCLK_PCHCTRL_CHEN_Msk;
    T.TC_CTRLA=TC_CTRLA_SWRST_Msk;if (!tc_wait()) {failures++;test_exit();}
    T.TC_CTRLA=TC_CTRLA_MODE_COUNT32|TC_CTRLA_PRESCALER_DIV1;T.TC_DBGCTRL=TC_DBGCTRL_DBGRUN_Msk;
    T.TC_CTRLA |= TC_CTRLA_ENABLE_Msk;if (!tc_wait()) {failures++;test_exit();}
    unsigned ok=1;uint32_t first=counter(&ok), start=SysTick->VAL;
    while (((start-SysTick->VAL)&0xFFFFFFU)<48000U) {}
    uint32_t elapsed=(start-SysTick->VAL)&0xFFFFFFU, delta=counter(&ok)-first;
    field("control-sys",elapsed);field("control-tc",delta);
    put_checked("timer-rate-ok",ok && delta>=47000U && delta<=49000U,1,1);
    put_checked("idle-ready-zero-budget",ready_until(SysTick->VAL,0),1,1);console_puts("\r\n");
    if (failures) test_exit();
    N->NVMCTRL_CTRLB=(N->NVMCTRL_CTRLB & ~NVMCTRL_CTRLB_CACHEDIS_Msk)|NVMCTRL_CTRLB_CACHEDIS(1)|NVMCTRL_CTRLB_MANW_Msk;
    unsigned bad=0, observations=0, errors=0;
    for (main_array=0;main_array<2;main_array++) for (unsigned mode=0;mode<3;mode++) for (unsigned rep=0;rep<4;rep++) {
        uint32_t row=main_array?MAIN_ROW:DF_ROW;
        N->NVMCTRL_ADDR=main_array?MAIN_ROW/2U:0;
        struct sample er,wp,clear;command(main_array?2:0x1A,1,&er);
        for (unsigned w=0;w<64;w++) bad+=*(volatile uint32_t*)(row+4U*w)!=0xFFFFFFFFU;
        command(0x44,0,&clear);
        for (unsigned w=0;w<16;w++) if (!mode) *(volatile uint32_t*)(row+4U*w)=0xA5000000U^(w*0x10203U)^rep;
        if (mode==1) *(volatile uint32_t*)row=0xFFFFFFFFU;
        command(main_array?4:0x1C,!mode,&wp);
        for (unsigned w=0;w<64;w++) bad+=*(volatile uint32_t*)(row+4U*w)!=
            ((!mode && w<16)?(0xA5000000U^(w*0x10203U)^rep):0xFFFFFFFFU);
        bad+=(N->NVMCTRL_STATUS & 0x1EU)!=0;bad+=check_deadline(&er);if (!mode) bad+=check_deadline(&wp);
        observation("erase",mode,rep,1,&er);observation("write",mode,rep,!mode,&wp);observations+=2;
    }
    for (main_array=0;main_array<2;main_array++) {
        uint32_t row=main_array?MAIN_ROW:DF_ROW;N->NVMCTRL_ADDR=main_array?MAIN_ROW/2U:0;
        struct sample clean;command(main_array?2:0x1A,0,&clean);
        for (unsigned kind=0;kind<2;kind++) {bad+=error_probe(kind);errors++;}
        for (unsigned w=0;w<64;w++) bad+=*(volatile uint32_t*)(row+4U*w)!=0xFFFFFFFFU;
    }
    T.TC_CTRLA &= ~TC_CTRLA_ENABLE_Msk;if (!tc_wait()) bad++;T.TC_DBGCTRL=0;
    put_checked("data-status-control-errors",bad,0,4);put_checked("error-recovery-checks",errors,4,4);
    put_checked("observations",observations,48,4);console_puts("\r\n");
    console_puts("nvmrobust: observations complete; nominal agreement not checked\r\n");test_exit();
}

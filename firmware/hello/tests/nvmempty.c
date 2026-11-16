/* Preregistered exact-C0 main-empty holdout: four last-row pages, cache
 * enabled/disabled, all-ones/cleared buffer, four samples per combination.
 * RAM READY IRQ timing is independent of nvmrobust's polling measurement.
 * Window 22..30 us includes measurement overhead; empirical, not electrical.
 * Only last-main-row ER/WP and PBC are allowed. No lock/user-row operations. */
#include "check.h"
#define N NVMCTRL_REGS
#define T (TC0_REGS->COUNT32)
#define ROW (FLASH_ADDR+FLASH_SIZE-256U)
#define RAM __attribute__((section(".ramfunc"),noinline,long_call))
#define LIMIT 4800000U
#define IRQBIT (1U<<NVMCTRL_IRQn)
static uint32_t vectors[48] __attribute__((aligned(512)));
static volatile uint32_t hits, end_sys, end_tc, after_sys, irq_ok, active, irq_ready, progress;
struct sample { uint32_t sys,tc,bracket,busy,ready,ok,loops,irq,ipsr; };
RAM static unsigned sync_tc(void)
{
    uint32_t start=SysTick->VAL;
    while (T.TC_SYNCBUSY || (T.TC_CTRLBSET & TC_CTRLBSET_CMD_Msk))
        if (((start-SysTick->VAL)&0xFFFFFFU)>=LIMIT) return 0;
    return 1;
}
RAM static uint32_t count(unsigned *ok)
{
    T.TC_CTRLBSET=TC_CTRLBSET_CMD_READSYNC;*ok &= sync_tc();return T.TC_COUNT;
}
RAM void NVMCTRL_Handler(void)
{
    end_sys=SysTick->VAL;
    N->NVMCTRL_INTENCLR=NVMCTRL_INTENCLR_READY_Msk;NVIC->ICPR[0]=IRQBIT;
    unsigned ok=1;end_tc=count(&ok);after_sys=SysTick->VAL;irq_ok=ok;
    active=__get_IPSR();irq_ready=!!(N->NVMCTRL_INTFLAG & NVMCTRL_INTFLAG_READY_Msk);hits++;
}
RAM static void timed(unsigned cmd,struct sample *s)
{
    uint32_t mask=__get_PRIMASK();__disable_irq();
    N->NVMCTRL_INTENCLR=NVMCTRL_INTENCLR_READY_Msk;NVIC->ICPR[0]=IRQBIT;
    hits=0;irq_ok=0;active=0;irq_ready=0;progress=0;unsigned ok=1;
    uint32_t before=SysTick->VAL,first=count(&ok),start=SysTick->VAL;
    N->NVMCTRL_CTRLA=0xA500U|cmd;s->busy=!(N->NVMCTRL_INTFLAG & NVMCTRL_INTFLAG_READY_Msk);
    uint32_t end,last,after;
    if (cmd!=0x44U) {
        N->NVMCTRL_INTENSET=NVMCTRL_INTENSET_READY_Msk;__enable_irq();
        while (!hits && ((start-SysTick->VAL)&0xFFFFFFU)<LIMIT) progress++;
        __disable_irq();end=end_sys;last=end_tc;after=after_sys;ok &= irq_ok && hits==1 && irq_ready;
    } else {
        while (!(N->NVMCTRL_INTFLAG & NVMCTRL_INTFLAG_READY_Msk) && ((start-SysTick->VAL)&0xFFFFFFU)<LIMIT) {}
        end=SysTick->VAL;last=count(&ok);after=SysTick->VAL;
    }
    N->NVMCTRL_INTENCLR=NVMCTRL_INTENCLR_READY_Msk;NVIC->ICPR[0]=IRQBIT;
    s->sys=(start-end)&0xFFFFFFU;s->tc=last-first;s->bracket=((before-start)&0xFFFFFFU)+((end-after)&0xFFFFFFU);
    s->busy=!!s->busy;s->ready=!!(N->NVMCTRL_INTFLAG & NVMCTRL_INTFLAG_READY_Msk);s->ok=ok;s->loops=progress;s->irq=hits;s->ipsr=active;
    __set_PRIMASK(mask);
}
static void command(unsigned cmd,struct sample *s)
{
    uint32_t address=N->NVMCTRL_ADDR*2U;
    if ((cmd!=2U && cmd!=4U && cmd!=0x44U) || address<ROW || address>=ROW+256U) {
        console_puts("refused NVM command FAIL\r\n");failures++;test_exit();
    }
    timed(cmd,s);
    if (!s->ready || !s->ok) {console_puts("NVM/timer/IRQ deadline FAIL\r\n");failures++;test_exit();}
}
static void field(const char *name,uint32_t value)
{
    console_puts(" ");console_puts(name);console_puts("=");console_put_dec(value);
}
int main(void)
{
    sys_initialize();console_puts("PP nvmempty: " BOARD_BANNER "\r\n");
    uint32_t did=DSU_REGS->DSU_DID;put_checked("did",did,0x11060202U,8);console_puts("\r\n");
    if (did!=0x11060202U) test_exit();
    uint32_t mask=__get_PRIMASK(),vtor=SCB->VTOR,enable=NVIC->ISER[0],priority=NVIC_GetPriority(NVMCTRL_IRQn);
    if (mask || __get_CONTROL() || NVIC->ISPR[0] || N->NVMCTRL_INTENSET || vtor>FLASH_ADDR+FLASH_SIZE-sizeof(vectors)) {
        console_puts("inactive core/IRQ preconditions FAIL\r\n");failures++;test_exit();
    }
    __disable_irq();NVIC->ICER[0]=0xFFFFFFFFU;
    SysTick->CTRL=0;SysTick->LOAD=0xFFFFFFU;SysTick->VAL=0;
    SysTick->CTRL=SysTick_CTRL_CLKSOURCE_Msk|SysTick_CTRL_ENABLE_Msk;
    MCLK_REGS->MCLK_APBCMASK |= MCLK_APBCMASK_TC0_Msk|MCLK_APBCMASK_TC1_Msk;
    GCLK_REGS->GCLK_PCHCTRL[TC0_GCLK_ID]=GCLK_PCHCTRL_GEN_GCLK0|GCLK_PCHCTRL_CHEN_Msk;
    T.TC_CTRLA=TC_CTRLA_SWRST_Msk;if (!sync_tc()) {failures++;test_exit();}
    T.TC_CTRLA=TC_CTRLA_MODE_COUNT32|TC_CTRLA_PRESCALER_DIV1;T.TC_DBGCTRL=TC_DBGCTRL_DBGRUN_Msk;
    T.TC_CTRLA |= TC_CTRLA_ENABLE_Msk;if (!sync_tc()) {failures++;test_exit();}
    for (unsigned n=0;n<48;n++) vectors[n]=((const uint32_t*)vtor)[n];
    vectors[16+NVMCTRL_IRQn]=(uint32_t)NVMCTRL_Handler;SCB->VTOR=(uint32_t)vectors;__DSB();__ISB();
    put_checked("ram-handler",((uint32_t)NVMCTRL_Handler & ~1U)>=0x20000000U && ((uint32_t)NVMCTRL_Handler & ~1U)<0x20010000U,1,1);
    unsigned ok=1;uint32_t first=count(&ok),start=SysTick->VAL;
    while (((start-SysTick->VAL)&0xFFFFFFU)<48000U) {}
    uint32_t delta=count(&ok)-first;put_checked("timer-rate-ok",ok && delta>=47000U && delta<=49000U,1,1);console_puts("\r\n");
    NVIC_ClearPendingIRQ(NVMCTRL_IRQn);NVIC_SetPriority(NVMCTRL_IRQn,0);NVIC_EnableIRQ(NVMCTRL_IRQn);
    hits=0;N->NVMCTRL_INTENSET=NVMCTRL_INTENSET_READY_Msk;start=SysTick->VAL;__enable_irq();
    while (!hits && ((start-SysTick->VAL)&0xFFFFFFU)<LIMIT) {}
    __disable_irq();N->NVMCTRL_INTENCLR=NVMCTRL_INTENCLR_READY_Msk;NVIC_ClearPendingIRQ(NVMCTRL_IRQn);
    put_checked("ready-irq-control",hits==1 && active==22 && irq_ready && irq_ok,1,1);console_puts("\r\n");
    if (failures) { test_exit(); } __enable_irq();
    unsigned bad=0,observations=0;
    for (unsigned cache=1;cache<=3;cache+=2) for (unsigned page=0;page<4;page++)
        for (unsigned form=0;form<2;form++) for (unsigned rep=0;rep<4;rep++) {
            N->NVMCTRL_CTRLB=(N->NVMCTRL_CTRLB & ~NVMCTRL_CTRLB_CACHEDIS_Msk)|NVMCTRL_CTRLB_CACHEDIS(cache)|NVMCTRL_CTRLB_MANW_Msk;
            N->NVMCTRL_ADDR=ROW/2U;struct sample erase,clear,write;command(2,&erase);
            N->NVMCTRL_ADDR=(ROW+64U*page)/2U;command(0x44,&clear);
            if (form) *(volatile uint32_t*)(ROW+64U*page)=0xFFFFFFFFU;
            unsigned loaded=!!(N->NVMCTRL_STATUS & NVMCTRL_STATUS_LOAD_Msk);bad+=loaded!=form;
            command(4,&write);
            for (unsigned w=0;w<64;w++) bad+=*(volatile uint32_t*)(ROW+4U*w)!=0xFFFFFFFFU;
            bad+=(N->NVMCTRL_STATUS & 0x1EU)!=0;bad+=!write.busy || !write.loops || write.irq!=1 || write.ipsr!=22;
            console_puts("empty-observe");field("page",page);field("cache",cache);field("form",form);field("rep",rep);field("load",loaded);
            put_dec_range("sys",write.sys,1056,1440);field("tc",write.tc);field("bracket",write.bracket);
            field("busy",write.busy);field("progress",write.loops);field("irq-hits",write.irq);field("active",write.ipsr);console_puts("\r\n");observations++;
        }
    struct sample clean;N->NVMCTRL_ADDR=ROW/2U;command(2,&clean);
    for (unsigned w=0;w<64;w++) bad+=*(volatile uint32_t*)(ROW+4U*w)!=0xFFFFFFFFU;
    __disable_irq();N->NVMCTRL_INTENCLR=NVMCTRL_INTENCLR_READY_Msk;NVIC->ICER[0]=0xFFFFFFFFU;NVIC_ClearPendingIRQ(NVMCTRL_IRQn);
    SCB->VTOR=vtor;__DSB();__ISB();NVIC_SetPriority(NVMCTRL_IRQn,priority);NVIC->ISER[0]=enable;
    T.TC_CTRLA &= ~TC_CTRLA_ENABLE_Msk;if (!sync_tc()) bad++;T.TC_DBGCTRL=0;
    bad+=SCB->VTOR!=vtor || NVIC->ISER[0]!=enable || NVIC->ISPR[0]!=0 || N->NVMCTRL_INTENSET!=0;__set_PRIMASK(mask);
    put_checked("data-control-restore-errors",bad,0,4);put_checked("observations",observations,64,4);console_puts("\r\n");
    console_puts("nvmempty: 64 page/cache/empty-form holdout samples checked\r\n");test_exit();
}

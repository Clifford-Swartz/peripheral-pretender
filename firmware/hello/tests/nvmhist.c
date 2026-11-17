/* Exact C0 last-main-row erase-history control. Adapted from the frozen
 * nvmref separate-clock probe. Six verified raw row states, two explicit
 * quiet intervals, RAM IRQ/poll, four rotated repeats. All samples stay in
 * SRAM until collection finishes; no UART in the command sequence.
 * Only ER/WP/PBC, never lock/security/configuration-row commands. Timing
 * observations retain the original windows and do not qualify PVT limits. */
#include "check.h"
#include "pp_device_plan.h"
#ifdef PP_NVM_HISTORY_CHALLENGE
#include "uart_challenge.h"
#endif
_Static_assert(FLASH_SIZE == 0x80000U, "Exact 512KiB geometry required");
_Static_assert(PP_DEVICE_PLAN_DID == 0x11060202U && PP_DEVICE_PLAN_DID_MASK == 0xFFFFFFFFU && PP_DEVICE_PLAN_REVISION == 2U, "Exact C0 identity required");
#define N NVMCTRL_REGS
#define T (TC0_REGS->COUNT32)
#define R (TC2_REGS->COUNT32)
#ifdef PP_NVM_HISTORY_INTERLEAVE
_Static_assert(PP_NVM_HISTORY_INTERLEAVE == 1 && FLASH_ADDR == 0 && PP_NVM_HISTORY_ROW0 == 0x7FE00U && PP_NVM_HISTORY_ROW1 == 0x7FF00U, "Only the two reviewed reserved rows are permitted");
const volatile uint32_t pp_nvm_history_rows[2] = {PP_NVM_HISTORY_ROW0, PP_NVM_HISTORY_ROW1};
static uint32_t selected_row = PP_NVM_HISTORY_ROW0;
#define ROW selected_row
#elif defined(PP_NVM_HISTORY_ROW)
_Static_assert(FLASH_ADDR == 0 && (PP_NVM_HISTORY_ROW == 0x7FE00U || PP_NVM_HISTORY_ROW == 0x7FF00U), "Only the two reviewed reserved rows are permitted");
#define ROW PP_NVM_HISTORY_ROW
/* Volatile makes this selector an independently readable ELF object and a
 * runtime precondition. It is read before issuing any NVM commands. */
const volatile uint32_t pp_nvm_history_row = ROW;
#else
#define ROW (FLASH_ADDR + FLASH_SIZE - 256U)
#endif
#define RAM __attribute__((section(".ramfunc"), noinline, long_call))
#define DEADLINE 4800000U
#define IRQBIT (1U << NVMCTRL_IRQn)
volatile uint32_t nvmhist_timeout, nvmhist_fault;
RAM void HardFault_Handler(void) { nvmhist_fault = 1; for (;;) __asm volatile ("nop"); }
static uint32_t vectors[48] __attribute__((aligned(512)));
static volatile uint32_t irq_hits, irq_sys, irq_tc, irq_after, irq_ok, irq_active, irq_ready, progress, irq_ref, irq_ref_after;

struct sample { uint32_t sys, tc, bracket, busy, ready, timer_ok, loops, reads, hits, active, ref, ref_pre, ref_post, start, finish; };

RAM static unsigned tc_wait(void)
{
    uint32_t start = SysTick->VAL;
    while (T.TC_SYNCBUSY || (T.TC_CTRLBSET & TC_CTRLBSET_CMD_Msk))
        if (((start - SysTick->VAL) & 0xFFFFFFU) >= DEADLINE) return 0;
    return 1;
}

RAM static uint32_t counter(unsigned *ok)
{
    T.TC_CTRLBSET = TC_CTRLBSET_CMD_READSYNC;
    *ok &= tc_wait();
    return T.TC_COUNT;
}

RAM static unsigned ref_wait(void)
{
    uint32_t start = SysTick->VAL;
    while (R.TC_SYNCBUSY || (R.TC_CTRLBSET & TC_CTRLBSET_CMD_Msk))
        if (((start-SysTick->VAL)&0xFFFFFFU)>=DEADLINE) return 0;
    return 1;
}
RAM static uint32_t ref_counter(unsigned *ok)
{
    R.TC_CTRLBSET = TC_CTRLBSET_CMD_READSYNC;
    *ok &= ref_wait(); return R.TC_COUNT;
}
RAM void NVMCTRL_Handler(void)
{
    irq_sys = SysTick->VAL; /* timestamp before touching any NVM register */
    N->NVMCTRL_INTENCLR = NVMCTRL_INTENCLR_READY_Msk;
    NVIC->ICPR[0] = IRQBIT;
    unsigned ok = 1;
    irq_tc = counter(&ok);
    irq_after = SysTick->VAL;
    irq_ref = ref_counter(&ok); irq_ref_after = SysTick->VAL;
    irq_ok = ok;
    irq_active = __get_IPSR();
    irq_ready = !!(N->NVMCTRL_INTFLAG & NVMCTRL_INTFLAG_READY_Msk);
    irq_hits++;
}

RAM static void timed(unsigned cmd, unsigned use_irq, struct sample *s)
{
    uint32_t saved = __get_PRIMASK();
    __disable_irq();
    N->NVMCTRL_INTENCLR = NVMCTRL_INTENCLR_READY_Msk;
    NVIC->ICPR[0] = IRQBIT;
    irq_hits = 0; irq_ok = 0; irq_active = 0; irq_ready = 0; progress = 0;
    unsigned ok = 1;
    uint32_t ref_before = SysTick->VAL, ref_first = ref_counter(&ok);
    uint32_t before = SysTick->VAL, first = counter(&ok);
    uint32_t start = SysTick->VAL, end, last, after;
    N->NVMCTRL_CTRLA = 0xA500U | cmd;
    s->busy = !(N->NVMCTRL_INTFLAG & NVMCTRL_INTFLAG_READY_Msk);
    s->reads = 0;
    if (use_irq) N->NVMCTRL_INTENSET = NVMCTRL_INTENSET_READY_Msk;
    __enable_irq();
    if (use_irq) {
        /* No NVM reads in this wait: only SRAM progress/done and SysTick. */
        while (!irq_hits && ((start - SysTick->VAL) & 0xFFFFFFU) < DEADLINE) progress++;
        __disable_irq();
        end = irq_sys; last = irq_tc; after = irq_after;
        ok &= irq_ok && irq_hits == 1 && irq_ready;
    } else {
        for (;;) {
            s->reads++;
            if (N->NVMCTRL_INTFLAG & NVMCTRL_INTFLAG_READY_Msk) break;
            if (((start - SysTick->VAL) & 0xFFFFFFU) >= DEADLINE) { ok = 0; break; }
            progress++;
        }
        end = SysTick->VAL; last = counter(&ok); after = SysTick->VAL;
        __disable_irq();
    }
    /* Never return to flash while a timed-out command remains busy. */
    if (!(N->NVMCTRL_INTFLAG & NVMCTRL_INTFLAG_READY_Msk)) {
        __disable_irq(); nvmhist_timeout = cmd; for (;;) __asm volatile ("nop");
    }
    N->NVMCTRL_INTENCLR = NVMCTRL_INTENCLR_READY_Msk;
    NVIC->ICPR[0] = IRQBIT;
    s->sys = (start - end) & 0xFFFFFFU; s->tc = last - first;
    s->bracket = ((before - start) & 0xFFFFFFU) + ((end - after) & 0xFFFFFFU);
    uint32_t ref_last, ref_after;
    if (use_irq) { ref_last = irq_ref; ref_after = irq_ref_after; }
    else { ref_last = ref_counter(&ok); ref_after = SysTick->VAL; }
    s->ref = ref_last-ref_first;
    s->ref_pre = (ref_before-start)&0xFFFFFFU;
    s->ref_post = (end-ref_after)&0xFFFFFFU;
    s->ready = !!(N->NVMCTRL_INTFLAG & NVMCTRL_INTFLAG_READY_Msk);
    s->timer_ok = ok; s->loops = progress; s->hits = irq_hits; s->active = irq_active;
    s->start = start; s->finish = SysTick->VAL;
    __set_PRIMASK(saved);
}

static void command(unsigned cmd, unsigned use_irq, struct sample *s)
{
    uint32_t address = N->NVMCTRL_ADDR * 2U;
    /* A page-buffer store updates ADDR within its page. WP need not see
     * the page's first word; ER is explicitly restricted to the row base. */
    if ((cmd != 2U && cmd != 4U && cmd != 0x44U) ||
#ifdef PP_NVM_HISTORY_INTERLEAVE
        (ROW != PP_NVM_HISTORY_ROW0 && ROW != PP_NVM_HISTORY_ROW1) ||
#endif
        address < ROW || address >= ROW + 256U ||
        (address & 3U) || (cmd == 2U && address != ROW) ||
        !(N->NVMCTRL_INTFLAG & NVMCTRL_INTFLAG_READY_Msk)) {
        console_puts("refused NVM command cmd=0x"); console_put_hex(cmd,2);
        console_puts(" address=0x"); console_put_hex(address,8);
        console_puts(" FAIL\r\n"); failures++; test_exit();
    }
    timed(cmd, use_irq, s);
    if (!s->ready || !s->timer_ok) {
        console_puts("NVM/timer/IRQ deadline FAIL\r\n"); failures++; test_exit();
    }
}

static void field(const char *name, uint32_t value)
{
    console_puts(" "); console_puts(name); console_puts("="); console_put_dec(value);
}

#define OBSERVATIONS 96U
struct history { struct sample erase, prep; unsigned rep, state, gap, method;
#ifdef PP_NVM_HISTORY_INTERLEAVE
    uint32_t row;
#endif
    uint32_t last_cmd, last_sys, since_last, gap_measured, words, zero_bits; };
static struct history history[OBSERVATIONS];
static const char *const states[6] = {"blank", "ffpage", "sparse", "zeroword", "zeropage", "zerorow"};
struct calibration { uint32_t ticks, inner, outer, ok; };
static struct calibration calibrations[2];

static unsigned calibrate(unsigned id)
{
    unsigned ok=1; uint32_t before=SysTick->VAL, first=ref_counter(&ok), start=SysTick->VAL;
    while (((start-SysTick->VAL)&0xFFFFFFU)<2400000U) {}
    uint32_t end=SysTick->VAL, last=ref_counter(&ok), after=SysTick->VAL;
    calibrations[id]=(struct calibration){last-first,(start-end)&0xFFFFFFU,(before-after)&0xFFFFFFU,ok};
    return ok && last-first>=1200U && last-first<=2200U;
}
static void print_calibration(unsigned id)
{
    const struct calibration *c=&calibrations[id];
    console_puts("ref-cal");field("id",id);field("ticks",c->ticks);
    field("inner",c->inner);field("outer",c->outer);field("ok",c->ok);console_puts("\r\n");
}
static uint32_t expected_word(unsigned state, unsigned word)
{
    static const uint32_t sparse[3]={0x69A50000U,0x12345678U,0xDEAD0000U};
    if(state==2 && word<3)return sparse[word];
    if((state==3 && word==0) || (state==4 && word<16) || state==5)return 0;
    return 0xFFFFFFFFU;
}
static void observation(unsigned id)
{
    const struct history *h=&history[id];const struct sample *s=&h->erase;
    console_puts("history-observe state=");console_puts(states[h->state]);
    console_puts(" method=");console_puts(h->method?"irq":"poll");
    field("id",id);field("rep",h->rep);field("gap",h->gap);field("gap-measured",h->gap_measured);
#ifdef PP_NVM_HISTORY_INTERLEAVE
    field("row",h->row);
#endif
    field("words",h->words);field("zero-bits",h->zero_bits);field("prep-sys",h->prep.sys);
    field("prep-tc",h->prep.tc);field("prep-bracket",h->prep.bracket);
    field("prep-ref",h->prep.ref);field("prep-ref-pre",h->prep.ref_pre);field("prep-ref-post",h->prep.ref_post);
    field("last-cmd",h->last_cmd);field("last-sys",h->last_sys);field("since-last",h->since_last);
    field("sys",s->sys);field("tc",s->tc);field("bracket",s->bracket);
    field("ref",s->ref);field("ref-pre",s->ref_pre);field("ref-post",s->ref_post);
    field("busy",s->busy);field("progress",s->loops);field("poll-reads",s->reads);
    field("irq-hits",s->hits);field("active",s->active);
    field("outside-nominal",s->sys<23520U || s->sys>24480U);console_puts("\r\n");
}

static unsigned gsync(void)
{
    uint32_t start=SysTick->VAL;
    while(GCLK_REGS->GCLK_SYNCBUSY)
        if(((start-SysTick->VAL)&0xFFFFFFU)>=DEADLINE)return 0;
    return 1;
}
int main(void)
{
    sys_initialize(); console_puts("PP nvmhist: " BOARD_BANNER "\r\n");
    uint32_t did = DSU_REGS->DSU_DID;
    put_checked("did", did, 0x11060202U, 8); console_puts("\r\n");
    if (did != 0x11060202U) test_exit();
    console_puts(PP_DEVICE_PLAN_LINE "\r\n");
#ifdef PP_NVM_HISTORY_CHALLENGE
    pp_uart_challenge("nvmrelease-echo nonce=");
#endif
    uint32_t saved_ctrlb = N->NVMCTRL_CTRLB;
    put_checked("main-row-unlocked", !!(N->NVMCTRL_LOCK & (1U<<15)), 1, 1);
    put_checked("cpu-div1", MCLK_REGS->MCLK_CPUDIV, MCLK_CPUDIV_CPUDIV_DIV1, 2);
    put_checked("osc-div1", OSCCTRL_REGS->OSCCTRL_OSC48MDIV, 0, 2);
    put_checked("gclk0", GCLK_REGS->GCLK_GENCTRL[0], GCLK_GENCTRL_DIV(1U) | GCLK_GENCTRL_SRC_OSC48M | GCLK_GENCTRL_GENEN_Msk, 8);
    put_checked("initial-ctrlb", saved_ctrlb, NVMCTRL_CTRLB_RWS(2U) | NVMCTRL_CTRLB_MANW_Msk, 8);
    put_checked("fault-injection-disabled", N->NVMCTRL_FLTCTRL, 0, 8);
    put_checked("ecc-disabled", !!(N->NVMCTRL_ECCCTRL & NVMCTRL_ECCCTRL_ECCDIS_Msk), 0, 1);
#ifdef PP_NVM_HISTORY_INTERLEAVE
    unsigned initial_erased = 1;
    for (unsigned ri = 0; ri < 2; ri++) {
        uint32_t row = ri ? PP_NVM_HISTORY_ROW1 : PP_NVM_HISTORY_ROW0;
        for (unsigned w = 0; w < 64; w++) initial_erased &= *(volatile uint32_t *)(row + 4U*w) == 0xFFFFFFFFU;
    }
    put_checked("rows-initial-erased", initial_erased, 1, 1);
    put_checked("row-plan", pp_nvm_history_rows[0] == PP_NVM_HISTORY_ROW0 && pp_nvm_history_rows[1] == PP_NVM_HISTORY_ROW1, 1, 1);
#elif defined(PP_NVM_HISTORY_ROW)
    unsigned initial_erased = 1;
    for (unsigned w = 0; w < 64; w++) initial_erased &= *(volatile uint32_t *)(ROW + 4U*w) == 0xFFFFFFFFU;
    put_checked("row-initial-erased", initial_erased, 1, 1);
    put_checked("row-plan", pp_nvm_history_row == ROW, 1, 1);
#endif
    console_puts("\r\n");
    if (failures) test_exit();
    uint32_t saved_mask = __get_PRIMASK(), saved_vtor = SCB->VTOR, saved_enable = NVIC->ISER[0];
    uint32_t saved_priority = NVIC_GetPriority(NVMCTRL_IRQn);
    if (saved_mask || __get_CONTROL() || NVIC->ISPR[0] || N->NVMCTRL_INTENSET ||
        saved_vtor > FLASH_ADDR + FLASH_SIZE - sizeof(vectors)) {
        console_puts("inactive core/IRQ preconditions FAIL\r\n"); failures++; test_exit();
    }
    uint32_t saved_apbc=MCLK_REGS->MCLK_APBCMASK;
    uint32_t saved_gen=GCLK_REGS->GCLK_GENCTRL[1];
    uint32_t saved_pch=GCLK_REGS->GCLK_PCHCTRL[TC2_GCLK_ID];
    uint32_t saved_fast_pch=GCLK_REGS->GCLK_PCHCTRL[TC0_GCLK_ID];
    if (saved_gen || saved_pch || saved_fast_pch ||
        T.TC_DBGCTRL || R.TC_DBGCTRL || T.TC_CTRLA || TC1_REGS->COUNT8.TC_CTRLA || R.TC_CTRLA || TC3_REGS->COUNT8.TC_CTRLA) {
        console_puts("owned reference timer preconditions FAIL\r\n"); failures++;test_exit();
    }
    __disable_irq(); NVIC->ICER[0] = 0xFFFFFFFFU;
    SysTick->CTRL = 0; SysTick->LOAD = 0xFFFFFFU; SysTick->VAL = 0;
    SysTick->CTRL = SysTick_CTRL_CLKSOURCE_Msk | SysTick_CTRL_ENABLE_Msk;
    MCLK_REGS->MCLK_APBCMASK |= MCLK_APBCMASK_TC0_Msk | MCLK_APBCMASK_TC1_Msk;
    GCLK_REGS->GCLK_PCHCTRL[TC0_GCLK_ID] = GCLK_PCHCTRL_GEN_GCLK0 | GCLK_PCHCTRL_CHEN_Msk;
    T.TC_CTRLA = TC_CTRLA_SWRST_Msk;
    if (!tc_wait()) { failures++; test_exit(); }
    T.TC_CTRLA = TC_CTRLA_MODE_COUNT32 | TC_CTRLA_PRESCALER_DIV1;
    T.TC_DBGCTRL = TC_DBGCTRL_DBGRUN_Msk;
    T.TC_CTRLA |= TC_CTRLA_ENABLE_Msk;
    if (!tc_wait()) { failures++; test_exit(); }
    GCLK_REGS->GCLK_GENCTRL[1]=GCLK_GENCTRL_DIV(1U)|GCLK_GENCTRL_SRC_OSCULP32K|GCLK_GENCTRL_GENEN_Msk;
    if(!gsync()){failures++;test_exit();}
    MCLK_REGS->MCLK_APBCMASK |= MCLK_APBCMASK_TC2_Msk|MCLK_APBCMASK_TC3_Msk;
    GCLK_REGS->GCLK_PCHCTRL[TC2_GCLK_ID]=GCLK_PCHCTRL_GEN_GCLK1|GCLK_PCHCTRL_CHEN_Msk;
    R.TC_CTRLA=TC_CTRLA_SWRST_Msk;if(!ref_wait()){failures++;test_exit();}
    R.TC_CTRLA=TC_CTRLA_MODE_COUNT32|TC_CTRLA_PRESCALER_DIV1;
    R.TC_DBGCTRL=TC_DBGCTRL_DBGRUN_Msk;R.TC_CTRLA|=TC_CTRLA_ENABLE_Msk;
    if(!ref_wait()){failures++;test_exit();}
    put_checked("ref-gen",GCLK_REGS->GCLK_GENCTRL[1],0x00010103U,8);
    put_checked("ref-route",GCLK_REGS->GCLK_PCHCTRL[TC2_GCLK_ID],GCLK_PCHCTRL_GEN_GCLK1|GCLK_PCHCTRL_CHEN_Msk,8);
    put_checked("ref-dbgrun",R.TC_DBGCTRL,TC_DBGCTRL_DBGRUN_Msk,2);
    put_checked("tc3-slave",!!(TC3_REGS->COUNT8.TC_STATUS&TC_STATUS_SLAVE_Msk),1,1);console_puts("\r\n");
    if(failures || !calibrate(0)){failures++;test_exit();}
    for (unsigned n = 0; n < 48; n++) vectors[n] = ((const uint32_t *)saved_vtor)[n];
    vectors[3] = (uint32_t)HardFault_Handler;
    vectors[16 + NVMCTRL_IRQn] = (uint32_t)NVMCTRL_Handler;
    SCB->VTOR = (uint32_t)vectors; __DSB(); __ISB();
    put_checked("ram-vtor", SCB->VTOR, (uint32_t)vectors, 8);
    put_checked("ram-handler", ((uint32_t)NVMCTRL_Handler & ~1U) >= 0x20000000U &&
                              ((uint32_t)NVMCTRL_Handler & ~1U) < 0x20010000U, 1, 1);
    console_puts("\r\n");
    unsigned ok = 1;
    uint32_t first = counter(&ok), start = SysTick->VAL;
    while (((start - SysTick->VAL) & 0xFFFFFFU) < 48000U) {}
    uint32_t elapsed = (start - SysTick->VAL) & 0xFFFFFFU, delta = counter(&ok) - first;
    field("control-sys", elapsed); field("control-tc", delta);
    put_checked("timer-rate-ok", ok && delta >= 47000U && delta <= 49000U, 1, 1);
    console_puts("\r\n");
    /* READY already high: validate RAM vector/IRQ delivery before flash writes. */
    NVIC_ClearPendingIRQ(NVMCTRL_IRQn); NVIC_SetPriority(NVMCTRL_IRQn, 0); NVIC_EnableIRQ(NVMCTRL_IRQn);
    irq_hits = 0; N->NVMCTRL_INTENSET = NVMCTRL_INTENSET_READY_Msk; start = SysTick->VAL;
    __enable_irq();
    while (!irq_hits && ((start - SysTick->VAL) & 0xFFFFFFU) < DEADLINE) {}
    __disable_irq(); N->NVMCTRL_INTENCLR = NVMCTRL_INTENCLR_READY_Msk; NVIC_ClearPendingIRQ(NVMCTRL_IRQn);
    put_checked("ready-irq-control", irq_hits == 1 && irq_active == 16U + NVMCTRL_IRQn && irq_ready && irq_ok, 1, 1);
    console_puts("\r\n");
    if (failures) test_exit();
    __enable_irq();
    N->NVMCTRL_CTRLB=saved_ctrlb|NVMCTRL_CTRLB_CACHEDIS(1);
    put_field("ctrlb",N->NVMCTRL_CTRLB,8);
#ifdef PP_NVM_HISTORY_INTERLEAVE
    put_field("row0",PP_NVM_HISTORY_ROW0,8);put_field("row1",PP_NVM_HISTORY_ROW1,8);put_field("interleave",1,1);
#else
    put_field("row",ROW,8);
#endif
    console_puts("\r\n");
    unsigned bad=0, not_busy=0, observations=0;
#ifdef PP_NVM_HISTORY_INTERLEAVE
    for(unsigned rep=0;rep<2;rep++) for(unsigned slot=0;slot<6;slot++)
    for(unsigned gi=0;gi<2;gi++) for(unsigned mi=0;mi<2;mi++) for(unsigned ri=0;ri<2;ri++) {
#else
    for(unsigned rep=0;rep<4;rep++) for(unsigned slot=0;slot<6;slot++)
    for(unsigned gi=0;gi<2;gi++) for(unsigned mi=0;mi<2;mi++) {
#endif
        unsigned state=(slot+rep)%6U, gap=(gi+rep)%2U, method=(mi+rep)%2U;
#ifdef PP_NVM_HISTORY_INTERLEAVE
        /* Each physical state/gap/method gets each row first once. */
        selected_row = ((ri+rep+state+gap+method)%2U) ? PP_NVM_HISTORY_ROW1 : PP_NVM_HISTORY_ROW0;
#endif
        struct history *h=&history[observations];struct sample prep,last;
        h->rep=rep;h->state=state;h->gap=gap?240000U:0;h->method=method;
#ifdef PP_NVM_HISTORY_INTERLEAVE
        h->row = ROW;
#endif
        N->NVMCTRL_ADDR=ROW/2U;command(2,0,&prep);h->prep=prep;
        for(unsigned w=0;w<64;w++)bad+=*(volatile uint32_t *)(ROW+4U*w)!=0xFFFFFFFFU;
        command(0x44,0,&last);h->last_cmd=0x44;
        unsigned pages=state==5?4U:(state?1U:0U);
        for(unsigned page=0;page<pages;page++) {
            N->NVMCTRL_ADDR=(ROW+64U*page)/2U;command(0x44,0,&last);
            unsigned count=state==2?3U:(state==3?1U:16U);
            for(unsigned w=0;w<count;w++) {
                *(volatile uint32_t *)(ROW+64U*page+4U*w)=expected_word(state,16U*page+w);
                h->words++;
            }
            command(4,0,&last);h->last_cmd=4;
        }
        h->last_sys=last.sys;
        for(unsigned w=0;w<64;w++) {
            uint32_t value=expected_word(state,w);
            bad+=*(volatile uint32_t *)(ROW+4U*w)!=value;
            for(unsigned bit=0;bit<32;bit++)h->zero_bits+=!(value&(1U<<bit));
        }
        uint32_t quiet=SysTick->VAL;
        while(((quiet-SysTick->VAL)&0xFFFFFFU)<h->gap) {}
        h->gap_measured=(quiet-SysTick->VAL)&0xFFFFFFU;
        N->NVMCTRL_ADDR=ROW/2U;command(2,method,&h->erase);
        h->since_last=(last.finish-h->erase.start)&0xFFFFFFU;
        for(unsigned w=0;w<64;w++)bad+=*(volatile uint32_t *)(ROW+4U*w)!=0xFFFFFFFFU;
        const struct sample *er=&h->erase;
        bad+=(N->NVMCTRL_STATUS&0x1CU)!=0;bad+=!er->loops;
        bad+=method?(er->hits!=1 || er->reads || er->active!=22):
                    (er->hits || !er->reads || er->active);
        bad+=h->gap_measured<h->gap || h->gap_measured-h->gap>=1000U;
        bad+=h->since_last<h->gap || h->since_last>=h->gap+DEADLINE;
        not_busy+=!er->busy;observations++;
    }
    bad+=!calibrate(1);
#ifdef PP_NVM_HISTORY_INTERLEAVE
    for (unsigned ri = 0; ri < 2; ri++) {
        selected_row = ri ? PP_NVM_HISTORY_ROW1 : PP_NVM_HISTORY_ROW0;
        struct sample final; N->NVMCTRL_ADDR = ROW / 2U; command(2, 0, &final);
        for (unsigned w = 0; w < 64; w++) bad += *(volatile uint32_t *)(ROW + 4U*w) != 0xFFFFFFFFU;
    }
#else
    struct sample final; N->NVMCTRL_ADDR = ROW / 2U; command(2, 0, &final);
    for (unsigned w = 0; w < 64; w++) bad += *(volatile uint32_t *)(ROW + 4U*w) != 0xFFFFFFFFU;
#endif
    __disable_irq(); N->NVMCTRL_INTENCLR = NVMCTRL_INTENCLR_READY_Msk;
    NVIC->ICER[0] = 0xFFFFFFFFU; NVIC_ClearPendingIRQ(NVMCTRL_IRQn);
    SCB->VTOR = saved_vtor; __DSB(); __ISB();
    NVIC_SetPriority(NVMCTRL_IRQn, saved_priority); NVIC->ISER[0] = saved_enable;
    /* DS60001632H34.6.2.2: disable and synchronize before software reset. */
    T.TC_CTRLA &= ~TC_CTRLA_ENABLE_Msk;
    R.TC_CTRLA &= ~TC_CTRLA_ENABLE_Msk;
    if(!tc_wait() || !ref_wait() || (T.TC_CTRLA&TC_CTRLA_ENABLE_Msk) || (R.TC_CTRLA&TC_CTRLA_ENABLE_Msk)) {
        console_puts("timer-disable-before-reset FAIL\r\n");failures++;test_exit();
    }
    T.TC_CTRLA=TC_CTRLA_SWRST_Msk;if(!tc_wait())bad++;
    R.TC_CTRLA=TC_CTRLA_SWRST_Msk;if(!ref_wait())bad++;
    /* Record software-reset debug behavior, then explicitly restore owned bits. */
    uint32_t reset_fast_debug=T.TC_DBGCTRL, reset_ref_debug=R.TC_DBGCTRL;
    T.TC_DBGCTRL=0;R.TC_DBGCTRL=0;

    GCLK_REGS->GCLK_PCHCTRL[TC2_GCLK_ID]=0;
    GCLK_REGS->GCLK_PCHCTRL[TC0_GCLK_ID]=0;
    GCLK_REGS->GCLK_GENCTRL[1]=0;if(!gsync())bad++;
    GCLK_REGS->GCLK_GENCTRL[1]=saved_gen;if(!gsync())bad++;
    GCLK_REGS->GCLK_PCHCTRL[TC2_GCLK_ID]=saved_pch;
    GCLK_REGS->GCLK_PCHCTRL[TC0_GCLK_ID]=saved_fast_pch;
    bad += T.TC_CTRLA || R.TC_CTRLA || T.TC_DBGCTRL || R.TC_DBGCTRL;
    bad += GCLK_REGS->GCLK_GENCTRL[1]!=saved_gen || GCLK_REGS->GCLK_PCHCTRL[TC2_GCLK_ID]!=saved_pch ||
           GCLK_REGS->GCLK_PCHCTRL[TC0_GCLK_ID]!=saved_fast_pch;
    MCLK_REGS->MCLK_APBCMASK=saved_apbc;bad += MCLK_REGS->MCLK_APBCMASK!=saved_apbc;
    N->NVMCTRL_CTRLB = saved_ctrlb; __DSB(); __ISB();
    bad += N->NVMCTRL_CTRLB != saved_ctrlb;
    bad += SCB->VTOR != saved_vtor || NVIC->ISER[0] != saved_enable || NVIC->ISPR[0] != 0 || N->NVMCTRL_INTENSET != 0;
    __set_PRIMASK(saved_mask);
    print_calibration(0);
    for(unsigned i=0;i<observations;i++)observation(i);
    print_calibration(1);
    console_puts("ref-reset fast-disabled=1 ref-disabled=1");field("fast-debug",reset_fast_debug);field("ref-debug",reset_ref_debug);console_puts("\r\n");
    put_checked("data-status-control-errors", bad, 0, 4); put_checked("commands-not-busy", not_busy, 0, 4);
    put_checked("observations", observations, OBSERVATIONS, 4); console_puts("\r\n");
    console_puts("nvmhist: 96 row-state observations complete; nominal agreement not checked\r\n"); test_exit();
}

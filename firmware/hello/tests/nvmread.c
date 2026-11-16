/* Exact C0 read-side timing control, DS60001632H26.6.2/Table46-36.
 * 3 READMODE values x CACHEDIS0/1 x RWS2/3 x IRQ/poll x4 repeats.
 * CPU/GCLK remain48MHz; never use RWS0/1 at48MHz or reserved readmode3.
 * RAM command/IRQ/timestamp paths, last main row only, ER/WP/PBC allowlist.
 * Reports original nominal outliers; does not qualify timing or electricals. */
#include "check.h"
#include "pp_device_plan.h"
_Static_assert(FLASH_SIZE == 0x80000U, "Exact 512KiB geometry required");
_Static_assert(PP_DEVICE_PLAN_DID == 0x11060202U && PP_DEVICE_PLAN_DID_MASK == 0xFFFFFFFFU && PP_DEVICE_PLAN_REVISION == 2U, "Exact C0 identity required");
#define N NVMCTRL_REGS
#define T (TC0_REGS->COUNT32)
#define ROW (FLASH_ADDR + FLASH_SIZE - 256U)
#define RAM __attribute__((section(".ramfunc"), noinline, long_call))
#define DEADLINE 4800000U
#define IRQBIT (1U << NVMCTRL_IRQn)
volatile uint32_t nvmread_timeout, nvmread_fault;
RAM void HardFault_Handler(void) { nvmread_fault = 1; for (;;) __asm volatile ("nop"); }
static uint32_t vectors[48] __attribute__((aligned(512)));
static volatile uint32_t irq_hits, irq_sys, irq_tc, irq_after, irq_ok, irq_active, irq_ready, progress;

struct sample { uint32_t sys, tc, bracket, busy, ready, timer_ok, loops, reads, hits, active; };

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

RAM void NVMCTRL_Handler(void)
{
    irq_sys = SysTick->VAL; /* timestamp before touching any NVM register */
    N->NVMCTRL_INTENCLR = NVMCTRL_INTENCLR_READY_Msk;
    NVIC->ICPR[0] = IRQBIT;
    unsigned ok = 1;
    irq_tc = counter(&ok);
    irq_after = SysTick->VAL;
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
        __disable_irq(); nvmread_timeout = cmd; for (;;) __asm volatile ("nop");
    }
    N->NVMCTRL_INTENCLR = NVMCTRL_INTENCLR_READY_Msk;
    NVIC->ICPR[0] = IRQBIT;
    s->sys = (start - end) & 0xFFFFFFU; s->tc = last - first;
    s->bracket = ((before - start) & 0xFFFFFFU) + ((end - after) & 0xFFFFFFU);
    s->ready = !!(N->NVMCTRL_INTFLAG & NVMCTRL_INTFLAG_READY_Msk);
    s->timer_ok = ok; s->loops = progress; s->hits = irq_hits; s->active = irq_active;
    __set_PRIMASK(saved);
}

static void command(unsigned cmd, unsigned use_irq, struct sample *s)
{
    uint32_t address = N->NVMCTRL_ADDR * 2U;
    if ((cmd != 2U && cmd != 4U && cmd != 0x44U) || address < ROW || address >= ROW + 64U) {
        console_puts("refused NVM command FAIL\r\n"); failures++; test_exit();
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

static void observation(const char *op, unsigned rep, unsigned use_irq, unsigned cfg, const struct sample *s)
{
    console_puts("read-observe op="); console_puts(op); console_puts(" method="); console_puts(use_irq ? "irq" : "poll");
    field("rep", rep); field("cfg", cfg); field("readmode", cfg%3U);
    field("cache", (cfg/3U)%2U); field("rws", 2U+cfg/6U);
    field("ctrlb", N->NVMCTRL_CTRLB); field("sys", s->sys); field("tc", s->tc); field("bracket", s->bracket);
    field("busy", s->busy); field("progress", s->loops); field("poll-reads", s->reads);
    field("irq-hits", s->hits); field("active", s->active);
    field("outside-nominal", s->sys < (op[0] == 'e' ? 23520U : 10320U) ||
                              s->sys > (op[0] == 'e' ? 24480U : 11040U));
    console_puts("\r\n");
}

int main(void)
{
    sys_initialize(); console_puts("PP nvmread: " BOARD_BANNER "\r\n");
    uint32_t did = DSU_REGS->DSU_DID;
    put_checked("did", did, 0x11060202U, 8); console_puts("\r\n");
    if (did != 0x11060202U) test_exit();
    console_puts(PP_DEVICE_PLAN_LINE "\r\n");
    uint32_t saved_ctrlb = N->NVMCTRL_CTRLB;
    put_checked("main-row-unlocked", !!(N->NVMCTRL_LOCK & (1U<<15)), 1, 1);
    put_checked("cpu-div1", MCLK_REGS->MCLK_CPUDIV, MCLK_CPUDIV_CPUDIV_DIV1, 2);
    put_checked("osc-div1", OSCCTRL_REGS->OSCCTRL_OSC48MDIV, 0, 2);
    put_checked("gclk0", GCLK_REGS->GCLK_GENCTRL[0], GCLK_GENCTRL_DIV(1U) | GCLK_GENCTRL_SRC_OSC48M | GCLK_GENCTRL_GENEN_Msk, 8);
    put_checked("initial-ctrlb", saved_ctrlb, NVMCTRL_CTRLB_RWS(2U) | NVMCTRL_CTRLB_MANW_Msk, 8);
    console_puts("\r\n");
    if (failures) test_exit();
    uint32_t saved_mask = __get_PRIMASK(), saved_vtor = SCB->VTOR, saved_enable = NVIC->ISER[0];
    uint32_t saved_priority = NVIC_GetPriority(NVMCTRL_IRQn);
    if (saved_mask || __get_CONTROL() || NVIC->ISPR[0] || N->NVMCTRL_INTENSET ||
        saved_vtor > FLASH_ADDR + FLASH_SIZE - sizeof(vectors)) {
        console_puts("inactive core/IRQ preconditions FAIL\r\n"); failures++; test_exit();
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
    put_field("row", ROW, 8); console_puts("\r\n");
    unsigned bad = 0, not_busy = 0, observations = 0;
    /* Permute configuration order across repeats; alternate method order. */
    for (unsigned rep = 0; rep < 4; rep++) for (unsigned slot = 0; slot < 12; slot++) {
      unsigned cfg = (slot*5U + rep*7U)%12U;
      uint32_t configured = (saved_ctrlb & ~(NVMCTRL_CTRLB_READMODE_Msk | NVMCTRL_CTRLB_CACHEDIS_Msk | NVMCTRL_CTRLB_RWS_Msk)) |
                            NVMCTRL_CTRLB_READMODE(cfg%3U) | NVMCTRL_CTRLB_CACHEDIS((cfg/3U)%2U) |
                            NVMCTRL_CTRLB_RWS(2U+cfg/6U) | NVMCTRL_CTRLB_MANW_Msk;
      N->NVMCTRL_CTRLB = configured; __DSB(); __ISB();
      if (N->NVMCTRL_CTRLB != configured) { failures++; test_exit(); }
      for (unsigned method = 0; method < 2; method++) {
        unsigned use_irq = method ^ (rep&1U);
        struct sample er, wp, clear;
        N->NVMCTRL_ADDR = ROW / 2U; command(2, use_irq, &er);
        for (unsigned w = 0; w < 64; w++) bad += *(volatile uint32_t *)(ROW + 4U*w) != 0xFFFFFFFFU;
        command(0x44, 0, &clear);
        uint32_t words[3] = {0x69A50000U | (rep * 0x111U), 0x12345678U ^ rep, 0xDEAD0000U | rep};
        for (unsigned w = 0; w < 3; w++) *(volatile uint32_t *)(ROW + 4U*w) = words[w];
        command(4, use_irq, &wp);
        for (unsigned w = 0; w < 64; w++) bad += *(volatile uint32_t *)(ROW + 4U*w) != (w < 3 ? words[w] : 0xFFFFFFFFU);
        bad += (N->NVMCTRL_STATUS & 0x1CU) != 0;
        bad += !er.loops || !wp.loops;
        bad += use_irq ? (er.hits != 1 || wp.hits != 1 || er.reads || wp.reads || er.active != 22 || wp.active != 22) :
                         (er.hits || wp.hits || !er.reads || !wp.reads || er.active || wp.active);
        not_busy += !er.busy + !wp.busy;
        observation("erase", rep, use_irq, cfg, &er); observation("write", rep, use_irq, cfg, &wp); observations += 2;
    }
    }
    struct sample final; N->NVMCTRL_ADDR = ROW / 2U; command(2, 0, &final);
    for (unsigned w = 0; w < 64; w++) bad += *(volatile uint32_t *)(ROW + 4U*w) != 0xFFFFFFFFU;
    __disable_irq(); N->NVMCTRL_INTENCLR = NVMCTRL_INTENCLR_READY_Msk;
    NVIC->ICER[0] = 0xFFFFFFFFU; NVIC_ClearPendingIRQ(NVMCTRL_IRQn);
    SCB->VTOR = saved_vtor; __DSB(); __ISB();
    NVIC_SetPriority(NVMCTRL_IRQn, saved_priority); NVIC->ISER[0] = saved_enable;
    T.TC_CTRLA &= ~TC_CTRLA_ENABLE_Msk; if (!tc_wait()) bad++; T.TC_DBGCTRL = 0;
    N->NVMCTRL_CTRLB = saved_ctrlb; __DSB(); __ISB();
    bad += N->NVMCTRL_CTRLB != saved_ctrlb;
    bad += SCB->VTOR != saved_vtor || NVIC->ISER[0] != saved_enable || NVIC->ISPR[0] != 0 || N->NVMCTRL_INTENSET != 0;
    __set_PRIMASK(saved_mask);
    put_checked("data-status-control-errors", bad, 0, 4); put_checked("commands-not-busy", not_busy, 0, 4);
    put_checked("observations", observations, 192, 4); console_puts("\r\n");
    console_puts("nvmread: 192 read-mode/cache/wait-state observations complete; nominal agreement not checked\r\n"); test_exit();
}

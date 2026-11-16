/* Exact JH01 C0 timing diagnostic, not a nominal timing acceptance test.
 * Only the last main-flash row is modified. Existing nvmctrl/nvmprofile
 * limits remain unchanged. RAM code compares SysTick with TC0/1 COUNT32,
 * with DBGRUN enabled, and interleaves normal/masked interrupt controls.
 * Both counters use GCLK0: this does not measure absolute clock accuracy.
 * No user-row, security or lock command is accepted. */
#include "check.h"
#define N NVMCTRL_REGS
#define T (TC0_REGS->COUNT32)
#define ROW (FLASH_ADDR + FLASH_SIZE - 256U)
#define RAM __attribute__((section(".ramfunc"), noinline, long_call))
#define DEADLINE 4800000U
#define REPEATS 32U

struct sample {
    uint32_t sys, tc, bracket, busy, ready, timer_ok, primask;
};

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

RAM static void timed(unsigned cmd, unsigned masked, struct sample *s)
{
    uint32_t saved = __get_PRIMASK();
    if (masked) __disable_irq();
    s->primask = __get_PRIMASK();
    unsigned ok = 1;
    uint32_t before = SysTick->VAL, first = counter(&ok);
    uint32_t start = SysTick->VAL;
    N->NVMCTRL_CTRLA = 0xA500U | cmd;
    s->busy = !(N->NVMCTRL_INTFLAG & NVMCTRL_INTFLAG_READY_Msk);
    while (!(N->NVMCTRL_INTFLAG & NVMCTRL_INTFLAG_READY_Msk) &&
           ((start - SysTick->VAL) & 0xFFFFFFU) < DEADLINE) {}
    uint32_t end = SysTick->VAL, last = counter(&ok);
    uint32_t after = SysTick->VAL;
    s->sys = (start - end) & 0xFFFFFFU;
    s->tc = last - first;
    s->bracket = ((before - start) & 0xFFFFFFU) + ((end - after) & 0xFFFFFFU);
    s->ready = !!(N->NVMCTRL_INTFLAG & NVMCTRL_INTFLAG_READY_Msk);
    s->timer_ok = ok;
    __set_PRIMASK(saved);
}

static void command(unsigned cmd, unsigned masked, struct sample *s)
{
    uint32_t address = N->NVMCTRL_ADDR * 2U;
    /* Exact command allowlist; refuse every other command, including locks. */
    if ((cmd != 2U && cmd != 4U && cmd != 0x44U) ||
        address < ROW || address >= ROW + 64U) {
        console_puts("refused NVM command FAIL\r\n"); failures++; test_exit();
    }
    timed(cmd, masked, s);
    if (!s->ready || !s->timer_ok) {
        console_puts("NVM/timer deadline FAIL\r\n"); failures++; test_exit();
    }
}

static void field(const char *name, uint32_t value)
{
    console_puts(" "); console_puts(name); console_puts("="); console_put_dec(value);
}

static void observation(const char *op, unsigned rep, unsigned masked, const struct sample *s)
{
    console_puts("main-observe op="); console_puts(op);
    field("rep", rep); field("masked", masked); field("sys", s->sys);
    field("tc", s->tc); field("bracket", s->bracket); field("busy", s->busy);
    field("primask", s->primask);
    /* Report the historical counterexamples explicitly; never turn them
     * into a timing pass merely because this observation completed. */
    field("outside-nominal", s->sys < (op[0] == 'e' ? 23520U : 10320U) ||
                              s->sys > (op[0] == 'e' ? 24480U : 11040U));
    console_puts("\r\n");
}

int main(void)
{
    sys_initialize(); console_puts("PP nvmmain: " BOARD_BANNER "\r\n");
    uint32_t did = DSU_REGS->DSU_DID;
    put_checked("did", did, 0x11060202U, 8); console_puts("\r\n");
    if (did != 0x11060202U) test_exit();
    SysTick->CTRL = 0; SysTick->LOAD = 0xFFFFFFU; SysTick->VAL = 0;
    SysTick->CTRL = SysTick_CTRL_CLKSOURCE_Msk | SysTick_CTRL_ENABLE_Msk;
    MCLK_REGS->MCLK_APBCMASK |= MCLK_APBCMASK_TC0_Msk | MCLK_APBCMASK_TC1_Msk;
    GCLK_REGS->GCLK_PCHCTRL[TC0_GCLK_ID] = GCLK_PCHCTRL_GEN_GCLK0 | GCLK_PCHCTRL_CHEN_Msk;
    T.TC_CTRLA = TC_CTRLA_SWRST_Msk;
    if (!tc_wait()) { failures++; test_exit(); }
    T.TC_CTRLA = TC_CTRLA_MODE_COUNT32 | TC_CTRLA_PRESCALER_DIV1;
    T.TC_DBGCTRL = TC_DBGCTRL_DBGRUN_Msk; /* set while disabled */
    T.TC_CTRLA |= TC_CTRLA_ENABLE_Msk;
    if (!tc_wait()) { failures++; test_exit(); }
    put_checked("tc-dbgrun", T.TC_DBGCTRL, TC_DBGCTRL_DBGRUN_Msk, 2);
    put_checked("tc1-slave", !!(TC1_REGS->COUNT8.TC_STATUS & TC_STATUS_SLAVE_Msk), 1, 1);
    console_puts("\r\n");
    unsigned ok = 1;
    uint32_t first = counter(&ok), start = SysTick->VAL;
    while (((start - SysTick->VAL) & 0xFFFFFFU) < 48000U) {}
    uint32_t elapsed = (start - SysTick->VAL) & 0xFFFFFFU, delta = counter(&ok) - first;
    field("control-sys", elapsed); field("control-tc", delta);
    put_checked("timer-rate-ok", ok && delta >= 47000U && delta <= 49000U, 1, 1);
    console_puts("\r\n");
    if (failures) test_exit(); /* no flash writes with a failed timer control */
    N->NVMCTRL_CTRLB = (N->NVMCTRL_CTRLB & ~NVMCTRL_CTRLB_CACHEDIS_Msk) |
                      NVMCTRL_CTRLB_CACHEDIS(1) | NVMCTRL_CTRLB_MANW_Msk;
    put_field("ctrlb", N->NVMCTRL_CTRLB, 8); put_field("row", ROW, 8); console_puts("\r\n");
    unsigned bad = 0, not_busy = 0, observations = 0;
    for (unsigned rep = 0; rep < REPEATS; rep++) for (unsigned masked = 0; masked < 2; masked++) {
        struct sample er, wp, clear;
        N->NVMCTRL_ADDR = ROW / 2U;
        command(2, masked, &er);
        for (unsigned w = 0; w < 64; w++) bad += *(volatile uint32_t *)(ROW + 4U*w) != 0xFFFFFFFFU;
        command(0x44, masked, &clear);
        uint32_t words[3] = {0x69A50000U | (rep * 0x111U), 0x12345678U ^ rep, 0xDEAD0000U | rep};
        for (unsigned w = 0; w < 3; w++) *(volatile uint32_t *)(ROW + 4U*w) = words[w];
        command(4, masked, &wp);
        for (unsigned w = 0; w < 64; w++) bad += *(volatile uint32_t *)(ROW + 4U*w) != (w < 3 ? words[w] : 0xFFFFFFFFU);
        bad += (N->NVMCTRL_STATUS & 0x1CU) != 0;
        bad += er.primask != masked || wp.primask != masked;
        not_busy += !er.busy + !wp.busy;
        observation("erase", rep, masked, &er); observation("write", rep, masked, &wp);
        observations += 2;
    }
    struct sample final;
    N->NVMCTRL_ADDR = ROW / 2U; command(2, 1, &final);
    for (unsigned w = 0; w < 64; w++) bad += *(volatile uint32_t *)(ROW + 4U*w) != 0xFFFFFFFFU;
    T.TC_CTRLA &= ~TC_CTRLA_ENABLE_Msk;
    if (!tc_wait()) bad++;
    T.TC_DBGCTRL = 0;
    put_checked("data-status-control-errors", bad, 0, 4);
    put_checked("commands-not-busy", not_busy, 0, 4);
    put_checked("observations", observations, 128, 4); console_puts("\r\n");
    console_puts("nvmmain: observations complete; nominal agreement not checked\r\n");
    test_exit();
}

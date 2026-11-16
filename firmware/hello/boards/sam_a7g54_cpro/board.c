/*
 * Clock, pin and console bring-up for the SAMA7G54 Curiosity Pro (EV53H00A),
 * in the order of MPLAB Harmony's SYS_Initialize (csp_apps_sam_a7g5
 * flexcom_usart_echo_interrupt, for the SAMA7G5-EK, whose console is the
 * same FLEXCOM3 on the same pins: CLK_Initialize, PIO_Initialize, the GIC,
 * FLEXCOM3_USART_Initialize). The image runs from
 * the DDR where the boot chain loaded it, with the PMC as the boot chain
 * left it, so only the peripheral clocks are set, as Harmony sets them.
 * Interrupts through the Cortex-A7's GIC (Arm GIC architecture v2: the
 * distributor and CPU interface at the DFP's GIC_*_BASE). Time comes from
 * the generic timer's physical count, at its CNTFRQ.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "console.h"
#include "sys_init.h"

/* FLEXCOM3's clock / (16 * 115200): CD 108, FP 4 eighths, as MCC sets */
#define VCOM_CD             108U
#define VCOM_FP             4U
#define FC3_TX              (1U << 16)  /* PD16, FLEXCOM3 IO0, function F */
#define FC3_RX              (1U << 17)  /* PD17, IO1 */

#define GICD                ((volatile uint32_t *)GIC_DISTRIBUTOR_BASE)
#define GICC                ((volatile uint32_t *)GIC_INTERFACE_BASE)
#define GICD_CTLR           0x000
#define GICD_ISENABLER      0x100
#define GICD_IPRIORITYR     0x400
#define GICD_ITARGETSR      0x800
#define GICC_CTLR           0x000
#define GICC_PMR            0x004
#define GICC_IAR            0x00C
#define GICC_EOIR           0x010

static inline void reg_write(volatile uint32_t *base, uint32_t off,
                             uint32_t v)
{
    base[off / 4U] = v;
}

static inline uint32_t reg_read(volatile uint32_t *base, uint32_t off)
{
    return base[off / 4U];
}

/* Called from startup.S's IRQ entry, Supervisor mode, interrupts masked */
void board_irq(void);
void board_irq(void)
{
    uint32_t iar = reg_read(GICC, GICC_IAR);

    if ((iar & 0x3FFU) == VCOM_IRQ_ID) {
        VCOM_Handler();
    }
    reg_write(GICC, GICC_EOIR, iar);
}

static void pmc_enable(uint32_t pid)
{
    PMC_REGS->PMC_PCR = PMC_PCR_CMD_Msk | PMC_PCR_EN_Msk | PMC_PCR_PID(pid);
}

static uint32_t pmc_pcr(uint32_t pid)
{
    PMC_REGS->PMC_PCR = PMC_PCR_PID(pid);
    return PMC_REGS->PMC_PCR;
}

static void clock_initialize(void)
{
    pmc_enable(ID_PIOA);                /* clocks every PIO group */
    pmc_enable(ID_FLEXCOM3);
}

/* LED0 an output, off; the console's pins to FLEXCOM3 */
static void pio_initialize(void)
{
    PIOD_REGS->PIO_MSKR = FC3_TX | FC3_RX;
    PIOD_REGS->PIO_CFGR = PIO_CFGR_FUNC_PERIPH_F;
    LED0_OFF();
    LED0_INIT();
}

static void vcom_usart_initialize(void)
{
    FLEXCOM3_REGS->FLEX_MR = FLEX_MR_OPMODE_USART;
    FLEXCOM3_REGS->FLEX_US_CR = FLEX_US_CR_RSTRX_Msk | FLEX_US_CR_RSTTX_Msk |
                                FLEX_US_CR_RSTSTA_Msk;
    FLEXCOM3_REGS->FLEX_US_MR = FLEX_US_MR_USCLKS_MCK |
                                FLEX_US_MR_CHRL_8_BIT | FLEX_US_MR_PAR_NO;
    FLEXCOM3_REGS->FLEX_US_BRGR = FLEX_US_BRGR_CD(VCOM_CD) |
                                  FLEX_US_BRGR_FP(VCOM_FP);
    FLEXCOM3_REGS->FLEX_US_CR = FLEX_US_CR_TXEN_Msk | FLEX_US_CR_RXEN_Msk;
}

/* FLEXCOM3's interrupt to CPU 0, level, enabled; then the CPU's IRQ */
static void gic_initialize(void)
{
    volatile uint8_t *prio = (volatile uint8_t *)GIC_DISTRIBUTOR_BASE +
                             GICD_IPRIORITYR;
    volatile uint8_t *target = (volatile uint8_t *)GIC_DISTRIBUTOR_BASE +
                               GICD_ITARGETSR;

    prio[VCOM_IRQ_ID] = 0xA0U;
    target[VCOM_IRQ_ID] = 0x01U;
    reg_write(GICD, GICD_ISENABLER + 4U * (VCOM_IRQ_ID / 32U),
              1U << (VCOM_IRQ_ID % 32U));
    reg_write(GICD, GICD_CTLR, 1U);
    reg_write(GICC, GICC_PMR, 0xF0U);
    reg_write(GICC, GICC_CTLR, 1U);
    __asm volatile("cpsie i" : : : "memory");
}

void sys_initialize(void)
{
    clock_initialize();
    pio_initialize();
    vcom_usart_initialize();
    gic_initialize();
}

/* The values sys_initialize() programmed, read back */
void report_steps(void)
{
    console_puts("step 1 clock:");
    put_checked("PCR(FC3)", pmc_pcr(ID_FLEXCOM3),
                PMC_PCR_EN_Msk | PMC_PCR_PID(ID_FLEXCOM3), 8);
    put_checked("CSR1", PMC_REGS->PMC_CSR1 & (1U << (ID_FLEXCOM3 - 32U)),
                1U << (ID_FLEXCOM3 - 32U), 8);
    console_puts("\r\n");

    console_puts("step 2 pio:");
    LED0_PIO->PIO_MSKR = LED0_MASK;
    put_checked("LED.CFGR", LED0_PIO->PIO_CFGR, PIO_CFGR_DIR_Msk, 8);
    PIOD_REGS->PIO_MSKR = FC3_TX;
    put_checked("TX.CFGR", PIOD_REGS->PIO_CFGR, PIO_CFGR_FUNC_PERIPH_F, 8);
    console_puts("\r\n");

    console_puts("step 3 usart:");
    put_checked("MR", FLEXCOM3_REGS->FLEX_US_MR & 0x3FFFU,
                FLEX_US_MR_CHRL_8_BIT | FLEX_US_MR_PAR_NO, 8);
    put_checked("BRGR", FLEXCOM3_REGS->FLEX_US_BRGR,
                FLEX_US_BRGR_CD(VCOM_CD) | FLEX_US_BRGR_FP(VCOM_FP), 8);
    console_puts("\r\n");

    console_puts("step 4 gic:");
    put_checked("ISENABLER2",
                reg_read(GICD, GICD_ISENABLER + 4U * (VCOM_IRQ_ID / 32U)) &
                (1U << (VCOM_IRQ_ID % 32U)), 1U << (VCOM_IRQ_ID % 32U), 8);
    put_checked("PMR", reg_read(GICC, GICC_PMR), 0xF0U, 8);
    console_puts("\r\n");
}

/* Identity: CHIPID, the core's MIDR */
void report_identity(void)
{
    uint32_t cidr = CHIPID_REGS->CHIPID_CIDR, midr;

    console_puts("chipid: CIDR=0x");
    console_put_hex(cidr, 8);
    if ((cidr & BOARD_CIDR_MASK) != BOARD_CIDR) {
        console_puts(BOARD_DID_EXPECTED);
        failures++;
    }
    console_puts(" EXID=0x");
    console_put_hex(CHIPID_REGS->CHIPID_EXID, 8);
    console_puts("\r\n");

    __asm volatile("mrc p15, 0, %0, c0, c0, 0" : "=r"(midr));
    console_puts("cp15: MIDR=0x");
    console_put_hex(midr, 8);
    console_puts("\r\n");
}

/* The generic timer: CNTPCT at CNTFRQ (ARMv7-A B8) */
static uint64_t cntpct(void)
{
    uint32_t lo, hi;

    __asm volatile("isb; mrrc p15, 0, %0, %1, c14" : "=r"(lo), "=r"(hi));
    return (uint64_t)hi << 32 | lo;
}

static uint32_t cntfrq(void)
{
    uint32_t f;

    __asm volatile("mrc p15, 0, %0, c14, c0, 0" : "=r"(f));
    return f;
}

static uint64_t tick_last;
static uint32_t tick_ms;

void systick_start(void)
{
    tick_ms = cntfrq() / 1000U;
    tick_last = cntpct();
}

/* SysTick's COUNTFLAG contract: at least one millisecond since the last */
bool systick_ms_elapsed(void)
{
    uint64_t now = cntpct();

    if (now - tick_last < tick_ms) {
        return false;
    }
    tick_last = now;
    return true;
}

void delay_us(uint32_t us)
{
    uint64_t end = cntpct() + (uint64_t)us * (cntfrq() / 1000000U);

    while (cntpct() < end) {
    }
}

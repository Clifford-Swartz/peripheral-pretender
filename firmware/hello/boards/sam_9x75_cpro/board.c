/*
 * Clock, pin and console bring-up for the SAM9X75 Curiosity Pro (EV29J11A),
 * in the order of MPLAB Harmony's SYS_Initialize for the kit
 * (csp_apps_sam_9x7 dbgu_echo_interrupt: CLK_Initialize, PIO_Initialize,
 * AIC_INT_Initialize, the WDT off, DBGU_Initialize). The image runs from
 * the DDR where the boot chain loaded it; the PMC is as the boot chain left
 * it (PLLA 800 MHz, MCK 266 MHz), so only the peripheral clocks are set, as
 * Harmony sets them. The vectors go to SRAM0 and MATRIX_MRCR maps SRAM0 at
 * address 0, as Harmony's cstartup.S does. Time comes from the PIT.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include <string.h>

#include "console.h"
#include "sys_init.h"

/* MCK / (16 * 115200), as MCC computes it (Harmony's plib_dbgu.c: 144) */
#define VCOM_CD             (MCK_HZ / (16U * 115200U))
/* One millisecond of MCK / 16 (DS60001813E 35.4) */
#define PIT_PIV_1MS         (MCK_HZ / 16U / 1000U - 1U)
#define DBGU_TX_PIN         27U         /* PA27, function A */
#define DBGU_RX_PIN         26U         /* PA26, function A */
#define SRAM0_BASE          0x00300000U
#define MATRIX_RCB_CPU      ((1U << 12) | (1U << 13))   /* DS Table 15.1 */
#define VECTORS_SIZE        0x40U       /* 8 branches and their literals */

extern uint32_t exception_table[];
extern uint32_t _sbss[], _ebss[];

/* The pack's startup leaves .data in place and calls this for the rest */
void _data_init(void)
{
    memset(_sbss, 0, (size_t)((char *)_ebss - (char *)_sbss));
}

/* The vectors in SRAM0, SRAM0 at 0 (Harmony's cstartup.S: remap) */
void _on_reset(void)
{
    volatile uint32_t *sram0 = (volatile uint32_t *)SRAM0_BASE;

    for (unsigned int i = 0; i < VECTORS_SIZE / 4U; i++) {
        sram0[i] = exception_table[i];
    }
    MATRIX_REGS->MATRIX_MRCR = MATRIX_RCB_CPU;
}

static void irq_enable(void)
{
    uint32_t cpsr;

    __asm volatile("mrs %0, cpsr" : "=r"(cpsr));
    cpsr &= ~0x80U;                     /* I */
    __asm volatile("msr cpsr_c, %0" : : "r"(cpsr) : "memory");
}

static void spurious_handler(void)
{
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
    pmc_enable(ID_PIOA);
    pmc_enable(ID_PIOC);
    pmc_enable(ID_DBGU);
}

/* LED0 an output, off; the DBGU pins to function A */
static void pio_initialize(void)
{
    uint32_t pins = (1U << DBGU_TX_PIN) | (1U << DBGU_RX_PIN);

    PIOA_REGS->PIO_ABCDSR[0] &= ~pins;
    PIOA_REGS->PIO_ABCDSR[1] &= ~pins;
    PIOA_REGS->PIO_PDR = pins;
    LED0_OFF();
    LED0_INIT();
}

static void dbgu_initialize(void)
{
    DBGU_REGS->DBGU_CR = DBGU_CR_RSTRX_Msk | DBGU_CR_RSTTX_Msk |
                         DBGU_CR_RSTSTA_Msk;
    DBGU_REGS->DBGU_MR = DBGU_MR_BRSRCCK_PERIPH_CLK | DBGU_MR_PAR_NO;
    DBGU_REGS->DBGU_BRGR = DBGU_BRGR_CD(VCOM_CD);
    DBGU_REGS->DBGU_CR = DBGU_CR_TXEN_Msk | DBGU_CR_RXEN_Msk;
}

/* The DBGU's line, level-sensitive, as Harmony's AIC_INT_Initialize */
static void aic_initialize(void)
{
    AIC_REGS->AIC_SSR = AIC_SSR_INTSEL(VCOM_PID);
    AIC_REGS->AIC_SMR = AIC_SMR_SRCTYPE_INT_LEVEL_SENSITIVE |
                        AIC_SMR_PRIOR(3U);
    AIC_REGS->AIC_SPU = (uint32_t)spurious_handler;
    AIC_REGS->AIC_SVR = (uint32_t)VCOM_Handler;
    AIC_REGS->AIC_IECR = AIC_IECR_INTEN_Msk;
    irq_enable();
}

void sys_initialize(void)
{
    clock_initialize();
    pio_initialize();
    WDT_REGS->WDT_MR = WDT_MR_WDDIS_Msk;
    dbgu_initialize();
    aic_initialize();
}

/* The values sys_initialize() programmed, read back */
void report_steps(void)
{
    uintptr_t zero;

    console_puts("step 1 clock:");
    put_checked("PCR(DBGU)", pmc_pcr(ID_DBGU),
                PMC_PCR_EN_Msk | PMC_PCR_PID(ID_DBGU), 8);
    put_checked("CSR0", PMC_REGS->PMC_CSR0 &
                ((1U << ID_PIOA) | (1U << ID_PIOC)),
                (1U << ID_PIOA) | (1U << ID_PIOC), 8);
    put_checked("CSR1", PMC_REGS->PMC_CSR1 & (1U << (ID_DBGU - 32U)),
                1U << (ID_DBGU - 32U), 8);
    console_puts("\r\n");

    console_puts("step 2 pio:");
    put_checked("LED.OSR", LED0_PIO->PIO_OSR & LED0_MASK, LED0_MASK, 8);
    put_checked("TX.PSR", PIOA_REGS->PIO_PSR & (1U << DBGU_TX_PIN), 0, 8);
    console_puts("\r\n");

    console_puts("step 3 dbgu:");
    put_checked("MR", DBGU_REGS->DBGU_MR, DBGU_MR_PAR_NO, 8);
    put_checked("BRGR", DBGU_REGS->DBGU_BRGR, VCOM_CD, 8);
    console_puts("\r\n");

    console_puts("step 4 aic:");
    AIC_REGS->AIC_SSR = AIC_SSR_INTSEL(VCOM_PID);
    put_checked("SMR", AIC_REGS->AIC_SMR, AIC_SMR_PRIOR(3U), 8);
    put_checked("SVR", AIC_REGS->AIC_SVR, (uint32_t)VCOM_Handler, 8);
    put_checked("IMR", AIC_REGS->AIC_IMR, 1, 8);
    console_puts("\r\n");

    console_puts("step 5 matrix:");
    put_checked("MRCR", MATRIX_REGS->MATRIX_MRCR, MATRIX_RCB_CPU, 8);
    /* Address 0 through a pointer the compiler cannot see as null */
    __asm volatile("" : "=r"(zero) : "0"(0U));
    put_checked("VEC0", *(volatile uint32_t *)zero, exception_table[0],
                8);
    console_puts("\r\n");
}

/* Identity: DBGU_CIDR and EXID, the core's MIDR */
void report_identity(void)
{
    uint32_t cidr = DBGU_REGS->DBGU_CIDR, midr;

    console_puts("dbgu: CIDR=0x");
    console_put_hex(cidr, 8);
    if ((cidr & BOARD_CIDR_MASK) != BOARD_CIDR) {
        console_puts(BOARD_DID_EXPECTED);
        failures++;
    }
    console_puts(" EXID=0x");
    console_put_hex(DBGU_REGS->DBGU_EXID, 8);
    console_puts("\r\n");

    __asm volatile("mrc p15, 0, %0, c0, c0, 0" : "=r"(midr));
    console_puts("cp15: MIDR=0x");
    console_put_hex(midr, 8);
    console_puts("\r\n");
}

/*
 * Milliseconds from the PIT, with SysTick's COUNTFLAG contract (src/util.c):
 * true when at least one period ended since the last call. PITS says so,
 * and reading PIT_PIVR clears it with PICNT.
 */
void systick_start(void)
{
    (void)PIT_REGS->PIT_PIVR;
    PIT_REGS->PIT_MR = PIT_MR_PIV(PIT_PIV_1MS) | PIT_MR_PITEN_Msk;
}

bool systick_ms_elapsed(void)
{
    if ((PIT_REGS->PIT_SR & PIT_SR_PITS_Msk) == 0U) {
        return false;
    }
    (void)PIT_REGS->PIT_PIVR;
    return true;
}

void delay_us(uint32_t us)
{
    uint32_t ticks = us * (MCK_HZ / 16U / 1000000U);
    uint32_t period = PIT_PIV_1MS + 1U;
    uint32_t last = PIT_REGS->PIT_PIIR & PIT_PIIR_CPIV_Msk, elapsed = 0;

    while (elapsed < ticks) {
        uint32_t now = PIT_REGS->PIT_PIIR & PIT_PIIR_CPIV_Msk;

        elapsed += (now - last + period) % period;
        last = now;
    }
}

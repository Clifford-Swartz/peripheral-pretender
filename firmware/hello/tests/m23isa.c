/*
 * Armv8-M Baseline on the Cortex-M23: what the core has and what it lacks.
 *
 * Has: Thumb-1 and MOVW, MOVT, B.W, CBZ, CBNZ, SDIV, UDIV, the exclusives,
 * load-acquire and store-release, TT (Arm DUI 1095A table 3-1, and what
 * arm-none-eabi-as takes for -march=armv8-m.base). Lacks the Main Extension:
 * each encoding below is what the assembler takes for armv8-m.main and
 * refuses for armv8-m.base, and must UNDEF. Without the Main Extension a
 * fault is a HardFault (DUI 1095A 2.4). Unaligned accesses fault too (3.3.5).
 * Two priority bits (DS60001513J, DS60001615L), the chip's MPU regions,
 * CCR.UNALIGN_TRP reads 1 and DIV_0_TRP 0 (DUI 1095A table 4-17).
 *
 * The handler steps over the faulting instruction, so each attempt counts
 * one fault. r0-r2 point at a scratch word: an instruction that wrongly ran
 * touches memory that exists, and is seen as "no fault", not as another
 * fault in its place.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "check.h"
#include "console.h"
#include "sys_init.h"
#include "util.h"

static volatile uint32_t faults;
static volatile uint32_t skip;
/* Alone in its 32 bytes: the MPU test makes exactly this block read-only */
static uint32_t scratch[8] __attribute__((aligned(32)));

void hard_fault_c(uint32_t *frame)
{
    faults++;
    frame[6] += skip;
}

void HardFault_Handler(void) __attribute__((naked));
void HardFault_Handler(void)
{
    __asm volatile(
        "movs r0, #4\n"
        "mov r1, lr\n"
        "tst r0, r1\n"
        "beq 1f\n"
        "mrs r0, psp\n"
        "b 2f\n"
        "1: mrs r0, msp\n"
        "2: ldr r2, =hard_fault_c\n"
        "bx r2\n");
}

#define SETUP   "mov r0, %0\nmov r1, %0\nmov r2, %0\n"
#define CLOBBER "r0", "r1", "r2", "r3", "memory", "cc"

/* 32-bit encoding that must fault */
#define UNDEF32(name, enc) do { \
    uint32_t before = faults; \
    skip = 4; \
    __asm volatile(SETUP ".inst.w " #enc "\n" : : "r" (scratch) : CLOBBER); \
    console_puts(" " name); \
    put_range("", faults - before, 1, 1, 2); \
} while (0)

/* 16-bit encoding that must fault */
#define UNDEF16(name, enc) do { \
    uint32_t before = faults; \
    skip = 2; \
    __asm volatile(SETUP ".inst.n " #enc "\n" : : "r" (scratch) : CLOBBER); \
    console_puts(" " name); \
    put_range("", faults - before, 1, 1, 2); \
} while (0)

static void main_extension_undefs(void)
{
    console_puts("load/store:");
    UNDEF32("ldr.w", 0xf8d10000);
    UNDEF32("str.w", 0xf8c10000);
    UNDEF32("ldrd", 0xe9d20100);
    UNDEF32("strd", 0xe9c20100);
    UNDEF32("ldm.w", 0xe8900006);
    UNDEF32("push.w", 0xe92d0006);
    UNDEF32("pld", 0xf890f000);
    end_line();

    console_puts("data:");
    UNDEF32("add.w", 0xeb010002);
    UNDEF32("mul.w", 0xfb01f002);
    UNDEF32("mla", 0xfb012003);
    UNDEF32("smull", 0xfb820103);
    UNDEF32("umull", 0xfba20103);
    UNDEF32("ubfx", 0xf3c10041);
    UNDEF32("bfi", 0xf3610042);
    UNDEF32("clz", 0xfab1f081);
    UNDEF32("rbit", 0xfa91f0a1);
    UNDEF32("ssat", 0xf3010000);
    end_line();

    console_puts("control:");
    UNDEF32("beq.w", 0xf0008000);
    UNDEF32("nop.w", 0xf3af8000);
    UNDEF16("it", 0xbf08);
    end_line();
}

static void divide(void)
{
    volatile int32_t a = -100, b = 7, zero = 0, min = INT32_MIN, m1 = -1;
    volatile uint32_t ua = 0xF0000000U, ub = 3;

    console_puts("divide:");
    put_range("sdiv", (uint32_t)(a / b), (uint32_t)-14, (uint32_t)-14, 8);
    put_range("udiv", ua / ub, 0x50000000U, 0x50000000U, 8);
    /* Division by zero gives 0: there is no DIV_0_TRP to set */
    put_range("sdiv0", (uint32_t)(a / zero), 0, 0, 8);
    put_range("over", (uint32_t)(min / m1), 0x80000000U, 0x80000000U, 8);
    end_line();
}

static void wide(void)
{
    uint32_t v, taken = 0;

    __asm volatile("movw %0, #0x5678\nmovt %0, #0x1234\n" : "=r" (v));
    __asm volatile(".syntax unified\nb.w 1f\nmovs %0, #1\n1:\n.syntax divided\n" : "+l" (taken) : : "cc");
    console_puts("wide:");
    put_range("movw/movt", v, 0x12345678U, 0x12345678U, 8);
    put_range("b.w", taken, 0, 0, 2);
    end_line();
}

static void exclusives(void)
{
    uint32_t v, st;
    volatile uint32_t *p = &scratch[1];

    *p = 0x11U;
    __asm volatile("ldrex %0, [%2]\nstrex %1, %3, [%2]\n"
                   : "=&r" (v), "=&r" (st) : "r" (p), "r" (0x22U) : "memory");
    console_puts("exclusive:");
    put_range("ldrex", v, 0x11U, 0x11U, 2);
    put_range("strex", st, 0, 0, 1);
    put_range("mem", *p, 0x22U, 0x22U, 2);
    /* No monitor held: the store fails and writes nothing */
    __asm volatile("clrex\nstrex %0, %2, [%1]\n"
                   : "=&r" (st) : "r" (p), "r" (0x33U) : "memory");
    put_range("nomon", st, 1, 1, 1);
    put_range("mem", *p, 0x22U, 0x22U, 2);
    __asm volatile("ldaex %0, [%2]\nstlex %1, %3, [%2]\n"
                   : "=&r" (v), "=&r" (st) : "r" (p), "r" (0x44U) : "memory");
    put_range("ldaex", v, 0x22U, 0x22U, 2);
    put_range("stlex", st, 0, 0, 1);
    __asm volatile("lda %0, [%1]\n" : "=r" (v) : "r" (p) : "memory");
    put_range("lda", v, 0x44U, 0x44U, 2);
    __asm volatile("stl %1, [%0]\n" : : "r" (p), "r" (0x55U) : "memory");
    put_range("stl", *p, 0x55U, 0x55U, 2);
    end_line();
}

static void system_registers(void)
{
    uint32_t before;

    console_puts("nvic:");
    NVIC->IPR[0] = 0xFFFFFFFFU;
    put_range("ipr", NVIC->IPR[0], 0xC0C0C0C0U, 0xC0C0C0C0U, 8);
    NVIC->IPR[0] = 0U;
    /* No PRIGROUP without the Main Extension */
    SCB->AIRCR = (0x05FAU << 16) | (5U << 8);
    put_range("prigroup", (SCB->AIRCR >> 8) & 7U, 0, 0, 1);
    end_line();

    console_puts("scb:");
    put_range("ccr", SCB->CCR & 0x18U, 0x08U, 0x08U, 2);
    put_range("mpu", (MPU->TYPE >> 8) & 0xFFU, BOARD_MPU_REGIONS,
              BOARD_MPU_REGIONS, 2);
    end_line();

    /* A word load from an odd address */
    before = faults;
    skip = 2;
    __asm volatile(".syntax unified\nmov r1, %0\nadds r1, #1\nldr r0, [r1]\n"
                   ".syntax divided\n"
                   : : "r" (scratch) : "r0", "r1", "memory", "cc");
    console_puts("unaligned:");
    put_range("ldr", faults - before, 1, 1, 2);
    end_line();
}

/*
 * PMSAv8: a read-only region of one 32-byte block on the default map. RLAR
 * names the last block of the region, so limit == base here. The checks wait
 * until the MPU is off, as nothing else may be written meanwhile.
 */
static void mpu_region(void)
{
    uint32_t base = (uint32_t)scratch, before = faults;
    uint32_t stored, loaded;

    ARM_MPU_SetMemAttr(0U, 0x44U);
    skip = 2;
    MPU->RNR = 0U;
    MPU->RBAR = base | (3U << 1) | 1U;  /* AP read-only, any, XN */
    MPU->RLAR = base | 1U;              /* limit, AttrIndx 0, enable */
    MPU->CTRL = MPU_CTRL_PRIVDEFENA_Msk | MPU_CTRL_ENABLE_Msk;
    __DSB();
    __ISB();

    __asm volatile(".syntax unified\nmov r1, %0\nmovs r0, #0\nstr r0, [r1]\n"
                   ".syntax divided\n"
                   : : "r" (scratch) : "r0", "r1", "memory");
    stored = faults - before;
    before = faults;
    (void)*(volatile uint32_t *)scratch;
    loaded = faults - before;

    MPU->CTRL = 0U;
    __DSB();
    __ISB();

    console_puts("mpu:");
    put_range("store", stored, 1, 1, 2);
    put_range("load", loaded, 0, 0, 2);
    end_line();
}

int main(void)
{
    sys_initialize();
    console_puts("m23isa\r\n");
    main_extension_undefs();
    divide();
    wide();
    exclusives();
    system_registers();
    mpu_region();
    test_exit();
    return 0;
}

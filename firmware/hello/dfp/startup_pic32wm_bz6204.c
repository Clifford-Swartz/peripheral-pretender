/*
 * GCC startup file for PIC32WM_BZ6204
 *
 * Copyright (c) 2026 Microchip Technology Inc. and its subsidiaries.
 *
 * SPDX-License-Identifier: Apache-2.0
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   https://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 *
 */

#include <stdint.h>
#include <stdbool.h>

#include "pic32wm_bz6204.h"

/* Initialize segments */
extern uint32_t _sfixed;
extern uint32_t _efixed;
extern uint32_t _etext;
extern uint32_t _srelocate;
extern uint32_t _erelocate;
extern uint32_t _szero;
extern uint32_t _ezero;
extern uint32_t _sstack;
extern uint32_t _estack;

/* Optional application-provided functions */
extern void __attribute__((weak)) _on_reset(void);
extern void __attribute__((weak)) _on_bootstrap(void);
extern void __attribute__((weak)) _on_exit(void);


/*
 * =============================================================================
 * TCM (Tightly Coupled Memory) Initialization — GCC / IAR / ARMCC
 * =============================================================================
 * Provides TCM_Enable() and TCM_Disable() using the standard CMSIS SCB
 * registers SCB->ITCMCR / SCB->DTCMCR.  These registers are present on all
 * Cortex-M7 devices that have ITCM and/or DTCM.  The guard below uses the
 * CMSIS __ITCM_PRESENT / __DTCM_PRESENT feature macros so this file compiles
 * out completely on cores without TCM.
 *
 * ORDERING:
 *   TCM_Enable() MUST run in Reset_Handler BEFORE the .data copy and .bss
 *   zero, because linker sections (e.g. .text_tcm) may be placed in ITCM or
 *   DTCM and the first write to those regions must be to enabled RAM.
 *
 * CONTROL BITS (written together in TCM_Enable):
 *   EN    — brings the TCM online at its architecturally-defined address.
 *   RMW   — "Read-Modify-Write" for narrower-than-word stores.  With RMW set,
 *           byte and half-word writes go through the hardware RMW path so
 *           they behave like normal byte/half-word accesses; without RMW,
 *           narrower stores cannot be performed on ECC-protected TCM because
 *           the syndrome covers the whole word.
 *   RETEN — "Retention".  Holds TCM contents (and their ECC syndromes, where
 *           applicable) across low-power / sleep transitions instead of
 *           powering the RAM off.  Without RETEN, the TCM wakes up
 *           uninitialised and would need to be re-seeded.
 *
 * User override:
 *   Define __STARTUP_TCM_DISABLE on the compiler command line to skip the
 *   TCM_Enable() call in Reset_Handler entirely (e.g. for bootloaders that
 *   must not claim the TCM).
 *
 * MISRA C:2012: the write to SCB->ITCMCR / SCB->DTCMCR combines bit masks
 * from the CMSIS core header; the left-hand side is volatile so the
 * assignment is an I/O access in the MISRA sense.
 */

#if (__ITCM_PRESENT == 1) || (__DTCM_PRESENT == 1)

__STATIC_INLINE void TCM_Enable(void)
{
    __DSB();
    __ISB();
#if (__ITCM_PRESENT == 1)
    SCB->ITCMCR = (SCB_ITCMCR_EN_Msk | SCB_ITCMCR_RMW_Msk | SCB_ITCMCR_RETEN_Msk);
#endif
#if (__DTCM_PRESENT == 1)
    SCB->DTCMCR = (SCB_DTCMCR_EN_Msk | SCB_DTCMCR_RMW_Msk | SCB_DTCMCR_RETEN_Msk);
#endif
    __DSB();
    __ISB();
}

__STATIC_INLINE void TCM_Disable(void)
{
    __DSB();
    __ISB();
#if (__ITCM_PRESENT == 1)
    SCB->ITCMCR &= ~(uint32_t)SCB_ITCMCR_EN_Msk;
#endif
#if (__DTCM_PRESENT == 1)
    SCB->DTCMCR &= ~(uint32_t)SCB_DTCMCR_EN_Msk;
#endif
    __DSB();
    __ISB();
}

#endif /* (__ITCM_PRESENT == 1) || (__DTCM_PRESENT == 1) */

/*
 * =============================================================================
 * CMCC (Cortex-M Cache Controller) Configuration
 * =============================================================================
 * Configures the hardware cache controller present on a number of Cortex-M
 * devices where a fixed-size on-chip SRAM is shared between the cache and
 * the TCM: the larger the TCM, the smaller the cache, and vice-versa.  This
 * file picks the cache size that matches the TCM length the linker has been
 * told to reserve.
 *
 * ALGORITHM (per CMCC instance):
 *   1. If CMCC_SR.CSTS is already set, the cache is enabled — leave the
 *      current configuration in place (this short-circuits warm-reset paths
 *      where the first-boot code has already configured the cache).  On
 *      dual-CMCC devices each instance is wrapped in its own `do { ... }
 *      while (0)` block so that a warm CMCC0 does not skip CMCC1.
 *   2. Clear CMCC_CTRL.CEN to place the cache in a known disabled state; a
 *      disabled cache is required before CMCC_CFG may be reprogrammed.
 *   3. Select a cache size via CMCC_CFG.CSIZESW, derived at compile time
 *      from __STARTUP_<tcm>_LENGTH (the linker script exposes this as 0
 *      when no TCM is reserved, so by default the full SRAM becomes cache).
 *   4. Re-enable the cache by writing CMCC_CTRL.CEN, unless the TCM length
 *      consumes the entire SRAM (in which case the cache is intentionally
 *      left disabled).
 *
 * LENGTH MACROS (from the linker script, default 0):
 *   __STARTUP_TCM_LENGTH    — single-CMCC devices
 *   __STARTUP_ITCM_LENGTH   — dual-CMCC devices (CMCC0 side, ITCM)
 *   __STARTUP_DTCM_LENGTH   — dual-CMCC devices (CMCC1 side, DTCM)
 * Override these on the compiler command line or in the linker script to
 * split the SRAM between cache and TCM.
 *
 * CALL SITE:
 *   CMCC_Configure() is called from SystemInit(), which runs after the
 *   core-level initialisation in Reset_Handler.  The cache is therefore
 *   available from the start of main().
 *
 * REGISTER-LEVEL COMPATIBILITY:
 *   CMCC v6 names the config bit-field CMCC_CFG_CSIZESW; CMCC v7 renames
 *   the same field to CMCC_CFG_PRGCSIZE.  The shim below aliases the v7
 *   macro onto the v6 name so the rest of the file uses one form.
 *
 * MISRA C:2012:
 *   - Rule 11.3 / 11.6: pointers to the CMCC register block come from the
 *     device header (e.g. CMCC_REGS) and are treated here as opaque MMIO.
 *   - Rule 15.5 (single point of exit): the per-instance `do { ... } while
 *     (0)` block uses `break` (not `return`) to short-circuit the
 *     "cache already on, leave it alone" case, so that on dual-CMCC devices
 *     the second instance is still configured when the first is already on.
 */

/* Compatibility shim: CMCC v6 uses CMCC_CFG_CSIZESW, v7 uses CMCC_CFG_PRGCSIZE */
#if !defined(CMCC_CFG_CSIZESW) && defined(CMCC_CFG_PRGCSIZE)
#define CMCC_CFG_CSIZESW CMCC_CFG_PRGCSIZE
#endif

#if !defined(CMCC_CFG_CSIZESW_CONF_CSIZE_1KB_Val)
#define   CMCC_CFG_CSIZESW_CONF_CSIZE_1KB_Val _UINT32_(0x0)
#endif
#if !defined(CMCC_CFG_CSIZESW_CONF_CSIZE_2KB_Val)
#define   CMCC_CFG_CSIZESW_CONF_CSIZE_2KB_Val _UINT32_(0x1)
#endif
#if !defined(CMCC_CFG_CSIZESW_CONF_CSIZE_4KB_Val)
#define   CMCC_CFG_CSIZESW_CONF_CSIZE_4KB_Val _UINT32_(0x2)
#endif
#if !defined(CMCC_CFG_CSIZESW_CONF_CSIZE_8KB_Val)
#define   CMCC_CFG_CSIZESW_CONF_CSIZE_8KB_Val _UINT32_(0x3)
#endif
#if !defined(CMCC_CFG_CSIZESW_CONF_CSIZE_16KB_Val)
#define   CMCC_CFG_CSIZESW_CONF_CSIZE_16KB_Val _UINT32_(0x4)
#endif
#if !defined(CMCC_CFG_CSIZESW_CONF_CSIZE_32KB_Val)
#define   CMCC_CFG_CSIZESW_CONF_CSIZE_32KB_Val _UINT32_(0x5)
#endif
#if !defined(CMCC_CFG_CSIZESW_CONF_CSIZE_64KB_Val)
#define   CMCC_CFG_CSIZESW_CONF_CSIZE_64KB_Val _UINT32_(0x6)
#endif

__STATIC_INLINE void CMCC_Configure(void)
{

#if defined(CMCC_REGS) && defined(CMCC_SR_CSTS_Msk)
    /* Per-instance `do { ... } while (0)` so that a warm cache on one CMCC
     * instance does not short-circuit configuration of any sibling instance.
     * MISRA-C:2012 Rule 15.5 deviation: `break` is used as a single early
     * exit to keep the body flat instead of nesting the remainder in an
     * else-branch. */
    do {
    /* If the cache is already enabled (warm reset / pre-configured by a
     * bootloader), leave the existing configuration untouched. */
    if (CMCC_REGS->CMCC_SR & CMCC_SR_CSTS_Msk) {
        break;
    }

    /* Disable the cache so that CMCC_CFG may be reprogrammed.  Per the CMCC
     * DOS, CMCC_CFG is read-only while the cache is enabled. */
    CMCC_REGS->CMCC_CTRL &= ~(CMCC_CTRL_CEN_Msk);

    /* Select the cache size based on the TCM length the linker script has
     * reserved.  The chain below expands to:
     *
     *     #if   __STARTUP_<tcm>_LENGTH == <size_0>  -> cache = MAX - <size_0>
     *     #elif __STARTUP_<tcm>_LENGTH == <size_1>  -> cache = MAX - <size_1>
     *     ...
     *     #elif __STARTUP_<tcm>_LENGTH == <size_N>  -> (all SRAM used as TCM;
     *                                                   no cache configured,
     *                                                   CEN remains cleared)
     *     #else                                     -> __STARTUP_<tcm>_LENGTH
     *                                                   is 0, undefined, or
     *                                                   not one of the listed
     *                                                   sizes -> default to
     *                                                   the maximum cache. */
#if (__STARTUP_TCM_LENGTH == 0x800)
    CMCC_REGS->CMCC_CFG = CMCC_CFG_CSIZESW(CMCC_CFG_CSIZESW_CONF_CSIZE_2KB_Val);
    CMCC_REGS->CMCC_CTRL |= CMCC_CTRL_CEN_Msk;
#elif (__STARTUP_TCM_LENGTH == 0xC00)
    CMCC_REGS->CMCC_CFG = CMCC_CFG_CSIZESW(CMCC_CFG_CSIZESW_CONF_CSIZE_1KB_Val);
    CMCC_REGS->CMCC_CTRL |= CMCC_CTRL_CEN_Msk;
#elif (__STARTUP_TCM_LENGTH == 0x1000)
    /* TCM consumes all of the shared SRAM -- no room for cache, leave CEN cleared. */
#else
    /* __STARTUP_TCM_LENGTH is 0, undefined, or not one of the listed
     * sizes -- default to the maximum cache size (no TCM reserved). */
    CMCC_REGS->CMCC_CFG = CMCC_CFG_CSIZESW(CMCC_CFG_CSIZESW_CONF_CSIZE_4KB_Val);
    CMCC_REGS->CMCC_CTRL |= CMCC_CTRL_CEN_Msk;
#endif
    } while (0);

#else /* CMCC_REGS */
    #warning "Failed to configure CMCC for this device"
#endif /* CMCC_REGS */

}

/** \cond DOXYGEN_SHOULD_SKIP_THIS */
int main(void);
/** \endcond */

/**
 * \brief Initialize the relocate (.data) segment and clear the zero (.bss)
 * segment using inline assembly that performs explicit 32-bit word
 * (ldr/str) accesses.
 *
 * This is written in assembly on purpose: a hand-written C loop can be
 * recognized by the compiler's loop-idiom optimizer
 * (-ftree-loop-distribute-patterns) and rewritten into a call to
 * memcpy()/memset(), which may use 8-bit accesses. Some init memory
 * (e.g. ECC-protected RAM) only tolerates 32-bit accesses, so the copy
 * must stay word-sized at every optimization level. Inline asm cannot
 * be turned into a libcall, so this holds for -O0..-O3/-Os and LTO
 * without relying on any build flag or function attribute.
 *
 * The sequence avoids post-indexed ldr/str so that a single block works
 * on every Cortex-M variant, including ARMv6-M (Cortex-M0/M0+/M23).
 */
static inline void startup_memory_init(void)
{
        /*
         * Initialize the relocate (.data) segment and clear the zero (.bss)
         * segment using inline assembly that performs explicit 32-bit word
         * (ldr/str) accesses.
         *
         * This is written in assembly on purpose: a hand-written C loop can be
         * recognized by the compiler's loop-idiom optimizer
         * (-ftree-loop-distribute-patterns) and rewritten into a call to
         * memcpy()/memset(), which may use 8-bit accesses. Some init memory
         * (e.g. ECC-protected RAM) only tolerates 32-bit accesses, so the copy
         * must stay word-sized at every optimization level. Inline asm cannot
         * be turned into a libcall, so this holds for -O0..-O3/-Os and LTO
         * without relying on any build flag or function attribute.
         *
         * The sequence avoids post-indexed ldr/str so that a single block works
         * on every Cortex-M variant, including ARMv6-M (Cortex-M0/M0+/M23).
         */
        __asm__ volatile (
                /*
                 * Force unified assembler syntax: the compiler emits inline asm
                 * under '.syntax divided', where the three-operand 'adds rd, rn,
                 * #imm' form is rejected as "not supported in Thumb16 mode" on
                 * ARMv6-M (Cortex-M0/M0+/M23). Unified syntax is valid on every
                 * Cortex-M core and the compiler restores '.syntax unified' after
                 * this block, so no restore is needed here.
                 */
                ".syntax unified       \n"
                /* Copy the relocate (.data) segment as 32-bit words. */
                "ldr  r0, =_etext      \n" /* source start            */
                "ldr  r1, =_srelocate  \n" /* destination start       */
                "ldr  r2, =_erelocate  \n" /* destination end         */
                "cmp  r0, r1           \n"
                "beq  2f               \n" /* skip copy if src == dst */
                "1:                    \n"
                "cmp  r1, r2           \n"
                "bhs  2f               \n"
                "ldr  r3, [r0]         \n"
                "str  r3, [r1]         \n"
                "adds r0, r0, #4       \n"
                "adds r1, r1, #4       \n"
                "b    1b               \n"
                "2:                    \n"
                /* Clear the zero (.bss) segment as 32-bit words. */
                "ldr  r1, =_szero      \n" /* destination start       */
                "ldr  r2, =_ezero      \n" /* destination end         */
                "movs r3, #0           \n"
                "3:                    \n"
                "cmp  r1, r2           \n"
                "bhs  4f               \n"
                "str  r3, [r1]         \n"
                "adds r1, r1, #4       \n"
                "b    3b               \n"
                "4:                    \n"
                ::: "r0", "r1", "r2", "r3", "cc", "memory"
        );
}

void __libc_init_array(void);

/* Reset handler */
void Reset_Handler(void);

/* Default empty handler */
void Default_Handler(void);

/* Cortex-M4 core handlers */
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wdeprecated-declarations"
void NonMaskableInt_Handler         (void) __attribute__ ((weak, alias("Default_Handler"))); /* Legacy handler name */
void NMI_Handler                    (void);
void MemoryManagement_Handler       (void) __attribute__ ((weak, alias("Default_Handler"))); /* Legacy handler name */
void MemManage_Handler              (void);
void SVCall_Handler                 (void) __attribute__ ((weak, alias("Default_Handler"))); /* Legacy handler name */
void SVC_Handler                    (void);
void DebugMonitor_Handler           (void) __attribute__ ((weak, alias("Default_Handler"))); /* Legacy handler name */
void DebugMon_Handler               (void);

/* Trampoline functions for backward compatibility */
void __attribute__ ((weak)) NMI_Handler(void) {
    NonMaskableInt_Handler();
}
void __attribute__ ((weak)) MemManage_Handler(void) {
    MemoryManagement_Handler();
}
void __attribute__ ((weak)) SVC_Handler(void) {
    SVCall_Handler();
}
void __attribute__ ((weak)) DebugMon_Handler(void) {
    DebugMonitor_Handler();
}
#pragma GCC diagnostic pop /* -Wdeprecated-declarations */

void HardFault_Handler              (void) __attribute__ ((weak, alias("Default_Handler")));
void BusFault_Handler               (void) __attribute__ ((weak, alias("Default_Handler")));
void UsageFault_Handler             (void) __attribute__ ((weak, alias("Default_Handler")));
void PendSV_Handler                 (void) __attribute__ ((weak, alias("Default_Handler")));
void SysTick_Handler                (void) __attribute__ ((weak, alias("Default_Handler")));

/* Peripherals handlers */
void RTC_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EIC_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void FREQM_Handler                  ( void ) __attribute__ ((weak, alias("Default_Handler")));
void NVM_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void CHANGE_NOTICE_A_Handler        ( void ) __attribute__ ((weak, alias("Default_Handler")));
void CHANGE_NOTICE_B_Handler        ( void ) __attribute__ ((weak, alias("Default_Handler")));
void CHANGE_NOTICE_C_Handler        ( void ) __attribute__ ((weak, alias("Default_Handler")));
void CHANGE_NOTICE_D_Handler        ( void ) __attribute__ ((weak, alias("Default_Handler")));
void CHANGE_NOTICE_E_Handler        ( void ) __attribute__ ((weak, alias("Default_Handler")));
void DMAC_0_3_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void DMAC_4_15_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EVSYS_0_3_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EVSYS_4_11_Handler             ( void ) __attribute__ ((weak, alias("Default_Handler")));
void PAC_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void RAMECC_Handler                 ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM0_Handler                ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM1_Handler                ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM2_Handler                ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM3_Handler                ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM4_Handler                ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM5_Handler                ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM6_Handler                ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC0_Handler                   ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC1_Handler                   ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC2_Handler                   ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TC0_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TC1_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TC2_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TC3_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TC4_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TC5_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TC6_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TC7_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TC8_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TC9_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void ADCHS_IRQ_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void ADCHS_FAULT_Handler            ( void ) __attribute__ ((weak, alias("Default_Handler")));
void ADCHS_FCC_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void ADCHS_BGVR_RDY_Handler         ( void ) __attribute__ ((weak, alias("Default_Handler")));
void AC_Handler                     ( void ) __attribute__ ((weak, alias("Default_Handler")));
void CRYPTO_0_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void CRYPTO_1_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void QSPI_Handler                   ( void ) __attribute__ ((weak, alias("Default_Handler")));
void ZB_INT0_Handler                ( void ) __attribute__ ((weak, alias("Default_Handler")));
void BT_INT0_Handler                ( void ) __attribute__ ((weak, alias("Default_Handler")));
void BT_INT1_Handler                ( void ) __attribute__ ((weak, alias("Default_Handler")));
void ARBITER_Handler                ( void ) __attribute__ ((weak, alias("Default_Handler")));
void CLKI_WAKEUP_NMI_Handler        ( void ) __attribute__ ((weak, alias("Default_Handler")));
void CVD_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void CRYPTO_2_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void QEI_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void CAN0_Handler                   ( void ) __attribute__ ((weak, alias("Default_Handler")));
void CAN1_Handler                   ( void ) __attribute__ ((weak, alias("Default_Handler")));
void ETH_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void USB_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void PLL_LOCK_BOOT_Handler          ( void ) __attribute__ ((weak, alias("Default_Handler")));
void PLL_LOCK_USER_Handler          ( void ) __attribute__ ((weak, alias("Default_Handler")));
void BT_LC_Handler                  ( void ) __attribute__ ((weak, alias("Default_Handler")));

/* Exception Table */
__attribute__ ((section(".vectors")))
const DeviceVectors exception_table = {

        /* Configure Initial Stack Pointer, using linker-generated symbols */
        .pvStack = (void*) (&_estack),



        .pfnReset_Handler              = (void*) Reset_Handler,
        .pfnNMI_Handler                = (void*) NMI_Handler,
        .pfnHardFault_Handler          = (void*) HardFault_Handler,
        .pfnMemManage_Handler          = (void*) MemManage_Handler,
        .pfnBusFault_Handler           = (void*) BusFault_Handler,
        .pfnUsageFault_Handler         = (void*) UsageFault_Handler,
        .pvReservedC9                  = (void*) (0UL), /* Reserved */
        .pvReservedC8                  = (void*) (0UL), /* Reserved */
        .pvReservedC7                  = (void*) (0UL), /* Reserved */
        .pvReservedC6                  = (void*) (0UL), /* Reserved */
        .pfnSVC_Handler                = (void*) SVC_Handler,
        .pfnDebugMon_Handler           = (void*) DebugMon_Handler,
        .pvReservedC3                  = (void*) (0UL), /* Reserved */
        .pfnPendSV_Handler             = (void*) PendSV_Handler,
        .pfnSysTick_Handler            = (void*) SysTick_Handler,

        /* Configurable interrupts */
        .pfnRTC_Handler                = (void*) RTC_Handler,    /* 0  Real-Time Counter */
        .pfnEIC_Handler                = (void*) EIC_Handler,    /* 1  External Interrupt Controller */
        .pfnFREQM_Handler              = (void*) FREQM_Handler,  /* 2  Frequency Meter */
        .pfnNVM_Handler                = (void*) NVM_Handler,    /* 3  flash controller */
        .pfnCHANGE_NOTICE_A_Handler    = (void*) CHANGE_NOTICE_A_Handler, /* 4  GPIO */
        .pfnCHANGE_NOTICE_B_Handler    = (void*) CHANGE_NOTICE_B_Handler, /* 5  GPIO */
        .pfnCHANGE_NOTICE_C_Handler    = (void*) CHANGE_NOTICE_C_Handler, /* 6  GPIO */
        .pfnCHANGE_NOTICE_D_Handler    = (void*) CHANGE_NOTICE_D_Handler, /* 7  GPIO */
        .pfnCHANGE_NOTICE_E_Handler    = (void*) CHANGE_NOTICE_E_Handler, /* 8  GPIO */
        .pfnDMAC_0_3_Handler           = (void*) DMAC_0_3_Handler, /* 9  Direct Memory Access Controller */
        .pfnDMAC_4_15_Handler          = (void*) DMAC_4_15_Handler, /* 10 Direct Memory Access Controller */
        .pfnEVSYS_0_3_Handler          = (void*) EVSYS_0_3_Handler, /* 11 Event System Interface */
        .pfnEVSYS_4_11_Handler         = (void*) EVSYS_4_11_Handler, /* 12 Event System Interface */
        .pfnPAC_Handler                = (void*) PAC_Handler,    /* 13 Peripheral Access Controller */
        .pfnRAMECC_Handler             = (void*) RAMECC_Handler, /* 14 RAM ECC */
        .pfnSERCOM0_Handler            = (void*) SERCOM0_Handler, /* 15 Serial Communication Interface */
        .pfnSERCOM1_Handler            = (void*) SERCOM1_Handler, /* 16 Serial Communication Interface */
        .pfnSERCOM2_Handler            = (void*) SERCOM2_Handler, /* 17 Serial Communication Interface */
        .pfnSERCOM3_Handler            = (void*) SERCOM3_Handler, /* 18 Serial Communication Interface */
        .pfnSERCOM4_Handler            = (void*) SERCOM4_Handler, /* 19 Serial Communication Interface */
        .pfnSERCOM5_Handler            = (void*) SERCOM5_Handler, /* 20 Serial Communication Interface */
        .pfnSERCOM6_Handler            = (void*) SERCOM6_Handler, /* 21 Serial Communication Interface */
        .pfnTCC0_Handler               = (void*) TCC0_Handler,   /* 22 Timer Counter Control */
        .pfnTCC1_Handler               = (void*) TCC1_Handler,   /* 23 Timer Counter Control */
        .pfnTCC2_Handler               = (void*) TCC2_Handler,   /* 24 Timer Counter Control */
        .pfnTC0_Handler                = (void*) TC0_Handler,    /* 25 Basic Timer Counter */
        .pfnTC1_Handler                = (void*) TC1_Handler,    /* 26 Basic Timer Counter */
        .pfnTC2_Handler                = (void*) TC2_Handler,    /* 27 Basic Timer Counter */
        .pfnTC3_Handler                = (void*) TC3_Handler,    /* 28 Basic Timer Counter */
        .pfnTC4_Handler                = (void*) TC4_Handler,    /* 29 Basic Timer Counter */
        .pfnTC5_Handler                = (void*) TC5_Handler,    /* 30 Basic Timer Counter */
        .pfnTC6_Handler                = (void*) TC6_Handler,    /* 31 Basic Timer Counter */
        .pfnTC7_Handler                = (void*) TC7_Handler,    /* 32 Basic Timer Counter */
        .pfnTC8_Handler                = (void*) TC8_Handler,    /* 33 Basic Timer Counter */
        .pfnTC9_Handler                = (void*) TC9_Handler,    /* 34 Basic Timer Counter */
        .pfnADCHS_IRQ_Handler          = (void*) ADCHS_IRQ_Handler, /* 35 12-bit Analog to Digital Converter */
        .pfnADCHS_FAULT_Handler        = (void*) ADCHS_FAULT_Handler, /* 36 12-bit Analog to Digital Converter */
        .pfnADCHS_FCC_Handler          = (void*) ADCHS_FCC_Handler, /* 37 12-bit Analog to Digital Converter */
        .pfnADCHS_BGVR_RDY_Handler     = (void*) ADCHS_BGVR_RDY_Handler, /* 38 12-bit Analog to Digital Converter */
        .pfnAC_Handler                 = (void*) AC_Handler,     /* 39 Analog Comparators */
        .pfnCRYPTO_0_Handler           = (void*) CRYPTO_0_Handler, /* 40  */
        .pfnCRYPTO_1_Handler           = (void*) CRYPTO_1_Handler, /* 41  */
        .pfnQSPI_Handler               = (void*) QSPI_Handler,   /* 42 Quad SPI interface */
        .pfnZB_INT0_Handler            = (void*) ZB_INT0_Handler, /* 43 ZigBee MAC DOS */
        .pfnBT_INT0_Handler            = (void*) BT_INT0_Handler, /* 44 BLE */
        .pfnBT_INT1_Handler            = (void*) BT_INT1_Handler, /* 45 BLE */
        .pfnARBITER_Handler            = (void*) ARBITER_Handler, /* 46 Radio Arbiter */
        .pfnCLKI_WAKEUP_NMI_Handler    = (void*) CLKI_WAKEUP_NMI_Handler, /* 47 BLE */
        .pfnCVD_Handler                = (void*) CVD_Handler,    /* 48 Hardware CVD Controller Macro */
        .pfnCRYPTO_2_Handler           = (void*) CRYPTO_2_Handler, /* 49  */
        .pfnQEI_Handler                = (void*) QEI_Handler,    /* 50  */
        .pfnCAN0_Handler               = (void*) CAN0_Handler,   /* 51 Control Area Network */
        .pfnCAN1_Handler               = (void*) CAN1_Handler,   /* 52 Control Area Network */
        .pfnETH_Handler                = (void*) ETH_Handler,    /* 53 Ethernet Controller */
        .pfnUSB_Handler                = (void*) USB_Handler,    /* 54 USB */
        .pfnPLL_LOCK_BOOT_Handler      = (void*) PLL_LOCK_BOOT_Handler, /* 55 BT ZB Subsystem */
        .pfnPLL_LOCK_USER_Handler      = (void*) PLL_LOCK_USER_Handler, /* 56 BT ZB Subsystem */
        .pfnBT_LC_Handler              = (void*) BT_LC_Handler   /* 57 BLE */
};

/**
 * \brief This is the code that gets called on processor reset.
 * To initialize the device, and call the main() routine.
 */
void Reset_Handler(void)
{
#if (__ITCM_PRESENT == 1) || (__DTCM_PRESENT == 1)
        /* Enable TCM before .data copy — linker may place sections in ITCM/DTCM */
#if !defined(__STARTUP_TCM_DISABLE)
        TCM_Enable();
#endif
#endif /* (__ITCM_PRESENT == 1) || (__DTCM_PRESENT == 1) */

        /* ECC RAM must be initialised before .bss zero-fill by C startup */
#if defined(TCMECC_REGS) && defined(TCMECC_CR_ENABLE_Msk)
        TCMECC_Initialize();
        FLEXRAM_EccInitialize();
#elif defined(DRMTCM_REGS)
        DRMTCM_RamInitialize();
#elif defined(MCRAMC_REGS) || defined(MCRAMC)
        MCRAMC_EccInitialize();
#endif

        /* Initialize .data and .bss using an assembly helper (MISRA Dir 4.3). */
        startup_memory_init();

#ifdef SCB_VTOR_TBLOFF_Msk
        /* Set the vector table base address */
        const uint32_t *pSrc = (uint32_t *) & _sfixed;
        SCB->VTOR = ((uint32_t) pSrc & SCB_VTOR_TBLOFF_Msk);
#endif

        /* Call the optional application-provided _on_reset() function. */
        if ((bool)_on_reset) {
                _on_reset();
        }

        /* Initialize the C library */
        __libc_init_array();

        /* Call the optional application-provided _on_bootstrap() function. */
        if ((bool)_on_bootstrap) {
                _on_bootstrap();
        }

        /* Branch to main function */
        (void)main();

        /* Call the optional application-provided _on_exit() function. */
        if ((bool)_on_exit) {
                _on_exit();
        } else {
                /* Infinite loop */
                while (true) {}
        }
}

/**
 * \brief Default interrupt handler for unused IRQs.
 */
void Default_Handler(void)
{
        while (true) {}
}

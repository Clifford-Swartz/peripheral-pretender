/*
 * GCC startup file for PIC32CM5112SG00100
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

#include "pic32cm5112sg00100.h"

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
 * ECC (Error Correcting Code) RAM Initialization — GCC / IAR / ARMCC
 * =============================================================================
 * ECC-protected RAM must be written before any read, so that every word has a
 * matching syndrome stored alongside its data.  Reading uninitialised RAM
 * would compute a syndrome from random bits and raise an uncorrectable-ECC
 * fault, so this code MUST run in Reset_Handler BEFORE the C library touches
 * RAM (i.e. before the .data copy and the .bss zero-fill, and before any
 * on-reset / low-level-init hook that might read RAM).
 *
 * Three independent init paths are provided, selected at compile time by
 * which peripheral register block the device header declares.  Feature
 * detection uses only symbols that the generated device header guarantees.
 * Devices without any ECC peripheral compile out all three paths.
 *
 *  1. TCMECC peripheral (guard: TCMECC_REGS && TCMECC_CR_ENABLE_Msk)
 *     - Dedicated TCM ECC controller with a per-chunk encoder/decoder enable.
 *     - An ECC line is 128 bytes; that is the natural write granularity at
 *       which a syndrome covers a complete line.  The sweep runs one chunk
 *       at a time using FPU VLDM/VSTM {d0-d15} (16 × 64 bits = 128 bytes).
 *     - Per chunk: disable ECC decode, read the chunk (tolerating whatever
 *       stale bits are in RAM), enable ECC encode, write the same bytes
 *       back.  The write-path now computes a valid syndrome for every line.
 *     - PLD prefetches the NEXT line in parallel with the current chunk's
 *       load, hiding memory latency.
 *     - After the TCM sweep, FLEXRAM_EccInitialize() applies the same chunk
 *       method to FlexRAM.
 *     - Cache is enabled for the sweep so that the read/write chunks benefit
 *       from the natural burst behaviour of the AHB bus master.
 *
 *  2. DRMTCM peripheral (guard: DRMTCM_REGS)
 *     - TCM/FlexRAM ECC that is always active — there is no per-chunk
 *       enable to toggle.  Writes always pass through the encoder, so a
 *       simple sweep of stores is enough to populate every syndrome.
 *     - Syndromes are computed per 64-bit word, so the sweep uses one
 *       64-bit store per word.
 *     - Three separate loops cover FlexRAM (optional via
 *       __STARTUP_ECC_START / __STARTUP_ECC_LEN), ITCM and DTCM.
 *
 *  3. MCRAMC peripheral (guard: MCRAMC_REGS || MCRAMC)
 *     - SRAM ECC that is always active (CTRLA.ENABLE is set at reset).
 *     - Syndromes are computed per 32-bit word; the sweep uses one 32-bit
 *       store per word over the ECC-protected SRAM region.
 *
 * User override macros (define on the compiler command line or via the
 * linker script):
 *   __STARTUP_ECC_START  — override the RAM base address for the sweep
 *   __STARTUP_ECC_LEN    — override the RAM byte length for the sweep
 *
 * MISRA C:2012 deviations (intentional, localised to this startup code):
 *   - Rule 11.6: casts from integer-valued ECC base macros (FLEXRAM_ADDR,
 *     ITCM_ADDR, DTCM_ADDR, DRAM_ADDR) to volatile pointers.  The address
 *     values originate in the device header and must be reached via MMIO.
 *   - Rule 18.4: pointer increment/compound-assign is used to sweep RAM.
 *     Array indexing is not applicable — the target is raw memory described
 *     only by a base address and length.
 */

/* -------------------------------------------------------------------------
 * TCMECC peripheral — per-chunk RMW over a 128-byte ECC line
 * ------------------------------------------------------------------------- */
#if defined(TCMECC_REGS) && defined(TCMECC_CR_ENABLE_Msk)

/* A TCMECC line is 128 bytes: 16 × 64-bit FPU registers.  VLDM / VSTM fill or
 * drain that many registers in one instruction, matching the hardware's ECC
 * granularity exactly. */
#define TCMECC_TRANSFER_CHUNK_SIZE (0x80U)

__STATIC_INLINE void TCMECC_Read_Chunk(uint32_t address)
{
    /* Load one 128-byte line into {d0-d15}; prefetch the next line so it is
     * already in the bus master's buffer when the next iteration starts. */
    __ASM volatile (
        "MOV  r8, %[addr]\n\t"
        "PLD  [r8, #0xC0]\n\t"
        "VLDM r8, {d0-d15}\n\t"
        : : [addr] "l" (address) : "r8"
    );
}

__STATIC_INLINE void TCMECC_Write_Chunk(uint32_t address)
{
    /* Store the 128 bytes currently in {d0-d15} back to RAM; with the TCMECC
     * encoder enabled, a valid syndrome is computed and stored for the line. */
    __ASM volatile (
        "MOV  r8, %[addr]\n\t"
        "VSTM r8, {d0-d15}\n\t"
        : : [addr] "l" (address) : "r8"
    );
}

/* Sweep one TCM region [addr, addr+size) one 128-byte ECC line at a time.
 *   1. Disable the TCMECC encoder/decoder so the read tolerates whatever
 *      bits happen to be in RAM (no uncorrectable fault on uninit data).
 *   2. Read the chunk into the FPU register file.
 *   3. Enable the TCMECC encoder; the subsequent write generates and stores
 *      a valid syndrome for the line.
 *   4. Barriers after every CR change ensure the enable/disable takes effect
 *      before the memory access it gates.
 */
static void TCMECC_InitOne(uint32_t addr, uint32_t size)
{
    uint32_t pTcm;
    for (pTcm = addr; pTcm < (addr + size); pTcm += TCMECC_TRANSFER_CHUNK_SIZE) {
        TCMECC_REGS->TCMECC_CR = 0U;                    /* ECC OFF for read  */
        __DSB();
        __ISB();
        TCMECC_Read_Chunk(pTcm);
        TCMECC_REGS->TCMECC_CR = TCMECC_CR_ENABLE_Msk;  /* ECC ON for write  */
        __DSB();
        __ISB();
        TCMECC_Write_Chunk(pTcm);
        __DSB();
        __ISB();
    }
}

__STATIC_INLINE void TCMECC_Initialize(void)
{
    __DSB();
    __ISB();

    /* Start with the TCMECC encoder/decoder disabled so the very first RAM
     * reads performed below do not fault on uninitialised data. */
    TCMECC_REGS->TCMECC_CR = 0U;
    __DSB();
    __ISB();

    /* Enable ITCM/DTCM without RMW or RETEN during the sweep.  RMW is only
     * needed for narrower-than-word host writes (which the sweep does not
     * perform); RETEN is set in the final step once ECC is valid. */
    SCB->ITCMCR = SCB_ITCMCR_EN_Msk;
    SCB->DTCMCR = SCB_DTCMCR_EN_Msk;
    __DSB();
    __ISB();

    /* Caches ON during the sweep: VLDM / VSTM become bursts across the bus
     * and each 128-byte line is touched once instead of word-by-word. */
    SCB_EnableICache();
    SCB_EnableDCache();

    TCMECC_InitOne(ITCM_ADDR, ITCM_SIZE);
    TCMECC_InitOne(DTCM_ADDR, DTCM_SIZE);

    SCB_DisableICache();
    SCB_DisableDCache();
    __DSB();
    __ISB();

    /* Now that every ECC line has a valid syndrome, switch the TCMs into
     * their run-time configuration (RMW + RETEN) and re-enable the encoder. */
    TCMECC_REGS->TCMECC_CR = 0U;
    SCB->ITCMCR = (SCB_ITCMCR_EN_Msk | SCB_ITCMCR_RMW_Msk | SCB_ITCMCR_RETEN_Msk);
    SCB->DTCMCR = (SCB_DTCMCR_EN_Msk | SCB_DTCMCR_RMW_Msk | SCB_DTCMCR_RETEN_Msk);
    __DSB();
    __ISB();
    TCMECC_REGS->TCMECC_CR = TCMECC_CR_ENABLE_Msk;
    __DSB();
    __ISB();
}

/* FlexRAM uses the same 128-byte RMW chunk method as the TCMs.  Because the
 * FlexRAM sweep runs after TCMECC_Initialize() has already re-enabled the
 * encoder, the per-chunk enable/disable dance is not repeated — each write
 * through the enabled encoder stores a valid syndrome on first touch.
 *
 * After the sweep, on devices that also expose a separate FLEXRAMECC error
 * controller (e.g. SAMRH707), its CR register is primed: the ONE bit must
 * be set for normal operation (hardware-mandated) and the latched fixable /
 * non-fixable error counters are reset so that post-sweep status reflects a
 * clean ECC state. FLEXRAMECC has no ENABLE bit — decoding is always on —
 * and its presence is detected via the FLEXRAMECC_REGS and
 * FLEXRAMECC_CR_ONE_Msk header symbols. */
__STATIC_INLINE void FLEXRAM_EccInitialize(void)
{
    uint32_t pFlexRam;
    __DSB();
    __ISB();
    for (pFlexRam = FLEXRAM_ADDR;
         pFlexRam < (FLEXRAM_ADDR + FlexRAM_SIZE);
         pFlexRam += TCMECC_TRANSFER_CHUNK_SIZE) {
        TCMECC_Read_Chunk(pFlexRam);
        __DSB();
        __ISB();
        TCMECC_Write_Chunk(pFlexRam);
        __DSB();
        __ISB();
    }
#if defined(FLEXRAMECC_REGS) && defined(FLEXRAMECC_CR_ONE_Msk)
    /* Set the mandatory ONE bit and clear any error counters latched during
     * the FlexRAM sweep so the application starts with a clean ECC state. */
    FLEXRAMECC_REGS->FLEXRAMECC_CR = FLEXRAMECC_CR_ONE_Msk
                                   | FLEXRAMECC_CR_RST_FIX_CPT_Msk
                                   | FLEXRAMECC_CR_RST_NOFIX_CPT_Msk;
#endif
    __DSB();
    __ISB();
}

#endif /* TCMECC_REGS */


/* -------------------------------------------------------------------------
 * DRMTCM peripheral — 64-bit sweep of FlexRAM, ITCM and DTCM
 * ------------------------------------------------------------------------- */
#if defined(DRMTCM_REGS)

#if defined(__STARTUP_ECC_START)
#define DRMTCM_ECC_START_ADDR  (__STARTUP_ECC_START)
#else
#define DRMTCM_ECC_START_ADDR  (FLEXRAM_ADDR)
#endif

#if defined(__STARTUP_ECC_LEN)
#define DRMTCM_ECC_INIT_LEN    (__STARTUP_ECC_LEN)
#else
#define DRMTCM_ECC_INIT_LEN    (FLEXRAM_SIZE)
#endif

/* DRMTCM covers FlexRAM, ITCM and DTCM and its ECC is always enabled (see
 * DRMTCM_CTRLA.ENABLE, reset value 0x02).  Every store passes through the
 * encoder, so a single 64-bit write per word of RAM is enough to populate
 * the whole region's syndromes.  The three loops cover the three RAM
 * regions in order. */
__STATIC_INLINE void DRMTCM_RamInitialize(void)
{
    volatile uint64_t *pRam;
    __DSB();
    __ISB();
    /* FlexRAM (or user-supplied region via __STARTUP_ECC_START / _LEN) */
    for (pRam = (volatile uint64_t*)(uintptr_t)DRMTCM_ECC_START_ADDR;
         pRam < (volatile uint64_t*)(uintptr_t)(DRMTCM_ECC_START_ADDR + DRMTCM_ECC_INIT_LEN);
         pRam++) {
        *pRam = 0ULL;
    }
    /* ITCM */
    for (pRam = (volatile uint64_t*)(uintptr_t)ITCM_ADDR;
         pRam < (volatile uint64_t*)(uintptr_t)(ITCM_ADDR + ITCM_SIZE);
         pRam++) {
        *pRam = 0ULL;
    }
    /* DTCM */
    for (pRam = (volatile uint64_t*)(uintptr_t)DTCM_ADDR;
         pRam < (volatile uint64_t*)(uintptr_t)(DTCM_ADDR + DTCM_SIZE);
         pRam++) {
        *pRam = 0ULL;
    }
    __DSB();
    __ISB();
}

#endif /* DRMTCM_REGS */


/* -------------------------------------------------------------------------
 * MCRAMC peripheral — 32-bit sweep of ECC-protected SRAM
 * ------------------------------------------------------------------------- */
#if defined(MCRAMC_REGS) || defined(MCRAMC)
#if defined(__STARTUP_ECC_START)
#define MCRAMC_ECC_START_ADDR  (__STARTUP_ECC_START)
#else
#define MCRAMC_ECC_START_ADDR   (MCRAMC_RET_ADDR)
#endif

#if defined(__STARTUP_ECC_LEN)
#define MCRAMC_ECC_INIT_LEN    (__STARTUP_ECC_LEN)
#else
#define MCRAMC_ECC_INIT_LEN   (MCRAMC_RET_SIZE)
#endif

/* MCRAMC protects SRAM with an always-enabled ECC (see MCRAMC_CTRLA.ENABLE,
 * reset value 0x02).  Syndromes are computed per 32-bit word, so a single
 * word-wide store per address is enough to populate the whole region. */
__STATIC_INLINE void MCRAMC_EccInitialize(void)
{
    volatile uint32_t *pSRAM;
    __DSB();
    __ISB();
    for (pSRAM = (volatile uint32_t*)(uintptr_t)MCRAMC_ECC_START_ADDR;
         pSRAM < (volatile uint32_t*)(uintptr_t)(MCRAMC_ECC_START_ADDR + MCRAMC_ECC_INIT_LEN);
         pSRAM++) {
        *pSRAM = 0U;
    }
    __DSB();
    __ISB();
}

#endif /* MCRAMC_REGS / MCRAMC */

/** \cond DOXYGEN_SHOULD_SKIP_THIS */
int main(void);
/** \endcond */

void __libc_init_array(void);

/* Reset handler */
void Reset_Handler(void);

/* Default empty handler */
void Default_Handler(void);

/* Cortex-M23 core handlers */
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wdeprecated-declarations"
void NonMaskableInt_Handler         (void) __attribute__ ((weak, alias("Default_Handler"))); /* Legacy handler name */
void NMI_Handler                    (void);
void SVCall_Handler                 (void) __attribute__ ((weak, alias("Default_Handler"))); /* Legacy handler name */
void SVC_Handler                    (void);

/* Trampoline functions for backward compatibility */
void __attribute__ ((weak)) NMI_Handler(void) {
    NonMaskableInt_Handler();
}
void __attribute__ ((weak)) SVC_Handler(void) {
    SVCall_Handler();
}
#pragma GCC diagnostic pop /* -Wdeprecated-declarations */

void HardFault_Handler              (void) __attribute__ ((weak, alias("Default_Handler")));
void PendSV_Handler                 (void) __attribute__ ((weak, alias("Default_Handler")));
void SysTick_Handler                (void) __attribute__ ((weak, alias("Default_Handler")));

/* Peripherals handlers */
void FCR_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void FCW_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void PM_Handler                     ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SUPC_Handler                   ( void ) __attribute__ ((weak, alias("Default_Handler")));
void OSCCTRL_XOSCRDY_Handler        ( void ) __attribute__ ((weak, alias("Default_Handler")));
void OSCCTRL_DFLLRDY_Handler        ( void ) __attribute__ ((weak, alias("Default_Handler")));
void OSCCTRL_PLLLOCKR_0_Handler     ( void ) __attribute__ ((weak, alias("Default_Handler")));
void OSC32KCTRL_XOSC32KRDY_Handler  ( void ) __attribute__ ((weak, alias("Default_Handler")));
void OSC32KCTRL_XOSC32KFAIL_Handler ( void ) __attribute__ ((weak, alias("Default_Handler")));
void MCLK_Handler                   ( void ) __attribute__ ((weak, alias("Default_Handler")));
void FREQM_Handler                  ( void ) __attribute__ ((weak, alias("Default_Handler")));
void WDT_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void RTC_TAMPER_Handler             ( void ) __attribute__ ((weak, alias("Default_Handler")));
void RTC_OVF_Handler                ( void ) __attribute__ ((weak, alias("Default_Handler")));
void RTC_PER0_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void RTC_CMP0_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EIC_EXTINT0_Handler            ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EIC_EXTINT1_Handler            ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EIC_EXTINT2_Handler            ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EIC_EXTINT3_Handler            ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EIC_EXTINT4_Handler            ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EIC_EXTINT5_Handler            ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EIC_EXTINT6_Handler            ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EIC_EXTINT7_Handler            ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EIC_EXTINT8_Handler            ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EIC_EXTINT9_Handler            ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EIC_EXTINT10_Handler           ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EIC_EXTINT11_Handler           ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EIC_EXTINT12_Handler           ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EIC_EXTINT13_Handler           ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EIC_EXTINT14_Handler           ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EIC_EXTINT15_Handler           ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EIC_NSCHK_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TRAM_Handler                   ( void ) __attribute__ ((weak, alias("Default_Handler")));
void MCRAMC_Handler                 ( void ) __attribute__ ((weak, alias("Default_Handler")));
void CAN0_INT0_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void CAN0_INT1_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void CAN0_BERR_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void CAN1_INT0_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void CAN1_INT1_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void CAN1_BERR_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void PORT_Handler                   ( void ) __attribute__ ((weak, alias("Default_Handler")));
void DMAC_TCMPL0_Handler            ( void ) __attribute__ ((weak, alias("Default_Handler")));
void DMAC_TCMPL1_Handler            ( void ) __attribute__ ((weak, alias("Default_Handler")));
void DMAC_TCMPL2_Handler            ( void ) __attribute__ ((weak, alias("Default_Handler")));
void DMAC_TCMPL3_Handler            ( void ) __attribute__ ((weak, alias("Default_Handler")));
void DMAC_TCMPL4_Handler            ( void ) __attribute__ ((weak, alias("Default_Handler")));
void HMATRIX2_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EVSYS_EVD0_Handler             ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EVSYS_EVD1_Handler             ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EVSYS_EVD2_Handler             ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EVSYS_EVD3_Handler             ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EVSYS_EVD4_Handler             ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EVSYS_EVD5_Handler             ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EVSYS_EVD6_Handler             ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EVSYS_EVD7_Handler             ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EVSYS_EVD8_Handler             ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EVSYS_EVD9_Handler             ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EVSYS_EVD10_Handler            ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EVSYS_EVD11_Handler            ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM0_6_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM0_5_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM0_0_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM0_1_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM0_2_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM0_3_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM0_4_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM1_6_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM1_5_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM1_0_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM1_1_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM1_2_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM1_3_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM1_4_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM2_6_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM2_5_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM2_0_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM2_1_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM2_2_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM2_3_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM2_4_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM3_6_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM3_5_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM3_0_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM3_1_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM3_2_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM3_3_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM3_4_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC0_DFS_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC0_CNT_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC0_MC0_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC0_MC1_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC1_DFS_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC1_CNT_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC1_MC0_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC1_MC1_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC2_DFS_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC2_CNT_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC2_MC0_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC2_MC1_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC3_DFS_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC3_CNT_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC3_MC0_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC3_MC1_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM4_6_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM4_5_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM4_0_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM4_1_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM4_2_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM4_3_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM4_4_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM5_6_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM5_5_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM5_0_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM5_1_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM5_2_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM5_3_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM5_4_Handler              ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC4_DFS_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC4_CNT_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC4_MC0_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC4_MC1_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC5_DFS_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC5_CNT_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC5_MC0_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC5_MC1_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC6_DFS_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC6_CNT_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC6_MC0_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC6_MC1_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void ADC_REQ0_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void ADC_REQ1_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void AC_Handler                     ( void ) __attribute__ ((weak, alias("Default_Handler")));
void PTC_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void USB_EORSMDNRSM_Handler         ( void ) __attribute__ ((weak, alias("Default_Handler")));
void USB_SOFHSOF_Handler            ( void ) __attribute__ ((weak, alias("Default_Handler")));
void USB_TRCPT00_Handler            ( void ) __attribute__ ((weak, alias("Default_Handler")));
void USB_TRCPT10_Handler            ( void ) __attribute__ ((weak, alias("Default_Handler")));
void AT_Handler                     ( void ) __attribute__ ((weak, alias("Default_Handler")));
void HSM_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void PUF_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));

/* Exception Table */
__attribute__ ((section(".vectors")))
const DeviceVectors exception_table = {

        /* Configure Initial Stack Pointer, using linker-generated symbols */
        .pvStack = (void*) (&_estack),



        .pfnReset_Handler              = (void*) Reset_Handler,
        .pfnNMI_Handler                = (void*) NMI_Handler,
        .pfnHardFault_Handler          = (void*) HardFault_Handler,
        .pvReservedC12                 = (void*) (0UL), /* Reserved */
        .pvReservedC11                 = (void*) (0UL), /* Reserved */
        .pvReservedC10                 = (void*) (0UL), /* Reserved */
        .pvReservedC9                  = (void*) (0UL), /* Reserved */
        .pvReservedC8                  = (void*) (0UL), /* Reserved */
        .pvReservedC7                  = (void*) (0UL), /* Reserved */
        .pvReservedC6                  = (void*) (0UL), /* Reserved */
        .pfnSVC_Handler                = (void*) SVC_Handler,
        .pvReservedC4                  = (void*) (0UL), /* Reserved */
        .pvReservedC3                  = (void*) (0UL), /* Reserved */
        .pfnPendSV_Handler             = (void*) PendSV_Handler,
        .pfnSysTick_Handler            = (void*) SysTick_Handler,

        /* Configurable interrupts */
        .pfnFCR_Handler                = (void*) FCR_Handler,    /* 0  Polaris Flash Read Controller */
        .pfnFCW_Handler                = (void*) FCW_Handler,    /* 1  Polaris Flash Write Controller */
        .pfnPM_Handler                 = (void*) PM_Handler,     /* 2  Power Manager */
        .pfnSUPC_Handler               = (void*) SUPC_Handler,   /* 3  Supply Controller */
        .pfnOSCCTRL_XOSCRDY_Handler    = (void*) OSCCTRL_XOSCRDY_Handler, /* 4  Oscillators Control */
        .pfnOSCCTRL_DFLLRDY_Handler    = (void*) OSCCTRL_DFLLRDY_Handler, /* 5  Oscillators Control */
        .pfnOSCCTRL_PLLLOCKR_0_Handler = (void*) OSCCTRL_PLLLOCKR_0_Handler, /* 6  Oscillators Control */
        .pfnOSC32KCTRL_XOSC32KRDY_Handler = (void*) OSC32KCTRL_XOSC32KRDY_Handler, /* 7  32kHz Oscillators Control */
        .pfnOSC32KCTRL_XOSC32KFAIL_Handler = (void*) OSC32KCTRL_XOSC32KFAIL_Handler, /* 8  32kHz Oscillators Control */
        .pfnMCLK_Handler               = (void*) MCLK_Handler,   /* 9  Polaris Main Clock Controller */
        .pfnFREQM_Handler              = (void*) FREQM_Handler,  /* 10 Frequency Meter */
        .pfnWDT_Handler                = (void*) WDT_Handler,    /* 11 Watchdog Timer */
        .pfnRTC_TAMPER_Handler         = (void*) RTC_TAMPER_Handler, /* 12 Real-Time Counter */
        .pfnRTC_OVF_Handler            = (void*) RTC_OVF_Handler, /* 13 Real-Time Counter */
        .pfnRTC_PER0_Handler           = (void*) RTC_PER0_Handler, /* 14 Real-Time Counter */
        .pfnRTC_CMP0_Handler           = (void*) RTC_CMP0_Handler, /* 15 Real-Time Counter */
        .pfnEIC_EXTINT0_Handler        = (void*) EIC_EXTINT0_Handler, /* 16 External Interrupt Controller */
        .pfnEIC_EXTINT1_Handler        = (void*) EIC_EXTINT1_Handler, /* 17 External Interrupt Controller */
        .pfnEIC_EXTINT2_Handler        = (void*) EIC_EXTINT2_Handler, /* 18 External Interrupt Controller */
        .pfnEIC_EXTINT3_Handler        = (void*) EIC_EXTINT3_Handler, /* 19 External Interrupt Controller */
        .pfnEIC_EXTINT4_Handler        = (void*) EIC_EXTINT4_Handler, /* 20 External Interrupt Controller */
        .pfnEIC_EXTINT5_Handler        = (void*) EIC_EXTINT5_Handler, /* 21 External Interrupt Controller */
        .pfnEIC_EXTINT6_Handler        = (void*) EIC_EXTINT6_Handler, /* 22 External Interrupt Controller */
        .pfnEIC_EXTINT7_Handler        = (void*) EIC_EXTINT7_Handler, /* 23 External Interrupt Controller */
        .pfnEIC_EXTINT8_Handler        = (void*) EIC_EXTINT8_Handler, /* 24 External Interrupt Controller */
        .pfnEIC_EXTINT9_Handler        = (void*) EIC_EXTINT9_Handler, /* 25 External Interrupt Controller */
        .pfnEIC_EXTINT10_Handler       = (void*) EIC_EXTINT10_Handler, /* 26 External Interrupt Controller */
        .pfnEIC_EXTINT11_Handler       = (void*) EIC_EXTINT11_Handler, /* 27 External Interrupt Controller */
        .pfnEIC_EXTINT12_Handler       = (void*) EIC_EXTINT12_Handler, /* 28 External Interrupt Controller */
        .pfnEIC_EXTINT13_Handler       = (void*) EIC_EXTINT13_Handler, /* 29 External Interrupt Controller */
        .pfnEIC_EXTINT14_Handler       = (void*) EIC_EXTINT14_Handler, /* 30 External Interrupt Controller */
        .pfnEIC_EXTINT15_Handler       = (void*) EIC_EXTINT15_Handler, /* 31 External Interrupt Controller */
        .pfnEIC_NSCHK_Handler          = (void*) EIC_NSCHK_Handler, /* 32 External Interrupt Controller */
        .pfnTRAM_Handler               = (void*) TRAM_Handler,   /* 33 TrustRAM */
        .pfnMCRAMC_Handler             = (void*) MCRAMC_Handler, /* 34 Multi-Channel RAM Controller */
        .pfnCAN0_INT0_Handler          = (void*) CAN0_INT0_Handler, /* 35 Control Area Network */
        .pfnCAN0_INT1_Handler          = (void*) CAN0_INT1_Handler, /* 36 Control Area Network */
        .pfnCAN0_BERR_Handler          = (void*) CAN0_BERR_Handler, /* 37 Control Area Network */
        .pfnCAN1_INT0_Handler          = (void*) CAN1_INT0_Handler, /* 38 Control Area Network */
        .pfnCAN1_INT1_Handler          = (void*) CAN1_INT1_Handler, /* 39 Control Area Network */
        .pfnCAN1_BERR_Handler          = (void*) CAN1_BERR_Handler, /* 40 Control Area Network */
        .pfnPORT_Handler               = (void*) PORT_Handler,   /* 41 Port Module */
        .pfnDMAC_TCMPL0_Handler        = (void*) DMAC_TCMPL0_Handler, /* 42 Direct Memory Access Controller */
        .pfnDMAC_TCMPL1_Handler        = (void*) DMAC_TCMPL1_Handler, /* 43 Direct Memory Access Controller */
        .pfnDMAC_TCMPL2_Handler        = (void*) DMAC_TCMPL2_Handler, /* 44 Direct Memory Access Controller */
        .pfnDMAC_TCMPL3_Handler        = (void*) DMAC_TCMPL3_Handler, /* 45 Direct Memory Access Controller */
        .pfnDMAC_TCMPL4_Handler        = (void*) DMAC_TCMPL4_Handler, /* 46 Direct Memory Access Controller */
        .pfnHMATRIX2_Handler           = (void*) HMATRIX2_Handler, /* 47 HSB Matrix */
        .pfnEVSYS_EVD0_Handler         = (void*) EVSYS_EVD0_Handler, /* 48 Event System Interface */
        .pfnEVSYS_EVD1_Handler         = (void*) EVSYS_EVD1_Handler, /* 49 Event System Interface */
        .pfnEVSYS_EVD2_Handler         = (void*) EVSYS_EVD2_Handler, /* 50 Event System Interface */
        .pfnEVSYS_EVD3_Handler         = (void*) EVSYS_EVD3_Handler, /* 51 Event System Interface */
        .pfnEVSYS_EVD4_Handler         = (void*) EVSYS_EVD4_Handler, /* 52 Event System Interface */
        .pfnEVSYS_EVD5_Handler         = (void*) EVSYS_EVD5_Handler, /* 53 Event System Interface */
        .pfnEVSYS_EVD6_Handler         = (void*) EVSYS_EVD6_Handler, /* 54 Event System Interface */
        .pfnEVSYS_EVD7_Handler         = (void*) EVSYS_EVD7_Handler, /* 55 Event System Interface */
        .pfnEVSYS_EVD8_Handler         = (void*) EVSYS_EVD8_Handler, /* 56 Event System Interface */
        .pfnEVSYS_EVD9_Handler         = (void*) EVSYS_EVD9_Handler, /* 57 Event System Interface */
        .pfnEVSYS_EVD10_Handler        = (void*) EVSYS_EVD10_Handler, /* 58 Event System Interface */
        .pfnEVSYS_EVD11_Handler        = (void*) EVSYS_EVD11_Handler, /* 59 Event System Interface */
        .pfnSERCOM0_6_Handler          = (void*) SERCOM0_6_Handler, /* 60 Serial Communication Interface */
        .pfnSERCOM0_5_Handler          = (void*) SERCOM0_5_Handler, /* 61 Serial Communication Interface */
        .pfnSERCOM0_0_Handler          = (void*) SERCOM0_0_Handler, /* 62 Serial Communication Interface */
        .pfnSERCOM0_1_Handler          = (void*) SERCOM0_1_Handler, /* 63 Serial Communication Interface */
        .pfnSERCOM0_2_Handler          = (void*) SERCOM0_2_Handler, /* 64 Serial Communication Interface */
        .pfnSERCOM0_3_Handler          = (void*) SERCOM0_3_Handler, /* 65 Serial Communication Interface */
        .pfnSERCOM0_4_Handler          = (void*) SERCOM0_4_Handler, /* 66 Serial Communication Interface */
        .pfnSERCOM1_6_Handler          = (void*) SERCOM1_6_Handler, /* 67 Serial Communication Interface */
        .pfnSERCOM1_5_Handler          = (void*) SERCOM1_5_Handler, /* 68 Serial Communication Interface */
        .pfnSERCOM1_0_Handler          = (void*) SERCOM1_0_Handler, /* 69 Serial Communication Interface */
        .pfnSERCOM1_1_Handler          = (void*) SERCOM1_1_Handler, /* 70 Serial Communication Interface */
        .pfnSERCOM1_2_Handler          = (void*) SERCOM1_2_Handler, /* 71 Serial Communication Interface */
        .pfnSERCOM1_3_Handler          = (void*) SERCOM1_3_Handler, /* 72 Serial Communication Interface */
        .pfnSERCOM1_4_Handler          = (void*) SERCOM1_4_Handler, /* 73 Serial Communication Interface */
        .pfnSERCOM2_6_Handler          = (void*) SERCOM2_6_Handler, /* 74 Serial Communication Interface */
        .pfnSERCOM2_5_Handler          = (void*) SERCOM2_5_Handler, /* 75 Serial Communication Interface */
        .pfnSERCOM2_0_Handler          = (void*) SERCOM2_0_Handler, /* 76 Serial Communication Interface */
        .pfnSERCOM2_1_Handler          = (void*) SERCOM2_1_Handler, /* 77 Serial Communication Interface */
        .pfnSERCOM2_2_Handler          = (void*) SERCOM2_2_Handler, /* 78 Serial Communication Interface */
        .pfnSERCOM2_3_Handler          = (void*) SERCOM2_3_Handler, /* 79 Serial Communication Interface */
        .pfnSERCOM2_4_Handler          = (void*) SERCOM2_4_Handler, /* 80 Serial Communication Interface */
        .pfnSERCOM3_6_Handler          = (void*) SERCOM3_6_Handler, /* 81 Serial Communication Interface */
        .pfnSERCOM3_5_Handler          = (void*) SERCOM3_5_Handler, /* 82 Serial Communication Interface */
        .pfnSERCOM3_0_Handler          = (void*) SERCOM3_0_Handler, /* 83 Serial Communication Interface */
        .pfnSERCOM3_1_Handler          = (void*) SERCOM3_1_Handler, /* 84 Serial Communication Interface */
        .pfnSERCOM3_2_Handler          = (void*) SERCOM3_2_Handler, /* 85 Serial Communication Interface */
        .pfnSERCOM3_3_Handler          = (void*) SERCOM3_3_Handler, /* 86 Serial Communication Interface */
        .pfnSERCOM3_4_Handler          = (void*) SERCOM3_4_Handler, /* 87 Serial Communication Interface */
        .pfnTCC0_DFS_Handler           = (void*) TCC0_DFS_Handler, /* 88 Timer Counter for Control Applications */
        .pfnTCC0_CNT_Handler           = (void*) TCC0_CNT_Handler, /* 89 Timer Counter for Control Applications */
        .pfnTCC0_MC0_Handler           = (void*) TCC0_MC0_Handler, /* 90 Timer Counter for Control Applications */
        .pfnTCC0_MC1_Handler           = (void*) TCC0_MC1_Handler, /* 91 Timer Counter for Control Applications */
        .pfnTCC1_DFS_Handler           = (void*) TCC1_DFS_Handler, /* 92 Timer Counter for Control Applications */
        .pfnTCC1_CNT_Handler           = (void*) TCC1_CNT_Handler, /* 93 Timer Counter for Control Applications */
        .pfnTCC1_MC0_Handler           = (void*) TCC1_MC0_Handler, /* 94 Timer Counter for Control Applications */
        .pfnTCC1_MC1_Handler           = (void*) TCC1_MC1_Handler, /* 95 Timer Counter for Control Applications */
        .pfnTCC2_DFS_Handler           = (void*) TCC2_DFS_Handler, /* 96 Timer Counter for Control Applications */
        .pfnTCC2_CNT_Handler           = (void*) TCC2_CNT_Handler, /* 97 Timer Counter for Control Applications */
        .pfnTCC2_MC0_Handler           = (void*) TCC2_MC0_Handler, /* 98 Timer Counter for Control Applications */
        .pfnTCC2_MC1_Handler           = (void*) TCC2_MC1_Handler, /* 99 Timer Counter for Control Applications */
        .pfnTCC3_DFS_Handler           = (void*) TCC3_DFS_Handler, /* 100 Timer Counter for Control Applications */
        .pfnTCC3_CNT_Handler           = (void*) TCC3_CNT_Handler, /* 101 Timer Counter for Control Applications */
        .pfnTCC3_MC0_Handler           = (void*) TCC3_MC0_Handler, /* 102 Timer Counter for Control Applications */
        .pfnTCC3_MC1_Handler           = (void*) TCC3_MC1_Handler, /* 103 Timer Counter for Control Applications */
        .pfnSERCOM4_6_Handler          = (void*) SERCOM4_6_Handler, /* 104 Serial Communication Interface */
        .pfnSERCOM4_5_Handler          = (void*) SERCOM4_5_Handler, /* 105 Serial Communication Interface */
        .pfnSERCOM4_0_Handler          = (void*) SERCOM4_0_Handler, /* 106 Serial Communication Interface */
        .pfnSERCOM4_1_Handler          = (void*) SERCOM4_1_Handler, /* 107 Serial Communication Interface */
        .pfnSERCOM4_2_Handler          = (void*) SERCOM4_2_Handler, /* 108 Serial Communication Interface */
        .pfnSERCOM4_3_Handler          = (void*) SERCOM4_3_Handler, /* 109 Serial Communication Interface */
        .pfnSERCOM4_4_Handler          = (void*) SERCOM4_4_Handler, /* 110 Serial Communication Interface */
        .pfnSERCOM5_6_Handler          = (void*) SERCOM5_6_Handler, /* 111 Serial Communication Interface */
        .pfnSERCOM5_5_Handler          = (void*) SERCOM5_5_Handler, /* 112 Serial Communication Interface */
        .pfnSERCOM5_0_Handler          = (void*) SERCOM5_0_Handler, /* 113 Serial Communication Interface */
        .pfnSERCOM5_1_Handler          = (void*) SERCOM5_1_Handler, /* 114 Serial Communication Interface */
        .pfnSERCOM5_2_Handler          = (void*) SERCOM5_2_Handler, /* 115 Serial Communication Interface */
        .pfnSERCOM5_3_Handler          = (void*) SERCOM5_3_Handler, /* 116 Serial Communication Interface */
        .pfnSERCOM5_4_Handler          = (void*) SERCOM5_4_Handler, /* 117 Serial Communication Interface */
        .pfnTCC4_DFS_Handler           = (void*) TCC4_DFS_Handler, /* 118 Timer Counter for Control Applications */
        .pfnTCC4_CNT_Handler           = (void*) TCC4_CNT_Handler, /* 119 Timer Counter for Control Applications */
        .pfnTCC4_MC0_Handler           = (void*) TCC4_MC0_Handler, /* 120 Timer Counter for Control Applications */
        .pfnTCC4_MC1_Handler           = (void*) TCC4_MC1_Handler, /* 121 Timer Counter for Control Applications */
        .pfnTCC5_DFS_Handler           = (void*) TCC5_DFS_Handler, /* 122 Timer Counter for Control Applications */
        .pfnTCC5_CNT_Handler           = (void*) TCC5_CNT_Handler, /* 123 Timer Counter for Control Applications */
        .pfnTCC5_MC0_Handler           = (void*) TCC5_MC0_Handler, /* 124 Timer Counter for Control Applications */
        .pfnTCC5_MC1_Handler           = (void*) TCC5_MC1_Handler, /* 125 Timer Counter for Control Applications */
        .pfnTCC6_DFS_Handler           = (void*) TCC6_DFS_Handler, /* 126 Timer Counter for Control Applications */
        .pfnTCC6_CNT_Handler           = (void*) TCC6_CNT_Handler, /* 127 Timer Counter for Control Applications */
        .pfnTCC6_MC0_Handler           = (void*) TCC6_MC0_Handler, /* 128 Timer Counter for Control Applications */
        .pfnTCC6_MC1_Handler           = (void*) TCC6_MC1_Handler, /* 129 Timer Counter for Control Applications */
        .pfnADC_REQ0_Handler           = (void*) ADC_REQ0_Handler, /* 130 ADC Controller */
        .pfnADC_REQ1_Handler           = (void*) ADC_REQ1_Handler, /* 131 ADC Controller */
        .pfnAC_Handler                 = (void*) AC_Handler,     /* 132 Analog Comparator Controller */
        .pfnPTC_Handler                = (void*) PTC_Handler,    /* 133 Polaris Peripheral Touch Controller */
        .pfnUSB_EORSMDNRSM_Handler     = (void*) USB_EORSMDNRSM_Handler, /* 134 Full-Speed Universal Serial Bus */
        .pfnUSB_SOFHSOF_Handler        = (void*) USB_SOFHSOF_Handler, /* 135 Full-Speed Universal Serial Bus */
        .pfnUSB_TRCPT00_Handler        = (void*) USB_TRCPT00_Handler, /* 136 Full-Speed Universal Serial Bus */
        .pfnUSB_TRCPT10_Handler        = (void*) USB_TRCPT10_Handler, /* 137 Full-Speed Universal Serial Bus */
        .pfnAT_Handler                 = (void*) AT_Handler,     /* 138 Anti-Tamper Controller (AT) */
        .pfnHSM_Handler                = (void*) HSM_Handler,    /* 139 Cryptographic Acceleration Module Lite */
        .pfnPUF_Handler                = (void*) PUF_Handler     /* 140 Physically Unclonable Function */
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

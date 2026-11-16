/*
 * GCC startup file for ATSAML22N18A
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

#include "saml22n18a.h"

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

/* Cortex-M0PLUS core handlers */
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
void SYSTEM_Handler                 ( void ) __attribute__ ((weak, alias("Default_Handler")));
void WDT_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void RTC_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EIC_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void FREQM_Handler                  ( void ) __attribute__ ((weak, alias("Default_Handler")));
void USB_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void NVMCTRL_Handler                ( void ) __attribute__ ((weak, alias("Default_Handler")));
void DMAC_Handler                   ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EVSYS_Handler                  ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM0_Handler                ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM1_Handler                ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM2_Handler                ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM3_Handler                ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM4_Handler                ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SERCOM5_Handler                ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TCC0_Handler                   ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TC0_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TC1_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TC2_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TC3_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void ADC_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void AC_Handler                     ( void ) __attribute__ ((weak, alias("Default_Handler")));
void PTC_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void SLCD_Handler                   ( void ) __attribute__ ((weak, alias("Default_Handler")));
void AES_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TRNG_Handler                   ( void ) __attribute__ ((weak, alias("Default_Handler")));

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
        .pfnSYSTEM_Handler             = (void*) SYSTEM_Handler, /* 0  Main Clock */
        .pfnWDT_Handler                = (void*) WDT_Handler,    /* 1  Watchdog Timer */
        .pfnRTC_Handler                = (void*) RTC_Handler,    /* 2  Real-Time Counter */
        .pfnEIC_Handler                = (void*) EIC_Handler,    /* 3  External Interrupt Controller */
        .pfnFREQM_Handler              = (void*) FREQM_Handler,  /* 4  Frequency Meter */
        .pfnUSB_Handler                = (void*) USB_Handler,    /* 5  Universal Serial Bus */
        .pfnNVMCTRL_Handler            = (void*) NVMCTRL_Handler, /* 6  Non-Volatile Memory Controller */
        .pfnDMAC_Handler               = (void*) DMAC_Handler,   /* 7  Direct Memory Access Controller */
        .pfnEVSYS_Handler              = (void*) EVSYS_Handler,  /* 8  Event System Interface */
        .pfnSERCOM0_Handler            = (void*) SERCOM0_Handler, /* 9  Serial Communication Interface */
        .pfnSERCOM1_Handler            = (void*) SERCOM1_Handler, /* 10 Serial Communication Interface */
        .pfnSERCOM2_Handler            = (void*) SERCOM2_Handler, /* 11 Serial Communication Interface */
        .pfnSERCOM3_Handler            = (void*) SERCOM3_Handler, /* 12 Serial Communication Interface */
        .pfnSERCOM4_Handler            = (void*) SERCOM4_Handler, /* 13 Serial Communication Interface */
        .pfnSERCOM5_Handler            = (void*) SERCOM5_Handler, /* 14 Serial Communication Interface */
        .pfnTCC0_Handler               = (void*) TCC0_Handler,   /* 15 Timer Counter Control */
        .pfnTC0_Handler                = (void*) TC0_Handler,    /* 16 Basic Timer Counter */
        .pfnTC1_Handler                = (void*) TC1_Handler,    /* 17 Basic Timer Counter */
        .pfnTC2_Handler                = (void*) TC2_Handler,    /* 18 Basic Timer Counter */
        .pfnTC3_Handler                = (void*) TC3_Handler,    /* 19 Basic Timer Counter */
        .pfnADC_Handler                = (void*) ADC_Handler,    /* 20 Analog Digital Converter */
        .pfnAC_Handler                 = (void*) AC_Handler,     /* 21 Analog Comparators */
        .pfnPTC_Handler                = (void*) PTC_Handler,    /* 22 Peripheral Touch Controller */
        .pfnSLCD_Handler               = (void*) SLCD_Handler,   /* 23 Segment Liquid Crystal Display Controller */
        .pfnAES_Handler                = (void*) AES_Handler,    /* 24 Advanced Encryption Standard */
        .pfnTRNG_Handler               = (void*) TRNG_Handler    /* 25 True Random Generator */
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

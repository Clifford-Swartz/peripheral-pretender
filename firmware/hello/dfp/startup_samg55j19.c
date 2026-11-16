/*
 * GCC startup file for ATSAMG55J19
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

#include "samg55j19.h"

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

void __libc_init_array(void);

/* Reset handler */
void Reset_Handler(void);

/* Default empty handler */
void Default_Handler(void);

/* Cortex-M4 core handlers */
void NonMaskableInt_Handler         (void) __attribute__ ((weak, alias("Default_Handler"))); /* Legacy handler name */
void MemoryManagement_Handler       (void) __attribute__ ((weak, alias("Default_Handler"))); /* Legacy handler name */
void SVCall_Handler                 (void) __attribute__ ((weak, alias("Default_Handler"))); /* Legacy handler name */
void DebugMonitor_Handler           (void) __attribute__ ((weak, alias("Default_Handler"))); /* Legacy handler name */

#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wdeprecated-declarations"
/* Trampoline functions for backward compatibility */
void NMI_Handler(void);
void __attribute__ ((weak)) NMI_Handler(void) {
    NonMaskableInt_Handler();
}
void MemManage_Handler(void);
void __attribute__ ((weak)) MemManage_Handler(void) {
    MemoryManagement_Handler();
}
void SVC_Handler(void);
void __attribute__ ((weak)) SVC_Handler(void) {
    SVCall_Handler();
}
void DebugMon_Handler(void);
void __attribute__ ((weak)) DebugMon_Handler(void) {
    DebugMonitor_Handler();
}
#pragma GCC diagnostic pop

void HardFault_Handler              (void) __attribute__ ((weak, alias("Default_Handler")));
void BusFault_Handler               (void) __attribute__ ((weak, alias("Default_Handler")));
void UsageFault_Handler             (void) __attribute__ ((weak, alias("Default_Handler")));
void PendSV_Handler                 (void) __attribute__ ((weak, alias("Default_Handler")));
void SysTick_Handler                (void) __attribute__ ((weak, alias("Default_Handler")));

/* Peripherals handlers */
void SUPC_Handler                   ( void ) __attribute__ ((weak, alias("Default_Handler")));
void RSTC_Handler                   ( void ) __attribute__ ((weak, alias("Default_Handler")));
void RTC_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void RTT_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void WDT_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void PMC_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void EFC_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void FLEXCOM7_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void FLEXCOM0_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void FLEXCOM1_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void PIOA_Handler                   ( void ) __attribute__ ((weak, alias("Default_Handler")));
void PIOB_Handler                   ( void ) __attribute__ ((weak, alias("Default_Handler")));
void PDMIC0_Handler                 ( void ) __attribute__ ((weak, alias("Default_Handler")));
void FLEXCOM2_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void MEM2MEM_Handler                ( void ) __attribute__ ((weak, alias("Default_Handler")));
void I2SC0_Handler                  ( void ) __attribute__ ((weak, alias("Default_Handler")));
void I2SC1_Handler                  ( void ) __attribute__ ((weak, alias("Default_Handler")));
void PDMIC1_Handler                 ( void ) __attribute__ ((weak, alias("Default_Handler")));
void FLEXCOM3_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void FLEXCOM4_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void FLEXCOM5_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void FLEXCOM6_Handler               ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TC0_CH0_Handler                ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TC0_CH1_Handler                ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TC0_CH2_Handler                ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TC1_CH0_Handler                ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TC1_CH1_Handler                ( void ) __attribute__ ((weak, alias("Default_Handler")));
void TC1_CH2_Handler                ( void ) __attribute__ ((weak, alias("Default_Handler")));
void ADC_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void UHP_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void UDP_Handler                    ( void ) __attribute__ ((weak, alias("Default_Handler")));
void CRCCU_Handler                  ( void ) __attribute__ ((weak, alias("Default_Handler")));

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
        .pfnSUPC_Handler               = (void*) SUPC_Handler,   /* 0  Supply Controller */
        .pfnRSTC_Handler               = (void*) RSTC_Handler,   /* 1  Reset Controller */
        .pfnRTC_Handler                = (void*) RTC_Handler,    /* 2  Real-time Clock */
        .pfnRTT_Handler                = (void*) RTT_Handler,    /* 3  Real-time Timer */
        .pfnWDT_Handler                = (void*) WDT_Handler,    /* 4  Watchdog Timer */
        .pfnPMC_Handler                = (void*) PMC_Handler,    /* 5  Power Management Controller */
        .pfnEFC_Handler                = (void*) EFC_Handler,    /* 6  Embedded Flash Controller */
        .pfnFLEXCOM7_Handler           = (void*) FLEXCOM7_Handler, /* 7  Flexible Serial Communication */
        .pfnFLEXCOM0_Handler           = (void*) FLEXCOM0_Handler, /* 8  Flexible Serial Communication */
        .pfnFLEXCOM1_Handler           = (void*) FLEXCOM1_Handler, /* 9  Flexible Serial Communication */
        .pvReserved10                  = (void*) (0UL),          /* 10 Reserved */
        .pfnPIOA_Handler               = (void*) PIOA_Handler,   /* 11 Parallel Input/Output Controller */
        .pfnPIOB_Handler               = (void*) PIOB_Handler,   /* 12 Parallel Input/Output Controller */
        .pfnPDMIC0_Handler             = (void*) PDMIC0_Handler, /* 13 Pulse Density Modulation Interface Controller */
        .pfnFLEXCOM2_Handler           = (void*) FLEXCOM2_Handler, /* 14 Flexible Serial Communication */
        .pfnMEM2MEM_Handler            = (void*) MEM2MEM_Handler, /* 15 Memory to Memory */
        .pfnI2SC0_Handler              = (void*) I2SC0_Handler,  /* 16 Inter-IC Sound Controller */
        .pfnI2SC1_Handler              = (void*) I2SC1_Handler,  /* 17 Inter-IC Sound Controller */
        .pfnPDMIC1_Handler             = (void*) PDMIC1_Handler, /* 18 Pulse Density Modulation Interface Controller */
        .pfnFLEXCOM3_Handler           = (void*) FLEXCOM3_Handler, /* 19 Flexible Serial Communication */
        .pfnFLEXCOM4_Handler           = (void*) FLEXCOM4_Handler, /* 20 Flexible Serial Communication */
        .pfnFLEXCOM5_Handler           = (void*) FLEXCOM5_Handler, /* 21 Flexible Serial Communication */
        .pfnFLEXCOM6_Handler           = (void*) FLEXCOM6_Handler, /* 22 Flexible Serial Communication */
        .pfnTC0_CH0_Handler            = (void*) TC0_CH0_Handler, /* 23 Timer/Counter 0 Channel 0 */
        .pfnTC0_CH1_Handler            = (void*) TC0_CH1_Handler, /* 24 Timer/Counter 0 Channel 1 */
        .pfnTC0_CH2_Handler            = (void*) TC0_CH2_Handler, /* 25 Timer/Counter 0 Channel 2 */
        .pfnTC1_CH0_Handler            = (void*) TC1_CH0_Handler, /* 26 Timer/Counter 1 Channel 0 */
        .pfnTC1_CH1_Handler            = (void*) TC1_CH1_Handler, /* 27 Timer/Counter 1 Channel 1 */
        .pfnTC1_CH2_Handler            = (void*) TC1_CH2_Handler, /* 28 Timer/Counter 1 Channel 2 */
        .pfnADC_Handler                = (void*) ADC_Handler,    /* 29 Analog-to-Digital Converter */
        .pvReserved30                  = (void*) (0UL),          /* 30 Reserved */
        .pvReserved31                  = (void*) (0UL),          /* 31 Reserved */
        .pvReserved32                  = (void*) (0UL),          /* 32 Reserved */
        .pvReserved33                  = (void*) (0UL),          /* 33 Reserved */
        .pvReserved34                  = (void*) (0UL),          /* 34 Reserved */
        .pvReserved35                  = (void*) (0UL),          /* 35 Reserved */
        .pvReserved36                  = (void*) (0UL),          /* 36 Reserved */
        .pvReserved37                  = (void*) (0UL),          /* 37 Reserved */
        .pvReserved38                  = (void*) (0UL),          /* 38 Reserved */
        .pvReserved39                  = (void*) (0UL),          /* 39 Reserved */
        .pvReserved40                  = (void*) (0UL),          /* 40 Reserved */
        .pvReserved41                  = (void*) (0UL),          /* 41 Reserved */
        .pvReserved42                  = (void*) (0UL),          /* 42 Reserved */
        .pvReserved43                  = (void*) (0UL),          /* 43 Reserved */
        .pvReserved44                  = (void*) (0UL),          /* 44 Reserved */
        .pvReserved45                  = (void*) (0UL),          /* 45 Reserved */
        .pvReserved46                  = (void*) (0UL),          /* 46 Reserved */
        .pfnUHP_Handler                = (void*) UHP_Handler,    /* 47 USB Host Port */
        .pfnUDP_Handler                = (void*) UDP_Handler,    /* 48 USB Device Port */
        .pfnCRCCU_Handler              = (void*) CRCCU_Handler   /* 49 Cyclic Redundancy Check Calculation Unit */
};

/**
 * \brief This is the code that gets called on processor reset.
 * To initialize the device, and call the main() routine.
 */
void Reset_Handler(void)
{
        const uint32_t *pSrc;
        uint32_t *pDest;

        /* Initialize the relocate segment */
        pSrc = &_etext;
        pDest = &_srelocate;

        if (pSrc != pDest) {
                while ((uintptr_t)pDest < (uintptr_t)&_erelocate) {
                        *pDest++ = *pSrc++;
                }
        }


        /* Clear the zero segment */
        for (pDest = &_szero; (uintptr_t)pDest < (uintptr_t)&_ezero; ++pDest) {
                *pDest = 0U;
        }


        /* Set the vector table base address */
        pSrc = (uint32_t *) & _sfixed;
        SCB->VTOR = ((uint32_t) pSrc & SCB_VTOR_TBLOFF_Msk);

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

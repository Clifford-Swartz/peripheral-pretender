/*
 * GCC startup file for PIC32CM5112GC00100
 *
 * Copyright (c) 2025 Microchip Technology Inc.  and its subsidiaries.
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

#include "pic32cm5112gc00100.h"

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
extern void __attribute__((weak,long_call)) _on_reset(void);
extern void __attribute__((weak,long_call)) _on_bootstrap(void);
extern void __attribute__((weak,long_call)) _on_exit(void);

/** \cond DOXYGEN_SHOULD_SKIP_THIS */
int main(void);
/** \endcond */

void __libc_init_array(void);

/* Reset handler */
void Reset_Handler(void);

/* Default empty handler */
void Dummy_Handler(void);

/* Cortex-M23 core handlers */
void NonMaskableInt_Handler ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void HardFault_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SVCall_Handler       ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void PendSV_Handler       ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SysTick_Handler      ( void ) __attribute__ ((weak, alias("Dummy_Handler")));

/* Peripherals handlers */
void FCR_Handler          ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void FCW_Handler          ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void PM_Handler           ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SUPC_Handler         ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void OSCCTRL_XOSCRDY_Handler ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void OSCCTRL_DFLLRDY_Handler ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void OSCCTRL_PLLLOCKR_0_Handler ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void OSC32KCTRL_XOSC32KRDY_Handler ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void OSC32KCTRL_XOSC32KFAIL_Handler ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void MCLK_Handler         ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void FREQM_Handler        ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void WDT_Handler          ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void RTC_TAMPER_Handler   ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void RTC_OVF_Handler      ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void RTC_PER0_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void RTC_CMP0_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EIC_EXTINT0_Handler  ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EIC_EXTINT1_Handler  ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EIC_EXTINT2_Handler  ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EIC_EXTINT3_Handler  ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EIC_EXTINT4_Handler  ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EIC_EXTINT5_Handler  ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EIC_EXTINT6_Handler  ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EIC_EXTINT7_Handler  ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EIC_EXTINT8_Handler  ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EIC_EXTINT9_Handler  ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EIC_EXTINT10_Handler ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EIC_EXTINT11_Handler ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EIC_EXTINT12_Handler ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EIC_EXTINT13_Handler ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EIC_EXTINT14_Handler ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EIC_EXTINT15_Handler ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EIC_NSCHK_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void MCRAMC_Handler       ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void CAN0_INT0_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void CAN0_INT1_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void CAN0_BERR_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void CAN1_INT0_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void CAN1_INT1_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void CAN1_BERR_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void PORT_Handler         ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void DMAC_TCMPL0_Handler  ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void DMAC_TCMPL1_Handler  ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void DMAC_TCMPL2_Handler  ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void DMAC_TCMPL3_Handler  ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void DMAC_TCMPL4_Handler  ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void HMATRIX2_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EVSYS_EVD0_Handler   ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EVSYS_EVD1_Handler   ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EVSYS_EVD2_Handler   ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EVSYS_EVD3_Handler   ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EVSYS_EVD4_Handler   ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EVSYS_EVD5_Handler   ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EVSYS_EVD6_Handler   ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EVSYS_EVD7_Handler   ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EVSYS_EVD8_Handler   ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EVSYS_EVD9_Handler   ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EVSYS_EVD10_Handler  ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void EVSYS_EVD11_Handler  ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM0_6_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM0_5_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM0_0_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM0_1_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM0_2_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM0_3_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM0_4_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM1_6_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM1_5_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM1_0_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM1_1_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM1_2_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM1_3_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM1_4_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM2_6_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM2_5_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM2_0_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM2_1_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM2_2_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM2_3_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM2_4_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM3_6_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM3_5_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM3_0_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM3_1_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM3_2_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM3_3_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM3_4_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC0_DFS_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC0_CNT_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC0_MC0_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC0_MC1_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC1_DFS_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC1_CNT_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC1_MC0_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC1_MC1_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC2_DFS_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC2_CNT_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC2_MC0_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC2_MC1_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC3_DFS_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC3_CNT_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC3_MC0_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC3_MC1_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM4_6_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM4_5_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM4_0_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM4_1_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM4_2_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM4_3_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM4_4_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM5_6_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM5_5_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM5_0_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM5_1_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM5_2_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM5_3_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void SERCOM5_4_Handler    ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC4_DFS_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC4_CNT_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC4_MC0_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC4_MC1_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC5_DFS_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC5_CNT_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC5_MC0_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC5_MC1_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC6_DFS_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC6_CNT_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC6_MC0_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void TCC6_MC1_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void ADC_REQ0_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void ADC_REQ1_Handler     ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void AC_Handler           ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void PTC_Handler          ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void USB_EORSMDNRSM_Handler ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void USB_SOFHSOF_Handler  ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void USB_TRCPT00_Handler  ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void USB_TRCPT10_Handler  ( void ) __attribute__ ((weak, alias("Dummy_Handler")));
void AT_Handler           ( void ) __attribute__ ((weak, alias("Dummy_Handler")));

/* Exception Table */
__attribute__ ((section(".vectors")))
const DeviceVectors exception_table = {

        /* Configure Initial Stack Pointer, using linker-generated symbols */
        .pvStack = (void*) (&_estack),

        .pfnReset_Handler              = (void*) Reset_Handler,
        .pfnNonMaskableInt_Handler     = (void*) NonMaskableInt_Handler,
        .pfnHardFault_Handler          = (void*) HardFault_Handler,
        .pvReservedC12                 = (void*) (0UL), /* Reserved */
        .pvReservedC11                 = (void*) (0UL), /* Reserved */
        .pvReservedC10                 = (void*) (0UL), /* Reserved */
        .pvReservedC9                  = (void*) (0UL), /* Reserved */
        .pvReservedC8                  = (void*) (0UL), /* Reserved */
        .pvReservedC7                  = (void*) (0UL), /* Reserved */
        .pvReservedC6                  = (void*) (0UL), /* Reserved */
        .pfnSVCall_Handler             = (void*) SVCall_Handler,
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
        .pvReserved33                  = (void*) (0UL),          /* 33 Reserved */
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
        .pfnAT_Handler                 = (void*) AT_Handler      /* 138 Anti-Tamper Controller (AT) */
};

/**
 * \brief This is the code that gets called on processor reset.
 * To initialize the device, and call the main() routine.
 */
void Reset_Handler(void)
{
        uint32_t *pSrc, *pDest;

        /* Initialize the relocate segment */
        pSrc = &_etext;
        pDest = &_srelocate;

        if (pSrc != pDest) {
                for (; pDest < &_erelocate;) {
                        *pDest++ = *pSrc++;
                }
        }

        /* Clear the zero segment */
        for (pDest = &_szero; pDest < &_ezero;) {
                *pDest++ = 0;
        }

        /* Set the vector table base address */
        pSrc = (uint32_t *) & _sfixed;
        SCB->VTOR = ((uint32_t) pSrc & SCB_VTOR_TBLOFF_Msk);

        /* Call the optional application-provided _on_reset() function. */
        if (_on_reset) {
                _on_reset();
        }

        /* Initialize the C library */
        __libc_init_array();

        /* Call the optional application-provided _on_bootstrap() function. */
        if (_on_bootstrap) {
                _on_bootstrap();
        }

        /* Branch to main function */
        main();

        /* Call the optional application-provided _on_exit() function. */
        if (_on_exit) {
               _on_exit();
        } else {
                /* Infinite loop */
                while (1);
        }
}

/**
 * \brief Default interrupt handler for unused IRQs.
 */
void Dummy_Handler(void)
{
        while (1) {
        }
}

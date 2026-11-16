/*
 * PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A) wiring for the hello image.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#ifndef BOARD_H
#define BOARD_H

#include "pic32cm5164jh01048.h"

#define BOARD_BANNER     "PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)"
#define BOARD_DID_EXPECTED  "(expected 0x11060x02)"

/* EV29G58A wiring (DS70005552): nEDBG VCOM on SERCOM1, LED0 on PA19. */
#define VCOM_USART          (&SERCOM1_REGS->USART_INT)
#define VCOM_IRQn           SERCOM1_IRQn
#define VCOM_Handler        SERCOM1_Handler
#define VCOM_HANDLER_NAME   "SERCOM1_Handler"
#define VCOM_IRQ_LABEL      "irq10"
#define LED0_GROUP          (&PORT_REGS->GROUP[0])  /* group 0 = port A */
#define LED0_MASK           PORT_PA19               /* active low */
#define PP_BOARD_BOOT_LED_PIN 19U /* DS70005552: LED1 on PA19; INEN readback */
/* SW0: PA27 to ground (board user guide) */
#define SW0_GROUP           (&PORT_REGS->GROUP[0])
#define SW0_PIN             27U

/* GCLK0 runs from OSC48M divided by 1 once sys_initialize() returns. */
#define CPU_CLOCK_HZ        48000000U

/* Pull-only stimulus: reviewed unloaded PA04/EXTINT4. PA16 is LIN TX. */
#define TEST_PIN_GROUP      (&PORT_REGS->GROUP[0])
#define TEST_PIN            4U
#define TEST_EXTINT         4U
#define PP_GPIO_TEST_ROUTE_REPORT 1
#define PP_ADCSEQ_REVIEWED_PLAN_REQUIRED 1 /* exact event/DMA IDs and unloaded EIC route */
#define PP_WDT_REVIEWED_PLAN_REQUIRED 1 /* exact identity before reset-path experiments */
#define PP_FREQM_REVIEWED_PLAN_REQUIRED 1 /* generated internal routes; no absent XOSC test */
#define PP_AC_REVIEWED_PLAN_REQUIRED 1 /* generated free CMP/event pads; PA18 carries LIN */
#define PP_CORE_REVIEWED_PLAN_REQUIRED 1 /* full descriptor MPU code/stack map */
#define PP_TC0_HANDLER     TC0_5_Handler /* TC0 and TC5 share IRQ20 */
#define PP_CCL_LOCAL_ENABLE_PROTECTION 1
#define PP_CCL_INTERNAL_STIMULUS 1 /* PA08/PA09 I2C bias prevents pull-only LUT1 inputs */
/* Free, bonded alternatives, away from the Nano touch electrodes. */
#define PP_CCL_OUT0_GROUP 0U
#define PP_CCL_OUT0_PIN   7U
#define PP_CCL_OUT1_GROUP 0U
#define PP_CCL_OUT1_PIN   11U
#define PP_CCL_IN5_GROUP  0U
#define PP_CCL_IN5_PIN    10U
#define PP_TCC_BUFFER_COMMAND_WAIT 1
#define PP_TCC_OFF_PA24_LEVEL 0U /* explicitly biased by the TCC fixture */
#define PP_TCC_OFF_PA24_PULLDOWN 1 /* unloaded Nano pad must not be assumed low */
#define PP_TCC_IDLE_PA08_LEVEL 1U /* Nano I2C pull-up R25 holds a released pad high */
#define PP_NVM_C0_TIMING 1 /* observed C0 timings; nvmctrl verifies the exact DID */

#endif /* BOARD_H */

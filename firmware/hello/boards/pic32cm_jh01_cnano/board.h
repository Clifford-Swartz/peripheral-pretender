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
/* SW0: PA27 to ground (board user guide) */
#define SW0_GROUP           (&PORT_REGS->GROUP[0])
#define SW0_PIN             27U

/* GCLK0 runs from OSC48M divided by 1 once sys_initialize() returns. */
#define CPU_CLOCK_HZ        48000000U

/* Peripheral tests: a free pin whose function A is EXTINT TEST_EXTINT */
#define TEST_PIN_GROUP      (&PORT_REGS->GROUP[0])
#define TEST_PIN            16U
#define TEST_EXTINT         0U

#endif /* BOARD_H */

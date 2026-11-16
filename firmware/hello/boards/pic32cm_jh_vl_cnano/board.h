/*
 * PIC32CM JH-VL Curiosity Nano+ Touch (EV16B95A) wiring for the hello image.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#ifndef BOARD_H
#define BOARD_H

#include "pic32cm6408jh00064.h"

#define BOARD_BANNER     "PIC32CM6408JH00064 on PIC32CM JH-VL Curiosity Nano+ Touch (EV16B95A)"
#define BOARD_DID_EXPECTED  "(expected 0x11060x18)"

/* EV16B95A wiring (DS70005600): nEDBG VCOM on SERCOM1, LED0 on PB17. */
#define VCOM_USART          (&SERCOM1_REGS->USART_INT)
#define VCOM_IRQn           SERCOM1_IRQn
#define VCOM_Handler        SERCOM1_Handler
#define VCOM_HANDLER_NAME   "SERCOM1_Handler"
#define VCOM_IRQ_LABEL      "irq10"
#define LED0_GROUP          (&PORT_REGS->GROUP[1])  /* group 1 = port B */
#define LED0_MASK           PORT_PB17
#define LED0_ACTIVE_HIGH                            /* the guide's schematic */
/* SW0: PB16 to ground (board user guide) */
#define SW0_GROUP           (&PORT_REGS->GROUP[1])
#define SW0_PIN             16U

/* GCLK0 runs from OSC48M divided by 1 once sys_initialize() returns. */
#define CPU_CLOCK_HZ        48000000U

/* Peripheral tests: a free pin whose function A is EXTINT TEST_EXTINT */
#define TEST_PIN_GROUP      (&PORT_REGS->GROUP[0])
#define TEST_PIN            2U
#define TEST_EXTINT         2U

#endif /* BOARD_H */

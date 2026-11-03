/*
 * Curiosity CircuitPython board (EV78P89A, PyKit Explorer) wiring for the
 * hello image.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#ifndef BOARD_H
#define BOARD_H

#include "same51j20a.h"

#define BOARD_BANNER \
    "ATSAME51J20A on SAM E51 Curiosity Nano (EV76S68A)"
#define BOARD_DID_EXPECTED  "(expected 0x61810x04)"

/*
 * EV76S68A (DS70005432): nEDBG VCOM on SERCOM5 (PB16/PB17, pads 0 and 1,
 * function C), LED0 on PA14 (active low), SW0 on PA15 to ground, no pull-up.
 */
#define VCOM_USART          (&SERCOM5_REGS->USART_INT)
#define VCOM_IRQn           SERCOM5_0_IRQn          /* DRE */
#define VCOM_Handler        SERCOM5_0_Handler
#define VCOM_HANDLER_NAME   "SERCOM5_0_Handler"
#define VCOM_IRQ_LABEL      "irq66"
#define LED0_GROUP          (&PORT_REGS->GROUP[0])  /* group 0 = port A */
#define LED0_MASK           PORT_PA14               /* active low */
#define SW0_GROUP           (&PORT_REGS->GROUP[0])
#define SW0_PIN             15U

/* Serial number words and the software calibration area (DS60001507) */
#define BOARD_SERIAL_ADDRS  { 0x008061FCU, 0x00806010U, 0x00806014U, \
                              0x00806018U }
#define BOARD_CALROW_ADDR   SW0_ADDR

/* DPLL0 at 120 MHz drives GCLK0 once sys_initialize() returns. */
#define CPU_CLOCK_HZ        120000000U

#endif /* BOARD_H */

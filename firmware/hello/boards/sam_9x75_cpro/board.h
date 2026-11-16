/*
 * SAM9X75 Curiosity Pro (EV29J11A) wiring for the hello image.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#ifndef BOARD_H
#define BOARD_H

#include "sam9x75d2g.h"

#define BOARD_BANNER     "SAM9X75D2G on SAM9X75 Curiosity Pro (EV29J11A)"
#define BOARD_DID_EXPECTED  "(expected 0x8975003X)"
/* DS60001813E Table 37.3: 0x8975003X, X the revision */
#define BOARD_CIDR          0x89750030U
#define BOARD_CIDR_MASK     0xFFFFFFF0U
#define BOARD_HAS_IDENTITY
#define BOARD_HAS_TICK

/*
 * DS50004158A: the console is the DBGU on PA26 (RX) / PA27 (TX), function
 * A (Table 3-19); the RGB LED's blue on PC20 through a MOSFET, so active
 * high (Table 3-21, Figure 3-43); the user button SW3 on PC9 to ground with
 * a 10 kOhm pull-up (Figure 3-42; Harmony names it USER_BUTTON).
 */
#define VCOM_USART          DBGU_REGS
#define VCOM_PID            ID_DBGU
#define VCOM_Handler        DBGU_Handler
#define VCOM_HANDLER_NAME   "DBGU_Handler"
#define VCOM_IRQ_LABEL      "irq47"
void DBGU_Handler(void);            /* src/console.c, through the AIC */
#define VCOM_TX_READY() \
    ((DBGU_REGS->DBGU_SR & DBGU_SR_TXRDY_Msk) != 0U)
#define VCOM_TX_DONE() \
    ((DBGU_REGS->DBGU_SR & DBGU_SR_TXEMPTY_Msk) != 0U)
#define VCOM_PUT(c)         (DBGU_REGS->DBGU_THR = (uint8_t)(c))
#define VCOM_TX_IRQ_ON()    (DBGU_REGS->DBGU_IER = DBGU_IER_TXRDY_Msk)
#define VCOM_TX_IRQ_OFF()   (DBGU_REGS->DBGU_IDR = DBGU_IDR_TXRDY_Msk)

#define LED0_PIO            PIOC_REGS
#define LED0_MASK           (1U << 20U)
#define SW0_PIO             PIOC_REGS
#define SW0_MASK            (1U << 9U)
#define LED0_ON()           (LED0_PIO->PIO_SODR = LED0_MASK)
#define LED0_OFF()          (LED0_PIO->PIO_CODR = LED0_MASK)
#define LED0_TOGGLE() do {                                       \
        if ((LED0_PIO->PIO_ODSR & LED0_MASK) != 0U) {            \
            LED0_PIO->PIO_CODR = LED0_MASK;                      \
        } else {                                                 \
            LED0_PIO->PIO_SODR = LED0_MASK;                      \
        }                                                        \
    } while (0)
#define LED0_INIT() do {                                         \
        LED0_PIO->PIO_PER = LED0_MASK;                           \
        LED0_PIO->PIO_OER = LED0_MASK;                           \
    } while (0)
/* The board's pull-up; the pad's own is left off, as Harmony leaves it */
#define SW0_INIT() do {                                          \
        SW0_PIO->PIO_PER = SW0_MASK;                             \
        SW0_PIO->PIO_ODR = SW0_MASK;                             \
    } while (0)
#define SW0_PRESSED()       ((SW0_PIO->PIO_PDSR & SW0_MASK) == 0U)

/* DS60001813E 25: CPU_CLK 800 MHz, MCK = CPU_CLK / 3, as the boot chain
 * leaves them */
#define CPU_CLOCK_HZ        800000000U
#define MCK_HZ              266666666U

/* ARMv5: no CPS instruction and no WFI; the ARM926EJ-S waits on CP15 c7 */
#define __WFI()     __asm volatile("mcr p15, 0, %0, c7, c0, 4" : : "r"(0) \
                                   : "memory")

#endif /* BOARD_H */

/*
 * SAMA7D65 Curiosity Pro (EV75M38A) wiring for the hello image.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#ifndef BOARD_H
#define BOARD_H

#include "sama7d65.h"

#define BOARD_BANNER     "SAMA7D65 on SAMA7D65 Curiosity Pro (EV75M38A)"
#define BOARD_DID_EXPECTED  "(expected 0x8026211X)"
/* ATDF CHIPID_CIDR (SAMA7D65_DFP 1.13.139); the low nibble is the revision */
#define BOARD_CIDR          0x80262110U
#define BOARD_CIDR_MASK     0xFFFFFFF0U
#define BOARD_HAS_IDENTITY
#define BOARD_HAS_TICK

/*
 * DS50004143A: the console ("DBGU" on the board) is FLEXCOM6 on PD18 (TX,
 * IO0) / PD19 (RX, IO1), function B in the ATDF's signals (Table 3-25); the
 * RGB LED's blue on PA21 through a TN2106 MOSFET, so active high (Table
 * 3-27, Figure 3-43); the user button SW3 on PC10 to ground with a 10 kOhm
 * pull-up (Figure 3-42).
 */
#define VCOM_USART          FLEXCOM6_REGS
#define VCOM_IRQ_ID         72U         /* FLEXCOM6_IRQn: its GIC id */
#define VCOM_Handler        FLEXCOM6_Handler
#define VCOM_HANDLER_NAME   "FLEXCOM6_Handler"
#define VCOM_IRQ_LABEL      "irq72"
void FLEXCOM6_Handler(void);        /* src/console.c, through the GIC */
#define VCOM_TX_READY() \
    ((FLEXCOM6_REGS->FLEX_US_CSR & FLEX_US_CSR_TXRDY_Msk) != 0U)
#define VCOM_TX_DONE() \
    ((FLEXCOM6_REGS->FLEX_US_CSR & FLEX_US_CSR_TXEMPTY_Msk) != 0U)
#define VCOM_PUT(c)         (FLEXCOM6_REGS->FLEX_US_THR = (uint8_t)(c))
#define VCOM_TX_IRQ_ON()    (FLEXCOM6_REGS->FLEX_US_IER = FLEX_US_IER_TXRDY_Msk)
#define VCOM_TX_IRQ_OFF()   (FLEXCOM6_REGS->FLEX_US_IDR = FLEX_US_IDR_TXRDY_Msk)

#define LED0_PIO            PIOA_REGS
#define LED0_MASK           (1U << 21U)
#define SW0_PIO             PIOC_REGS
#define SW0_MASK            (1U << 10U)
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
        LED0_PIO->PIO_MSKR = LED0_MASK;                          \
        LED0_PIO->PIO_CFGR = PIO_CFGR_DIR_Msk;                   \
    } while (0)
/* The board's pull-up; the pad's own is left off */
#define SW0_INIT() do {                                          \
        SW0_PIO->PIO_MSKR = SW0_MASK;                            \
        SW0_PIO->PIO_CFGR = 0U;                                  \
    } while (0)
#define SW0_PRESSED()       ((SW0_PIO->PIO_PDSR & SW0_MASK) == 0U)

/* Harmony's projects: CPU_CLOCK_FREQUENCY; FLEXCOM6 is on MCK8, 100 MHz
 * (DS60001851E Table 12.1 and the clock figure) */
#define CPU_CLOCK_HZ        800000000U
#define FLEXCOM6_CLOCK_HZ   100000000U

/* The PIO's groups, as Harmony's plib_pio.h names them */
#define PIOA_REGS           (&PIO_REGS->PIO_GROUP[0])
#define PIOC_REGS           (&PIO_REGS->PIO_GROUP[2])
#define PIOD_REGS           (&PIO_REGS->PIO_GROUP[3])

/* ARMv7-A's wait for interrupt, unless the pack's core header has it */
#ifndef __WFI
#define __WFI()     __asm volatile("wfi" : : : "memory")
#endif

#endif /* BOARD_H */

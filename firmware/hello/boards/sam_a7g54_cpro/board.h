/*
 * SAMA7G54 Curiosity Pro (EV53H00A) wiring for the hello image.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#ifndef BOARD_H
#define BOARD_H

#include "sama7g54.h"

#define BOARD_BANNER     "SAMA7G54 on SAMA7G54 Curiosity Pro (EV53H00A)"
#define BOARD_DID_EXPECTED  "(expected 0x8016211X)"
/* ATDF CHIPID_CIDR (SAMA7G5_DFP 1.16.352); the low nibble is the revision */
#define BOARD_CIDR          0x80162110U
#define BOARD_CIDR_MASK     0xFFFFFFF0U
#define BOARD_HAS_IDENTITY
#define BOARD_HAS_TICK

/*
 * The kit's schematic (SAMA7G54_cPRO REV1): the console ("DBGU" on the
 * board, sheet 8) is FLEXCOM3 on PD16 (TX, IO0) / PD17 (RX, IO1), function F
 * in the ATDF's signals, as Harmony's SAMA7G5-EK projects set it; the RGB
 * LED's blue on PB15 through a TN2106 MOSFET, so active high (sheet 27); the
 * user button SW3 on PD19 to ground with a 10 kOhm pull-up, R273 (sheet 27).
 */
#define VCOM_USART          FLEXCOM3_REGS
#define VCOM_IRQ_ID         73U         /* FLEXCOM3_IRQn: its GIC id */
#define VCOM_Handler        FLEXCOM3_Handler
#define VCOM_HANDLER_NAME   "FLEXCOM3_Handler"
#define VCOM_IRQ_LABEL      "irq73"
void FLEXCOM3_Handler(void);        /* src/console.c, through the GIC */
#define VCOM_TX_READY() \
    ((FLEXCOM3_REGS->FLEX_US_CSR & FLEX_US_CSR_TXRDY_Msk) != 0U)
#define VCOM_TX_DONE() \
    ((FLEXCOM3_REGS->FLEX_US_CSR & FLEX_US_CSR_TXEMPTY_Msk) != 0U)
#define VCOM_PUT(c)         (FLEXCOM3_REGS->FLEX_US_THR = (uint8_t)(c))
#define VCOM_TX_IRQ_ON()    (FLEXCOM3_REGS->FLEX_US_IER = FLEX_US_IER_TXRDY_Msk)
#define VCOM_TX_IRQ_OFF()   (FLEXCOM3_REGS->FLEX_US_IDR = FLEX_US_IDR_TXRDY_Msk)

#define LED0_PIO            PIOB_REGS
#define LED0_MASK           (1U << 15U)
#define SW0_PIO             PIOD_REGS
#define SW0_MASK            (1U << 19U)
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

/* Harmony's projects: CPU_CLOCK_FREQUENCY; FLEXCOM3 is on MCK1, 200 MHz
 * (DS60001765D Table 12.1 and the block diagram) */
#define CPU_CLOCK_HZ        800000000U
#define FLEXCOM3_CLOCK_HZ   200000000U

/* The PIO's groups, as Harmony's plib_pio.h names them */
#define PIOB_REGS           (&PIO_REGS->PIO_GROUP[1])
#define PIOD_REGS           (&PIO_REGS->PIO_GROUP[3])

/* ARMv7-A's wait for interrupt, unless the pack's core header has it */
#ifndef __WFI
#define __WFI()     __asm volatile("wfi" : : : "memory")
#endif

#endif /* BOARD_H */

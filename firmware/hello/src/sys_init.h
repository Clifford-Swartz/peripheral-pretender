/*
 * Board bring-up interface of the hello image. Each board directory
 * (boards/<BOARD>/) provides board.h and board.c.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#ifndef SYS_INIT_H
#define SYS_INIT_H

#include <stdint.h>

#include "board.h"
#include "device_compat.h"

/*
 * LED0 and SW0 on a PORT. A board with other I/O (a classic SAM's PIO) gives
 * LED0_ON(), LED0_OFF(), LED0_TOGGLE(), LED0_INIT(), SW0_INIT() and
 * SW0_PRESSED() in board.h, and defines report_identity() in board.c.
 */
#ifndef LED0_ON
#ifdef BOARD_PIC32_GPIO
/* PIC32-style pins: LAT, TRIS, PORT and their shadows (WBZ, PIC32CX BZ) */
#define LED0_SET()          (LED0_GPIO->GPIO_LATSET = LED0_MASK)
#define LED0_CLR()          (LED0_GPIO->GPIO_LATCLR = LED0_MASK)
#define LED0_TOGGLE()       (LED0_GPIO->GPIO_LATINV = LED0_MASK)
#define LED0_INIT()         (LED0_GPIO->GPIO_TRISCLR = LED0_MASK)
#define SW0_PRESSED()       (((SW0_GPIO->GPIO_PORT >> SW0_PIN) & 1U) == 0U)
#define SW0_INIT()          ((void)0)       /* the board's own pull-up */
#else
#define LED0_SET()          (LED0_GROUP->PORT_OUTSET = LED0_MASK)
#define LED0_CLR()          (LED0_GROUP->PORT_OUTCLR = LED0_MASK)
#define LED0_TOGGLE()       (LED0_GROUP->PORT_OUTTGL = LED0_MASK)
#define LED0_INIT()         (LED0_GROUP->PORT_DIRSET = LED0_MASK)
#define SW0_PRESSED()       ((SW0_GROUP->PORT_IN & (1U << SW0_PIN)) == 0U)
#define SW0_INIT() do {                                                 \
        SW0_GROUP->PORT_DIRCLR = 1U << SW0_PIN;                         \
        SW0_GROUP->PORT_OUTSET = 1U << SW0_PIN;      /* pull-up */      \
        SW0_GROUP->PORT_PINCFG[SW0_PIN] = PORT_PINCFG_INEN_Msk |        \
                                          PORT_PINCFG_PULLEN_Msk;       \
    } while (0)
#endif
/* LED0 on and off; boards with an active-high LED0 say LED0_ACTIVE_HIGH */
#ifdef LED0_ACTIVE_HIGH
#define LED0_ON()           LED0_SET()
#define LED0_OFF()          LED0_CLR()
#else
#define LED0_ON()           LED0_CLR()
#define LED0_OFF()          LED0_SET()
#endif
#endif /* LED0_ON */

/* board.c: Harmony's SYS_Initialize for the board, access for access */
void sys_initialize(void);
/* board.c: one line per SYS_Initialize step, read back with checks */
void report_steps(void);
/* board.c, on a board without a DSU: what identifies the chip */
void report_identity(void);

/* util.h: put_field(), put_checked() for report_steps() */
#include "util.h"

#endif /* SYS_INIT_H */

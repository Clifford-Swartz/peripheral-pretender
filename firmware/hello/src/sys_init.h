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

/* LED0 on and off; boards with an active-high LED0 say LED0_ACTIVE_HIGH */
#ifdef BOARD_PIC32_GPIO
/* PIC32-style pins: LAT, TRIS, PORT and their shadows (WBZ, PIC32CX BZ) */
#define LED0_SET()          (LED0_GPIO->GPIO_LATSET = LED0_MASK)
#define LED0_CLR()          (LED0_GPIO->GPIO_LATCLR = LED0_MASK)
#define LED0_TOGGLE()       (LED0_GPIO->GPIO_LATINV = LED0_MASK)
#define LED0_OUTPUT()       (LED0_GPIO->GPIO_TRISCLR = LED0_MASK)
#define SW0_LEVEL()         ((SW0_GPIO->GPIO_PORT >> SW0_PIN) & 1U)
#else
#define LED0_SET()          (LED0_GROUP->PORT_OUTSET = LED0_MASK)
#define LED0_CLR()          (LED0_GROUP->PORT_OUTCLR = LED0_MASK)
#define LED0_TOGGLE()       (LED0_GROUP->PORT_OUTTGL = LED0_MASK)
#define LED0_OUTPUT()       (LED0_GROUP->PORT_DIRSET = LED0_MASK)
#define SW0_LEVEL()         ((SW0_GROUP->PORT_IN >> SW0_PIN) & 1U)
#endif
#ifdef LED0_ACTIVE_HIGH
#define LED0_ON()           LED0_SET()
#define LED0_OFF()          LED0_CLR()
#else
#define LED0_ON()           LED0_CLR()
#define LED0_OFF()          LED0_SET()
#endif

/* board.c: Harmony's SYS_Initialize for the board, access for access */
void sys_initialize(void);
/* board.c: one line per SYS_Initialize step, read back with checks */
void report_steps(void);

/* util.h: put_field(), put_checked() for report_steps() */
#include "util.h"

#endif /* SYS_INIT_H */

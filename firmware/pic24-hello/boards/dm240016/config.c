/*
 * DM240016 configuration words: FRC at 8 MHz, the watchdog off.
 * Settings as Microchip's demo (system.c) has them, except the clock.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include <xc.h>

#pragma config FNOSC = FRC
#pragma config PLLMODE = DISABLED
#pragma config IESO = OFF
#pragma config POSCMD = NONE
#pragma config OSCIOFCN = ON
#pragma config IOL1WAY = OFF
#pragma config FCKSM = CSECMD
#pragma config FWDTEN = ON_SWDTEN
#pragma config ICS = PGD2
#pragma config JTAGEN = OFF

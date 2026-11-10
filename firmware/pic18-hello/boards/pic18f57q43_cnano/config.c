/*
 * Configuration bits of the PIC18F57Q43 for pic18-hello: HFINTOSC at
 * 64 MHz from reset, no watchdog, the vectored interrupt controller,
 * low-voltage programming as the Curiosity Nano's debugger needs it.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include <xc.h>

#pragma config FEXTOSC = OFF, RSTOSC = HFINTOSC_64MHZ
#pragma config CLKOUTEN = OFF, PR1WAY = OFF, CSWEN = ON, FCMEN = OFF
#pragma config MCLRE = EXTMCLR, PWRTS = PWRT_OFF, MVECEN = ON, IVT1WAY = OFF
#pragma config LPBOREN = OFF, BOREN = SBORDIS
#pragma config BORV = VBOR_1P9, ZCD = OFF, PPS1WAY = OFF, STVREN = ON
#pragma config LVP = ON, XINST = OFF
#pragma config WDTCPS = WDTCPS_31, WDTE = OFF
#pragma config BBEN = OFF, SAFEN = OFF, DEBUG = OFF
#pragma config WRTB = OFF, WRTC = OFF, WRTD = OFF, WRTSAF = OFF, WRTAPP = OFF
#pragma config CP = OFF

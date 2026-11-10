/*
 * PIC18F57Q43 Curiosity Nano (DM164150) wiring for pic18-hello.
 *
 * DS40002186B (user guide): LED0 on RF3 (yellow, to VDD: active low), SW0
 * on RB4 to ground with no external pull-up (enable WPUB4), the virtual
 * COM port on RF0 (target TX) and RF1 (target RX). The UART reaches RF0
 * through PPS: UART1 TX is output code 0x20 (DS40002147H Table 21-2), RF1
 * is input code 0b101001 (port F, pin 1; Table 21-1).
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#ifndef PIC18_HELLO_BOARD_H
#define PIC18_HELLO_BOARD_H

#include <xc.h>

#define _XTAL_FREQ      64000000UL      /* HFINTOSC 64 MHz, config.c */

#define BOARD_BANNER    "PIC18F57Q43 on PIC18F57Q43 Curiosity Nano (DM164150)"

#define LED0_ON()       (LATFbits.LATF3 = 0)
#define LED0_OFF()      (LATFbits.LATF3 = 1)
#define LED0_TOGGLE()   (LATFbits.LATF3 ^= 1)
#define LED0_INIT()     do { LED0_OFF(); TRISFbits.TRISF3 = 0; } while (0)

#define SW0_INIT()      do { TRISBbits.TRISB4 = 1; ANSELBbits.ANSELB4 = 0; \
                             WPUBbits.WPUB4 = 1; } while (0)
#define SW0_PRESSED()   (!PORTBbits.RB4)

/* Virtual COM port: UART1, TX on RF0, RX on RF1 */
#define VCOM_PINS() do { \
        ANSELFbits.ANSELF0 = 0; ANSELFbits.ANSELF1 = 0; \
        TRISFbits.TRISF0 = 0; TRISFbits.TRISF1 = 1; \
        RF0PPS = 0x20; U1RXPPS = 0x29; \
    } while (0)
#define VCOM_CON0       U1CON0
#define VCOM_CON1       U1CON1
#define VCOM_BRGL       U1BRGL
#define VCOM_BRGH       U1BRGH
#define VCOM_TXB        U1TXB
#define VCOM_TX_READY() (PIR4bits.U1TXIF)
#define VCOM_TX_DONE()  (U1ERRIRbits.TXMTIF)

/* Timer0 interrupt vector of the vectored interrupt controller */
#define TMR0_IRQ        TMR0
#define TMR0_IE         PIE3bits.TMR0IE
#define TMR0_IF         PIR3bits.TMR0IF

#endif /* PIC18_HELLO_BOARD_H */

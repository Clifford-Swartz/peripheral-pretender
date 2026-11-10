/*
 * PIC24FJ256GA7 Curiosity (DM240016) wiring for pic24-hello.
 *
 * Microchip's DM240016 demo code (pic24fj256ga7_curiosity_board_demo.zip:
 * bsp/leds.c, bsp/buttons.c, bsp/hardware.txt): LED1 on RA8 and LED2 on
 * RA9 (lit when high), S1 on RA11 and S2 on RA12 (low when pressed, the
 * board pulls them up), mikroBUS A UART TX on RB0 (RP0), RX on RB1 (RP1).
 * The kit's debugger (PKOB) has no virtual COM port: the console is UART1
 * on mikroBUS A. PPS (DS30010118E Table 11-7): U1TX is output function 3.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#ifndef PIC24_HELLO_KIT_H
#define PIC24_HELLO_KIT_H

#define BOARD_BANNER    "PIC24FJ256GA705 on PIC24FJ256GA7 Curiosity (DM240016)"

/* FRC, 8 MHz (config.c: FNOSC = FRC); FCY = FOSC / 2 */
#define FCY             4000000UL

/* LED0: LED1 on RA8, active high. SW0: S1 on RA11 to ground. */
#define LED0_ON()       (LATAbits.LATA8 = 1)
#define LED0_OFF()      (LATAbits.LATA8 = 0)
#define LED0_TOGGLE()   (LATAbits.LATA8 ^= 1)
#define LED0_INIT()     (TRISAbits.TRISA8 = 0)
#define SW0_PRESSED()   (!PORTAbits.RA11)
#define SW0_INIT()      (TRISAbits.TRISA11 = 1)

/* Console: UART1, TX RB0/RP0, RX RB1/RP1 (mikroBUS A) */
#define CONSOLE_MODE    U1MODE
#define CONSOLE_STA     U1STA
#define CONSOLE_TXREG   U1TXREG
#define CONSOLE_BRG     U1BRG
#define BOARD_PINS_INIT() do {                                      \
        ANSBbits.ANSB0 = 0;                                         \
        ANSBbits.ANSB1 = 0;                                         \
        TRISBbits.TRISB0 = 0;                                       \
        RPOR0bits.RP0R = 3;             /* U1TX */                  \
        RPINR18bits.U1RXR = 1;          /* RP1 */                   \
    } while (0)

#endif /* PIC24_HELLO_KIT_H */

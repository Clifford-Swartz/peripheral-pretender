/*
 * The interrupt and reset model of a PIC18 with the vectored interrupt
 * controller, checked against the data sheet (DS40002147H): prints one line
 * per check and "PP:EXIT 0" when all hold.
 *
 * 1. User priority (11.4.1): a low priority software interrupt runs with
 *    INTCON1.STAT = 01; a high priority Timer0 flag set inside it preempts
 *    it with STAT = 11; back in the low handler STAT is 01 again; in main
 *    it is 00 (11.13.2).
 * 2. Natural order (11.4.2): with IPEN = 0, SWINT (vector 0) and TMR0
 *    (vector 31) pending together run in vector order.
 * 3. Context save (11.6): main's PRODL and FSR0 survive handlers that
 *    change them (XC8 relies on the hardware context save).
 * 4. Resets (14): the RESET instruction clears PCON0.RI; a stack overflow
 *    resets with STVREN and sets PCON0.STKOVF.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "console.h"

#define MAGIC 0xA5C3u

static __persistent uint16_t magic;
static __persistent uint8_t stage;
static __persistent uint8_t fails;

static volatile uint8_t order[8];
static volatile uint8_t n_order;
static volatile uint8_t stat_low, stat_high, stat_back;

void __interrupt(irq(SWINT), base(8)) sw_isr(void)
{
    order[n_order++] = 0;
    stat_low = INTCON1 >> 6;
    if (INTCON0bits.IPEN) {
        PIR3bits.TMR0IF = 1;        /* the high priority one preempts */
        stat_back = INTCON1 >> 6;
    }
    PRODL = 0x11;
    FSR0 = 0x0123;
    PIR0bits.SWIF = 0;
}

void __interrupt(irq(TMR0), base(8)) tmr0_isr(void)
{
    order[n_order++] = 31;
    stat_high = INTCON1 >> 6;
    PRODL = 0x22;
    FSR0 = 0x0456;
    PIR3bits.TMR0IF = 0;
}

void __interrupt(irq(default), base(8)) default_isr(void)
{
    order[n_order++] = 0xEE;
}

static void check(const char *what, uint8_t got, uint8_t want)
{
    console_puts(got == want ? "ok   " : "FAIL ");
    console_puts(what);
    console_puts(" = 0x");
    console_hex2(got);
    if (got != want) {
        console_puts(" want 0x");
        console_hex2(want);
        fails++;
    }
    console_puts("\r\n");
}

static void deep(void)
{
    asm("rcall _deep");
}

void main(void)
{
    console_init();
    if (magic != MAGIC) {
        magic = MAGIC;
        stage = 0;
        fails = 0;
    }

    if (stage == 0) {
        console_puts("PP irq: " BOARD_BANNER "\r\n");
        /* 1. User priority: SWINT low, TMR0 high */
        INTCON0bits.IPEN = 1;
        IPR0bits.SWIP = 0;
        IPR3bits.TMR0IP = 1;
        PIE0bits.SWIE = 1;
        PIE3bits.TMR0IE = 1;
        INTCON0bits.GIEL = 1;
        INTCON0bits.GIEH = 1;
        PRODL = 0x5A;
        FSR0 = 0x0789;
        PIR0bits.SWIF = 1;
        NOP();
        NOP();
        check("preempted order[0]", order[0], 0);
        check("preempted order[1]", order[1], 31);
        check("STAT in low ISR", stat_low, 1);
        check("STAT in high over low", stat_high, 3);
        check("STAT back in low ISR", stat_back, 1);
        check("STAT in main", INTCON1 >> 6, 0);
        check("PRODL kept", PRODL, 0x5A);
        check("FSR0L kept", FSR0L, 0x89);
        check("FSR0H kept", FSR0H, 0x07);

        /* 2. Natural order with IPEN = 0 */
        INTCON0bits.GIE = 0;
        INTCON0bits.IPEN = 0;
        n_order = 0;
        PIR3bits.TMR0IF = 1;
        PIR0bits.SWIF = 1;
        INTCON0bits.GIE = 1;
        NOP();
        NOP();
        check("pending together order[0]", order[0], 0);
        check("pending together order[1]", order[1], 31);
        INTCON0bits.GIE = 0;

        /* 4. RESET instruction */
        check("PCON0.RI after POR", PCON0bits.RI, 1);
        stage = 1;
        console_flush();
        asm("RESET");
    } else if (stage == 1) {
        check("PCON0.RI after RESET", PCON0bits.RI, 0);
        PCON0bits.RI = 1;
        check("PCON0.STKOVF before", PCON0bits.STKOVF, 0);
        stage = 2;
        console_flush();
        deep();
    } else {
        check("PCON0.STKOVF after overflow", PCON0bits.STKOVF, 1);
        check("STKPTR after the reset", STKPTR, 0);
        PCON0bits.STKOVF = 0;
        console_puts(fails ? "PP:EXIT 1\r\n" : "PP:EXIT 0\r\n");
        console_flush();
        magic = 0;
        for (;;) {
        }
    }
    for (;;) {
    }
}

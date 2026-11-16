/*
 * Interrupt and trap tests: software-set IFS flags with IEC and IPC, the
 * CPU priority (SR.IPL), nesting, a lower priority waiting for RETFIE,
 * the exception stack frame (PC, then SRL:IPL3:PC<22:16>), GIE, the
 * address error and math error traps (INTCON1). Same frame as the
 * assembly tests (tests/isa.c): results in isa_results, their number in
 * isa_count; golden from the MPLAB X simulator (tests/golden/isa_irq.txt).
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "board.h"

#define N 48

uint16_t isa_results[N];
const uint16_t __attribute__((space(prog))) isa_count = N;
static volatile uint16_t n;
volatile uint16_t frame[2];
static volatile uint16_t nest_seen;

static void put(uint16_t v)
{
    if (n < N) {
        isa_results[n++] = v;
    }
}

/* Timer1's vector, priority 4: records SR and the stacked frame */
void __attribute__((interrupt, no_auto_psv)) _T1Interrupt(void)
{
    IFS0bits.T1IF = 0;
    put(0x7100 | (SR & 0xff));
    if (nest_seen == 1) {
        /* raise INT0 at priority 6: nests now */
        IFS0bits.INT0IF = 1;
        put(0x7101);
        nest_seen = 2;
    }
}

/* INT0, priority 6 */
void __attribute__((interrupt, no_auto_psv)) _INT0Interrupt(void)
{
    IFS0bits.INT0IF = 0;
    put(0x6000 | (SR & 0xff));
}

/* UART1 RX vector used as a priority 2 source */
void __attribute__((interrupt, no_auto_psv)) _U1RXInterrupt(void)
{
    IFS0bits.U1RXIF = 0;
    put(0x2000 | (SR & 0xff));
}

/*
 * A spare source: IC1 (IFS0<1>) on the PIC24F, CNA (IFS0<2>) on the
 * dsPIC33C, which has no IC1
 */
#ifdef _IC1IF
#define SPARE_IF    IFS0bits.IC1IF
#define SPARE_IE    IEC0bits.IC1IE
#define SPARE_IP    IPC0bits.IC1IP
#define SPARE_ISR   "__IC1Interrupt"
#define SPARE_BIT   "1"
#else
#define SPARE_IF    IFS0bits.CNAIF
#define SPARE_IE    IEC0bits.CNAIE
#define SPARE_IP    IPC0bits.CNAIP
#define SPARE_ISR   "__CNAInterrupt"
#define SPARE_BIT   "2"
#endif

/*
 * Its vector, in assembly so nothing is pushed before it looks: the
 * frame is [W15-4] PC<15:0>, [W15-2] SRL:IPL3:PC<22:16>
 */
__asm__(".global " SPARE_ISR "\n"
        SPARE_ISR ":\n"
        "    push w0\n"
        "    mov [w15-6], w0\n"
        "    mov w0, _frame\n"
        "    mov [w15-4], w0\n"
        "    mov w0, _frame+2\n"
        "    bclr _IFS0, #" SPARE_BIT "\n"
        "    pop w0\n"
        "    retfie\n");

void __attribute__((interrupt, no_auto_psv)) _AddressError(void)
{
    put(0xae00 | (INTCON1 & 0xff));
    INTCON1bits.ADDRERR = 0;
}

void __attribute__((interrupt, no_auto_psv)) _MathError(void)
{
    put(0x3e00 | (INTCON1 & 0xff));
    INTCON1bits.MATHERR = 0;
}

void isa_test(void)
{
    volatile uint16_t a = 7, z = 0, one = 1;
    volatile uint16_t *odd;

#ifndef _IC1IF
    /*
     * dsPIC33C: the data sheets reset GIE to 1, the simulator (and the
     * EDC) to 0; set it so both run the same test
     */
    INTCON2bits.GIE = 1;
#endif
    IPC0bits.T1IP = 4;
    IPC0bits.INT0IP = 6;
    IPC2bits.U1RXIP = 2;
    SPARE_IP = 3;
    IEC0bits.T1IE = 1;
    IEC0bits.INT0IE = 1;
    IEC0bits.U1RXIE = 1;

    /* 1. taken at once */
    IFS0bits.T1IF = 1;
    put(0x0001);

    /* 2. masked by SR.IPL 5, taken when it drops */
    SRbits.IPL = 5;
    IFS0bits.T1IF = 1;
    put(0x0002);
    SRbits.IPL = 0;
    put(0x0003);

    /* 3. nesting: T1 raises INT0 (6 > 4) */
    nest_seen = 1;
    IFS0bits.T1IF = 1;
    put(0x0004);

    /* 4. a lower priority waits for the higher one's RETFIE */
    SRbits.IPL = 3;
    IFS0bits.U1RXIF = 1;
    IFS0bits.T1IF = 1;
    put(0x0005);
    SRbits.IPL = 0;
    put(0x0006);

    /* 5. two pending at once: priority first */
    SRbits.IPL = 7;
    IFS0bits.U1RXIF = 1;
    IFS0bits.INT0IF = 1;
    IFS0bits.T1IF = 1;
    SRbits.IPL = 0;
    put(0x0007);

    /* 6. GIE clear masks everything */
    INTCON2bits.GIE = 0;
    IFS0bits.T1IF = 1;
    put(0x0008);
    INTCON2bits.GIE = 1;
    put(0x0009);

    /* 7. the stack frame: return PC, then SRL:IPL3:PC<22:16> */
    SPARE_IE = 1;
    SR = 0x0005;                      /* C and OV set, IPL 0 */
    SPARE_IF = 1;
    put(frame[1]);
    put(frame[0]);

    /* 8. traps: a misaligned word read, a division by zero */
    odd = (volatile uint16_t *)((uint16_t)&isa_results[0] + one);
    put(*odd != 0xffff ? 0x00a1 : 0x00a1);
    put(a / z);
    put(INTCON1 & 0x1e);
}

/*
 * Configuration Change Protection on the AVR64EA48: which writes to a
 * protected register land. One line per check, then "PP:EXIT n", n the
 * failed checks. The register is CLKCTRL.MCLKCTRLB (DS40002324 12.5.2,
 * Property: Configuration Change Protection); after each check it goes
 * back to its reset value, OSCHF / 6, so the console keeps its baud rate.
 *
 * Expectations, from DS40002324: 7.4.6.1 (the protected write must come
 * "within four instructions" of the IOREG signature; any other data write
 * ends the window), 7.6.1 (CPU.CCP: 0xD8 IOREG, 0x9D SPM; reads 1 in bit 0
 * while the IOREG window is open). Silicon has confirmed the first two
 * checks (docs/research/twin-vs-instruments.md, finding 1); the rest are
 * the data sheet's word until a board runs this.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "board.h"
#include <avr/xmega.h>

#define MCLKB_RESET     (CLKCTRL_PDIV_DIV6_gc | CLKCTRL_PEN_bm)

static uint8_t failures;

static void check(const char *what, uint8_t got, uint8_t want)
{
    console_puts(what);
    console_puts(": ");
    console_hex2(got);
    if (got != want) {
        console_puts(" FAIL, want ");
        console_hex2(want);
        failures++;
    }
    console_puts("\r\n");
}

/* The value MCLKCTRLB was left with; then back to the reset value */
static uint8_t take(void)
{
    uint8_t v = CLKCTRL.MCLKCTRLB;

    _PROTECTED_WRITE(CLKCTRL.MCLKCTRLB, MCLKB_RESET);
    return v;
}

/* IOREG signature, @n NOPs, MCLKCTRLB = 0: the write is instruction n + 1 */
#define WRITE_AFTER(n)                                                  \
    __asm__ __volatile__(                                               \
        "out %[ccp], %[key]\n\t"                                        \
        ".rept " #n "\n\tnop\n\t.endr\n\t"                              \
        "sts %[reg], __zero_reg__\n\t"                                  \
        :: [ccp] "I" (_SFR_IO_ADDR(CCP)), [key] "r" ((uint8_t)CCP_IOREG_gc), \
           [reg] "i" (&CLKCTRL.MCLKCTRLB) : "memory")

int main(void)
{
    volatile uint8_t *ccp = &CCP;
    uint8_t v;

    console_init();
    console_puts("ccpwin: CLKCTRL.MCLKCTRLB under CCP\r\n");
    check("reset", CLKCTRL.MCLKCTRLB, MCLKB_RESET);

    /* The repro's planted bug: silicon leaves the register as it was */
    CLKCTRL.MCLKCTRLB = 0x00;
    check("unprotected", take(), MCLKB_RESET);

    _PROTECTED_WRITE(CLKCTRL.MCLKCTRLB, 0x00);
    check("protected", take(), 0x00);

    /* Within four instructions of the signature: 1st..4th land, 5th not */
    WRITE_AFTER(0);
    check("write 1st", take(), 0x00);
    WRITE_AFTER(1);
    check("write 2nd", take(), 0x00);
    WRITE_AFTER(2);
    check("write 3rd", take(), 0x00);
    WRITE_AFTER(3);
    check("write 4th", take(), 0x00);
    WRITE_AFTER(4);
    check("write 5th", take(), MCLKB_RESET);

    /* The SPM signature does not unlock an I/O register */
    __asm__ __volatile__(
        "out %[ccp], %[key]\n\t"
        "sts %[reg], __zero_reg__\n\t"
        :: [ccp] "I" (_SFR_IO_ADDR(CCP)), [key] "r" ((uint8_t)CCP_SPM_gc),
           [reg] "i" (&CLKCTRL.MCLKCTRLB) : "memory");
    check("spm key", take(), MCLKB_RESET);

    /* Another data write first ends the window */
    __asm__ __volatile__(
        "out %[ccp], %[key]\n\t"
        "sts %[gpr], __zero_reg__\n\t"
        "sts %[reg], __zero_reg__\n\t"
        :: [ccp] "I" (_SFR_IO_ADDR(CCP)), [key] "r" ((uint8_t)CCP_IOREG_gc),
           [gpr] "i" (&GPR.GPR0), [reg] "i" (&CLKCTRL.MCLKCTRLB)
        : "memory");
    check("write after a write", take(), MCLKB_RESET);

    /* CPU.CCP reads the open window */
    __asm__ __volatile__(
        "out %[ccp], %[key]\n\t"
        "in %[v], %[ccp]\n\t"
        : [v] "=r" (v)
        : [ccp] "I" (_SFR_IO_ADDR(CCP)), [key] "r" ((uint8_t)CCP_IOREG_gc)
        : "memory");
    check("ccp in window", v, 0x01);
    check("ccp after", CCP, 0x00);

    /* Signature and write through pointers (ST): the window still opens */
    __asm__ __volatile__(
        "st Z, %[key]\n\t"
        "st X, __zero_reg__\n\t"
        :: "z" (ccp), "x" (&CLKCTRL.MCLKCTRLB),
           [key] "r" ((uint8_t)CCP_IOREG_gc) : "memory");
    check("st pointers", take(), 0x00);

    console_puts("PP:EXIT ");
    if (failures >= 10) {
        console_putc((char)('0' + failures / 10));
    }
    console_putc((char)('0' + failures % 10));
    console_puts("\r\n");
    console_flush();
    for (;;) {
    }
}

/*
 * isa: the core, checked from inside. Each test computes something whose
 * result the MIPS32 Architecture for Programmers Volume II (the MIPS32
 * instruction set, Release 2) fixes, and compares it with the value written
 * here; then the exceptions, the core timer, a software interrupt, the
 * interrupt controller's EIC request and the shadow register set, as the
 * PIC32 Family Reference Manual section 2 (DS61113E) describes them, and
 * the same arithmetic again in MIPS16e (the PIC32MM's microAptiv UC, which
 * runs microMIPS only: the whole image is microMIPS, and the "mips16"
 * functions are too). Prints each failure and "PP:EXIT <failures>" (0:
 * all pass).
 *
 * The shadow set of priority 7: DEVCFG3.FSRSSEL on a PIC32MX (board.c),
 * PRISS.PRI7SS on a PIC32MM (set here; DS60001324B Register 7-2).
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include <sys/attribs.h>
#include "board.h"
#include "console.h"

static unsigned failures;

static void check(const char *what, uint32_t got, uint32_t want)
{
    if (got != want) {
        failures++;
        console_puts("FAIL ");
        console_puts(what);
        console_field("got", got);
        console_field("want", want);
        console_puts("\r\n");
    }
}

/* Keep the compiler from folding: the operands come from memory */
static volatile uint32_t va = 0x89ABCDEF, vb = 0x12345678, vc = 7;
static volatile int32_t vneg = -100;

#define R2(insn, out, in) __asm__ volatile(insn : "=r"(out) : "r"(in))

static void alu(void)
{
    uint32_t a = va, b = vb, r;
    uint64_t p;
    int32_t q;

    check("addu", a + b, 0x9BE02467);
    check("subu", b - a, 0x88888889);
    check("slt", (int32_t)a < (int32_t)b, 1);
    check("sltu", a < b, 0);
    check("sra", (uint32_t)((int32_t)a >> 4), 0xF89ABCDE);
    check("srl", a >> 4, 0x089ABCDE);
    check("sllv", b << (vc + 21), 0x80000000);
    R2("rotr %0, %1, 8", r, a);
    check("rotr", r, 0xEF89ABCD);
    R2("seb %0, %1", r, a);
    check("seb", r, 0xFFFFFFEF);
    R2("seh %0, %1", r, a);
    check("seh", r, 0xFFFFCDEF);
    R2("wsbh %0, %1", r, a);
    check("wsbh", r, 0xAB89EFCD);
    R2("ext %0, %1, 4, 12", r, a);
    check("ext", r, 0x00000CDE);
    r = b;
    __asm__ volatile("ins %0, %1, 8, 8" : "+r"(r) : "r"(a));
    check("ins", r, 0x1234EF78);
    R2("clz %0, %1", r, b);
    check("clz", r, 3);
    R2("clo %0, %1", r, a);
    check("clo", r, 1);
    __asm__ volatile("mul %0, %1, %2" : "=r"(r) : "r"(a), "r"(b));
    check("mul", r, 0xE242D208);
    p = (uint64_t)a * b;
    check("multu.hi", p >> 32, 0x09CA39E0);
    check("multu.lo", (uint32_t)p, 0xE242D208);
    p = (uint64_t)((int64_t)(int32_t)a * (int32_t)b);
    check("mult.hi", p >> 32, 0xF795E368);
    q = vneg / (int32_t)vc;
    check("div", q, (uint32_t)-14);
    check("mod", vneg % (int32_t)vc, (uint32_t)-2);
    check("divu", a / vc, 0x13AAD446);
    check("modu", a % vc, 5);
    {
        uint32_t hi, lo;

        __asm__ volatile("mtlo %2\n\tmthi %3\n\tmadd %4, %5\n\t"
                         "mflo %0\n\tmfhi %1"
                         : "=r"(lo), "=r"(hi)
                         : "r"(1u), "r"(2u), "r"(a), "r"(b));
        check("madd.lo", lo, 0xE242D209);
        check("madd.hi", hi, 0xF795E36A);
        __asm__ volatile("mtlo %2\n\tmthi %3\n\tmsubu %4, %5\n\t"
                         "mflo %0\n\tmfhi %1"
                         : "=r"(lo), "=r"(hi)
                         : "r"(0u), "r"(0u), "r"(a), "r"(b));
        check("msubu.lo", lo, 0x1DBD2DF8);
        check("msubu.hi", hi, 0xF635C61F);
    }
    {
        uint32_t d = 5, z = 0;

        __asm__ volatile("movn %0, %1, %2" : "+r"(d) : "r"(9u), "r"(z));
        check("movn", d, 5);
        __asm__ volatile("movz %0, %1, %2" : "+r"(d) : "r"(9u), "r"(z));
        check("movz", d, 9);
    }
}

static volatile uint8_t bytes[8] __attribute__((aligned(4))) =
    { 0x81, 0x82, 0x83, 0x84, 0x85, 0x86, 0x87, 0x88 };

static void loads(void)
{
    volatile uint8_t *p = bytes;
    uint32_t r;

    check("lb", (uint32_t)(int8_t)p[1], 0xFFFFFF82);
    check("lbu", p[1], 0x82);
    check("lh", (uint32_t)*(volatile int16_t *)(p + 2), 0xFFFF8483);
    check("lhu", *(volatile uint16_t *)(p + 2), 0x8483);
    /* An unaligned word, little endian: lwr then lwl (Volume II, LWL) */
    __asm__ volatile("lwr %0, 1(%1)\n\tlwl %0, 4(%1)"
                     : "=&r"(r) : "r"(p) : "memory");
    check("lwl/lwr", r, 0x85848382);
    __asm__ volatile("swr %0, 2(%1)\n\tswl %0, 5(%1)"
                     : : "r"(0x11223344u), "r"(p) : "memory");
    check("swl/swr lo", *(volatile uint32_t *)p, 0x33448281);
    check("swl/swr hi", *(volatile uint32_t *)(p + 4), 0x88871122);
    {
        uint32_t v, ok;

        __asm__ volatile("ll %0, 0(%2)\n\taddiu %0, %0, 1\n\t"
                         "sc %0, 0(%2)\n\tmove %1, %0"
                         : "=&r"(v), "=r"(ok) : "r"(p) : "memory");
        check("ll/sc", ok, 1);
        check("ll/sc value", *(volatile uint32_t *)p, 0x33448282);
    }
}

/* --- Exceptions ------------------------------------------------------ */

static volatile uint32_t exc_cause, exc_epc, exc_badvaddr;

/* XC32 calls this for every general exception: note it, step over it */
void _general_exception_handler(void)
{
    exc_cause = _CP0_GET_CAUSE();
    exc_epc = _CP0_GET_EPC();
    exc_badvaddr = _CP0_GET_BADVADDR();
    _CP0_SET_EPC(exc_epc + 4);
}

static void exceptions(void)
{
    uint32_t big = 0x7FFFFFFF, sink;

    /* An lw at an odd address (the compiler would split a C access) */
    exc_cause = 0;
    __asm__ volatile("lw %0, 1(%1)" : "=r"(sink) : "r"(bytes) : "memory");
    (void)sink;
    check("AdEL code", (exc_cause >> 2) & 0x1F, 4);
    check("AdEL badvaddr", exc_badvaddr, (uint32_t)(bytes + 1));
    exc_cause = 0;
    __asm__ volatile("add %0, %0, %1" : "+r"(big) : "r"(1u));
    check("Ov code", (exc_cause >> 2) & 0x1F, 12);
    check("Ov keeps rd", big, 0x7FFFFFFF);
    exc_cause = 0;
    __asm__ volatile("syscall");
    check("Sys code", (exc_cause >> 2) & 0x1F, 8);
    exc_cause = 0;
    __asm__ volatile("teq $0, $0");
    check("Tr code", (exc_cause >> 2) & 0x1F, 13);
}

/* --- Interrupts ------------------------------------------------------ */

static volatile uint32_t ct_count, cs0_count, srs_css, srs_pss, srs_ripl;
static volatile uint32_t srs_intstat, srs_sp_prev;

void __ISR(_CORE_TIMER_VECTOR, IPL2SOFT) core_timer_isr(void)
{
    ct_count++;
    _CP0_SET_COMPARE(_CP0_GET_COUNT() + 0x7FFFFFFF);
    IFS0CLR = _IFS0_CTIF_MASK;
}

void __ISR(_CORE_SOFTWARE_0_VECTOR, IPL3SOFT) cs0_isr(void)
{
    cs0_count++;
    _CP0_BIC_CAUSE(1 << 8);
    IFS0CLR = _IFS0_CS0IF_MASK;
}

/* Priority 7 is the shadow set's (board.c: FSRSSEL = PRIORITY_7) */
void __ISR(_CORE_SOFTWARE_1_VECTOR, IPL7SRS) cs1_isr(void)
{
    uint32_t srsctl = _CP0_GET_SRSCTL(), prev;

    srs_css = srsctl & 0xF;
    srs_pss = (srsctl >> 6) & 0xF;
    srs_ripl = (_CP0_GET_CAUSE() >> 10) & 0x3F;
    srs_intstat = INTSTAT;
    __asm__ volatile("rdpgpr %0, $sp" : "=r"(prev));
    srs_sp_prev = prev;
    _CP0_BIC_CAUSE(1 << 9);
    IFS0CLR = _IFS0_CS1IF_MASK;
}

static void interrupts(void)
{
    uint32_t start, sp;

    IPC0CLR = _IPC0_CTIP_MASK | _IPC0_CS0IP_MASK | _IPC0_CS1IP_MASK;
    IPC0SET = (2 << _IPC0_CTIP_POSITION) | (3 << _IPC0_CS0IP_POSITION) |
              (7 << _IPC0_CS1IP_POSITION);
    IFS0CLR = _IFS0_CTIF_MASK | _IFS0_CS0IF_MASK | _IFS0_CS1IF_MASK;
    IEC0SET = _IEC0_CTIE_MASK | _IEC0_CS0IE_MASK | _IEC0_CS1IE_MASK;
    INTCONSET = _INTCON_MVEC_MASK;
#ifdef _PRISS_PRI7SS_POSITION
    PRISS = 1 << _PRISS_PRI7SS_POSITION;
#endif
    __builtin_enable_interrupts();

    /* Core timer: Compare 1000 counts ahead */
    _CP0_SET_COMPARE(_CP0_GET_COUNT() + 1000);
    start = _CP0_GET_COUNT();
    while (!ct_count && _CP0_GET_COUNT() - start < 1000000) {
    }
    check("core timer", ct_count, 1);

    _CP0_BIS_CAUSE(1 << 8);
    for (start = 0; !cs0_count && start < 1000; start++) {
    }
    check("software 0", cs0_count, 1);

    __asm__ volatile("move %0, $sp" : "=r"(sp));
    _CP0_BIS_CAUSE(1 << 9);
    for (start = 0; !srs_css && start < 1000; start++) {
    }
    check("srs CSS", srs_css, 1);
    check("srs PSS", srs_pss, 0);
    check("srs RIPL", srs_ripl, 7);
    check("srs INTSTAT", srs_intstat, (7 << 8) | _CORE_SOFTWARE_1_VECTOR);
    check("srs rdpgpr sp", srs_sp_prev, sp);
    check("srs back in set 0", _CP0_GET_SRSCTL() & 0xF, 0);

    __builtin_disable_interrupts();
}

/* --- MIPS16e ---------------------------------------------------------- */

/* The compressed ISA of the core: MIPS16e, or microMIPS on a microAptiv UC */
#if defined(__mips_micromips)
#define COMPRESSED __attribute__((micromips, noinline))
#else
#define COMPRESSED __attribute__((mips16, noinline))
#endif

static uint32_t COMPRESSED
m16_sum(volatile uint32_t *v, unsigned n)
{
    uint32_t s = 0;

    for (unsigned i = 0; i < n; i++) {
        s = (s << 3) ^ (v[i] + i);
    }
    return s;
}

static uint32_t __attribute__((noinline))
m32_sum(volatile uint32_t *v, unsigned n)
{
    uint32_t s = 0;

    for (unsigned i = 0; i < n; i++) {
        s = (s << 3) ^ (v[i] + i);
    }
    return s;
}

static int32_t COMPRESSED m16_div(int32_t a, int32_t b)
{
    return a / b + a % b;
}

static volatile uint32_t words[5] = { 1, 0x80000000, 0xDEADBEEF, 42, 7 };

static void mips16(void)
{
    check("mips16 sum", m16_sum(words, 5), m32_sum(words, 5));
    check("mips16 sum value", m16_sum(words, 5), 0xAB6FAF23);
    check("mips16 div", (uint32_t)m16_div(vneg, vc), (uint32_t)(-14 - 2));
}

int main(void)
{
    console_init();
    console_puts("\r\nPP pic32m-hello isa: " BOARD_BANNER "\r\n");
    alu();
    loads();
    exceptions();
    interrupts();
    mips16();
    console_puts("isa: ");
    console_hex(failures, 2);
    console_puts(" failures\r\n");
    console_exit(failures > 9 ? 9 : failures);
}

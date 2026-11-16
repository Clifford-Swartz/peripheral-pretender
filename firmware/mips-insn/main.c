/*
 * PIC32 MIPS instruction test image: main and the exception handler.
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 *
 * main() runs insn_test() (insn.S, from gen_insn.py) and stops at done().
 * Every exception the test raises comes to _general_exception_handler(),
 * which counts it, keeps its Cause and BadVAddr, and resumes after the
 * faulting instruction (none is in a delay slot). Nothing touches a
 * peripheral: the image runs on a CPU with flash and RAM only.
 */
#include <stdint.h>
#include <xc.h>

void insn_test(void);

volatile uint32_t exc_count, exc_cause, exc_badvaddr, exc_epc;

void _general_exception_handler(void)
{
    exc_count++;
    exc_cause = _CP0_GET_CAUSE();
    exc_badvaddr = _CP0_GET_BADVADDR();
    exc_epc = _CP0_GET_EPC();
    _CP0_SET_EPC(exc_epc + 4);
}

void __attribute__((noinline)) done(void)
{
    for (;;) {
        __asm__ volatile("nop");
    }
}

int main(void)
{
    insn_test();
    done();
    return 0;
}

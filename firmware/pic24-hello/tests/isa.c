/*
 * The frame of the instruction tests (tests/isa_*.s): run isa_test(),
 * stop at isa_done() (the simulator's breakpoint), then dump the results
 * on the console, eight words a line, and "PP:EXIT 0".
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "board.h"

extern uint16_t isa_results[];
extern const uint16_t __attribute__((space(prog))) isa_count;
void isa_test(void);

void __attribute__((noinline)) isa_done(void)
{
    __asm__ volatile ("nop");
}

int main(void)
{
    uint16_t n;

    console_init();
    TBLPAG = __builtin_tblpage(&isa_count);
    n = __builtin_tblrdl(__builtin_tbloffset(&isa_count));
    isa_test();
    isa_done();
    console_puts("PP isa: ");
    console_hex4(n);
    console_puts(" words\r\n");
    for (uint16_t i = 0; i < n; i++) {
        console_hex4(isa_results[i]);
        console_puts((i % 8) == 7 || i == n - 1 ? "\r\n" : " ");
    }
    console_puts("PP:EXIT 0\r\n");
    console_flush();
    for (;;) {
    }
}

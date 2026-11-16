/*
 * A busy loop for timing engines (docs/research/renode-vs-qemu.md): 2^24
 * rounds of a 32-bit LCG with no peripheral access, then the result and
 * PP:EXIT 0. What it measures is the CPU emulation alone.
 * Run: py -m tools.pp run build/<board>/spin.elf --icount 5
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "check.h"

#define ROUNDS  (1U << 24)

int main(void)
{
    uint32_t x = 1U;

    sys_initialize();
    console_puts("PP spin: start\r\n");
    for (uint32_t i = 0; i < ROUNDS; i++) {
        x = x * 1664525U + 1013904223U;
    }
    put_field("x", x, 8);
    console_puts("\r\n");
    test_exit();
}

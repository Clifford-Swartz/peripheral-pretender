/*
 * A console-bound load for timing engines (docs/research/renode-vs-qemu.md):
 * 2000 lines of 64 characters through the board's console UART, polled,
 * then PP:EXIT 0. What it measures is the UART model and each character's
 * trip through the bus, at the UART's baud rate where the engine paces it.
 * Run: py -m tools.pp run build/<board>/chatter.elf --icount 5
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "check.h"

#define LINES   2000U

int main(void)
{
    sys_initialize();
    for (uint32_t i = 0; i < LINES; i++) {
        console_puts("PP chatter ");
        console_put_hex(i, 8);
        console_puts(" the quick brown fox jumps over the lazy dog\r\n");
    }
    test_exit();
}

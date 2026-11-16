/* Deterministic debugger visits and RAM writes, without reset or NVM writes.
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */
#include "check.h"

volatile uint32_t debug_iteration;
volatile uint32_t debug_value;
volatile uint32_t debug_visits;

__attribute__((noinline)) void debugprobe_checkpoint(uint32_t phase)
{
    __asm volatile("nop");
    debug_value = 0x50500000U + phase;
    debug_visits++;
    __asm volatile("nop");
}

int main(void)
{
    sys_initialize();
    systick_start();
    console_puts("PP debugprobe: " BOARD_BANNER "\r\n");
    console_puts("debugprobe: six deterministic visits\r\n");
    for (uint32_t phase = 1; phase <= 6; ++phase) {
        debug_iteration = phase;
        debugprobe_checkpoint(phase);
        console_puts("visit:");
        put_checked("iteration", debug_iteration, phase, 1);
        put_checked("value", debug_value, 0x50500000U + phase, 8);
        put_checked("visits", debug_visits, phase, 1);
        end_line();
    }
    console_puts("debugprobe: visits and writes complete\r\n");
    test_exit();
}

/*
 * pic32m-hello console: the board's UART at 115200 8N1, polled.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#ifndef CONSOLE_H
#define CONSOLE_H

#include <stdint.h>

void console_init(void);
void console_putc(char c);
void console_puts(const char *s);
void console_hex(uint32_t v, unsigned digits);
void console_field(const char *name, uint32_t v);
void console_flush(void);
/* "PP:EXIT <code>", then wait for the last byte, then stop here */
void console_exit(unsigned code) __attribute__((noreturn));

/* Busy wait on the core timer (CP0 Count runs at SYSCLK / 2) */
void delay_ms(unsigned ms);

#endif /* CONSOLE_H */

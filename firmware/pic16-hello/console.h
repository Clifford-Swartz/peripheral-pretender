/*
 * Virtual COM port output for pic16-hello.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#ifndef PIC16_HELLO_CONSOLE_H
#define PIC16_HELLO_CONSOLE_H

#include <stdint.h>

void console_init(void);
void console_putc(char c);
void console_puts(const char *s);
void console_hex2(uint8_t v);
void console_flush(void);

#endif /* PIC16_HELLO_CONSOLE_H */

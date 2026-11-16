/*
 * Virtual COM port output for pic18-hello (115200 8N1).
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#ifndef PIC18_HELLO_CONSOLE_H
#define PIC18_HELLO_CONSOLE_H

#include <stdint.h>
#include PP_BOARD

void console_init(void);
void console_putc(char c);
void console_puts(const char *s);
void console_hex2(uint8_t v);
void console_flush(void);

#endif /* PIC18_HELLO_CONSOLE_H */

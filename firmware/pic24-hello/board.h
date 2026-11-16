/*
 * pic24-hello: the board of the build (BOARD=...) and the console.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#ifndef PIC24_HELLO_BOARD_H
#define PIC24_HELLO_BOARD_H

#include <xc.h>
#include <stdint.h>
#include "kit.h"             /* boards/<board>/, on the include path */

void console_init(void);
void console_putc(char c);
void console_puts(const char *s);
void console_hex4(uint16_t v);
void console_flush(void);
void delay_ms(uint16_t ms);

#endif /* PIC24_HELLO_BOARD_H */

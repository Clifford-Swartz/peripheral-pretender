/*
 * 8x8 G/R/Y/B Click demo for the web board view: a MAX7219 driving an 8x8
 * LED matrix on EXT1 (through a mikroBUS Xplained Pro adapter) on SERCOM1
 * SPI, LOAD on CS (PA17). The MC00's version of firmware/avr-hello's
 * matrix.c: draws a smiley, reports the frame on the VCOM port and prints
 * "PP:EXIT 0", then scrolls "PIC" across the matrix forever, a column
 * every 120 ms.
 *
 *   -M pic32cm-mc00-cpro,ext1=8x8g
 *
 * MAX7219 data sheet: 16-bit frames, register in D11..D8, data in D7..D0,
 * latched by the rising edge of LOAD (CS). The 8x8 G Click's schematic
 * (MikroElektronika v100) draws digit 7 as the left column and segments DP,
 * A..G as the rows top to bottom; the physical LED order is not confirmed.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "ext1_spi.h"

#define REG_DIGIT0      0x01U
#define REG_DECODE      0x09U
#define REG_INTENSITY   0x0AU
#define REG_SCAN_LIMIT  0x0BU
#define REG_SHUTDOWN    0x0CU
#define REG_TEST        0x0FU

static void max7219_write(uint8_t reg, uint8_t data)
{
    cs_low();
    spi_xfer(reg);
    spi_xfer(data);
    cs_high();                                            /* latch */
}

/* Show 8 columns, left to right (bit 7 = top row): digit 7 is the left */
static void show(const uint8_t *cols)
{
    for (unsigned int i = 0; i < 8U; i++) {
        max7219_write((uint8_t)(REG_DIGIT0 + 7U - i), cols[i]);
    }
}

static const uint8_t smiley[8] = {
    0x3C, 0x42, 0xA9, 0x85, 0x85, 0xA9, 0x42, 0x3C,
};

/* "PIC " as 5x7 columns, bit 7 = top row */
static const uint8_t text[] = {
    0xFE, 0x90, 0x90, 0x90, 0x60, 0x00,
    0x00, 0x82, 0xFE, 0x82, 0x00, 0x00,
    0x7C, 0x82, 0x82, 0x82, 0x44, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
};

int main(void)
{
    uint8_t frame[8];
    unsigned int pos = 0;

    sys_initialize();
    systick_start();
    console_puts("PP matrix: " BOARD_BANNER "\r\n");
    spi_init();
    max7219_write(REG_TEST, 0);
    max7219_write(REG_SCAN_LIMIT, 7);
    max7219_write(REG_DECODE, 0);
    max7219_write(REG_INTENSITY, 4);
    max7219_write(REG_SHUTDOWN, 1);
    show(smiley);

    console_puts("frame:");
    for (unsigned int i = 0; i < 8U; i++) {
        console_putc(' ');
        console_put_hex(smiley[i], 2);
    }
    console_puts("\r\nPP:EXIT 0\r\n");
    console_flush();
    delay_ms(1000);                         /* the smiley stays a second */

    for (;;) {
        for (unsigned int i = 0; i < 8U; i++) {
            frame[i] = text[(pos + i) % sizeof(text)];
        }
        show(frame);
        pos = (pos + 1U) % sizeof(text);
        delay_ms(120);
    }
}

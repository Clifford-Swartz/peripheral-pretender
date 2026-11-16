/*
 * Thermo 8 Click demo: an MCP9808 temperature sensor (I2C address 0x18) in
 * mikroBUS socket 1 of the Curiosity Nano Base, on TWI0 (SDA PA2, SCL PA3,
 * PORTMUX default). Reads the manufacturer ID (register 6) and the ambient
 * temperature (register 5) three times with smart mode off, prints them on
 * the VCOM port and "PP:EXIT 0". A probe target for TWI0's pads
 * (tests/instruments/test_probe_wire.py).
 *
 * TWI0 host, DS40002324 chapter TWI: MBAUD = f_CLK_PER / (2 f_SCL) - 5 for
 * 100 kHz is 11 (f_SCL = f_CLK_PER / (10 + 2 MBAUD), T_RISE 0); write
 * MSTATUS.BUSSTATE = IDLE after enabling; MADDR starts, MDATA sends, WIF
 * and RIF say when, MCTRLB.MCMD = RECVTRANS acknowledges (ACKACT 0) and
 * reads on, STOP ends with ACKACT. MCP9808 data sheet: register pointer,
 * then a 16-bit register MSB first.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "board.h"

#define MCP9808         0x18

static void twi_init(void)
{
    TWI0.MBAUD = 11;
    TWI0.MCTRLA = TWI_ENABLE_bm;
    TWI0.MSTATUS = TWI_BUSSTATE_IDLE_gc;
}

static void twi_wait(uint8_t flag)
{
    while (!(TWI0.MSTATUS & flag)) {
    }
}

/* Register @reg of the MCP9808, MSB first; -1 when it does not answer */
static int32_t mcp_read(uint8_t reg)
{
    uint16_t v;

    TWI0.MADDR = MCP9808 << 1;
    twi_wait(TWI_WIF_bm);
    if (TWI0.MSTATUS & TWI_RXACK_bm) {
        TWI0.MCTRLB = TWI_MCMD_STOP_gc;
        return -1;
    }
    TWI0.MDATA = reg;
    twi_wait(TWI_WIF_bm);
    TWI0.MADDR = MCP9808 << 1 | 1;              /* repeated START, read */
    twi_wait(TWI_RIF_bm);
    v = (uint16_t)TWI0.MDATA << 8;
    TWI0.MCTRLB = TWI_MCMD_RECVTRANS_gc;        /* ACK, the next byte */
    twi_wait(TWI_RIF_bm);
    v |= TWI0.MDATA;
    TWI0.MCTRLB = TWI_ACKACT_bm | TWI_MCMD_STOP_gc;     /* NACK, STOP */
    return v;
}

int main(void)
{
    console_init();
    twi_init();
    console_puts("\r\nPP twi: " BOARD_BANNER ", Thermo 8 on mikroBUS 1\r\n");
    for (uint8_t i = 0; i < 3; i++) {
        int32_t id = mcp_read(6), ta = mcp_read(5);

        console_puts("id=0x");
        console_hex2((uint8_t)(id >> 8));
        console_hex2((uint8_t)id);
        console_puts(" ta=0x");
        console_hex2((uint8_t)(ta >> 8));
        console_hex2((uint8_t)ta);
        console_puts("\r\n");
    }
    console_puts("PP:EXIT 0\r\n");
    console_flush();
    for (;;) {
    }
}

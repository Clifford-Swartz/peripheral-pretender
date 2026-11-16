/*
 * hello for PIC32 MIPS kits: the banner, the identity and clock registers,
 * three blinks of LED0 and "PP:EXIT 0" on the board's serial port.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "board.h"
#include "console.h"

int main(void)
{
    console_init();
    LED0_OFF();
    LED0_ANSELCLR = LED0_MASK;
    LED0_TRISCLR = LED0_MASK;

    console_puts("\r\nPP pic32m-hello: " BOARD_BANNER "\r\n");
    console_puts("id:");
    console_field("devid", DEVID);
    console_field("prid", _CP0_GET_PRID());
    console_field("config", _CP0_GET_CONFIG());
    console_field("config1", _CP0_GET_CONFIG1());
    console_field("config3", _CP0_GET_CONFIG3());
    console_puts("\r\nclock:");
    console_field("osccon", OSCCON);
    console_puts("\r\n");

    for (unsigned i = 0; i < 6; i++) {
        LED0_LATINV = LED0_MASK;
        delay_ms(150);
    }
    console_exit(0);
}

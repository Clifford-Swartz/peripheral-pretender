/*
 * Microchip dsPIC33A (33Axxx / dsPIC33AK / PIC32AK) CPU registers for tlib.
 *
 * Peripheral Pretender: a personal project. AI-assisted code; not for
 * submission upstream. LGPL-2.1-or-later, as tlib.
 */
#pragma once

typedef enum {
    W_0_32 = 0,
    W_15_32 = 15,
    PC_32 = 16,
    SR_32 = 17,
    SPLIM_32 = 18,
    CORCON_32 = 19,
    INTCON_32 = 20,
    RCOUNT_32 = 21,
    DCOUNT_32 = 22,
    ACCAL_32 = 23, /* ACCA bits 31:0 */
    ACCAH_32 = 24, /* ACCA bits 63:32 */
    ACCBL_32 = 25, /* ACCB bits 31:0 */
    ACCBH_32 = 26, /* ACCB bits 63:32 */
    FCR_32 = 27,
    DISIIPL_32 = 28,
} Registers;

#define RA                    W_0_32
#define RETURN_ADDRESS_OFFSET 0

/*
 * Microchip dsPIC33A exports callable from Renode C# (PP_Dspic33aCpu).
 *
 * Peripheral Pretender: a personal project. AI-assisted code; not for
 * submission upstream. LGPL-2.1-or-later, as tlib.
 */
#pragma once

#include <stdint.h>

enum Dspic33aStateId {
    DSPIC33A_STATE_RESET_PC      = 0,
    DSPIC33A_STATE_IVT_BASE      = 1,
    DSPIC33A_STATE_SP_RESET      = 2,
    DSPIC33A_STATE_IPL           = 3,
    DSPIC33A_STATE_BOOT_FROM_VEC = 4,
    DSPIC33A_STATE_IRQ_VECTOR    = 5,
    DSPIC33A_STATE_IRQ_LEVEL     = 6,
};

void tlib_dspic33a_set_irq_line(int32_t line, int32_t level);
void tlib_dspic33a_set_pending_irq(int32_t vector, int32_t level);
uint32_t tlib_dspic33a_get_state(int32_t which);
void tlib_dspic33a_set_state(int32_t which, uint32_t value);

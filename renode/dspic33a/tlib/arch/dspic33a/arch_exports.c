/*
 * Microchip dsPIC33A exports callable from Renode C# (PP_Dspic33aCpu).
 *
 * Peripheral Pretender: a personal project. AI-assisted code; not for
 * submission upstream. LGPL-2.1-or-later, as tlib.
 */
#include <stdint.h>

#include "cpu.h"
#include "arch_exports.h"
#include "unwind.h"

void tlib_dspic33a_set_irq_line(int32_t line, int32_t level)
{
    dspic33a_set_irq_line(cpu, line, level);
}
EXC_VOID_2(tlib_dspic33a_set_irq_line, int32_t, line, int32_t, level)

void tlib_dspic33a_set_pending_irq(int32_t vector, int32_t level)
{
    dspic33a_set_pending_irq(cpu, vector, level);
}
EXC_VOID_2(tlib_dspic33a_set_pending_irq, int32_t, vector, int32_t, level)

uint32_t tlib_dspic33a_get_state(int32_t which)
{
    switch (which) {
        case DSPIC33A_STATE_RESET_PC:      return cpu->reset_pc;
        case DSPIC33A_STATE_IVT_BASE:      return cpu->ivt_base;
        case DSPIC33A_STATE_SP_RESET:      return cpu->sp_reset;
        case DSPIC33A_STATE_IPL:           return cpu->sr_ipl;
        case DSPIC33A_STATE_BOOT_FROM_VEC: return cpu->boot_from_vec;
        case DSPIC33A_STATE_IRQ_VECTOR:    return (uint32_t)cpu->irq_vector;
        case DSPIC33A_STATE_IRQ_LEVEL:     return (uint32_t)cpu->irq_level;
        default:                           return 0;
    }
}
EXC_INT_1(uint32_t, tlib_dspic33a_get_state, int32_t, which)

void tlib_dspic33a_set_state(int32_t which, uint32_t value)
{
    switch (which) {
        case DSPIC33A_STATE_RESET_PC:
            cpu->reset_pc = value & ~1u;
            break;
        case DSPIC33A_STATE_IVT_BASE:
            cpu->ivt_base = value & ~3u;
            break;
        case DSPIC33A_STATE_SP_RESET:
            cpu->sp_reset = value & ~3u;
            break;
        case DSPIC33A_STATE_BOOT_FROM_VEC:
            cpu->boot_from_vec = value ? 1u : 0u;
            break;
        default:
            break;
    }
}
EXC_VOID_2(tlib_dspic33a_set_state, int32_t, which, uint32_t, value)

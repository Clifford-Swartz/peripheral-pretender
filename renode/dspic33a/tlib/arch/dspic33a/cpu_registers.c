/*
 * Microchip dsPIC33A register accessors for Renode / GDB.
 *
 * Peripheral Pretender: a personal project. AI-assisted code; not for
 * submission upstream. LGPL-2.1-or-later, as tlib.
 */
#include <stdint.h>

#include "cpu.h"
#include "cpu_registers.h"
#include "unwind.h"

uint32_t tlib_get_register_value_32(int reg_number)
{
    switch (reg_number) {
        case W_0_32 ... W_15_32:
            return cpu->w[reg_number];
        case PC_32:
            return cpu->pc;
        case SR_32:
            return dspic33a_get_sr(cpu);
        case SPLIM_32:
            return cpu->splim;
        case CORCON_32:
            return cpu->corcon;
        case INTCON_32:
            return cpu->intcon;
        case RCOUNT_32:
            return cpu->rcount;
        case DCOUNT_32:
            return cpu->dcount;
        case ACCAL_32:
            return (uint32_t)cpu->acc[0];
        case ACCAH_32:
            return (uint32_t)(cpu->acc[0] >> 32);
        case ACCBL_32:
            return (uint32_t)cpu->acc[1];
        case ACCBH_32:
            return (uint32_t)(cpu->acc[1] >> 32);
        case FCR_32:
            return cpu->fcr;
        case DISIIPL_32:
            return cpu->disiipl;
        default:
            tlib_abortf("dsPIC33A: read from undefined CPU register %d", reg_number);
            return 0;
    }
}
EXC_INT_1(uint32_t, tlib_get_register_value_32, int, reg_number)

void tlib_set_register_value_32(int reg_number, uint32_t value)
{
    switch (reg_number) {
        case W_0_32 ... W_15_32:
            cpu->w[reg_number] = value;
            break;
        case PC_32:
            cpu->pc = value & ~1u;
            break;
        case SR_32:
            dspic33a_set_sr(cpu, value);
            break;
        case SPLIM_32:
            cpu->splim = value & 0x00fffffcU;
            break;
        case CORCON_32:
            cpu->corcon = value;
            break;
        case INTCON_32:
            cpu->intcon = value;
            break;
        case RCOUNT_32:
            cpu->rcount = value;
            break;
        case DCOUNT_32:
            cpu->dcount = value;
            break;
        case ACCAL_32:
            cpu->acc[0] = (cpu->acc[0] & 0xffffffff00000000ULL) | value;
            break;
        case ACCAH_32:
            cpu->acc[0] = (cpu->acc[0] & 0x00000000ffffffffULL) | ((uint64_t)value << 32);
            break;
        case ACCBL_32:
            cpu->acc[1] = (cpu->acc[1] & 0xffffffff00000000ULL) | value;
            break;
        case ACCBH_32:
            cpu->acc[1] = (cpu->acc[1] & 0x00000000ffffffffULL) | ((uint64_t)value << 32);
            break;
        case FCR_32:
            cpu->fcr = value;
            break;
        case DISIIPL_32:
            cpu->disiipl = value & 7u;
            break;
        default:
            tlib_abortf("dsPIC33A: write to undefined CPU register %d", reg_number);
            break;
    }
}
EXC_VOID_2(tlib_set_register_value_32, int, reg_number, uint32_t, value)

/*
 * Microchip dsPIC33A (33Axxx / dsPIC33AK / PIC32AK) CPU definitions for tlib.
 *
 * Peripheral Pretender: a personal project. AI-assisted code; not for
 * submission upstream.
 *
 * This library is free software; you can redistribute it and/or
 * modify it under the terms of the GNU Lesser General Public
 * License as published by the Free Software Foundation; either
 * version 2.1 of the License, or (at your option) any later version.
 *
 * This library is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
 * Lesser General Public License for more details.
 *
 * You should have received a copy of the GNU Lesser General Public
 * License along with this library; if not, see
 * <http://www.gnu.org/licenses/lgpl-2.1.html>
 *
 * dsPIC33A uses a flat 32-bit byte-addressed unified memory space with
 * mixed 16-bit (bit 15 == 0) and 32-bit (4-byte aligned, bit 31 == 1)
 * instructions, 16x 32-bit working registers W0-W15 (W15 = upward-growing SP),
 * 32-bit PC/SR/SPLIM/CORCON/INTCON/RCOUNT/DCOUNT, and two 64-bit accumulators.
 */
#pragma once

#if (TARGET_LONG_BITS != 32)
#error "dsPIC33A is built as a 32-bit target."
#endif

#include "cpu_registers.h"
#include "cpu-defs.h"

#define TARGET_PAGE_BITS            10
#define TARGET_PHYS_ADDR_SPACE_BITS 32
#define TARGET_VIRT_ADDR_SPACE_BITS 32

#define NB_MMU_MODES      1
#define MMU_MODE0_SUFFIX  _flat
#define DSPIC33A_MMU_IDX  0

/* Exceptions */
#define EXCP_DSPIC33A_IRQ     1
#define EXCP_DSPIC33A_ILLEGAL 2

/* SR bits */
#define DSPIC33A_SR_C   (1u << 0)
#define DSPIC33A_SR_Z   (1u << 1)
#define DSPIC33A_SR_OV  (1u << 2)
#define DSPIC33A_SR_N   (1u << 3)
#define DSPIC33A_SR_RA  (1u << 4)
#define DSPIC33A_SR_IPL (7u << 5)
#define DSPIC33A_SR_DC  (1u << 8)

/* TB flags */
#define DSPIC33A_TB_RA  (1u << 0) /* REPEAT loop active on next instruction */

/* Core SFR window (p33AK*.gld: 0x00..0x3F) */
#define DSPIC33A_CORE_SFR_END 0x40u

typedef struct DisasContext DisasContext;

typedef struct CPUState {
    uint32_t w[16];     /* W0-W15, 32-bit each (W15 = SP, grows upward) */
    uint32_t pc;        /* 32-bit byte PC, bit 0 clear */

    /* SR split into individual flags for fast TCG codegen */
    uint32_t sr_c;
    uint32_t sr_z;
    uint32_t sr_ov;
    uint32_t sr_n;
    uint32_t sr_ra;
    uint32_t sr_ipl;
    uint32_t sr_dc;
    uint32_t sr_hi;     /* upper bits SR<31:9> */

    /* Core control / DSP registers */
    uint64_t acc[2];    /* 64-bit accumulators A and B */
    uint32_t splim;
    uint32_t corcon;
    uint32_t intcon;
    uint32_t rcount;
    uint32_t dcount;
    uint32_t disiipl;
    uint32_t fcr;
    uint32_t modcon;
    uint32_t xmodsrt;
    uint32_t xmodend;
    uint32_t ymodsrt;
    uint32_t ymodend;
    uint32_t xbrev;
    uint32_t pctrap;
    uint32_t fex;
    uint32_t fex2;
    uint32_t pchold;
    uint32_t vfa;

    /* Interrupt state (up to 256 external vector lines via OnGPIO) */
    uint32_t irq_pending[8]; /* 256-bit bitmap of asserted vector lines */
    int32_t irq_vector;      /* explicit pending vector or -1 */
    int32_t irq_level;       /* priority 1..7 */
    uint32_t active_vector;  /* vector being dispatched */

    /* Preserved across cpu_reset() */
    uint32_t reset_pc;       /* Reset PC (default 0x800000; 0xC00000 on 256/512 parts) */
    uint32_t ivt_base;       /* IVTBASE (default 0x800000) */
    uint32_t sp_reset;       /* Initial W15 (default 0x4020) */
    uint32_t boot_from_vec;  /* If non-zero, read initial PC from [reset_pc] */

    CPU_COMMON
} CPUState;

static inline uint32_t dspic33a_get_sr(CPUState *env)
{
    return (env->sr_c & 1u)
        | ((env->sr_z & 1u) << 1)
        | ((env->sr_ov & 1u) << 2)
        | ((env->sr_n & 1u) << 3)
        | ((env->sr_ra & 1u) << 4)
        | ((env->sr_ipl & 7u) << 5)
        | ((env->sr_dc & 1u) << 8)
        | (env->sr_hi & ~0x1ffu);
}

static inline void dspic33a_set_sr(CPUState *env, uint32_t sr)
{
    env->sr_c = sr & 1u;
    env->sr_z = (sr >> 1) & 1u;
    env->sr_ov = (sr >> 2) & 1u;
    env->sr_n = (sr >> 3) & 1u;
    env->sr_ra = (sr >> 4) & 1u;
    env->sr_ipl = (sr >> 5) & 7u;
    env->sr_dc = (sr >> 8) & 1u;
    env->sr_hi = sr & ~0x1ffu;
}

static inline int cpu_mmu_index(CPUState *env)
{
    return DSPIC33A_MMU_IDX;
}

#include "cpu-all.h"

static inline void cpu_get_tb_cpu_state(CPUState *env, target_ulong *pc,
                                        target_ulong *cs_base, int *flags)
{
    *pc = env->pc;
    *cs_base = 0;
    *flags = env->sr_ra ? DSPIC33A_TB_RA : 0;
}

static inline bool cpu_has_work(CPUState *env)
{
    if (is_interrupt_pending(env, CPU_INTERRUPT_HARD)) {
        env->wfi = 0;
    }
    return !env->wfi;
}

#include "exec-all.h"

static inline void cpu_pc_from_tb(CPUState *env, TranslationBlock *tb)
{
    env->pc = tb->pc;
}

struct DisasContext {
    struct DisasContextBase base;
    CPUState *env;
    uint32_t pc;
    uint32_t npc;
    int max_insns;
    int num_insns;
};

/* Events forwarded to C# PP_Dspic33aCpu */
typedef enum Dspic33aCpuEvent {
    DSPIC33A_EV_RESET     = 0,
    DSPIC33A_EV_BREAK     = 1,
    DSPIC33A_EV_PWRSAV    = 2,
    DSPIC33A_EV_ILLEGAL   = 3,
    DSPIC33A_EV_IRQ_ENTER = 4,
    DSPIC33A_EV_IRQ_EXIT  = 5,
    DSPIC33A_EV_CLRWDT    = 6,
} Dspic33aCpuEvent;

void dspic33a_set_irq_line(CPUState *env, int line, int level);
void dspic33a_set_pending_irq(CPUState *env, int vector, int level);
void dspic33a_do_interrupt(CPUState *env);

/*
 * Microchip dsPIC33A (33Axxx / dsPIC33AK / PIC32AK) CPU helpers for tlib:
 * models, reset, flat 32-bit TLB, core SFRs, ALU/shift/bitop flag helpers,
 * stack/call/return, and interrupt dispatch.
 *
 * Peripheral Pretender: a personal project. AI-assisted code; not for
 * submission upstream.
 *
 * This library is free software; you can redistribute it and/or
 * modify it under the terms of the GNU Lesser General Public
 * License as published by the Free Software Foundation; either
 * version 2.1 of the License, or (at your option) any later version.
 */
#include <string.h>

#include "cpu.h"
#include "arch_callbacks.h"
#include "softmmu_exec.h"
#include "helper.h"
#include "bit_helper.h"

#ifndef ARRAY_SIZE
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#endif

/* ALU operation codes (packed with width in bits 11:8: 1=byte, 2=word, 4=long) */
enum {
    ALU_ADD   = 0,
    ALU_ADDC  = 1,
    ALU_SUB   = 2,
    ALU_SUBB  = 3,
    ALU_AND   = 4,
    ALU_IOR   = 5,
    ALU_XOR   = 6,
    ALU_COM   = 7,
    ALU_NEG   = 8,
    ALU_CP    = 9,
    ALU_CPB   = 10,
    ALU_MULSS = 11,
    ALU_MULUU = 12,
};

/* Shift / rotate operation codes */
enum {
    SH_SL   = 0,
    SH_LSR  = 1,
    SH_ASR  = 2,
    SH_RLC  = 3,
    SH_RLNC = 4,
    SH_RRC  = 5,
    SH_RRNC = 6,
};

/* Bit operation codes */
enum {
    BIT_BCLR   = 0,
    BIT_BSET   = 1,
    BIT_BTG    = 2,
    BIT_BTST_Z = 3,
    BIT_BTST_C = 4,
    BIT_BTSTS_Z = 5,
    BIT_BSW_Z  = 6,
};

/* Condition codes */
enum {
    COND_N      = 0,
    COND_NN     = 1,
    COND_Z      = 2,
    COND_NZ     = 3,
    COND_GT     = 4,
    COND_GE     = 5,
    COND_LT     = 6,
    COND_LE     = 7,
    COND_C      = 8,
    COND_NC     = 9,
    COND_OV     = 10,
    COND_NOV    = 11,
    COND_LEU    = 12,
    COND_GTU    = 13,
    COND_ALWAYS = 14,
};

/* ---------------------------------------------------------------- models */

static const char *const dspic33a_models[] = {
    "dspic33a",
    "dspic33ak",
    "pic32ak",
    "33Axxx",
    "33axxx",
};

int cpu_init(const char *cpu_model)
{
    unsigned i;

    for (i = 0; i < ARRAY_SIZE(dspic33a_models); i++) {
        if (!strcmp(cpu_model, dspic33a_models[i])) {
            cpu->reset_pc = 0x00800000u;
            cpu->ivt_base = 0x00800000u;
            cpu->sp_reset = 0x00004020u;
            cpu->boot_from_vec = 0u;
            cpu_reset(cpu);
            return 0;
        }
    }
    return -1;
}

void tlib_arch_dispose(void)
{
}

void cpu_reset(CPUState *env)
{
    memset(env, 0, offsetof(CPUState, reset_pc));
    env->pc = env->reset_pc;
    env->w[15] = env->sp_reset;
    env->splim = 0x00007ff0u;
    env->corcon = 0x00000020u; /* SATDW default */
    env->irq_vector = -1;
    env->irq_level = 0;
    env->wfi = 0;
    env->exception_index = -1;
}

/* ------------------------------------------------------------ interrupts */

static bool any_irq_pending(CPUState *env)
{
    int i;
    if (env->irq_vector >= 0) {
        return true;
    }
    for (i = 0; i < 8; i++) {
        if (env->irq_pending[i] != 0) {
            return true;
        }
    }
    return false;
}

static int find_best_irq(CPUState *env, int *out_level)
{
    int i, b;
    if (env->irq_vector >= 0 && env->irq_level > (int)env->sr_ipl) {
        *out_level = env->irq_level;
        return env->irq_vector;
    }
    /* GPIO vector lines default to priority 4 (standard dsPIC33A IPC reset) */
    if (4 > (int)env->sr_ipl) {
        for (i = 0; i < 8; i++) {
            uint32_t mask = env->irq_pending[i];
            if (mask) {
                for (b = 0; b < 32; b++) {
                    if (mask & (1u << b)) {
                        *out_level = 4;
                        return i * 32 + b;
                    }
                }
            }
        }
    }
    return -1;
}

void dspic33a_set_irq_line(CPUState *env, int line, int level)
{
    if (line < 0 || line >= 256) {
        return;
    }
    if (level) {
        env->irq_pending[line >> 5] |= (1u << (line & 31));
    } else {
        env->irq_pending[line >> 5] &= ~(1u << (line & 31));
    }
    if (any_irq_pending(env)) {
        cpu_interrupt(env, CPU_INTERRUPT_HARD);
    } else {
        cpu_reset_interrupt(env, CPU_INTERRUPT_HARD);
    }
}

void dspic33a_set_pending_irq(CPUState *env, int vector, int level)
{
    env->irq_vector = vector;
    env->irq_level = vector < 0 ? 0 : (level & 7);
    if (any_irq_pending(env)) {
        cpu_interrupt(env, CPU_INTERRUPT_HARD);
    } else {
        cpu_reset_interrupt(env, CPU_INTERRUPT_HARD);
    }
}

int process_interrupt(int interrupt_request, CPUState *env)
{
    int level = 0;
    int vec;

    if (tlib_is_in_debug_mode()) {
        return 0;
    }
    if (!(interrupt_request & CPU_INTERRUPT_HARD)) {
        return 0;
    }
    vec = find_best_irq(env, &level);
    if (vec < 0) {
        return 0;
    }
    env->active_vector = (uint32_t)vec;
    env->irq_level = level;
    env->exception_index = EXCP_DSPIC33A_IRQ;
    dspic33a_do_interrupt(env);
    return 1;
}

void dspic33a_do_interrupt(CPUState *env)
{
    uint32_t vec = env->active_vector;
    uint32_t sp = env->w[15] & ~3u;
    uint32_t sr = dspic33a_get_sr(env);
    uint32_t ivt_addr = env->ivt_base + 4u + 4u * vec;
    uint32_t target;

    if (env->interrupt_begin_callback_enabled) {
        tlib_on_interrupt_begin(vec);
    }

    /* Push return PC then SR onto upward-growing stack */
    __inner_stl_mmu(sp, env->pc, DSPIC33A_MMU_IDX, NULL);
    sp += 4u;
    __inner_stl_mmu(sp, sr, DSPIC33A_MMU_IDX, NULL);
    sp += 4u;
    env->w[15] = sp;

    /* Acknowledge GPIO line if it drove this vector */
    if (vec < 256u) {
        env->irq_pending[vec >> 5] &= ~(1u << (vec & 31));
    }
    if (env->irq_vector == (int32_t)vec) {
        env->irq_vector = -1;
    }

    env->sr_ipl = (uint32_t)(env->irq_level & 7);
    target = __inner_ldl_err_mmu(ivt_addr, DSPIC33A_MMU_IDX, NULL, NULL) & ~1u;
    if (target != 0 && target != 0xfffffffeu) {
        env->pc = target;
    }
    env->exception_index = -1;
    env->wfi = 0;

    if (!any_irq_pending(env)) {
        cpu_reset_interrupt(env, CPU_INTERRUPT_HARD);
    }
    tlib_dspic33a_event(DSPIC33A_EV_IRQ_ENTER, (int32_t)vec);
}

void do_interrupt(CPUState *env)
{
    if (env->exception_index == EXCP_DSPIC33A_IRQ) {
        dspic33a_do_interrupt(env);
    }
}

void cpu_exec_prologue(CPUState *env)
{
    if (env->boot_from_vec && env->pc == env->reset_pc) {
        uint32_t entry = __inner_ldl_err_mmu(env->reset_pc, DSPIC33A_MMU_IDX, NULL, NULL) & ~1u;
        if (entry != 0 && entry != 0xfffffffeu) {
            env->pc = entry;
        }
        env->boot_from_vec = 0;
    }
}

void cpu_exec_epilogue(CPUState *env)
{
}

/* --------------------------------------------------------- flat 32-bit MMU */

int arch_tlb_fill(CPUState *env, target_ulong addr, int access_type, int mmu_idx,
                  void *retaddr, int no_page_fault, int access_width,
                  target_phys_addr_t *paddr)
{
    target_ulong page = addr & TARGET_PAGE_MASK;
    *paddr = page;
    tlb_set_page(env, page, *paddr, PAGE_READ | PAGE_WRITE | PAGE_EXEC,
                 mmu_idx, TARGET_PAGE_SIZE);
    return TRANSLATE_SUCCESS;
}

void arch_raise_mmu_fault_exception(CPUState *env, int errcode, int access_type,
                                    target_ulong address, void *retaddr)
{
    cpu_restore_state(env, retaddr);
    cpu_loop_exit(env);
}

target_phys_addr_t cpu_get_phys_page_debug(CPUState *env, target_ulong addr)
{
    return addr & TARGET_PAGE_MASK;
}

uint64_t cpu_get_state_for_memory_transaction(CPUState *env, target_ulong addr,
                                              int access_type)
{
    return 0;
}

/* --------------------------------------------------------- core SFRs & mem */

static uint32_t core_sfr_read(CPUState *env, uint32_t addr)
{
    switch (addr & ~3u) {
        case 0x00: return env->pc;
        case 0x04: return env->splim;
        case 0x08: return env->rcount;
        case 0x0c: return env->disiipl;
        case 0x10: return env->corcon;
        case 0x14: return env->modcon;
        case 0x18: return env->xmodsrt;
        case 0x1c: return env->xmodend;
        case 0x20: return env->ymodsrt;
        case 0x24: return env->ymodend;
        case 0x28: return env->xbrev;
        case 0x2c: return env->pctrap;
        case 0x30: return env->fex;
        case 0x34: return env->fex2;
        case 0x38: return env->pchold;
        case 0x3c: return env->vfa;
        default:   return 0;
    }
}

static void core_sfr_write(CPUState *env, uint32_t addr, uint32_t val)
{
    switch (addr & ~3u) {
        case 0x04: env->splim = val & 0x00fffffcu; break;
        case 0x08: env->rcount = val; break;
        case 0x0c: env->disiipl = val & 7u; break;
        case 0x10: env->corcon = val; break;
        case 0x14: env->modcon = val; break;
        case 0x18: env->xmodsrt = val; break;
        case 0x1c: env->xmodend = val; break;
        case 0x20: env->ymodsrt = val; break;
        case 0x24: env->ymodend = val; break;
        case 0x28: env->xbrev = val; break;
        case 0x2c: env->pctrap = val; break;
        case 0x30: env->fex = val; break;
        case 0x34: env->fex2 = val; break;
        case 0x38: env->pchold = val; break;
        case 0x3c: env->vfa = val; break;
        default: break;
    }
}

uint32_t HELPER(ld)(CPUState *env, uint32_t addr, uint32_t size)
{
    void *ra = GETPC();

    if (addr < DSPIC33A_CORE_SFR_END) {
        uint32_t v = core_sfr_read(env, addr);
        uint32_t shift = (addr & 3u) * 8u;
        v >>= shift;
        if (size == 1) {
            return v & 0xffu;
        }
        if (size == 2) {
            return v & 0xffffu;
        }
        return v;
    }
    switch (size) {
        case 1: return __inner_ldb_err_mmu(addr, DSPIC33A_MMU_IDX, NULL, ra);
        case 2: return __inner_ldw_err_mmu(addr, DSPIC33A_MMU_IDX, NULL, ra);
        default: return __inner_ldl_err_mmu(addr, DSPIC33A_MMU_IDX, NULL, ra);
    }
}

void HELPER(st)(CPUState *env, uint32_t addr, uint32_t val, uint32_t size)
{
    void *ra = GETPC();

    if (addr < DSPIC33A_CORE_SFR_END) {
        if (size == 4 && (addr & 3u) == 0) {
            core_sfr_write(env, addr, val);
        } else {
            uint32_t cur = core_sfr_read(env, addr);
            uint32_t shift = (addr & 3u) * 8u;
            uint32_t mask = (size == 1) ? 0xffu : 0xffffu;
            cur = (cur & ~(mask << shift)) | ((val & mask) << shift);
            core_sfr_write(env, addr, cur);
        }
        return;
    }
    switch (size) {
        case 1: __inner_stb_mmu(addr, val, DSPIC33A_MMU_IDX, ra); break;
        case 2: __inner_stw_mmu(addr, val, DSPIC33A_MMU_IDX, ra); break;
        default: __inner_stl_mmu(addr, val, DSPIC33A_MMU_IDX, ra); break;
    }
}

/* ----------------------------------------------------------- ALU helpers */

static inline uint32_t width_mask(uint32_t size)
{
    if (size == 1) return 0xffu;
    if (size == 2) return 0xffffu;
    return 0xffffffffu;
}

static inline uint32_t sign_bit(uint32_t size)
{
    if (size == 1) return 0x80u;
    if (size == 2) return 0x8000u;
    return 0x80000000u;
}

uint32_t HELPER(alu)(CPUState *env, uint32_t op_sz, uint32_t a, uint32_t b)
{
    uint32_t op = op_sz & 0xffu;
    uint32_t size = (op_sz >> 8) & 0xffu;
    uint32_t mask = width_mask(size);
    uint32_t sbit = sign_bit(size);
    uint64_t ua = a & mask;
    uint64_t ub = b & mask;
    uint64_t r64 = 0;
    uint32_t res = 0;

    switch (op) {
        case ALU_ADD:
        case ALU_ADDC: {
            uint64_t cin = (op == ALU_ADDC) ? (env->sr_c & 1u) : 0u;
            r64 = ua + ub + cin;
            res = (uint32_t)(r64 & mask);
            env->sr_c = (r64 > mask) ? 1u : 0u;
            env->sr_dc = (((ua & 0xfu) + (ub & 0xfu) + cin) > 0xfu) ? 1u : 0u;
            env->sr_ov = (((~(ua ^ ub) & (ua ^ res)) & sbit) != 0) ? 1u : 0u;
            env->sr_n = (res & sbit) ? 1u : 0u;
            env->sr_z = (res == 0) ? 1u : 0u;
            break;
        }
        case ALU_SUB:
        case ALU_SUBB:
        case ALU_CP:
        case ALU_CPB: {
            uint64_t bin = (op == ALU_SUBB || op == ALU_CPB) ? (1u - (env->sr_c & 1u)) : 0u;
            r64 = ua - ub - bin;
            res = (uint32_t)(r64 & mask);
            /* dsPIC33A C=1 means NO borrow (ua >= ub + bin) */
            env->sr_c = (ua >= (ub + bin)) ? 1u : 0u;
            env->sr_dc = ((ua & 0xfu) >= ((ub & 0xfu) + bin)) ? 1u : 0u;
            env->sr_ov = ((((ua ^ ub) & (ua ^ res)) & sbit) != 0) ? 1u : 0u;
            env->sr_n = (res & sbit) ? 1u : 0u;
            if (op == ALU_CPB || op == ALU_SUBB) {
                /* sticky Z for multi-precision borrow subtract/compare */
                env->sr_z = (res == 0) ? env->sr_z : 0u;
            } else {
                env->sr_z = (res == 0) ? 1u : 0u;
            }
            break;
        }
        case ALU_AND:
            res = (uint32_t)((ua & ub) & mask);
            env->sr_n = (res & sbit) ? 1u : 0u;
            env->sr_z = (res == 0) ? 1u : 0u;
            break;
        case ALU_IOR:
            res = (uint32_t)((ua | ub) & mask);
            env->sr_n = (res & sbit) ? 1u : 0u;
            env->sr_z = (res == 0) ? 1u : 0u;
            break;
        case ALU_XOR:
            res = (uint32_t)((ua ^ ub) & mask);
            env->sr_n = (res & sbit) ? 1u : 0u;
            env->sr_z = (res == 0) ? 1u : 0u;
            break;
        case ALU_COM:
            res = (uint32_t)((~ua) & mask);
            env->sr_n = (res & sbit) ? 1u : 0u;
            env->sr_z = (res == 0) ? 1u : 0u;
            break;
        case ALU_NEG: {
            r64 = (0ull - ua);
            res = (uint32_t)(r64 & mask);
            env->sr_c = (ua == 0) ? 1u : 0u;
            env->sr_ov = (ua == sbit) ? 1u : 0u;
            env->sr_n = (res & sbit) ? 1u : 0u;
            env->sr_z = (res == 0) ? 1u : 0u;
            break;
        }
        case ALU_MULSS: {
            int64_t sa = (size == 2) ? (int64_t)(int16_t)ua : (int64_t)(int32_t)ua;
            int64_t sb = (size == 2) ? (int64_t)(int16_t)ub : (int64_t)(int32_t)ub;
            res = (uint32_t)(sa * sb);
            break;
        }
        case ALU_MULUU: {
            res = (uint32_t)(ua * ub);
            break;
        }
        default:
            break;
    }
    return res;
}

uint32_t HELPER(shift)(CPUState *env, uint32_t op_sz, uint32_t val, uint32_t cnt)
{
    uint32_t op = op_sz & 0xffu;
    uint32_t size = (op_sz >> 8) & 0xffu;
    uint32_t bits = size * 8u;
    uint32_t mask = width_mask(size);
    uint32_t sbit = sign_bit(size);
    uint32_t v = val & mask;
    uint32_t c = cnt & 31u;
    uint32_t res = v;

    switch (op) {
        case SH_SL:
            if (c > 0) {
                env->sr_c = (c <= bits) ? ((v >> (bits - c)) & 1u) : 0u;
                res = (c >= bits) ? 0u : ((v << c) & mask);
            }
            break;
        case SH_LSR:
            if (c > 0) {
                env->sr_c = (c <= bits) ? ((v >> (c - 1u)) & 1u) : 0u;
                res = (c >= bits) ? 0u : (v >> c);
            }
            break;
        case SH_ASR:
            if (c > 0) {
                int32_t sv = (size == 1) ? (int32_t)(int8_t)v :
                             (size == 2) ? (int32_t)(int16_t)v : (int32_t)v;
                env->sr_c = (c <= bits) ? (((uint32_t)sv >> (c - 1u)) & 1u) : ((sv < 0) ? 1u : 0u);
                if (c >= bits) {
                    res = (sv < 0) ? mask : 0u;
                } else {
                    res = ((uint32_t)(sv >> c)) & mask;
                }
            }
            break;
        case SH_RLC: {
            uint32_t old_c = env->sr_c & 1u;
            env->sr_c = (v & sbit) ? 1u : 0u;
            res = ((v << 1) | old_c) & mask;
            break;
        }
        case SH_RLNC: {
            uint32_t msb = (v & sbit) ? 1u : 0u;
            res = ((v << 1) | msb) & mask;
            break;
        }
        case SH_RRC: {
            uint32_t old_c = env->sr_c & 1u;
            env->sr_c = v & 1u;
            res = ((v >> 1) | (old_c << (bits - 1u))) & mask;
            break;
        }
        case SH_RRNC: {
            uint32_t lsb = v & 1u;
            res = ((v >> 1) | (lsb << (bits - 1u))) & mask;
            break;
        }
        default:
            break;
    }
    env->sr_n = (res & sbit) ? 1u : 0u;
    env->sr_z = (res == 0) ? 1u : 0u;
    return res;
}

uint32_t HELPER(bitop)(CPUState *env, uint32_t op_sz, uint32_t val, uint32_t bit)
{
    uint32_t op = op_sz & 0xffu;
    uint32_t size = (op_sz >> 8) & 0xffu;
    uint32_t b = bit & (size * 8u - 1u);
    uint32_t bmask = 1u << b;

    switch (op) {
        case BIT_BCLR:
            return val & ~bmask;
        case BIT_BSET:
            return val | bmask;
        case BIT_BTG:
            return val ^ bmask;
        case BIT_BTST_Z:
            env->sr_z = (val & bmask) ? 0u : 1u;
            return val;
        case BIT_BTST_C:
            env->sr_c = (val & bmask) ? 1u : 0u;
            return val;
        case BIT_BTSTS_Z:
            env->sr_z = (val & bmask) ? 0u : 1u;
            return val | bmask;
        case BIT_BSW_Z:
            return env->sr_z ? (val | bmask) : (val & ~bmask);
        default:
            return val;
    }
}

uint32_t HELPER(cond)(CPUState *env, uint32_t cond)
{
    uint32_t c = env->sr_c & 1u;
    uint32_t z = env->sr_z & 1u;
    uint32_t ov = env->sr_ov & 1u;
    uint32_t n = env->sr_n & 1u;

    switch (cond) {
        case COND_N:      return n;
        case COND_NN:     return n ^ 1u;
        case COND_Z:      return z;
        case COND_NZ:     return z ^ 1u;
        case COND_GT:     return (z == 0 && (n == ov)) ? 1u : 0u;
        case COND_GE:     return (n == ov) ? 1u : 0u;
        case COND_LT:     return (n != ov) ? 1u : 0u;
        case COND_LE:     return (z != 0 || (n != ov)) ? 1u : 0u;
        case COND_C:      return c;
        case COND_NC:     return c ^ 1u;
        case COND_OV:     return ov;
        case COND_NOV:    return ov ^ 1u;
        case COND_LEU:    return (c == 0 || z != 0) ? 1u : 0u;
        case COND_GTU:    return (c != 0 && z == 0) ? 1u : 0u;
        case COND_ALWAYS: return 1u;
        default:          return 0u;
    }
}

void HELPER(acc_op)(CPUState *env, uint32_t acc_idx, uint32_t op)
{
    int dst = acc_idx & 1;
    int other = dst ^ 1;
    int64_t a = (int64_t)env->acc[dst];
    int64_t b = (int64_t)env->acc[other];

    switch (op) {
        case 0: env->acc[dst] = (uint64_t)(a + b); break;
        case 1: env->acc[dst] = (uint64_t)(a - b); break;
        case 2: env->acc[dst] = (uint64_t)(-a); break;
        case 3: env->acc[dst] = (uint64_t)(a < b ? a : b); break;
        case 4: env->acc[dst] = 0; break;
        case 5: env->acc[dst] = (uint64_t)(a > b ? a : b); break;
        default: break;
    }
}

/* ----------------------------------------------------- stack & control */

void HELPER(call_push)(CPUState *env, uint32_t ret_pc)
{
    void *ra = GETPC();
    uint32_t sp = env->w[15] & ~3u;
    __inner_stl_mmu(sp, ret_pc, DSPIC33A_MMU_IDX, ra);
    env->w[15] = sp + 4u;
}

uint32_t HELPER(ret_pop)(CPUState *env)
{
    void *ra = GETPC();
    uint32_t sp = (env->w[15] - 4u) & ~3u;
    uint32_t pc = __inner_ldl_err_mmu(sp, DSPIC33A_MMU_IDX, NULL, ra);
    env->w[15] = sp;
    return pc & ~1u;
}

uint32_t HELPER(retfie)(CPUState *env)
{
    void *ra = GETPC();
    uint32_t sp = env->w[15] & ~3u;
    uint32_t sr, pc;

    sp -= 4u;
    sr = __inner_ldl_err_mmu(sp, DSPIC33A_MMU_IDX, NULL, ra);
    sp -= 4u;
    pc = __inner_ldl_err_mmu(sp, DSPIC33A_MMU_IDX, NULL, ra);
    env->w[15] = sp;
    dspic33a_set_sr(env, sr);
    tlib_dspic33a_event(DSPIC33A_EV_IRQ_EXIT, 0);
    if (any_irq_pending(env)) {
        env->tb_restart_request = 1;
    }
    return pc & ~1u;
}

void HELPER(lnk)(CPUState *env, uint32_t frame_size)
{
    void *ra = GETPC();
    uint32_t sp = env->w[15] & ~3u;
    __inner_stl_mmu(sp, env->w[14], DSPIC33A_MMU_IDX, ra);
    sp += 4u;
    env->w[14] = sp;
    env->w[15] = sp + frame_size;
}

void HELPER(ulnk)(CPUState *env)
{
    void *ra = GETPC();
    uint32_t sp = (env->w[14] - 4u) & ~3u;
    env->w[14] = __inner_ldl_err_mmu(sp, DSPIC33A_MMU_IDX, NULL, ra);
    env->w[15] = sp;
}

void HELPER(fcr_op)(CPUState *env, uint32_t op_imm)
{
    uint32_t imm = op_imm & 0xffffu;
    uint32_t is_ior = (op_imm >> 16) & 1u;
    if (is_ior) {
        env->fcr |= imm;
    } else {
        env->fcr &= imm;
    }
}

void HELPER(clrwdt)(CPUState *env)
{
    tlib_dspic33a_event(DSPIC33A_EV_CLRWDT, 0);
}

void HELPER(pwrsav)(CPUState *env, uint32_t mode)
{
    tlib_dspic33a_event(DSPIC33A_EV_PWRSAV, (int32_t)(mode & 1u));
    env->wfi = 1;
    env->exception_index = EXCP_WFI;
    cpu_loop_exit(env);
    __builtin_unreachable();
}

void HELPER(reset)(CPUState *env)
{
    tlib_dspic33a_event(DSPIC33A_EV_RESET, 0);
    env->wfi = 1;
    env->exception_index = EXCP_WFI;
    cpu_loop_exit(env);
    __builtin_unreachable();
}

void HELPER(break_insn)(CPUState *env)
{
    tlib_dspic33a_event(DSPIC33A_EV_BREAK, (int32_t)env->pc);
    env->wfi = 1;
    env->exception_index = EXCP_WFI;
    cpu_loop_exit(env);
    __builtin_unreachable();
}

void HELPER(illegal)(CPUState *env, uint32_t insn)
{
    tlib_printf(LOG_LEVEL_ERROR,
                "dsPIC33A: unimplemented/illegal opcode 0x%08x at PC=0x%08x",
                insn, env->pc);
    tlib_dspic33a_event(DSPIC33A_EV_ILLEGAL, (int32_t)insn);
    env->wfi = 1;
    env->exception_index = EXCP_WFI;
    cpu_loop_exit(env);
    __builtin_unreachable();
}

void HELPER(debug)(CPUState *env)
{
    env->exception_index = EXCP_DEBUG;
    cpu_loop_exit(env);
    __builtin_unreachable();
}

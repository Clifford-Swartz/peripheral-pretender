/*
 * Microchip dsPIC33A (33Axxx / dsPIC33AK / PIC32AK) TCG instruction translator
 * for tlib.
 *
 * Peripheral Pretender: a personal project. AI-assisted code; not for
 * submission upstream.
 *
 * Every opcode and bitfield below was empirically verified against Microchip
 * xc-dsc-gcc / xc-dsc-objdump v3.10 with dsPIC33AK-MC_DFP (-mcpu=33AK128MC106).
 *
 * This library is free software; you can redistribute it and/or
 * modify it under the terms of the GNU Lesser General Public
 * License as published by the Free Software Foundation; either
 * version 2.1 of the License, or (at your option) any later version.
 */
#include "cpu.h"
#include "arch_callbacks.h"
#include "tb-helper.h"
#include "bit_helper.h"

#define DISAS_NORETURN 4
#define DISAS_TOO_MANY 5
#define DISAS_EXIT     6
#define DISAS_LOOKUP   7

#define DSPIC33A_MAX_INSNS 512

/* Match helper.c enums */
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

enum {
    SH_SL   = 0,
    SH_LSR  = 1,
    SH_ASR  = 2,
    SH_RLC  = 3,
    SH_RLNC = 4,
    SH_RRC  = 5,
    SH_RRNC = 6,
};

enum {
    BIT_BCLR    = 0,
    BIT_BSET    = 1,
    BIT_BTG     = 2,
    BIT_BTST_Z  = 3,
    BIT_BTST_C  = 4,
    BIT_BTSTS_Z = 5,
    BIT_BSW_Z   = 6,
};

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

/* Per-instruction tracked local temps (freed after every instruction) */
#define MAX_INSN_TEMPS 96
static TCGv_i32 insn_temps[MAX_INSN_TEMPS];
static int n_insn_temps;

static TCGv_i32 d_track(TCGv_i32 t)
{
    if (n_insn_temps >= MAX_INSN_TEMPS) {
        tlib_abort("dsPIC33A: too many TCG temps in one instruction");
    }
    insn_temps[n_insn_temps++] = t;
    return t;
}

static TCGv_i32 d_temp(void)
{
    return d_track(tcg_temp_local_new_i32());
}

static TCGv_i32 d_const(int32_t v)
{
    return d_track(tcg_const_local_i32(v));
}

static void d_free_temps(void)
{
    int i;
    for (i = 0; i < n_insn_temps; i++) {
        tcg_temp_free_i32(insn_temps[i]);
    }
    n_insn_temps = 0;
}

/* TCG global state */
static TCGv_i32 cpu_pc;
static TCGv_i32 cpu_w[16];

static const char w_names[16][4] = {
    "w0", "w1", "w2", "w3", "w4", "w5", "w6", "w7",
    "w8", "w9", "w10", "w11", "w12", "w13", "w14", "w15",
};

void translate_init(void)
{
    int i;
    cpu_pc = tcg_global_mem_new_i32(TCG_AREG0, offsetof(CPUState, pc), "pc");
    for (i = 0; i < 16; i++) {
        cpu_w[i] = tcg_global_mem_new_i32(TCG_AREG0, offsetof(CPUState, w[i]),
                                          w_names[i]);
    }
}

/* ----------------------------------------------------------- helpers */

static void gen_goto_tb(DisasContext *ctx, unsigned slot, uint32_t dest)
{
    TranslationBlock *tb = ctx->base.tb;
    dest &= ~1u;
    if ((dest & TARGET_PAGE_MASK) == (tb->pc & TARGET_PAGE_MASK) &&
        !(tb->flags & DSPIC33A_TB_RA)) {
        tcg_gen_goto_tb(slot);
        tcg_gen_movi_i32(cpu_pc, dest);
        gen_exit_tb(tb, slot);
    } else {
        tcg_gen_movi_i32(cpu_pc, dest);
        gen_exit_tb_no_chaining(tb);
    }
    ctx->base.is_jmp = DISAS_NORETURN;
}

static void gen_illegal(DisasContext *ctx, uint32_t insn)
{
    tcg_gen_movi_i32(cpu_pc, ctx->pc);
    gen_helper_illegal(cpu_env, d_const((int32_t)insn));
    ctx->base.is_jmp = DISAS_NORETURN;
}

static TCGv_i32 gen_ld(TCGv_i32 ea, int size)
{
    TCGv_i32 v = d_temp();
    gen_helper_ld(v, cpu_env, ea, d_const(size));
    return v;
}

static void gen_st(TCGv_i32 ea, TCGv_i32 v, int size)
{
    gen_helper_st(cpu_env, ea, v, d_const(size));
}

/* Write value into Wd preserving upper bits for .b / .w, replacing all for .l */
static void gen_write_w(int rd, TCGv_i32 val, int size, bool zero_ext)
{
    if (size == 4) {
        tcg_gen_mov_i32(cpu_w[rd], val);
    } else if (zero_ext) {
        if (size == 1) {
            tcg_gen_andi_i32(cpu_w[rd], val, 0xff);
        } else {
            tcg_gen_andi_i32(cpu_w[rd], val, 0xffff);
        }
    } else if (size == 2) {
        TCGv_i32 hi = d_temp();
        TCGv_i32 lo = d_temp();
        tcg_gen_andi_i32(hi, cpu_w[rd], 0xffff0000u);
        tcg_gen_andi_i32(lo, val, 0x0000ffffu);
        tcg_gen_or_i32(cpu_w[rd], hi, lo);
    } else { /* size == 1 */
        TCGv_i32 hi = d_temp();
        TCGv_i32 lo = d_temp();
        tcg_gen_andi_i32(hi, cpu_w[rd], 0xffffff00u);
        tcg_gen_andi_i32(lo, val, 0x000000ffu);
        tcg_gen_or_i32(cpu_w[rd], hi, lo);
    }
}

/* Compute effective address & apply pre-update for indirect modes 1..7 */
static TCGv_i32 gen_ea_pre(int reg, int mode, int wb, int size)
{
    TCGv_i32 ea = d_temp();
    switch (mode) {
        case 1: /* [Wn] */
        case 2: /* [Wn--] */
        case 3: /* [Wn++] */
            tcg_gen_mov_i32(ea, cpu_w[reg]);
            break;
        case 4: /* [--Wn] */
            tcg_gen_subi_i32(cpu_w[reg], cpu_w[reg], size);
            tcg_gen_mov_i32(ea, cpu_w[reg]);
            break;
        case 5: /* [++Wn] */
            tcg_gen_addi_i32(cpu_w[reg], cpu_w[reg], size);
            tcg_gen_mov_i32(ea, cpu_w[reg]);
            break;
        case 7: /* [Wn + Wb] */
            tcg_gen_add_i32(ea, cpu_w[reg], cpu_w[wb]);
            break;
        default:
            tcg_gen_mov_i32(ea, cpu_w[reg]);
            break;
    }
    return ea;
}

static void gen_ea_post(int reg, int mode, int size)
{
    if (mode == 2) {
        tcg_gen_subi_i32(cpu_w[reg], cpu_w[reg], size);
    } else if (mode == 3) {
        tcg_gen_addi_i32(cpu_w[reg], cpu_w[reg], size);
    }
}

static TCGv_i32 gen_read_op(int reg, int mode, int wb, int size)
{
    if (mode == 0) {
        TCGv_i32 v = d_temp();
        tcg_gen_mov_i32(v, cpu_w[reg]);
        return v;
    }
    TCGv_i32 ea = gen_ea_pre(reg, mode, wb, size);
    TCGv_i32 v = gen_ld(ea, size);
    gen_ea_post(reg, mode, size);
    return v;
}

static void gen_write_op(int reg, int mode, int wb, int size, TCGv_i32 val, bool zero_ext)
{
    if (mode == 0) {
        gen_write_w(reg, val, size, zero_ext);
        return;
    }
    TCGv_i32 ea = gen_ea_pre(reg, mode, wb, size);
    gen_st(ea, val, size);
    gen_ea_post(reg, mode, size);
}

static TCGv_i32 gen_alu_call(int op, int size, TCGv_i32 a, TCGv_i32 b)
{
    TCGv_i32 res = d_temp();
    gen_helper_alu(res, cpu_env, d_const((size << 8) | op), a, b);
    return res;
}

static TCGv_i32 gen_shift_call(int op, int size, TCGv_i32 a, TCGv_i32 cnt)
{
    TCGv_i32 res = d_temp();
    gen_helper_shift(res, cpu_env, d_const((size << 8) | op), a, cnt);
    return res;
}

static void gen_set_nz_flags(TCGv_i32 val, int size)
{
    TCGv_i32 mask = d_temp();
    TCGv_i32 z = d_temp();
    TCGv_i32 n = d_temp();
    uint32_t m = (size == 1) ? 0xffu : (size == 2) ? 0xffffu : 0xffffffffu;
    int sshift = size * 8 - 1;

    tcg_gen_andi_i32(mask, val, m);
    tcg_gen_setcondi_i32(TCG_COND_EQ, z, mask, 0);
    tcg_gen_st_i32(z, cpu_env, offsetof(CPUState, sr_z));
    tcg_gen_shri_i32(n, mask, sshift);
    tcg_gen_andi_i32(n, n, 1);
    tcg_gen_st_i32(n, cpu_env, offsetof(CPUState, sr_n));
}

/* ----------------------------------------------------- 16-bit decoder */

static bool decode_insn16(DisasContext *ctx, uint16_t insn)
{
    uint32_t hi = (insn >> 8) & 0x7fu;
    int rd = (insn >> 4) & 0xf;
    int rs = insn & 0xf;

    /* 0x0000: neop, 0x01xx: nop */
    if (hi == 0x00 || hi == 0x01) {
        return true;
    }

    /* 0x02: mov.w Ws, Wd; 0x03: mov.l Ws, Wd */
    if (hi == 0x02 || hi == 0x03) {
        int sz = (hi == 0x03) ? 4 : 2;
        gen_write_w(rd, cpu_w[rs], sz, false);
        return true;
    }

    /* 0x08..0x0F: mov.l Ws, [W15/W14 + simm5*4] and loads */
    if (hi >= 0x08 && hi <= 0x0f) {
        int base = (hi & 2) ? 14 : 15;
        int is_load = (hi & 4) != 0;
        int32_t off = sextract32(insn, 4, 5) * 4;
        TCGv_i32 ea = d_temp();
        tcg_gen_addi_i32(ea, cpu_w[base], off);
        if (is_load) {
            TCGv_i32 v = gen_ld(ea, 4);
            tcg_gen_mov_i32(cpu_w[rs], v);
        } else {
            gen_st(ea, cpu_w[rs], 4);
        }
        return true;
    }

    /* 0x10..0x11: mov.l #uimm5, Wd (Wd = rs, uimm5 = bits 8:4) */
    if (hi == 0x10 || hi == 0x11) {
        uint32_t imm = extract32(insn, 4, 5);
        tcg_gen_movi_i32(cpu_w[rs], imm);
        return true;
    }

    /* 0x14..0x17: mulss/muluu .{w,l} Wrs, Wrd, Wrd */
    if (hi >= 0x14 && hi <= 0x17) {
        int sz = (hi & 1) ? 4 : 2;
        int op = (hi & 2) ? ALU_MULUU : ALU_MULSS;
        TCGv_i32 res = gen_alu_call(op, sz, cpu_w[rs], cpu_w[rd]);
        /* 16x16->32 multiply writes full 32-bit or 16-bit; .l writes 32-bit */
        gen_write_w(rd, res, 4, false);
        return true;
    }

    /* 0x1C..0x1D: mov.{w,l} [--Wrs], Wrd */
    if (hi == 0x1c || hi == 0x1d) {
        int sz = (hi & 1) ? 4 : 2;
        TCGv_i32 v = gen_read_op(rs, 4, 0, sz);
        gen_write_w(rd, v, sz, false);
        return true;
    }

    /* 0x1E..0x1F: mov.{w,l} Wrs, [Wrd++] */
    if (hi == 0x1e || hi == 0x1f) {
        int sz = (hi & 1) ? 4 : 2;
        gen_write_op(rd, 3, 0, sz, cpu_w[rs], false);
        return true;
    }

    /* 0x20..0x25: in-place asr.l / lsr.l / sl.l Wrs, #uimm5, Wrs */
    if (hi >= 0x20 && hi <= 0x25) {
        uint32_t cnt = extract32(insn, 4, 5);
        int op = (hi <= 0x21) ? SH_ASR : (hi <= 0x23) ? SH_LSR : SH_SL;
        TCGv_i32 res = gen_shift_call(op, 4, cpu_w[rs], d_const((int32_t)cnt));
        tcg_gen_mov_i32(cpu_w[rs], res);
        return true;
    }

    /* 0x28..0x2D: single-bit shift asr/lsr/sl .{w,l} Wrs, Wrd */
    if (hi >= 0x28 && hi <= 0x2d) {
        int sz = (hi & 1) ? 4 : 2;
        int op = (hi <= 0x29) ? SH_ASR : (hi <= 0x2b) ? SH_LSR : SH_SL;
        TCGv_i32 res = gen_shift_call(op, sz, cpu_w[rs], d_const(1));
        gen_write_w(rd, res, sz, false);
        return true;
    }

    /* 0x30..0x37: rlc/rlnc/rrc/rrnc .{w,l} Wrs, Wrd */
    if (hi >= 0x30 && hi <= 0x37) {
        int sz = (hi & 1) ? 4 : 2;
        int op = (hi <= 0x31) ? SH_RLC :
                 (hi <= 0x33) ? SH_RLNC :
                 (hi <= 0x35) ? SH_RRC : SH_RRNC;
        TCGv_i32 res = gen_shift_call(op, sz, cpu_w[rs], d_const(1));
        gen_write_w(rd, res, sz, false);
        return true;
    }

    /* 0x38..0x3B: cp/cpb .{w,l} Wrs, #uimm4 (rd is #uimm4) */
    if (hi >= 0x38 && hi <= 0x3b) {
        int sz = (hi & 1) ? 4 : 2;
        int op = (hi & 2) ? ALU_CPB : ALU_CP;
        gen_alu_call(op, sz, cpu_w[rs], d_const(rd));
        return true;
    }

    /* 0x3C..0x3F: cp/cpb .{w,l} Wrd, Wrs */
    if (hi >= 0x3c && hi <= 0x3f) {
        int sz = (hi & 1) ? 4 : 2;
        int op = (hi & 2) ? ALU_CPB : ALU_CP;
        gen_alu_call(op, sz, cpu_w[rd], cpu_w[rs]);
        return true;
    }

    /* 0x40..0x49: bclr/bset/btg/btst.lz/btsts.bz Wrs, #bit5 */
    if (hi >= 0x40 && hi <= 0x49) {
        uint32_t bit = extract32(insn, 4, 5);
        int grp = (hi - 0x40) >> 1;
        int op = (grp == 0) ? BIT_BCLR :
                 (grp == 1) ? BIT_BSET :
                 (grp == 2) ? BIT_BTG :
                 (grp == 3) ? BIT_BTST_Z : BIT_BTSTS_Z;
        TCGv_i32 res = d_temp();
        gen_helper_bitop(res, cpu_env, d_const((4 << 8) | op), cpu_w[rs], d_const((int32_t)bit));
        if (op != BIT_BTST_Z) {
            tcg_gen_mov_i32(cpu_w[rs], res);
        }
        return true;
    }

    /* 0x4A..0x4D: bsw.{w,l}z / btst.{w,l}z Wrs, Wrd */
    if (hi >= 0x4a && hi <= 0x4d) {
        int sz = (hi & 1) ? 4 : 2;
        int op = (hi <= 0x4b) ? BIT_BSW_Z : BIT_BTST_Z;
        TCGv_i32 res = d_temp();
        gen_helper_bitop(res, cpu_env, d_const((sz << 8) | op), cpu_w[rs], cpu_w[rd]);
        if (op == BIT_BSW_Z) {
            gen_write_w(rs, res, sz, false);
        }
        return true;
    }

    /* 0x60..0x71: 2-op ALU .{w,l} */
    if (hi >= 0x60 && hi <= 0x71) {
        int sz = (hi & 1) ? 4 : 2;
        int grp = (hi - 0x60) >> 1;
        TCGv_i32 res;
        switch (grp) {
            case 0: /* add Wrs, Wrd, Wrd */
                res = gen_alu_call(ALU_ADD, sz, cpu_w[rs], cpu_w[rd]);
                break;
            case 1: /* addc Wrs, Wrd, Wrd */
                res = gen_alu_call(ALU_ADDC, sz, cpu_w[rs], cpu_w[rd]);
                break;
            case 2: /* sub Wrd, Wrs, Wrd */
                res = gen_alu_call(ALU_SUB, sz, cpu_w[rd], cpu_w[rs]);
                break;
            case 3: /* subb Wrd, Wrs, Wrd */
                res = gen_alu_call(ALU_SUBB, sz, cpu_w[rd], cpu_w[rs]);
                break;
            case 4: /* and Wrd, Wrs, Wrd */
                res = gen_alu_call(ALU_AND, sz, cpu_w[rd], cpu_w[rs]);
                break;
            case 5: /* ior Wrd, Wrs, Wrd */
                res = gen_alu_call(ALU_IOR, sz, cpu_w[rd], cpu_w[rs]);
                break;
            case 6: /* subr Wrd, Wrs, Wrd -> Wrs - Wrd */
                res = gen_alu_call(ALU_SUB, sz, cpu_w[rs], cpu_w[rd]);
                break;
            case 7: /* subbr Wrd, Wrs, Wrd -> Wrs - Wrd - ~C */
                res = gen_alu_call(ALU_SUBB, sz, cpu_w[rs], cpu_w[rd]);
                break;
            default: /* xor Wrs, Wrd, Wrd */
                res = gen_alu_call(ALU_XOR, sz, cpu_w[rs], cpu_w[rd]);
                break;
        }
        gen_write_w(rd, res, sz, false);
        return true;
    }

    /* 0x72..0x73: control / stack / DSP misc */
    if (hi == 0x72 || hi == 0x73) {
        switch (rs) {
            case 0x0: /* retfie */
                gen_helper_retfie(cpu_pc, cpu_env);
                ctx->base.is_jmp = DISAS_EXIT;
                return true;
            case 0x1: /* return */
                gen_helper_ret_pop(cpu_pc, cpu_env);
                ctx->base.is_jmp = DISAS_LOOKUP;
                return true;
            case 0x2: /* break */
                tcg_gen_movi_i32(cpu_pc, ctx->pc);
                gen_helper_break_insn(cpu_env);
                ctx->base.is_jmp = DISAS_NORETURN;
                return true;
            case 0x3: /* ulnk */
                gen_helper_ulnk(cpu_env);
                return true;
            case 0x5: /* clrwdt */
                gen_helper_clrwdt(cpu_env);
                return true;
            case 0x6: /* ctxtswp (no-op in v1) */
                return true;
            case 0x7: /* pwrsav #mode */
                tcg_gen_movi_i32(cpu_pc, ctx->npc);
                gen_helper_pwrsav(cpu_env, d_const(rd & 1));
                ctx->base.is_jmp = DISAS_NORETURN;
                return true;
            case 0x8 ... 0xd: { /* add/sub/neg/min/clr/max A|B */
                int acc = (hi == 0x73) ? 1 : 0;
                gen_helper_acc_op(cpu_env, d_const(acc), d_const(rs - 8));
                return true;
            }
            case 0xe: { /* lnk #uimm5*4 */
                uint32_t frame = extract32(insn, 4, 5) * 4u;
                gen_helper_lnk(cpu_env, d_const((int32_t)frame));
                return true;
            }
            case 0xf: { /* repeat #uimm5 */
                uint32_t cnt = extract32(insn, 4, 5);
                tcg_gen_st_i32(d_const((int32_t)cnt), cpu_env, offsetof(CPUState, rcount));
                tcg_gen_st_i32(d_const(1), cpu_env, offsetof(CPUState, sr_ra));
                tcg_gen_movi_i32(cpu_pc, ctx->npc);
                ctx->base.is_jmp = DISAS_EXIT;
                return true;
            }
            default:
                return false;
        }
    }

    /* 0x74..0x75: add.l Wrs, #uimm5, Wrs */
    if (hi == 0x74 || hi == 0x75) {
        uint32_t imm = extract32(insn, 4, 5);
        TCGv_i32 res = gen_alu_call(ALU_ADD, 4, cpu_w[rs], d_const((int32_t)imm));
        tcg_gen_mov_i32(cpu_w[rs], res);
        return true;
    }

    /* 0x76..0x77: sub.l #uimm5, Wrs -> Wrs = Wrs - imm */
    if (hi == 0x76 || hi == 0x77) {
        uint32_t imm = extract32(insn, 4, 5);
        TCGv_i32 res = gen_alu_call(ALU_SUB, 4, cpu_w[rs], d_const((int32_t)imm));
        tcg_gen_mov_i32(cpu_w[rs], res);
        return true;
    }

    /* 0x78..0x79: com.{w,l} Wrs, Wrd */
    if (hi == 0x78 || hi == 0x79) {
        int sz = (hi & 1) ? 4 : 2;
        TCGv_i32 res = gen_alu_call(ALU_COM, sz, cpu_w[rs], d_const(0));
        gen_write_w(rd, res, sz, false);
        return true;
    }

    /* 0x7A..0x7B: subr.{w,l} Wrs, #0, Wrd (i.e. NEG) */
    if (hi == 0x7a || hi == 0x7b) {
        int sz = (hi & 1) ? 4 : 2;
        TCGv_i32 res = gen_alu_call(ALU_NEG, sz, cpu_w[rs], d_const(0));
        gen_write_w(rd, res, sz, false);
        return true;
    }

    /* 0x7C..0x7F: se.w / se (.b->.l) / ze.w / ze (.b->.l) Wrs, Wrd */
    if (hi >= 0x7c && hi <= 0x7f) {
        TCGv_i32 tmp = d_temp();
        switch (hi) {
            case 0x7c: tcg_gen_ext16s_i32(tmp, cpu_w[rs]); break; /* se.w */
            case 0x7d: tcg_gen_ext8s_i32(tmp, cpu_w[rs]);  break; /* se */
            case 0x7e: tcg_gen_ext16u_i32(tmp, cpu_w[rs]); break; /* ze.w */
            default:   tcg_gen_ext8u_i32(tmp, cpu_w[rs]);  break; /* ze */
        }
        tcg_gen_mov_i32(cpu_w[rd], tmp);
        gen_set_nz_flags(tmp, 4);
        return true;
    }

    return false;
}

/* ----------------------------------------------------- 32-bit decoder */

static int decode_bra_cond(uint32_t op_hi, uint32_t lo4)
{
    if (op_hi == 0xa6) {
        switch (lo4) {
            case 0x2: return COND_N;
            case 0x6: return COND_NN;
            case 0xa: return COND_Z;
            case 0xe: return COND_NZ;
        }
    } else if (op_hi == 0xa8) {
        switch (lo4) {
            case 0x2: return COND_GT;
            case 0x6: return COND_GE;
            case 0xa: return COND_LT;
            case 0xe: return COND_LE;
        }
    } else if (op_hi == 0xaa) {
        switch (lo4) {
            case 0x2: return COND_C;
            case 0x6: return COND_NC;
            case 0xa: return COND_OV;
            case 0xe: return COND_NOV;
        }
    } else if (op_hi == 0xae) {
        switch (lo4) {
            case 0x2: return COND_LEU;
            case 0x6: return COND_GTU;
            case 0xa: return COND_ALWAYS;
        }
    }
    return -1;
}

static int decode_movif_cond(uint32_t c3)
{
    static const int map[8] = {
        COND_Z, COND_C, COND_N, COND_OV,
        COND_GT, COND_LT, COND_GTU, COND_LEU,
    };
    return map[c3 & 7u];
}

static bool decode_insn32(DisasContext *ctx, uint32_t insn)
{
    uint32_t op_hi = (insn >> 24) & 0xffu;
    uint32_t lo2 = insn & 3u;
    uint32_t lo4 = insn & 0xfu;

    /* 1. mov.l #imm32, Wd (two-word 64-bit encoding: 0x80....x1 + 0x80....x5) */
    if (op_hi == 0x80 && lo4 == 0x1) {
        uint32_t w1 = ldl_code(ctx->pc + 4);
        if (((w1 >> 24) & 0xffu) == 0x80 && (w1 & 0xfu) == 0x5) {
            uint32_t imm = extract32(insn, 4, 20)
                         | (extract32(w1, 4, 6) << 20)
                         | (extract32(w1, 13, 6) << 26);
            int wd = extract32(w1, 20, 4);
            ctx->npc = ctx->pc + 8;
            tcg_gen_movi_i32(cpu_w[wd], imm);
            return true;
        }
        return false;
    }

    /* 2. mov.sl #simm24, Wd: bits 31:30 == 0b10 (0x80..0xBF) && bits 1:0 == 3 */
    if ((insn & 0xc0000003u) == 0x80000003u) {
        int wd = extract32(insn, 26, 4);
        int32_t imm = sextract32(insn, 2, 24);
        tcg_gen_movi_i32(cpu_w[wd], (uint32_t)imm);
        return true;
    }

    /* 3. movs.{w,l,b} #imm16, dst: bits 31:27 == 0b10001 (0x88..0x8F) && bits 1:0 == 1 */
    if ((op_hi & 0xf8u) == 0x88 && lo2 == 1) {
        int wd = extract32(insn, 20, 4);
        int dmode = extract32(insn, 10, 3);
        uint32_t imm16 = extract32(insn, 4, 6)
                       | (extract32(insn, 13, 7) << 6)
                       | (extract32(insn, 24, 3) << 13);
        int sz_bits = extract32(insn, 2, 2);
        int sz;
        uint32_t val;
        if (sz_bits == 0) { /* movs.w */
            sz = 2;
            val = imm16;
        } else if (sz_bits == 2) { /* movs.l (sign-extended 16->32) */
            sz = 4;
            val = (uint32_t)(int32_t)(int16_t)imm16;
        } else { /* movs.b */
            sz = 1;
            val = imm16 & 0xffu;
        }
        gen_write_op(wd, dmode, 0, sz, d_const((int32_t)val), false);
        return true;
    }

    /* 4. Direct memory mov.{w,l} addr <-> Wn: 0x90..0x97 && bits 1:0 == 1 */
    if (op_hi >= 0x90 && op_hi <= 0x97 && lo2 == 1) {
        bool is_store = (op_hi & 4) != 0;
        int reg = extract32(insn, 2, 2) | (extract32(insn, 24, 2) << 2);
        bool is_long = extract32(insn, 4, 1) != 0;
        int sz = is_long ? 4 : 2;
        uint32_t addr = is_long ? (extract32(insn, 6, 18) << 2)
                                : (extract32(insn, 5, 19) << 1);
        TCGv_i32 ea = d_const((int32_t)addr);
        if (is_store) {
            gen_st(ea, cpu_w[reg], sz);
        } else {
            TCGv_i32 v = gen_ld(ea, sz);
            gen_write_w(reg, v, sz, false);
        }
        return true;
    }

    /* 5. FCR/SR bitmask ops: and #imm16, FCR / ior #imm16, FCR (0x90..0x93, lo2 == 2) */
    if (op_hi >= 0x90 && op_hi <= 0x93 && lo2 == 2) {
        uint32_t imm = extract32(insn, 4, 16);
        uint32_t is_ior = extract32(insn, 2, 1);
        gen_helper_fcr_op(cpu_env, d_const((int32_t)((is_ior << 16) | imm)));
        return true;
    }

    /* 6. Indexed load/store [Wb + simm12*scale]: 0xFC/0xFD && bits 1:0 == 3 */
    if ((op_hi == 0xfc || op_hi == 0xfd) && lo2 == 3) {
        bool is_store = extract32(insn, 2, 1) != 0;
        bool is_byte = extract32(insn, 3, 1) != 0;
        bool is_long = (op_hi == 0xfd);
        int sz = is_byte ? 1 : (is_long ? 4 : 2);
        bool zero_ext = (!is_store && is_byte && !is_long); /* mov.bz */
        int32_t off = sextract32(insn, 4, 12) * sz;
        int r_hi = extract32(insn, 20, 4);
        int r_lo = extract32(insn, 16, 4);
        int base = is_store ? r_hi : r_lo;
        int reg = is_store ? r_lo : r_hi;
        TCGv_i32 ea = d_temp();

        tcg_gen_addi_i32(ea, cpu_w[base], off);
        if (is_store) {
            gen_st(ea, cpu_w[reg], sz);
        } else {
            TCGv_i32 v = gen_ld(ea, sz);
            gen_write_w(reg, v, sz, zero_ext);
        }
        return true;
    }

    /* 7. movif.{w,l,b} cond, Wtrue, Wfalse, dst: 0xF6/0xF7 && bits 1:0 == 3 */
    if ((op_hi == 0xf6 || op_hi == 0xf7) && lo2 == 3) {
        int wd = extract32(insn, 20, 4);
        int wf = extract32(insn, 16, 4);
        int wt = extract32(insn, 6, 4);
        int dmode = extract32(insn, 10, 3);
        int cond = decode_movif_cond(extract32(insn, 13, 3));
        bool is_byte = extract32(insn, 3, 1) != 0;
        int sz = is_byte ? 1 : ((op_hi == 0xf7) ? 4 : 2);
        TCGv_i32 cval = d_temp();
        TCGv_i32 sel = d_temp();

        gen_helper_cond(cval, cpu_env, d_const(cond));
        tcg_gen_movcond_i32(TCG_COND_NE, sel, cval, d_const(0), cpu_w[wt], cpu_w[wf]);
        gen_write_op(wd, dmode, 0, sz, sel, false);
        return true;
    }

    /* 8. Branches: bra [cond,] rel20 (0xA6/0xA8/0xAA/0xAE, lo2 == 2) */
    if ((op_hi == 0xa6 || op_hi == 0xa8 || op_hi == 0xaa || op_hi == 0xae) && lo2 == 2) {
        int cond = decode_bra_cond(op_hi, lo4);
        if (cond >= 0) {
            int32_t rel = sextract32(insn, 4, 20) << 1;
            uint32_t target = (ctx->npc + (uint32_t)rel) & ~1u;
            if (cond == COND_ALWAYS) {
                gen_goto_tb(ctx, 0, target);
            } else {
                TCGv_i32 cval = d_temp();
                int taken = gen_new_label();
                gen_helper_cond(cval, cpu_env, d_const(cond));
                tcg_gen_brcondi_i32(TCG_COND_NE, cval, 0, taken);
                gen_goto_tb(ctx, 0, ctx->npc);
                gen_set_label(taken);
                gen_goto_tb(ctx, 1, target);
            }
            return true;
        }
    }

    /* 9. rcall rel20: 0xD4, lo4 == 2 */
    if (op_hi == 0xd4 && lo4 == 2) {
        int32_t rel = sextract32(insn, 4, 20) << 1;
        uint32_t target = (ctx->npc + (uint32_t)rel) & ~1u;
        gen_helper_call_push(cpu_env, d_const((int32_t)ctx->npc));
        gen_goto_tb(ctx, 0, target);
        return true;
    }

    /* 10. call Wn / goto Wn: 0xD6, lo4 == 0xE (call) or 0xA (goto) */
    if (op_hi == 0xd6 && (lo4 == 0xe || lo4 == 0xa)) {
        int wn = extract32(insn, 16, 4);
        if (lo4 == 0xe) {
            gen_helper_call_push(cpu_env, d_const((int32_t)ctx->npc));
        }
        tcg_gen_andi_i32(cpu_pc, cpu_w[wn], ~1u);
        ctx->base.is_jmp = DISAS_LOOKUP;
        return true;
    }

    /* 11. repeat.w Wn: 0xD8, lo4 == 2 */
    if (op_hi == 0xd8 && lo4 == 2) {
        int wn = extract32(insn, 16, 4);
        TCGv_i32 cnt = d_temp();
        tcg_gen_andi_i32(cnt, cpu_w[wn], 0xffffu);
        tcg_gen_st_i32(cnt, cpu_env, offsetof(CPUState, rcount));
        tcg_gen_st_i32(d_const(1), cpu_env, offsetof(CPUState, sr_ra));
        tcg_gen_movi_i32(cpu_pc, ctx->npc);
        ctx->base.is_jmp = DISAS_EXIT;
        return true;
    }

    /* 12. goto abs24: 0xDA/0xDB, lo2 == 2 */
    if ((op_hi == 0xda || op_hi == 0xdb) && lo2 == 2) {
        uint32_t target = extract32(insn, 2, 23) << 1;
        gen_goto_tb(ctx, 0, target);
        return true;
    }

    /* 13. call abs24: 0xDE/0xDF, lo2 == 2 */
    if ((op_hi == 0xde || op_hi == 0xdf) && lo2 == 2) {
        uint32_t target = extract32(insn, 2, 23) << 1;
        gen_helper_call_push(cpu_env, d_const((int32_t)ctx->npc));
        gen_goto_tb(ctx, 0, target);
        return true;
    }

    /* 14. retlw.{w,l} #imm16, Wd: 0xCC/0xCD, lo4 == 2 */
    if ((op_hi == 0xcc || op_hi == 0xcd) && lo4 == 2) {
        int wd = extract32(insn, 20, 4);
        uint32_t imm16 = extract32(insn, 4, 16);
        int sz = (op_hi == 0xcd) ? 4 : 2;
        uint32_t val = (sz == 4) ? (uint32_t)(int32_t)(int16_t)imm16 : imm16;
        gen_write_w(wd, d_const((int32_t)val), sz, false);
        gen_helper_ret_pop(cpu_pc, cpu_env);
        ctx->base.is_jmp = DISAS_LOOKUP;
        return true;
    }

    /* 15. reset (0xFA000003), break32 (0xF2020000), nopr (0xFE000003) */
    if (insn == 0xfa000003u) {
        tcg_gen_movi_i32(cpu_pc, ctx->pc);
        gen_helper_reset(cpu_env);
        ctx->base.is_jmp = DISAS_NORETURN;
        return true;
    }
    if (insn == 0xf2020000u) {
        tcg_gen_movi_i32(cpu_pc, ctx->pc);
        gen_helper_break_insn(cpu_env);
        ctx->base.is_jmp = DISAS_NORETURN;
        return true;
    }
    if (insn == 0xfe000003u) {
        return true; /* nopr */
    }

    /* 16. cp.{w,l,b} Wn, #lit10: 0xC4/0xC5, bits 2:0 == 6 */
    if ((op_hi == 0xc4 || op_hi == 0xc5) && (insn & 7u) == 6) {
        int wn = extract32(insn, 20, 4);
        bool is_byte = extract32(insn, 3, 1) != 0;
        int sz = is_byte ? 1 : ((op_hi == 0xc5) ? 4 : 2);
        uint32_t imm = extract32(insn, 4, 10);
        gen_alu_call(ALU_CP, sz, cpu_w[wn], d_const((int32_t)imm));
        return true;
    }

    /* Common 32-bit operand fields for remaining register/indirect instructions */
    int wd = extract32(insn, 20, 4);
    int ws = extract32(insn, 16, 4);
    int smode = extract32(insn, 13, 3);
    int dmode = extract32(insn, 10, 3);
    int wb = extract32(insn, 6, 4);
    bool bbit = extract32(insn, 3, 1) != 0;

    /* 17. mov.{w,l,b,bz} src, dst: 0x82/0x83, lo2 == 0 */
    if ((op_hi == 0x82 || op_hi == 0x83) && lo2 == 0) {
        bool is_long = (op_hi == 0x83);
        int sz = bbit ? 1 : (is_long ? 4 : 2);
        bool zero_ext = (bbit && !is_long); /* mov.bz */
        TCGv_i32 v = gen_read_op(ws, smode, wb, sz);
        gen_write_op(wd, dmode, wb, sz, v, zero_ext);
        return true;
    }

    /* 18. 3-op multiply mulss/muluu .{w,l}: 0x94..0x97, lo2 == 0 */
    if (op_hi >= 0x94 && op_hi <= 0x97 && lo2 == 0) {
        int sz = (op_hi & 1) ? 4 : 2;
        int op = (op_hi & 2) ? ALU_MULUU : ALU_MULSS;
        TCGv_i32 b = gen_read_op(ws, smode, wb, sz);
        TCGv_i32 res = gen_alu_call(op, sz, cpu_w[wb], b);
        gen_write_op(wd, dmode, wb, 4, res, false);
        return true;
    }

    /* 19. 3-op immediate shifts asr/lsr/sl .{w,l}: 0xA0..0xA5, lo2 == 0 */
    if (op_hi >= 0xa0 && op_hi <= 0xa5 && lo2 == 0) {
        /* Note: bit 3 selects .l (1) vs .w (0); shift count = bits 24,23:20; dst = ws(19:16); src = wb(9:6) */
        int sz = bbit ? 4 : 2;
        int op = (op_hi <= 0xa1) ? SH_ASR : (op_hi <= 0xa3) ? SH_LSR : SH_SL;
        uint32_t cnt = ((op_hi & 1) << 4) | (uint32_t)wd;
        TCGv_i32 res = gen_shift_call(op, sz, cpu_w[wb], d_const((int32_t)cnt));
        gen_write_op(ws, dmode, wb, sz, res, false);
        return true;
    }

    /* 20. Register-count shifts asr/lsr/sl .{w,l}: 0xA8..0xAD, lo2 == 0 */
    if (op_hi >= 0xa8 && op_hi <= 0xad && lo2 == 0) {
        int sz = (op_hi & 1) ? 4 : 2;
        int op = (op_hi <= 0xa9) ? SH_ASR : (op_hi <= 0xab) ? SH_LSR : SH_SL;
        bool is_3op = extract32(insn, 2, 1) != 0;
        if (is_3op) {
            /* sl.l Wb, Wd(cnt), Ws(dst) -- verified: 04 00 23 ad -> sl.l w0, w2, w3 */
            TCGv_i32 res = gen_shift_call(op, sz, cpu_w[wb], cpu_w[wd]);
            gen_write_w(ws, res, sz, false);
        } else {
            /* 2-op single-bit shift src(ws)->dst(wd) */
            TCGv_i32 a = gen_read_op(ws, smode, wb, sz);
            TCGv_i32 res = gen_shift_call(op, sz, a, d_const(1));
            gen_write_op(wd, dmode, wb, sz, res, false);
        }
        return true;
    }

    /* 21. Rotates rlc/rlnc/rrc/rrnc .{w,l}: 0xB0..0xB7, lo2 == 0 */
    if (op_hi >= 0xb0 && op_hi <= 0xb7 && lo2 == 0) {
        int sz = (op_hi & 1) ? 4 : 2;
        int op = (op_hi <= 0xb1) ? SH_RLC :
                 (op_hi <= 0xb3) ? SH_RLNC :
                 (op_hi <= 0xb5) ? SH_RRC : SH_RRNC;
        TCGv_i32 a = gen_read_op(ws, smode, wb, sz);
        TCGv_i32 res = gen_shift_call(op, sz, a, d_const(1));
        gen_write_op(wd, dmode, wb, sz, res, false);
        return true;
    }

    /* 22. Compare 32-bit: 0xB8..0xBF, lo2 == 0 */
    if (op_hi >= 0xb8 && op_hi <= 0xbf && lo2 == 0) {
        int sz = bbit ? 1 : ((op_hi & 1) ? 4 : 2);
        int op = (op_hi & 2) ? ALU_CPB : ALU_CP;
        if (op_hi <= 0xbb) {
            /* cp Ws, #lit: lit = (bits 9:4) | (wd << 6) */
            uint32_t imm = (uint32_t)wd | (extract32(insn, 4, 6) << 4);
            TCGv_i32 a = gen_read_op(ws, smode, wb, sz);
            gen_alu_call(op, sz, a, d_const((int32_t)imm));
        } else {
            /* cp Wd, Ws */
            TCGv_i32 b = gen_read_op(ws, smode, wb, sz);
            gen_alu_call(op, sz, cpu_w[wd], b);
        }
        return true;
    }

    /* 23. Bit ops 32-bit: 0xC0..0xCD, lo2 == 0 */
    if (op_hi >= 0xc0 && op_hi <= 0xcd && lo2 == 0) {
        if (op_hi <= 0xc9) {
            int grp = (op_hi - 0xc0) >> 1;
            int sz = bbit ? 4 : 2;
            uint32_t bit = ((op_hi & 1) << 4) | (uint32_t)wd;
            int op;
            if (grp == 0) op = BIT_BCLR;
            else if (grp == 1) op = BIT_BSET;
            else if (grp == 2) op = BIT_BTG;
            else if (grp == 3) op = extract32(insn, 4, 1) ? BIT_BTST_C : BIT_BTST_Z;
            else op = BIT_BTSTS_Z;

            if (smode == 0) {
                TCGv_i32 res = d_temp();
                gen_helper_bitop(res, cpu_env, d_const((sz << 8) | op), cpu_w[ws], d_const((int32_t)bit));
                if (op != BIT_BTST_Z && op != BIT_BTST_C) {
                    gen_write_w(ws, res, sz, false);
                }
            } else {
                TCGv_i32 ea = gen_ea_pre(ws, smode, wb, sz);
                TCGv_i32 v = gen_ld(ea, sz);
                TCGv_i32 res = d_temp();
                gen_helper_bitop(res, cpu_env, d_const((sz << 8) | op), v, d_const((int32_t)bit));
                if (op != BIT_BTST_Z && op != BIT_BTST_C) {
                    gen_st(ea, res, sz);
                }
                gen_ea_post(ws, smode, sz);
            }
            return true;
        } else {
            /* 0xCA..0xCD: bsw.{w,l}z / btst.{w,l}z Ws, Wd */
            int sz = (op_hi & 1) ? 4 : 2;
            int op = (op_hi <= 0xcb) ? BIT_BSW_Z : BIT_BTST_Z;
            TCGv_i32 res = d_temp();
            gen_helper_bitop(res, cpu_env, d_const((sz << 8) | op), cpu_w[ws], cpu_w[wd]);
            if (op == BIT_BSW_Z) {
                gen_write_w(ws, res, sz, false);
            }
            return true;
        }
    }

    /* 24. 32-bit 3-op ALU (register & literal): 0xE0..0xF1 */
    if (op_hi >= 0xe0 && op_hi <= 0xf1 && (lo2 == 0 || lo2 == 2)) {
        int grp = (op_hi - 0xe0) >> 1;
        bool is_lit = (lo2 == 2);
        int sz = bbit ? 1 : ((op_hi & 1) ? 4 : 2);
        int alu_op;
        bool rev = false;

        switch (grp) {
            case 0: alu_op = ALU_ADD;  break;
            case 1: alu_op = ALU_ADDC; break;
            case 2: alu_op = ALU_SUB;  break;
            case 3: alu_op = ALU_SUBB; break;
            case 4: alu_op = ALU_AND;  break;
            case 5: alu_op = ALU_IOR;  break;
            case 6:
                if (is_lit) {
                    /* and1.l / and1.w: AND with 1-extended 7-bit literal */
                    alu_op = ALU_AND;
                } else {
                    alu_op = ALU_SUB;
                    rev = true;
                }
                break;
            case 7: alu_op = ALU_SUBB; rev = true; break;
            default: alu_op = ALU_XOR; break;
        }

        if (is_lit) {
            uint32_t lit7 = extract32(insn, 4, 6) | (extract32(insn, 2, 1) << 6);
            uint32_t imm = (grp == 6) ? (0xffffff80u | lit7) : lit7;
            TCGv_i32 a = gen_read_op(ws, smode, 0, sz);
            TCGv_i32 res = gen_alu_call(alu_op, sz, a, d_const((int32_t)imm));
            gen_write_op(wd, dmode, 0, sz, res, false);
        } else {
            TCGv_i32 b = gen_read_op(ws, smode, wb, sz);
            TCGv_i32 res = rev ? gen_alu_call(alu_op, sz, b, cpu_w[wb])
                               : gen_alu_call(alu_op, sz, cpu_w[wb], b);
            gen_write_op(wd, dmode, wb, sz, res, false);
        }
        return true;
    }

    /* 25. 32-bit unary/extend/subr-lit: 0xF8..0xFF, lo2 == 0 */
    if (op_hi >= 0xf8 && op_hi <= 0xff && lo2 == 0) {
        if (op_hi == 0xf8 || op_hi == 0xf9) { /* com */
            int sz = bbit ? 1 : ((op_hi & 1) ? 4 : 2);
            TCGv_i32 a = gen_read_op(ws, smode, wb, sz);
            TCGv_i32 res = gen_alu_call(ALU_COM, sz, a, d_const(0));
            gen_write_op(wd, dmode, wb, sz, res, false);
            return true;
        }
        if (op_hi == 0xfa || op_hi == 0xfb) { /* subr Ws, #lit, Wd -> lit - Ws */
            int sz = bbit ? 1 : ((op_hi & 1) ? 4 : 2);
            uint32_t imm = extract32(insn, 4, 6);
            TCGv_i32 a = gen_read_op(ws, smode, 0, sz);
            TCGv_i32 res = gen_alu_call(ALU_SUB, sz, d_const((int32_t)imm), a);
            gen_write_op(wd, dmode, 0, sz, res, false);
            return true;
        }
        if (op_hi >= 0xfc && op_hi <= 0xff) { /* se.w / se / ze.w / ze */
            int in_sz = (op_hi == 0xfc || op_hi == 0xfe) ? 2 : 1;
            TCGv_i32 a = gen_read_op(ws, smode, wb, in_sz);
            TCGv_i32 tmp = d_temp();
            if (op_hi == 0xfc) tcg_gen_ext16s_i32(tmp, a);
            else if (op_hi == 0xfd) tcg_gen_ext8s_i32(tmp, a);
            else if (op_hi == 0xfe) tcg_gen_ext16u_i32(tmp, a);
            else tcg_gen_ext8u_i32(tmp, a);
            gen_write_op(wd, dmode, wb, 4, tmp, false);
            gen_set_nz_flags(tmp, 4);
            return true;
        }
    }

    return false;
}

/* ----------------------------------------------------- TB lifecycle */

void setup_disas_context(DisasContextBase *base, CPUState *env)
{
    DisasContext *ctx = (DisasContext *)base;
    ctx->env = env;
    ctx->pc = base->pc;
    ctx->npc = base->pc;
    ctx->num_insns = 0;
    n_insn_temps = 0;
    ctx->max_insns = (base->tb->flags & DSPIC33A_TB_RA) ? 1 : DSPIC33A_MAX_INSNS;
}

void gen_sync_pc(DisasContext *ctx)
{
    tcg_gen_movi_i32(cpu_pc, ctx->base.pc);
}

int gen_breakpoint(DisasContextBase *base, CPUBreakpoint *bp)
{
    DisasContext *ctx = (DisasContext *)base;
    tcg_gen_movi_i32(cpu_pc, ctx->base.pc);
    gen_helper_debug(cpu_env);
    ctx->base.is_jmp = DISAS_NORETURN;
    return 1;
}

int gen_intermediate_code(CPUState *env, DisasContextBase *base)
{
    DisasContext *ctx = (DisasContext *)base;
    uint32_t page_first = ctx->base.tb->pc & TARGET_PAGE_MASK;
    uint32_t first = ctx->npc;
    bool ok;
    uint32_t raw = 0;

    ctx->num_insns++;
    tcg_gen_insn_start(ctx->npc);
    ctx->pc = ctx->npc;

    if ((ctx->pc & 3u) == 0) {
        uint32_t w32 = ldl_code(ctx->pc);
        if (w32 & 0x80000000u) {
            raw = w32;
            ctx->npc = ctx->pc + 4;
            ok = decode_insn32(ctx, w32);
        } else {
            uint16_t insn16 = (uint16_t)(w32 & 0xffffu);
            raw = insn16;
            ctx->npc = ctx->pc + 2;
            ok = decode_insn16(ctx, insn16);
        }
    } else {
        uint16_t insn16 = lduw_code(ctx->pc);
        raw = insn16;
        ctx->npc = ctx->pc + 2;
        ok = decode_insn16(ctx, insn16);
    }

    if (!ok) {
        gen_illegal(ctx, raw);
    }

    ctx->base.pc = ctx->npc;
    ctx->base.tb->size += ctx->npc - first;

    if (ctx->base.is_jmp == DISAS_NEXT &&
        (ctx->base.pc - page_first >= TARGET_PAGE_SIZE - 8 ||
         ctx->num_insns >= ctx->max_insns)) {
        ctx->base.is_jmp = DISAS_TOO_MANY;
    }

    d_free_temps();
    return ctx->base.is_jmp == DISAS_NEXT;
}

static void gen_repeat_end(DisasContext *ctx)
{
    TCGv_i32 rc = d_temp();
    int done = gen_new_label();

    tcg_gen_ld_i32(rc, cpu_env, offsetof(CPUState, rcount));
    tcg_gen_brcondi_i32(TCG_COND_EQ, rc, 0, done);
    tcg_gen_subi_i32(rc, rc, 1);
    tcg_gen_st_i32(rc, cpu_env, offsetof(CPUState, rcount));
    tcg_gen_movi_i32(cpu_pc, ctx->pc);
    gen_exit_tb_no_chaining(ctx->base.tb);

    gen_set_label(done);
    tcg_gen_st_i32(d_const(0), cpu_env, offsetof(CPUState, sr_ra));
    tcg_gen_movi_i32(cpu_pc, ctx->npc);
    gen_exit_tb_no_chaining(ctx->base.tb);
}

uint32_t gen_intermediate_code_epilogue(CPUState *env, DisasContextBase *base)
{
    DisasContext *ctx = (DisasContext *)base;

    switch (ctx->base.is_jmp) {
        case DISAS_NORETURN:
            break;
        case DISAS_NEXT:
        case DISAS_TOO_MANY:
            if (ctx->base.tb->flags & DSPIC33A_TB_RA) {
                gen_repeat_end(ctx);
                break;
            }
            gen_goto_tb(ctx, 0, ctx->npc);
            break;
        case DISAS_LOOKUP:
        case DISAS_EXIT:
            gen_exit_tb_no_chaining(ctx->base.tb);
            break;
        default:
            tlib_abort("dsPIC33A: unexpected is_jmp at end of TB");
    }
    d_free_temps();
    return 0;
}

void restore_state_to_opc(CPUState *env, TranslationBlock *tb, target_ulong *data)
{
    env->pc = data[0];
}

/*
 * Microchip dsPIC33A TCG helper declarations for tlib.
 *
 * Peripheral Pretender: a personal project. AI-assisted code; not for
 * submission upstream. LGPL-2.1-or-later, as tlib.
 */

#include "def-helper.h"

/* Flat 32-bit memory access (intercepts core SFRs 0x00..0x3F) */
DEF_HELPER_3(ld, i32, env, i32, i32)
DEF_HELPER_4(st, void, env, i32, i32, i32)

/* ALU / Shift / Bitops / Conditions (sets exact N/Z/C/OV/DC flags) */
DEF_HELPER_4(alu, i32, env, i32, i32, i32)
DEF_HELPER_4(shift, i32, env, i32, i32, i32)
DEF_HELPER_4(bitop, i32, env, i32, i32, i32)
DEF_HELPER_2(cond, i32, env, i32)
DEF_HELPER_3(acc_op, void, env, i32, i32)

/* Stack / Control flow / System */
DEF_HELPER_2(call_push, void, env, i32)
DEF_HELPER_1(ret_pop, i32, env)
DEF_HELPER_1(retfie, i32, env)
DEF_HELPER_2(lnk, void, env, i32)
DEF_HELPER_1(ulnk, void, env)
DEF_HELPER_2(fcr_op, void, env, i32)
DEF_HELPER_1(clrwdt, void, env)
DEF_HELPER_2(pwrsav, noreturn, env, i32)
DEF_HELPER_1(reset, noreturn, env)
DEF_HELPER_1(break_insn, noreturn, env)
DEF_HELPER_2(illegal, noreturn, env, i32)
DEF_HELPER_1(debug, noreturn, env)

#include "def-helper.h"

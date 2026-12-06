# Microchip dsPIC33A (`33Axxx`) Native `tlib` CPU Core for MIT Renode 1.17

This folder contains the self-contained, reproducible `tlib` CPU core (`arch/dspic33a`) and Renode Infrastructure glue (`Cores/renode/arch/dspic33a`) for Microchip's 32-bit `dsPIC33AK` and `PIC32AK` (`33Axxx`) silicon families (69 ATDF parts).

## Pinned Upstream Commits (Renode `v1.17.0`)
- `renode-infrastructure`: `066a7f13c052215632d469c995c89aea37c573b1`
- `tlib`: `167decf9129758829762e582939128c0694e90d6`

## Contents
- `tlib/arch/dspic33a/` — LGPL-2.1-or-later `tlib` architecture (`cpu.h`, `cpu_registers.{h,c}`, `arch_exports.{h,c}`, `arch_callbacks.{h,c}`, `helper.{h,c}`, `translate.c`)
- `infrastructure/src/Emulator/Cores/renode/arch/dspic33a/renode_dspic33a_callbacks.c` — MIT Renode `EXTERNAL_AS` callback glue
- `patches/` — clean `git format-patch` patches against the pinned `tlib` and `renode-infrastructure` commits
- `build.sh` — reproducible MSYS2 UCRT64 / Unix build script producing `translate-dspic33a-le.so`
- `build/translate-dspic33a-le.so` — built Windows x64 `tlib` shared library

## Architecture Highlights (Verified Against `xc-dsc-gcc` / `xc-dsc-objdump` v3.10)
- **Unified 32-bit flat byte-addressed memory space**: Flash at `0x800000` (`dsPIC33AK128MC*`, `PIC32AK*`) or `0xC00000` (`dsPIC33AK256/512*`), RAM at `0x4000`, Core CPU SFRs at `0x00..0x3F`, peripheral SFRs via `PP_RegBlock` at `0x40+`.
- **Architectural state**: `W0`..`W15` (32-bit, `W15` = upward-growing SP), 32-bit `PC`, `SR` (`C`, `Z`, `OV`, `N`, `RA`, `IPL<2:0>`, `DC`), `SPLIM`, `CORCON`, `INTCON`, `RCOUNT`, `DCOUNT`, `FCR`, `DISIIPL`, and 64-bit accumulators `ACCA`/`ACCB`.
- **Mixed 16-bit / 32-bit / 64-bit instruction fetch**: 16-bit instructions (`bit 15 == 0`, 2-byte aligned) and 32-bit instructions (`bit 31 == 1`, 4-byte aligned, plus 64-bit `mov.l #imm32, Wd` pairs).
- **Implemented instruction families**:
  - Data movement: 16/32-bit `mov.{l,w,b,bz}`, `mov.l #imm32`, `mov.sl #simm24`, `movs.{l,w,b} #imm16`, direct memory `mov.{l,w}`, indexed `[Wn+off]`, SP/FP frame `[W15/W14+off]`, indirect `[Wn]`, `[Wn++]`, `[Wn--]`, `[++Wn]`, `[--Wn]`, `[Wn+Wb]`, `movif.{l,w,b}`, `se`/`se.w`/`ze`/`ze.w`, `lnk`/`ulnk`.
  - ALU & Multiply & Shift & Bitops: `add`, `addc`, `sub`, `subb`, `subr`, `subbr`, `and`, `and1`, `ior`, `xor`, `com`, `neg`, `mulss`, `muluu`, `sl`, `lsr`, `asr`, `rlc`, `rlnc`, `rrc`, `rrnc`, `bset`, `bclr`, `btg`, `btst`, `btsts`, `bsw`, `cp`, `cpb`, `add/sub/neg/min/max/clr A|B`, `and/ior #imm, FCR`.
  - Control flow & System: `bra` (unconditional + all 14 signed/unsigned/flag conditions), `rcall`, `call abs24`, `call Wn`, `goto abs24`, `goto Wn`, `return`, `retlw.{w,l}`, `retfie`, `repeat`/`repeat.w`, `nop`/`neop`/`nopr`, `pwrsav`, `clrwdt`, `reset`, `break`, and `OnGPIO` 256-vector IVT interrupt dispatch.

## Rebuild & Test
```bash
MSYSTEM=UCRT64 /c/msys64/usr/bin/bash.exe -lc 'renode/dspic33a/build.sh --install /c/pp/renode/renode_1.17.0-portable'
py -m pytest tests/renode/test_renode_dspic33a.py -v
```

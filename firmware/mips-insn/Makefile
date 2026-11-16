# PIC32 MIPS instruction test image (M4K: MIPS32 Release 2, MIPS16e).
# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
#
#   make -C firmware/mips-insn [PACKS=<packs>]      (MSYS2 UCRT64)
#
# gen_insn.py writes insn.S; build/insn.elf runs in lockstep on pp-qemu and
# on Renode (py -m tools.pp_renode lockstep --core mips,
# tests/renode/test_renode_mips.py). Built with MPLAB XC32 for the
# PIC32MX470F512H (the PIC32MX470 Curiosity's part) and its device pack.

XC32   ?= /c/Program Files/Microchip/xc32/v4.45
CC     := "$(XC32)/bin/xc32-gcc"
PY     ?= py
PACKS  ?= $(HOME)/.mchp_packs
DFP    := $(PACKS)/Microchip/PIC32MX_DFP/1.7.380
BUILD  := build

all: $(BUILD)/insn.elf

$(BUILD)/insn.S: gen_insn.py
	@mkdir -p $(BUILD)
	$(PY) gen_insn.py $(BUILD)

$(BUILD)/insn.elf: $(BUILD)/insn.S main.c Makefile
	$(CC) -mprocessor=32MX470F512H -mdfp="$(DFP)" -O1 -g -o $@ main.c $(BUILD)/insn.S \
	    -Wl,-Map=$(BUILD)/insn.map

clean:
	rm -rf $(BUILD)

.PHONY: all clean

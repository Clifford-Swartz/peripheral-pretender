# PIC18 instruction-class images: pic-as (MPLAB XC8 v2.50) for the PIC18F57Q43.
# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
#
#   make -C firmware/pic18-insn PACKS=<packs folder>      (MSYS2 UCRT64)
#
# gen_insn.py writes the sources; build/insn.elf and build/xinst.elf run in
# lockstep on pp-qemu and on Renode (py -m tools.pp_renode lockstep --core
# pic18, tests/renode/test_renode_pic18.py). xinst.S needs the extended
# instruction set: -misa=xinst, and XINST = ON in its configuration.

XC8    ?= /c/Program Files/Microchip/xc8/v2.50
PACKS  ?= $(HOME)/.mchp_packs
DFP    ?= $(PACKS)/Microchip/PIC18F-Q_DFP/1.31.492
AS     := "$(XC8)/pic-as/bin/pic-as"
PY     ?= py
BUILD  := build
ASFLAGS := -mcpu=18F57Q43 -mdfp="$(DFP)/xc8" -xassembler-with-cpp

all: $(BUILD)/insn.elf $(BUILD)/xinst.elf

$(BUILD)/insn.S $(BUILD)/xinst.S: gen_insn.py
	@mkdir -p $(BUILD)
	$(PY) gen_insn.py $(BUILD)

$(BUILD)/insn.elf: $(BUILD)/insn.S
	cd $(BUILD) && $(AS) $(ASFLAGS) -o insn.elf insn.S

$(BUILD)/xinst.elf: $(BUILD)/xinst.S
	cd $(BUILD) && $(AS) $(ASFLAGS) -misa=xinst -o xinst.elf xinst.S

clean:
	rm -rf $(BUILD)

.PHONY: all clean

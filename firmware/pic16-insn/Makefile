# PIC16 instruction test images: pic-as (MPLAB XC8 v2.50) for the PIC16F18446.
# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
#
#   make -C firmware/pic16-insn PACKS=<packs folder>      (MSYS2 UCRT64)
#
# gen_insn.py writes the sources; build/<image>.elf and .hex run on the
# twin (tests/test_pic16_cpu.py) and in the MPLAB X simulator
# (py -m harness.mdb_pic16).

XC8    ?= /c/Program Files/Microchip/xc8/v2.50
PACKS  ?= $(HOME)/.mchp_packs
DFP    ?= $(PACKS)/Microchip/PIC16F1xxxx_DFP/1.32.471
AS     := "$(XC8)/pic-as/bin/pic-as"
PY     ?= py
BUILD  := build
IMAGES := alu core reset lockstep

all: $(foreach i,$(IMAGES),$(BUILD)/$(i).elf)

$(BUILD)/%.S: gen_insn.py
	@mkdir -p $(BUILD)
	$(PY) gen_insn.py $(BUILD)

$(BUILD)/%.elf: $(BUILD)/%.S
	cd $(BUILD) && $(AS) -mcpu=16F18446 -mdfp="$(DFP)/xc8" -Wa,-a \
	    -o $*.elf $*.S

clean:
	rm -rf $(BUILD)

.PHONY: all clean

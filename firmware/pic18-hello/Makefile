# pic18-hello: firmware for the PIC18 kits, built with MPLAB XC8 (PIC).
# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
#
#   make -C firmware/pic18-hello BOARD=<boards/ folder> [APP="hello blinky"] PACKS=<packs>
#
# Output in build/<board>/<app>.elf and .hex. boards/<board>/ holds board.h
# (the kit's wiring), board.mk (the device and its pack) and config.c (the
# configuration bits). Applications: hello (banner, identity registers,
# three blinks of LED0, "PP:EXIT 0"), blinky (LED0 at 2 Hz, 8 Hz while SW0
# is held, from a Timer0 interrupt), isa (the instruction test image: no
# board, results in data memory).
# XC8 defaults to v2.50; PACKS is the folder scripts/fetch_packs.py fills.

XC8    ?= /c/Program Files/Microchip/xc8/v2.50
CC     := "$(XC8)/bin/xc8-cc"
AS     := "$(XC8)/pic-as/bin/pic-as"
PACKS  ?= $(HOME)/.mchp_packs
BOARD  ?= pic18f57q43_cnano
include boards/$(BOARD)/board.mk
DFP    := $(PACKS)/Microchip/$(DFP_DIR)/xc8
BUILD  := build/$(BOARD)
APP    ?= hello blinky

CFLAGS := -mcpu=$(DEVICE) -mdfp="$(DFP)" -O1 -std=c99 -Wall \
          -DPP_BOARD='"boards/$(BOARD)/board.h"' -I.
COMMON := boards/$(BOARD)/config.c console.c

all: $(foreach a,$(APP),$(BUILD)/$(a).elf)

$(BUILD)/isa.elf: isa.s Makefile
	@mkdir -p $(BUILD)/isa-obj
	cd $(BUILD)/isa-obj && $(AS) -mcpu=$(DEVICE) -mdfp="$(DFP)" \
	    -xassembler-with-cpp -o ../isa.elf ../../../isa.s

$(BUILD)/%.elf: %.c $(COMMON) console.h boards/$(BOARD)/board.h Makefile
	@mkdir -p $(BUILD)/$*-obj
	cd $(BUILD)/$*-obj && $(CC) $(CFLAGS) -I../../.. -o ../$*.elf \
	    $(addprefix ../../../,$< $(COMMON))

clean:
	rm -rf $(BUILD)

.PHONY: all clean

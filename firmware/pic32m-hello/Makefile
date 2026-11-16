# pic32m-hello: test firmware for PIC32 MIPS kits (PIC32MX, MM, MK, MZ).
# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
#
# Builds with MPLAB XC32 (its MIPS compiler) and the kit's device pack:
#   make -C firmware/pic32m-hello BOARD=<boards/ folder> [APP="hello blinky isa"] PACKS=<packs>
# (MSYS2 UCRT64), output in build/<board>/. PACKS is the folder
# scripts/fetch_packs.py fills (~/.mchp_packs); XC32= overrides the compiler.
# Applications:
#   hello   banner, identity and clock registers, three blinks of LED0,
#           "PP:EXIT 0" on the board's serial port
#   blinky  LED0 at 2 Hz, 8 Hz while SW0 is held, presses reported; time
#           from a timer interrupt (Timer2, multi-vector mode)
#   isa     the core: MIPS32r2 and MIPS16e instructions against values from
#           the MIPS32 instruction set manual, the core timer, the EIC
#           interrupt path and the shadow register set; "PP:EXIT 0" when all
#           pass, else the failures and "PP:EXIT 1"

XC32   ?= /c/Program Files/Microchip/xc32/v4.45
CC     := "$(XC32)/bin/xc32-gcc"
BIN2HEX:= "$(XC32)/bin/xc32-bin2hex"
BOARD  ?= pic32mx470_curiosity
include boards/$(BOARD)/board.mk
PACKS  ?= $(HOME)/.mchp_packs
DFP    := $(PACKS)/Microchip/$(DFP_DIR)
BUILD  := build/$(BOARD)
APPS   := hello blinky isa
APP    ?= $(APPS)

CFLAGS := -mprocessor=$(DEVICE) -mdfp="$(DFP)" -Iboards/$(BOARD) -I. \
          -O1 -g -std=gnu11 -Wall -Wextra -ffunction-sections -fdata-sections
LDFLAGS:= -Wl,--gc-sections
COMMON := console.c boards/$(BOARD)/board.c

all: $(foreach a,$(APP),$(BUILD)/$(a).elf $(BUILD)/$(a).hex)

$(BUILD)/%.elf: %.c $(COMMON) console.h boards/$(BOARD)/board.h Makefile
	@mkdir -p $(BUILD)
	$(CC) $(CFLAGS) $(LDFLAGS) -o $@ $< $(COMMON) -Wl,-Map=$(BUILD)/$*.map

$(BUILD)/%.hex: $(BUILD)/%.elf
	$(BIN2HEX) $<

clean:
	rm -rf $(BUILD)

.PHONY: all clean

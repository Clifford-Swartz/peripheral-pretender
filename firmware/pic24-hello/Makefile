# pic24-hello: firmware for the PIC24 and dsPIC kits.
# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
#
# Builds with MPLAB XC16 and the kit's device pack:
#   make -C firmware/pic24-hello BOARD=<boards/ folder> APP="hello blinky" PACKS=<packs>
# (MSYS2 UCRT64), output in build/<board>/. tools/pp/new_board.py writes
# boards/<board>/. Applications: hello (banner, identity, three blinks of
# LED0, PP:EXIT 0 on the console UART), blinky (LED0 at 2 Hz, 8 Hz while
# SW0 is held, from a Timer1 interrupt). tests/: CPU instruction tests
# (make tests), each ending with PP:EXIT.
# XC16 defaults to the installed v2.10; PACKS= is the folder
# scripts/fetch_packs.py fills.

XC16   ?= /c/Program Files/Microchip/xc16/v2.10
CC     := "$(XC16)/bin/xc16-gcc"
BIN2HEX:= "$(XC16)/bin/xc16-bin2hex"
PACKS  ?= $(HOME)/.mchp_packs
BOARD  ?= dm240016
include boards/$(BOARD)/board.mk
DFP    := $(PACKS)/Microchip/$(DFP_DIR)
BUILD  := build/$(BOARD)
APPS   := hello blinky
APP    ?= $(APPS)
TESTS  := $(patsubst tests/%.s,%,$(wildcard tests/*.s)) \
          $(patsubst tests/%.c,%,$(wildcard tests/isa_*.c))
# dsPIC33C-only tests (tests/dsp/): bit fields, CPBxx, the DSP registers
ifneq ($(findstring 33C,$(DEVICE)),)
TESTS  += $(patsubst tests/dsp/%.s,%,$(wildcard tests/dsp/*.s))
endif

CFLAGS := -mcpu=$(DEVICE) -mdfp="$(DFP)/xc16" -O1 -g -std=gnu99 -Wall \
          -I. -Iboards/$(BOARD)
LDFLAGS = -Wl,--script=p$(DEVICE).gld,--heap=0,-Map=$(basename $@).map

all: $(foreach a,$(APP),$(BUILD)/$(a).elf $(BUILD)/$(a).hex)
tests: $(foreach t,$(TESTS),$(BUILD)/$(t).elf)

$(BUILD)/%.elf: %.c console.c board.h Makefile boards/$(BOARD)/kit.h boards/$(BOARD)/config.c
	@mkdir -p $(BUILD)
	$(CC) $(CFLAGS) $(LDFLAGS) -o $@ $< console.c boards/$(BOARD)/config.c

# Instruction tests: assembly with the console's C around it
$(BUILD)/%.elf: tests/%.s tests/isa.c console.c board.h Makefile boards/$(BOARD)/config.c
	@mkdir -p $(BUILD)
	$(CC) $(CFLAGS) $(LDFLAGS) -o $@ tests/isa.c $< console.c boards/$(BOARD)/config.c

$(BUILD)/%.elf: tests/dsp/%.s tests/isa.c console.c board.h Makefile boards/$(BOARD)/config.c
	@mkdir -p $(BUILD)
	$(CC) $(CFLAGS) $(LDFLAGS) -o $@ tests/isa.c $< console.c boards/$(BOARD)/config.c

$(BUILD)/%.elf: tests/%.c tests/isa.c console.c board.h Makefile boards/$(BOARD)/config.c
	@mkdir -p $(BUILD)
	$(CC) $(CFLAGS) $(LDFLAGS) -o $@ tests/isa.c $< console.c boards/$(BOARD)/config.c

$(BUILD)/%.hex: $(BUILD)/%.elf
	$(BIN2HEX) $<

clean:
	rm -rf $(BUILD)

.PHONY: all tests clean

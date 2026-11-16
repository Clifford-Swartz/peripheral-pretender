# pic16-hello: firmware for the enhanced mid-range PIC16 Curiosity Nanos.
# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
#
# Builds with MPLAB XC8 v2.50 (xc8-cc) and the PIC16F1xxxx device pack:
#   make -C firmware/pic16-hello BOARD=<boards/ folder> [APP="hello blinky"]
#        PACKS=<the folder scripts/fetch_packs.py fills>       (MSYS2 UCRT64)
# Output in build/<board>/: <app>.elf (what QEMU loads) and <app>.hex.
# boards/<board>/: board.h (LED0, SW0, the VCOM EUSART and its PPS),
# board.c (configuration words), board.mk (DEVICE, DFP_DIR).

XC8    ?= /c/Program Files/Microchip/xc8/v2.50
PACKS  ?= $(HOME)/.mchp_packs
BOARD  ?= pic16f18446_cnano
include boards/$(BOARD)/board.mk
DFP    := $(PACKS)/Microchip/$(DFP_DIR)
CC     := "$(XC8)/bin/xc8-cc"
BUILD  := build/$(BOARD)
APPS   := hello blinky
APP    ?= $(APPS)
SRC    := $(CURDIR)

CFLAGS := -mcpu=$(DEVICE) -mdfp="$(DFP)/xc8" -O2 -std=c99 \
          -I"$(SRC)" -I"$(SRC)/boards/$(BOARD)"

all: $(foreach a,$(APP),$(BUILD)/$(a).elf)

# xc8-cc leaves its intermediate files beside its output: a folder an app
$(BUILD)/%.elf: %.c console.c console.h boards/$(BOARD)/board.h \
                boards/$(BOARD)/board.c Makefile
	@mkdir -p $(BUILD)/$*
	cd $(BUILD)/$* && $(CC) $(CFLAGS) -o "$(SRC)/$(BUILD)/$*/$*.elf" \
	    "$(SRC)/$*.c" "$(SRC)/console.c" "$(SRC)/boards/$(BOARD)/board.c"
	cp $(BUILD)/$*/$*.elf $(BUILD)/$*/$*.hex $(BUILD)/

clean:
	rm -rf build

.PHONY: all clean

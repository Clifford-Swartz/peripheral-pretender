# avr-hello: firmware for the AVR64EA48 Curiosity Nano (EV66E56A).
# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
#
# Builds with the avr-gcc in MPLAB XC8 and the AVR-Ex device pack:
#   make -C firmware/avr-hello [APP=hello|blinky|matrix|scroll|dgigpio|adc|nanobase|twi]   (MSYS2 UCRT64)
# Other kits: make BOARD=<boards/ folder> APP="hello blinky" PACKS=<packs>,
# output in build/<board>/. tools/pp/new_board.py writes boards/<board>/.
# Applications: hello (first light, golden/avr64ea48-b1/hello-vcom.bin),
# ccp (the CCP repro of docs/research/twin-vs-instruments.md finding 1, as
# built for silicon), ccpwin (Configuration Change Protection checks),
# blinky (LED0/SW0 demo for the web view, TCB0 interrupt), matrix (8x8 G
# Click on mikroBUS socket 1 of a Curiosity Nano Base), scroll ("MICROCHIP"
# scrolling on that 8x8 G Click), nanobase (POT on
# mb1's AN, GNSS on mb2's UART: mb1=pot,mb2=gnss), twi (Thermo 8 on mb1's
# I2C, TWI0: mb1=thermo8).
# XC8 and DFP default to the MPLAB X install; override XC8= / DFP=, or
# PACKS= (the folder scripts/fetch_packs.py fills) to use its AVR-Ex DFP.

XC8    ?= /c/Program Files/Microchip/xc8/v4.00
CC     := "$(XC8)/avr/bin/avr-gcc"
OBJCOPY:= "$(XC8)/avr/bin/avr-objcopy"
ifdef BOARD
include boards/$(BOARD)/board.mk
DFP    := $(PACKS)/Microchip/$(DFP_DIR)
BUILD  := build/$(BOARD)
APPS   := hello blinky
BOARD_FLAGS := -DPP_KIT_BOARD='"boards/$(BOARD)/board.h"'
HELLO  := kithello.c console.c
else
ifdef PACKS
DFP    ?= $(PACKS)/Microchip/AVR-Ex_DFP/2.8.189
endif
DFP    ?= /c/Program Files/Microchip/MPLABX/v6.20/packs/Microchip/AVR-Ex_DFP/2.8.189
DEVICE := avr64ea48
BUILD  := build
APPS   := hello blinky matrix scroll dgigpio adc nanobase ccp ccpwin twi
HELLO  := hello.c
endif
APP    ?= $(APPS)

# Packs lay the device's specs and start-up out in gcc/dev/<device>; the AVR
# Sx pack only as xc8/avr
ifeq ($(shell test -d "$(DFP)/gcc/dev/$(DEVICE)" && echo yes),yes)
SPECS  := -B "$(DFP)/gcc/dev/$(DEVICE)"
else
SPECS  := -B "$(DFP)/xc8/avr" -B "$(DFP)/xc8/avr/lib/avrxmega3" -L "$(DFP)/xc8/avr/lib/avrxmega3"
endif

CFLAGS := -mmcu=$(DEVICE) $(SPECS) -isystem "$(DFP)/include" $(BOARD_FLAGS) \
          -Os -g -std=gnu11 -Wall -Wextra -ffunction-sections -fdata-sections
LDFLAGS:= -Wl,--gc-sections

all: $(foreach a,$(APP),$(BUILD)/$(a).elf $(BUILD)/$(a).hex)

# hello is self-contained (first light); the others share the console
$(BUILD)/hello.elf: $(HELLO) board.h Makefile
	@mkdir -p $(BUILD)
	$(CC) $(CFLAGS) $(LDFLAGS) -o $@ $(HELLO)

$(BUILD)/%.elf: %.c console.c board.h Makefile
	@mkdir -p $(BUILD)
	$(CC) $(CFLAGS) $(LDFLAGS) -o $@ $< console.c

# ccpwin counts instructions after the CCP signature: no procedural
# abstraction moving them into subroutines
$(BUILD)/ccpwin.elf: CFLAGS += -mno-pa

# tools/instruments/repro/avr64ea48_ccp, unchanged: its own USART code
REPRO  := ../../tools/instruments/repro/avr64ea48_ccp
$(BUILD)/ccp.elf: $(REPRO)/main.c Makefile
	@mkdir -p $(BUILD)
	$(CC) $(CFLAGS) $(LDFLAGS) -o $@ $<

# Program flash only: no fuses, lock bits or signature (harness.nano_run
# refuses anything else)
$(BUILD)/%.hex: $(BUILD)/%.elf
	$(OBJCOPY) -O ihex -R .eeprom -R .fuse -R .lock -R .signature $< $@

clean:
	rm -rf $(BUILD)

.PHONY: all clean

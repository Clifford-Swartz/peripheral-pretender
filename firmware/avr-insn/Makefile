# AVR instruction test image: avr-as (MPLAB XC8) for the AVRxt core.
# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
#
#   make -C firmware/avr-insn          (MSYS2 UCRT64)
#
# gen_insn.py writes insn.S; build/insn.elf runs in lockstep on pp-qemu and
# on Renode (py -m tools.pp_renode lockstep, tests/renode/test_renode_avr.py).
# cpuregs.S (by hand): stores to SREG and SP, checked on Renode alone.

XC8    ?= /c/Program Files/Microchip/xc8/v4.00
CC     := "$(XC8)/avr/bin/avr-gcc"
PY     ?= py
BUILD  := build

all: $(BUILD)/insn.elf $(BUILD)/cpuregs.elf

$(BUILD)/insn.S: gen_insn.py
	@mkdir -p $(BUILD)
	$(PY) gen_insn.py $(BUILD)

$(BUILD)/insn.elf: $(BUILD)/insn.S
	$(CC) -mmcu=avrxmega3 -nostartfiles -nostdlib -Wl,-Ttext=0 -o $@ $<

$(BUILD)/cpuregs.elf: cpuregs.S
	@mkdir -p $(BUILD)
	$(CC) -mmcu=avrxmega3 -nostartfiles -nostdlib -Wl,-Ttext=0 -o $@ $<

clean:
	rm -rf $(BUILD)

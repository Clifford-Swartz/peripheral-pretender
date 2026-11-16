# SAM9X75 Curiosity Pro (EV29J11A)
DEVICE       := sam9x75d2g
DFP_DIR      := SAM9X7_DFP/1.14.258
# ARM926EJ-S in ARM state; no CMSIS core, no SysTick, no NVIC
ARCH         := -mcpu=arm926ej-s -marm
CMSIS_CORE   :=
# The pack's assembler startup; the pack's linker script cannot be used (see
# ddr.ld). The six mode stacks need more than the pack's 1 KB default.
STARTUP      := dfp/startup_sam9x75d2g.S
LDSCRIPT     := boards/sam_9x75_cpro/ddr.ld
BOARD_LDFLAGS := -Wl,--defsym=STACK_SIZE=0x2000
VCOM_IRQ     := 47
VCOM_HANDLER := DBGU_Handler

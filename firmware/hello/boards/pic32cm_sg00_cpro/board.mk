# PIC32CM SG00 Curiosity Pro (EV53V42A)
DEVICE       := pic32cm5112sg00100
DFP_DIR      := PIC32CM-SG00_DFP/1.2.83
ARCH         := -mcpu=cortex-m23 -mthumb
CMSIS_CORE   := core_cm23.h
BOARD_LDFLAGS := -Wl,--defsym=RAM_ORIGIN=0x20000000 -Wl,--defsym=RAM_LENGTH=0x20000
VCOM_IRQ     := 106
VCOM_HANDLER := SERCOM4_0_Handler

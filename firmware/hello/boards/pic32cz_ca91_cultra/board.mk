# PIC32CZ CA91 Curiosity Ultra (EV59J33A)
DEVICE       := pic32cz4010ca91208
DFP_DIR      := PIC32CZ-CA91_DFP/1.4.23
# Cortex-M7; the hello image keeps to integer code
ARCH         := -mcpu=cortex-m7 -mthumb -mfloat-abi=soft
CMSIS_CORE   := core_cm7.h
BOARD_LDFLAGS := -Wl,--defsym=RAM_ORIGIN=0x20020000 -Wl,--defsym=RAM_LENGTH=0x100000
VCOM_IRQ     := 64
VCOM_HANDLER := SERCOM1_0_Handler

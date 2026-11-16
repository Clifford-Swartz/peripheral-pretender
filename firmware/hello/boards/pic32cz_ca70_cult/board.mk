# PIC32CZ CA70 Curiosity Ultra (EV56T44A)
DEVICE       := pic32cz2051ca70144
DFP_DIR      := PIC32CZ-CA70_DFP/1.4.79
# Cortex-M7; the hello image keeps to integer code
ARCH         := -mcpu=cortex-m7 -mthumb -mfloat-abi=soft
CMSIS_CORE   := core_cm7.h
# The DFP's script puts RAM at 0, the ITCM: this kit's data goes in
# the SRAM, which needs no GPNVM setting
BOARD_LDFLAGS := -Wl,--defsym=RAM_ORIGIN=0x20400000 -Wl,--defsym=RAM_LENGTH=0x80000
VCOM_IRQ     := 8
VCOM_HANDLER := UART1_Handler

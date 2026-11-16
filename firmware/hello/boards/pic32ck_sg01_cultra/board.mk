# PIC32CK SG01 Curiosity Ultra (EV33A17A)
DEVICE       := pic32ck2051sg01144
DFP_DIR      := PIC32CK-SG_DFP/1.10.278/PIC32CK-SG01
# Cortex-M33; the hello image keeps to integer code
ARCH         := -mcpu=cortex-m33 -mthumb -mfloat-abi=soft
CMSIS_CORE   := core_cm33.h
BOARD_LDFLAGS := -Wl,--defsym=RAM_ORIGIN=0x20000000 -Wl,--defsym=RAM_LENGTH=0x80000
VCOM_IRQ     := 103
VCOM_HANDLER := SERCOM5_0_Handler

# PIC32CK GC01 Curiosity Ultra (EV44P93A)
DEVICE       := pic32ck2051gc01144
DFP_DIR      := PIC32CK-GC_DFP/1.5.239/PIC32CK-GC01
# Cortex-M33; the hello image keeps to integer code
ARCH         := -mcpu=cortex-m33 -mthumb -mfloat-abi=soft
CMSIS_CORE   := core_cm33.h
BOARD_LDFLAGS := -Wl,--defsym=RAM_ORIGIN=0x20000000 -Wl,--defsym=RAM_LENGTH=0x80000
VCOM_IRQ     := 103
VCOM_HANDLER := SERCOM5_0_Handler

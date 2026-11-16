# PIC32 BZ6 Curiosity Board (EV31U42A)
DEVICE       := pic32wm_bz6204
DFP_DIR      := PIC32CX-BZ6_DFP/1.5.90/PIC32WM_BZ6204
# Cortex-M4F; the hello image keeps to integer code
ARCH         := -mcpu=cortex-m4 -mthumb -mfloat-abi=soft
CMSIS_CORE   := core_cm4.h
VCOM_IRQ     := 15
VCOM_HANDLER := SERCOM0_Handler
BOARD_LDFLAGS := -Wl,--defsym=ROM_ORIGIN=0x01000200,--defsym=ROM_LENGTH=0x1FFE00

# WBZ351 Curiosity Board (EV19J06A)
DEVICE       := wbz351
DFP_DIR      := PIC32CX-BZ3_DFP/1.4.259/WBZ35
# Cortex-M4F; the hello image keeps to integer code
ARCH         := -mcpu=cortex-m4 -mthumb -mfloat-abi=soft
CMSIS_CORE   := core_cm4.h
VCOM_IRQ     := 12
VCOM_HANDLER := SERCOM0_Handler
BOARD_LDFLAGS := -Wl,--defsym=ROM_ORIGIN=0x01000200,--defsym=ROM_LENGTH=0x7FE00

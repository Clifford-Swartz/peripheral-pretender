# PIC32CX SG41 Curiosity Ultra (EV06X38A)
DEVICE       := pic32cx1025sg41128
DFP_DIR      := PIC32CX-SG41_DFP/1.6.172
# Cortex-M4F; the hello image keeps to integer code
ARCH         := -mcpu=cortex-m4 -mthumb -mfloat-abi=soft
CMSIS_CORE   := core_cm4.h
VCOM_IRQ     := 62
VCOM_HANDLER := SERCOM4_0_Handler

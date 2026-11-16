# WBZ451HPE Curiosity Board (EV79Y91A)
DEVICE       := wbz451h
DFP_DIR      := PIC32CX-BZ_DFP/1.4.243/WBZ451H
# Cortex-M4F; the hello image keeps to integer code
ARCH         := -mcpu=cortex-m4 -mthumb -mfloat-abi=soft
CMSIS_CORE   := core_cm4.h
VCOM_IRQ     := 13
VCOM_HANDLER := SERCOM1_Handler

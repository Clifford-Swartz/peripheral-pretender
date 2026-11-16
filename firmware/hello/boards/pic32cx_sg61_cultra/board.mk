# PIC32CX SG61 Curiosity Ultra (EV09H35A)
DEVICE       := pic32cx1025sg61128
DFP_DIR      := PIC32CX-SG61_DFP/1.3.171
# Cortex-M4F; the hello image keeps to integer code
ARCH         := -mcpu=cortex-m4 -mthumb -mfloat-abi=soft
CMSIS_CORE   := core_cm4.h
VCOM_IRQ     := 62
VCOM_HANDLER := SERCOM4_0_Handler

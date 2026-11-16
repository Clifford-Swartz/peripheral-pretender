# SAM E54 Curiosity Ultra v2 (EV66Z56A)
DEVICE       := same54p20a
DFP_DIR      := SAME54_DFP/3.12.283
# Cortex-M4F; the hello image keeps to integer code
ARCH         := -mcpu=cortex-m4 -mthumb -mfloat-abi=soft
CMSIS_CORE   := core_cm4.h
VCOM_IRQ     := 50
VCOM_HANDLER := SERCOM1_0_Handler

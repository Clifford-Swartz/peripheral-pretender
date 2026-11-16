# SAM E54 Xplained Pro (ATSAME54-XPRO)
DEVICE       := same54p20a
DFP_DIR      := SAME54_DFP/3.12.283
# Cortex-M4F; the hello image keeps to integer code
ARCH         := -mcpu=cortex-m4 -mthumb -mfloat-abi=soft
CMSIS_CORE   := core_cm4.h
VCOM_IRQ     := 54
VCOM_HANDLER := SERCOM2_0_Handler

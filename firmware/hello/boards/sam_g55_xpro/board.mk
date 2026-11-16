# SAM G55 Xplained Pro (ATSAMG55-XPRO)
DEVICE       := samg55j19
DFP_DIR      := SAMG_DFP/3.10.223/samg55
# Cortex-M4F; the hello image keeps to integer code
ARCH         := -mcpu=cortex-m4 -mthumb -mfloat-abi=soft
CMSIS_CORE   := core_cm4.h
VCOM_IRQ     := 7
VCOM_HANDLER := FLEXCOM7_Handler

# SAM E51 Curiosity Nano (EV76S68A)
DEVICE       := same51j20a
DFP_DIR      := SAME51_DFP/3.9.267
# Cortex-M4F; the hello image keeps to integer code
ARCH         := -mcpu=cortex-m4 -mthumb -mfloat-abi=soft
CMSIS_CORE   := core_cm4.h
# The VCOM's DRE interrupt is SERCOM5 line 0
VCOM_IRQ     := 66
VCOM_HANDLER := SERCOM5_0_Handler

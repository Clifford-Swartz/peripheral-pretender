# SAM L11 Xplained Pro (DM320205)
DEVICE       := saml11e16a
DFP_DIR      := SAML11_DFP/4.6.350
ARCH         := -mcpu=cortex-m23 -mthumb
CMSIS_CORE   := core_cm23.h
VCOM_IRQ     := 22
VCOM_HANDLER := SERCOM0_0_Handler

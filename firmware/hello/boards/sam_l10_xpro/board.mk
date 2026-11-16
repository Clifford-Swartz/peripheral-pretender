# SAM L10 Xplained Pro (DM320204)
DEVICE       := saml10e16a
DFP_DIR      := SAML10_DFP/3.12.277
ARCH         := -mcpu=cortex-m23 -mthumb
CMSIS_CORE   := core_cm23.h
VCOM_IRQ     := 22
VCOM_HANDLER := SERCOM0_0_Handler

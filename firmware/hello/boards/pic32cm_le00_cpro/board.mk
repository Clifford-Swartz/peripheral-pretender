# PIC32CM LE00 Curiosity Pro (EV80P12A)
DEVICE       := pic32cm5164le00100
DFP_DIR      := PIC32CM-LE_DFP/1.4.336
ARCH         := -mcpu=cortex-m23 -mthumb
CMSIS_CORE   := core_cm23.h
VCOM_IRQ     := 43
VCOM_HANDLER := SERCOM3_0_Handler

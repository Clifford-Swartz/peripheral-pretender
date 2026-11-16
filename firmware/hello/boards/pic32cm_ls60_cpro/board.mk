# PIC32CM LS60 Curiosity Pro (EV76R77A)
DEVICE       := pic32cm5164ls60100
DFP_DIR      := PIC32CM-LS_DFP/1.4.351/PIC32CM-LS60
ARCH         := -mcpu=cortex-m23 -mthumb
CMSIS_CORE   := core_cm23.h
VCOM_IRQ     := 43
VCOM_HANDLER := SERCOM3_0_Handler

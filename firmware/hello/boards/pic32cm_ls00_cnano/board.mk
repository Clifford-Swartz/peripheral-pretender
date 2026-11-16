# PIC32CM LS00 Curiosity Nano+ Touch (EV41C56A)
DEVICE       := pic32cm5164ls00048
DFP_DIR      := PIC32CM-LS_DFP/1.4.351/PIC32CM-LS00
ARCH         := -mcpu=cortex-m23 -mthumb
CMSIS_CORE   := core_cm23.h
VCOM_IRQ     := 43
VCOM_HANDLER := SERCOM3_0_Handler

# SAM V71 Xplained Ultra (ATSAMV71-XULT)
DEVICE       := samv71q21b
DFP_DIR      := SAMV71_DFP/4.13.257/samv71b
# Cortex-M7; the hello image keeps to integer code
ARCH         := -mcpu=cortex-m7 -mthumb -mfloat-abi=soft
CMSIS_CORE   := core_cm7.h
# The DFP's script puts RAM at 0, the ITCM: this kit's data goes in
# the SRAM, which needs no GPNVM setting
BOARD_LDFLAGS := -Wl,--defsym=RAM_ORIGIN=0x20400000 -Wl,--defsym=RAM_LENGTH=0x60000
VCOM_IRQ     := 14
VCOM_HANDLER := USART1_Handler

# SAMA7G54 Curiosity Pro (EV53H00A)
DEVICE       := sama7g54
DFP_DIR      := SAMA7G5_DFP/1.16.352
# Cortex-A7 in ARM state, soft float (the image keeps to integer code)
ARCH         := -mcpu=cortex-a7 -marm -mfloat-abi=soft
CMSIS_CORE   :=
# The pack's startup drives an AIC the SAMA7G5 does not have; the SAMA7D65
# board's startup and DDR link (the same 1 GB at 0x60000000) serve both
STARTUP      := boards/sam_a7d65_cpro/startup.S
LDSCRIPT     := boards/sam_a7d65_cpro/ddr.ld
VCOM_IRQ     := 73
VCOM_HANDLER := FLEXCOM3_Handler

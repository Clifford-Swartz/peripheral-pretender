# SAMA7D65 Curiosity Pro (EV75M38A)
DEVICE       := sama7d65
DFP_DIR      := SAMA7D65_DFP/1.13.139
# Cortex-A7 in ARM state, soft float (the image keeps to integer code)
ARCH         := -mcpu=cortex-a7 -marm -mfloat-abi=soft
CMSIS_CORE   :=
# The pack's startup drives an AIC the SAMA7D6 does not have: the board's own
STARTUP      := boards/sam_a7d65_cpro/startup.S
LDSCRIPT     := boards/sam_a7d65_cpro/ddr.ld
VCOM_IRQ     := 72
VCOM_HANDLER := FLEXCOM6_Handler

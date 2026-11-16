# Microprocessors: bare metal now, Linux later

Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).

State on 2026-11-10: the SAM9X75 Curiosity Pro (EV29J11A, SAM9X75D2G, ARM926EJ-S), the SAMA7D65
Curiosity Pro (EV75M38A, Cortex-A7) and the SAMA7G54 Curiosity Pro (EV53H00A, Cortex-A7) run
bare-metal images on `mchp-mpu-kit`
(`hw/arm/mchp_mpu_soc.c`). This note says what is skipped today and what a Linux boot would cost.
Nothing here has been tried; the hours are estimates on the scale of `docs/research/board-targets.md`.

## What the twin skips today

| Stage | On the kit | On the twin |
|---|---|---|
| Boot ROM (RomBOOT) | reads the boot strategy (BSC, fuses), loads AT91Bootstrap from SD, NAND, QSPI or e.MMC into SRAM | not modelled: no ROM image; address 0 is the boot window, SRAM0 after `MATRIX_MRCR` |
| AT91Bootstrap | PMC: main crystal, PLLA, CPU and MCK dividers; DDR controller and PHY training; loads the next stage (U-Boot, or a bare-metal `harmony.bin`) into DDR | not run: the PMC starts in the state the data sheet's final configuration describes (`boot-state`), the DDR is plain RAM, `-kernel` loads the ELF |
| Bare-metal application | Harmony: MMU and caches on, AIC or GIC, peripherals | runs unchanged (an ELF, not the `.bin`) |

## What Linux would need

Linux on these kits boots AT91Bootstrap, then U-Boot, then a kernel with a device tree from
Microchip's `linux4microchip` tree. Two routes:

1. **The real boot chain** (the faithful one): build AT91Bootstrap and U-Boot for the kit and boot
   them from an emulated SD card. Costs:
   - SDMMC (Arasan-based SDHCI, 44002): QEMU has `sdhci`; a Microchip front end and the boot ROM's
     use of it. 8 h.
   - A boot ROM model, or a shortcut that loads AT91Bootstrap into SRAM0 as the ROM would
     (`boot.bin` from the FAT partition) and starts it. 4 h for the shortcut; the real ROM image is
     not public.
   - MPDDRC/UDDRC + PHY: training must succeed. Status bits that read "done" once the sequence is
     written; registers stored. 4-8 h per controller (SAM9X7 MPDDRC, SAMA7 UDDRC+DDR3PHY).
   - PMC PLL decoding (PMC_PLL_CTRL0/1, UPDT, ISR0) so AT91Bootstrap's PLL waits finish and the
     clock tree follows: 6 h.
2. **Direct kernel boot** (what QEMU boards usually do): `-kernel zImage -dtb <kit>.dtb`, skipping
   AT91Bootstrap and U-Boot. Costs:
   - Kernel drivers the device tree enables: `at91-sama5d2_aic` / `at91rm9200_aic` (AIC: done),
     GIC (done), `atmel_pmc`-family clock driver (PLL, MCK, peripheral and generic clocks read back
     sensibly: 8 h), `pinctrl-at91-pio4` (PIO4 front end: done for functions A-D, E-G and drive
     settings to store: 2 h), `atmel_serial` (DBGU and FLEXCOM USART: the UART model; the driver
     uses PDC/XDMAC and timeouts: RTOR/TIMEOUT 3 h, XDMAC on these chips 8 h or disable DMA in the
     DTB), PIT64B or TCB as clocksource (`microchip-pit64b`: 6 h; the SAM9X7's `timer-atmel-pit`:
     done; the A7's generic timer: QEMU's), the system counter's enable (SAMA7: 1 h), RSTC and
     SHDWC for reboot/poweroff (2 h).
   - Storage: an initramfs avoids SDMMC entirely.
   - Total for a console shell on initramfs: about 30-35 h per family, most of it the clock tree and
     the PIT64B.

Route 2 first: it reuses everything here, and the chips' peripheral models are what the kits'
Linux users exercise. Route 1 adds the boot chain once the peripherals hold.

## What the bare-metal models leave open

- The SAM9X7's PMC: PLLs not decoded; the SAMA7's MCKx are fixed at the data sheet's figure.
- No TC, PIT64B, XDMAC, FLEXCOM SPI/TWI, WDT/DWDT, RSTC reset requests on these SoCs yet.
- Cycle timing: Harmony's `PIT_TimerRestart` waits on CPIV and depends on bus cycles the twin does
  not count (see `playbooks/onboard-board.md`, microprocessors).

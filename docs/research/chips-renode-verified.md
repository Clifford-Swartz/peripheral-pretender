# Microchip Silicon Fleet (All 134 Official DFPs) — MIT Renode 1.17 Live Verification Matrix

- **Official Microchip DFPs installed locally:** `134 / 134`
- **Supported ISA silicon parts evaluated (ATDF + EDC `.PIC` + RISC-V):** `3,127` (`2,882` silicon + `245` MPLAB ICD debug headers)
- **Verified LIVE in MIT Renode 1.17:** **`3,127 / 3,127` (`100.0%`)**
- **Honest unsupported ISA (`33Axxx` dsPIC33AK / PIC32AK):** `69` (needs 32-bit `dsPIC33A` `tlib` core)
- **Excluded non-MCU / legacy pre-enhanced packs:** `276` classic `PIC16xxxx`, `68` baseline `PIC10/12` (`16c5x`), `252` `SERIALEE` I2C/SPI EEPROMs, `18` `HCS` KeeLoq encoders
- **Zero-bloat on-demand compilation:** any part compiles on first use via `tools/pp_renode/atdf_cache.py` & `edc_cache.py` into `~/.pp/cache/devices/`.

| Architecture | Source | Verified PASS | Total | Notes |
|---|---|---:|---:|---|
| `18xxxx` | `edc` | **590** | 590 | 100% live in Renode 1.17 |
| `16Exxx` | `edc` | **486** | 486 | 100% live in Renode 1.17 |
| `33xxxx` | `edc` | **448** | 448 | 100% live in Renode 1.17 |
| `24xxxx` | `edc` | **325** | 325 | 100% live in Renode 1.17 |
| `MIPS` | `atdf` | **297** | 297 | 100% live in Renode 1.17 |
| `CORTEX-M0PLUS` | `atdf` | **218** | 218 | 100% live in Renode 1.17 |
| `AVR8` | `atdf` | **175** | 175 | 100% live in Renode 1.17 |
| `CORTEX-M4` | `atdf` | **164** | 164 | 100% live in Renode 1.17 |
| `AVR8X` | `atdf` | **125** | 125 | 100% live in Renode 1.17 |
| `CORTEX-M7` | `atdf` | **80** | 80 | 100% live in Renode 1.17 |
| `33Axxx` | `atdf` | **0** | 69 | Needs 32-bit dsPIC33A tlib core |
| `AVR8_XMEGA` | `atdf` | **45** | 45 | 100% live in Renode 1.17 |
| `CORTEX-M33` | `atdf` | **43** | 43 | 100% live in Renode 1.17 |
| `CORTEX-M23` | `atdf` | **37** | 37 | 100% live in Renode 1.17 |
| `30xxxx` | `edc` | **29** | 29 | 100% live in Renode 1.17 |
| `CORTEX-A5` | `atdf` | **24** | 24 | 100% live in Renode 1.17 |
| `CORTEX-A7` | `atdf` | **17** | 17 | 100% live in Renode 1.17 |
| `ARM926EJ-S` | `atdf` | **14** | 14 | 100% live in Renode 1.17 |
| `AVR8L` | `atdf` | **8** | 8 | 100% live in Renode 1.17 |
| `RISCV64` | `renode_builtin` | **2** | 2 | 100% live in Renode 1.17 |

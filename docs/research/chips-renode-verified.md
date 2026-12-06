# Microchip Silicon Fleet — MIT Renode 1.17 Live Verification Matrix

- **Total unique Microchip parts evaluated (ATDF + EDC `.PIC` + RISC-V):** `1,710`
- **Supported ISA parts:** `1,682`
- **Verified LIVE in MIT Renode 1.17:** **`1,682 / 1,682` (`100.0%`)**
- **Honest unsupported ISA (`33Axxx` dsPIC33AK):** `28` (needs 32-bit `dsPIC33A` `tlib` core)
- **On-demand zero-bloat compilation:** any chip in `~/.mchp_packs/Microchip/` compiles on first use via `tools/pp_renode/atdf_cache.py` & `edc_cache.py` into `~/.pp/cache/devices/` (`0` repo bloat).

| Architecture | Source | Verified PASS | Total | Notes |
|---|---|---:|---:|---|
| `MIPS` | `atdf` | **297** | 297 | 100% live in Renode 1.17 |
| `CORTEX-M0PLUS` | `atdf` | **188** | 188 | 100% live in Renode 1.17 |
| `18xxxx` | `edc` | **186** | 186 | 100% live in Renode 1.17 |
| `16Exxx` | `edc` | **183** | 183 | 100% live in Renode 1.17 |
| `AVR8` | `atdf` | **160** | 160 | 100% live in Renode 1.17 |
| `24xxxx` | `edc` | **144** | 144 | 100% live in Renode 1.17 |
| `AVR8X` | `atdf` | **124** | 124 | 100% live in Renode 1.17 |
| `33xxxx` | `edc` | **118** | 118 | 100% live in Renode 1.17 |
| `CORTEX-M4` | `atdf` | **82** | 82 | 100% live in Renode 1.17 |
| `CORTEX-M7` | `atdf` | **60** | 60 | 100% live in Renode 1.17 |
| `CORTEX-M33` | `atdf` | **43** | 43 | 100% live in Renode 1.17 |
| `CORTEX-M23` | `atdf` | **37** | 37 | 100% live in Renode 1.17 |
| `33Axxx` | `atdf` | **0** | 28 | Needs 32-bit dsPIC33A tlib core |
| `CORTEX-A5` | `atdf` | **19** | 19 | 100% live in Renode 1.17 |
| `CORTEX-A7` | `atdf` | **17** | 17 | 100% live in Renode 1.17 |
| `ARM926EJ-S` | `atdf` | **14** | 14 | 100% live in Renode 1.17 |
| `AVR8L` | `atdf` | **8** | 8 | 100% live in Renode 1.17 |
| `RISCV64` | `renode_builtin` | **2** | 2 | 100% live in Renode 1.17 |

# Renode from the generator's data

Owner decision (2026-11-10): Renode becomes the main engine and new
peripheral work goes there first. One source of truth: every peripheral fact
the generator gives pp-qemu reaches Renode from the same data, never copied
by hand into C#.

pp-qemu gets the generator's facts as C: the per-IP register tables and
constants (`include/hw/mchp/gen/`), the SoC description (`include/hw/<arch>/
<device>_gen.h`) and the device descriptor (`hw/<arch>/<device>_device.h`),
whose types are in `include/hw/mchp/mchp_device.h`. Renode gets them through
`devices/<device>.json` (generator/mchpgen/jsongen.py, the same `DeviceSem`
the headers come from) and `tools/pp_renode/platform.py`, which writes the
platform (`.repl`), one table per instance for `PP_RegBlock` (`regs/*.txt`,
format in `PP_RegBlock.cs`) and the models' constructor parameters.

`tests/generator/test_json_core.py` checks the descriptor against the
generated headers in a pp-qemu tree; `tests/renode/test_renode_gen.py`
checks that the facts reach every Renode platform and behave there.

## The audit

R: reaches Renode through the descriptor and platform.py. H: hand-coded in a
C# model or in platform.py (the same fact, copied). M: missing or wrong on
Renode. "Before" is integrate/wave2 at c37514a; "now" is branch renode/gen.

### Arm: register tables (per IP, ATDF plus overlays)

| Fact (pp-qemu consumer) | Before | Now | Notes |
|---|---|---|---|
| Register map: offset, size, count, stride, reset, impl, wmask, w1c, rdz (`MchpRegInfo`) | R | R | table `reg` |
| Enable-protected bits (overlay `enable_protected`) | R | R | |
| SYNCBUSY bits (overlay `sync`) | R | R | |
| Flags: PAC, alias set/clear/toggle, DYNAMIC, hooks, write-only, read-only | R | R | |
| BUSY_BUSERR (overlay `write_while_syncbusy`, pp-qemu's pedantic mode) | M | M | in the table, not enforced |
| Register aliases (`alias_of`) | R | R | |
| Field masks and value names (`R_*_MASK`, enumerations of the per-IP headers) | H | H | in the tables (`field`, `value`), but 9 models hard-code register offsets (PP_Adc5x, PP_Dmac5x, PP_Evsys5x, PP_Rtc, PP_RtcU2202, PP_SamXdmac, PP_Tc, PP_TcU2212, PP_Usb) and more hard-code field masks and enumerations (EIC SENSE, TC WAVEGEN and EVACT, USB INTFLAG, ...) |
| Modes: selector, views (overlay `modes`, `mode_values`) | R | R | |
| Reset overrides (overlays, profiles) | R | R | |
| Fuse-loaded fields (`MchpFuseReset`, profile `reset_from`) | R | R | |
| Interrupt flag and enable registers of each view (`irq_source`) | R | R | table `irq` |

### Arm: instances (`MchpInstanceInfo`)

| Fact | Before | Now | Notes |
|---|---|---|---|
| base, slot_size, regs_size | R | R | |
| Second view outside the slot (`alias_*`: PORT_IOBUS on 22 parts, the JH01's DIVAS_IOBUS, the L11/LS NVMCTRL_SEC, the PIC32CK EIC_SEC and PORT_SEC) | M | R | was only the PIC32CZ PORT; now a range registration (`alias_registration()`) |
| Second view inside the slot (the L11/LS PAC, EIC, EVSYS, PORT `_SEC`) | M | M | Renode cannot overlap it with the slot's own registration; needs the slot split around it |
| NVIC line (`irq`) | R | R | |
| Shared line, OR gate input (`irq_input`) | R | R | a CombinedInput; inputs in instance order, not `irq_input`'s: an OR, so the same |
| Lines of an instance with several (`nirqs`) | M | R | the BZ and PIC32CZ parts were wired to one line; PIC32CK SERCOM order was recomputed (`tz_wire()`); capped at 16 |
| INTFLAG bits behind each line (`irq_masks`, patches 0116/0119) | M | R | table `lines`; was "bit k on line k" (see the bugs below) |
| `pac_id` | R | R | classic SAM PMC clock ids (sam.py); not used elsewhere by pp-qemu |
| `gclk_core`, `gclk_slow` | R | R | |
| `dmac_rx`, `dmac_tx` | R | R | classic SAM (sam.py) |
| CORE, FUSES, NO_REGS flags | H | H | platform.py's `CORE_IPS` set and NVM-row range, not the instance flags |
| TCC counter_bits, channels, outputs, features | R | R | from the instance's ATDF parameters, as cgen.py |
| Standby: RUNSTDBY/ENABLE offset and masks | R | R | `runstdby()` repeats cgen.py's rule on the same views |
| module, ip_id, ip_version | R | R | |

### Arm: device (`MchpDeviceInfo`)

| Fact | Before | Now | Notes |
|---|---|---|---|
| SCB->CPUID (`cpuid`) | H | R | `core.cpuid`; five constant sets in platform.py went (sam.py still has its own) |
| Interrupt count (`num_irq`) | M | M | Renode's NVIC takes no count: ICTR reports its own |
| NVIC priority bits (`nvic_prio_bits`) | M | R | was only on Armv8-M and classic SAM; Renode's NVIC keeps 8 bits by default |
| Security Extension (`v8m_security`) | R | R | `core.secure` |
| SAU regions (`v8m_sau_regions`) | H | R | `core.sau_regions` (0 everywhere) |
| Cortex-M23 MPU regions (`m23_mpu_ns_regions`, `m23_mpu_s_regions`) | H | R | `core.mpu_ns_regions`, `mpu_s_regions`; was a table by series prefix |
| Memories: flash, data flash, SRAM, segments | R | R | |
| NVM rows: fill, default words, serial number addresses and defaults | R | R | |
| Interrupt lines: names, sources (`irq_lines`) | R | R | `interrupts` |
| GCLK peripheral channels | R | R | |
| Pad signals and PMUX functions | R | R | PP_Port `signals`, ADC/AC pads, EIC inputs |
| EVSYS generators and users | R | R | |
| Silicon revisions (`revisions`) | H | R | `core.revisions`; platform.py read the profile YAML and its `like` chain itself |
| DMAC trigger ids | R | R | |

### Facts both engines hand-code (the generator's next work)

| Fact | Before | Now | Where |
|---|---|---|---|
| DMAC level triggers: INTFLAG address and mask per trigger | H | H | pp-qemu `pic32cm_dmac_triggers()`, platform.py `dmac_level_triggers()`; the tables have the registers and fields by name |
| GCLK GENCTRL.SRC numbering per family | H | H | pp-qemu `mchp_gclk_src_*[]`, platform.py `GCLK_SOURCES`, `TZ_GCLK_SOURCES`; the descriptor has GENCTRL.SRC's values |
| `irq_lines` hooks: ADC U2500, OSCCTRL U2401, RTC, USB, DMAC, SDADC | H | H | pp-qemu's hooks and the C# overrides agree; the generated masks equal the ADC U2500 and OSCCTRL U2401 ones |
| EVSYS CHANNEL.PATH encoding | M | R | pp-qemu hand-codes 03601's (patch 0120); PP_Evsys5x now reads the ATDF's field values |
| PIC32CZ SERCOM, RTC, TCC line outputs (PP_Pic32cSercom, PP_Pic32cRtc, PP_Pic32cTcc) | H | H | their own `Line0..` outputs with the old rule and SERCOM order; the masks are in their tables, unused |
| BZ PPS input and output codes | H | H | pp-qemu `mchp_bz.c` `bz2_pps`..., `PP_Bz.cs` `Bz2`... |
| PIC32CK MPU regions (16; ATDF 8) | H | H | data sheet override in `pic32cm_soc.c` and `V8M_MPU_REGIONS`; belongs in the profile |

### AVR, PIC32 MIPS, PIC16, PIC18, PIC24

| Fact | Before | Now | Notes |
|---|---|---|---|
| AVR signature, memories, register tables, vectors, revisions, data rows | M | M | in the descriptor; platform.py builds no AVR platform (`CPU_TYPES`) |
| AVR routes: WOn, USART TxD, SPI MOSI/SCK, TWI SDA/SCL through PORTMUX (`MchpAvrRoute`) | M | M | now in the descriptor (`routes`) |
| AVR CCP registers (`MchpAvrCcpReg`, profile `ccp`) | M | M | now in the descriptor (`ccp_regs`) |
| PIC32 MIPS interrupt sources, vectors, priority levels, shadow sets | M | M | in the descriptor; platform.py builds no MIPS platform |
| PIC32 MIPS PPS pins and output codes (`MchpMipsPpsPin`, `MchpMipsPpsOut`) | M | M | now in the descriptor (`pps`) |
| PIC16, PIC18, PIC24/dsPIC SFRs, PPS, configuration | M | M | their own descriptors (pic16gen, pic18gen, pic24gen); no Renode platform |

### Counts

| | Reaches | Hand-coded | Missing |
|---|---|---|---|
| Before (c37514a) | 26 | 12 | 14 (8 Arm, 6 on cores with no Renode platform) |
| Now (renode/gen) | 35 | 8 | 9 (3 Arm, 6 on cores with no Renode platform) |

## Bugs this found on Renode

All were fixed on pp-qemu by patches 0116, 0119 and 0120 or never there:

- INTFLAG bits on the wrong NVIC line, by the old rule: SAM D5x/E5x and
  PIC32CX SG TCC (MC0 on TCCn_MC5), DAC (EMPTY0 on DAC_EMPTY_1), NVMCTRL,
  SUPC, PDEC; PIC32CK and PIC32CM SG00/GC00 TCC and OSCCTRL; SG00/GC00 RTC
  and SERCOM (03715_cm); SAM L1x and PIC32CM Lx ADC (RESRDY on ADC_OTHER) and
  DAC. The PIC32CK and SG00/GC00 EIC's 17th line (NSCHK) was not connected.
- EVSYS: channels 4 and up all on line 4 (PIC32CM Lx: EVSYS_0..7; SG00/GC00:
  a line per channel); the WBZ35x/45x and PIC32WM-BZ6 EVSYS had one line
  (EVSYS_0_3 for every channel; EVSYS_4_11 never).
- EVSYS 03601 (PIC32CK; SG00/GC00 once ported): CHANNEL.PATH 0, the
  asynchronous path, ran as the synchronous one.
- The NVIC kept 8 priority bits on every Cortex-M0+, M4 and M7 part (2 or 3
  on silicon): FreeRTOS's port sizes priorities by writing 0xFF and reading
  back.
- PORT_IOBUS (22 Cortex-M0+/M23 parts), the JH01's DIVAS_IOBUS, and the
  L11/LS NVMCTRL_SEC, PIC32CK EIC_SEC and PORT_SEC views were not mapped.

## What is left

- The secure views inside a slot (SAM L11, PIC32CM LS `_SEC`).
- PP_Pic32cSercom, PP_Pic32cRtc, PP_Pic32cTcc onto the `lines` masks (then
  the PIC32CZ wiring is the generic one).
- sam.py: SCB->CPUID from `core.cpuid`.
- Register offsets and field masks in the nine models above: look them up
  by name (`Find`, `Mask`) as the others do.
- Into the generator, for both engines: DMAC level triggers, GCLK source
  numbering, the irq_lines hooks that equal generated masks, BZ PPS codes,
  the PIC32CK's MPU regions (profile).
- `num_irq`: Renode's NVIC would need a parameter.

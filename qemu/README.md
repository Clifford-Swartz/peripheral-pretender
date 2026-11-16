# The pp-qemu fork

The twin's QEMU side lives in a separate checkout, `pp-qemu`, next to this repo: upstream QEMU
**v11.1.2** plus the commits in `patches/`, on branch `pp/main`. This repo carries the fork as
patches rather than a full QEMU history. These patches are AI-assisted and must never be submitted
upstream, because QEMU declines AI-generated contributions (`docs/devel/code-provenance.rst`).

| patch | content |
|---|---|
| 0001 | `scripts/symlink-install-tree.py`: skip symlink failures on Windows (no Developer Mode/admin needed) |
| 0002 | generated per-IP register tables (`include/hw/mchp/`) |
| 0003 | generated device description and NVM-rows image (`include/hw/arm/pic32cm5164jh01100_gen.h`, `hw/arm/pic32cm5164jh01100_nvmrows.h`) |
| 0004 | part A: register-file helper, generic regblock, clock and system models, SoC, `pic32cm-jh01-cpro` board, qtest, board docs |
| 0005 | part B: SERCOM USART and PORT models, LED0 and SW0 on the board, SERCOM and PORT qtests |
| 0006 | review fixes: clock migration, SERCOM loadvm, ICSR.RETTOBASE on ARMv6-M, unimplemented-write log cap, WDT CONFIG/EWCTRL protection |
| 0007 | generic `pic32cm-soc` built from generated device descriptors; PIC32CM1216MC00048 and the `pic32cm-mc00-cpro` board; tables regenerated for both devices (shared constants, per-device tables); MC00 qtest and board docs |
| 0008 | reset values checked against PIC32CM MC00 silicon (golden reset dump): DSU ROM table, MTB IDs, OSC48MRDY flag, PA30 SWCLK, EVSYS, MC00 calibration and bus-matrix values |
| 0009 | EIC model (edges, levels, NMI, clock-dependent synchronization as on silicon); PORT routes pads muxed to function A to the EIC; EIC qtest |
| 0010 | TC model (COUNT8/16/32, commands, one-shot, buffering, pairing), behaviour checked on silicon; regblock gclk_update hook; TC qtest |
| 0011 | RTC model for the MC00 (three modes, PER flags, calendar, alarm); OSC32KCTRL CLK_RTC_OSC output; power-on-only reset for RTC and OSC32KCTRL (as on silicon); RTC qtest |
| 0012 | Per-instance counter width for TCC registers (TCC0/1 24-bit, TCC2 16-bit; ATDF SIZE), matching silicon reset values |
| 0013 | EVSYS model (channels, users, software events, CHSTATUS/OVR/EVD as on silicon); generated event table (MchpDeviceInfo.events) wired by the SoC; event outputs of EIC (levels for level senses), TC and RTC; event inputs of TC (COUNT, RETRIGGER, START) and PORT (OUT/SET/CLR/TGL); EVSYS qtest |
| 0014 | `cortex-m0plus` CPU type (M0+ r0p1 CPUID, 8-region ARMv6-M MPU in the PMSAv7 format, CONTROL.nPRIV); ARMv6-M MPU_RASR/RBAR masks as on silicon; fix for disabled MPU subregions caching a whole TLB page; PIC32CM SoC uses it; board docs brought up to date |
| 0015 | TCC model (single/dual-slope waveform modes, flags, STATUS.CMPx, one-shot, commands, buffers with silicon SYNCBUSY behaviour, CNTSEL, event inputs/outputs), checked against MC00 silicon; TCC qtest; board docs |
| 0016 | Peripheral outputs on pads: PORT `pmux-in`/`pmux-active`/`pad` lines and per-pad duty accounting (`pX-stats`); TCC waveform outputs WO[x] (pin level checked on silicon); SoC wiring from the signal table; LED pull-up on the boards; TC/TCC keep scheduling after a catch-up jump |
| 0017 | SERCOM SPI host and I2C host (on the QEMU SSI and I2C buses), checked against MC00 silicon; EDBG data gateway I2C target (0x28) on the MC00 board; qtests |
| 0018 | Click boards on the MC00 board (`ext1=`/`ext2=` machine options); the Thermo 8 Click (`mchp-mcp9808` I2C temperature sensor with a live `temperature` property and an open-drain ALERT on INT); PORT `pX-levels`; qtests |
| 0019 | Thermo 8 Click: its 4.7 kOhm pull-up (R3) on INT, so an inactive ALERT reads high without the pad's pull-up |
| 0020 | Click table per mikroBUS signal (RST/PWM/INT/CS, I2C or SPI, the Clicks' pull resistors); Button G (`click-button`), 7seg (`74hc595` chain on SPI) and Relay Clicks; qtests |
| 0021 | `target/avr`: `avrxt` CPU type for the AVRxt core (AVR Dx/Ex, tinyAVR 0/1/2, megaAVR 0): I/O from data address 0 with no mapped register file, CPUINT interrupt levels (SREG.I kept on entry, RETI ends a level); loader accepts avr-gcc avrxmega ELFs |
| 0022 | generated AVR64EA48 tables (`include/hw/mchp/gen/avr64ea48/`, `include/hw/avr/avr64ea48_gen.h`, `hw/avr/avr64ea48_device.h`) and the AVR types in `mchp_device.h` |
| 0023 | generic `avr8x-soc` (flash, FLMAP window, SRAM, EEPROM, CCP, regblocks wired by vector); PORT/VPORT, USART, CLKCTRL, CPUINT, NVMCTRL and NVM-byte models; the `avr64ea48-cnano` board (LED0, SW0, VCOM on USART1); qtest |
| 0024 | regenerated AVR64EA48 tables: SPI and TCB overlays, CLKCTRL.MCLKSTATUS read-only by field |
| 0025 | AVR8X SPI host and TCB (periodic interrupt); MAX7219 (8x8 G Click); shared mikroBUS Click catalog `hw/misc/mikrobus.c` (the MC00 board uses it too); `mb1=`..`mb3=` Click slots of a Curiosity Nano Base on `avr64ea48-cnano`; qtests, board docs |
| 0026 | Buzz Click (`click-buzzer`: tone from the PWM pin's edges); each SPI Click gets its socket's CS index (two SPI Clicks on one board failed before); qtests |
| 0027 | SSD1351 OLED driver and the OLED C Click (`oledc`); `pp_panel`, the panel picture (`frame`, `frame-gen`) that headless front ends poll, shared by future display controllers; qtests |
| 0028 | MCP3204 SPI ADC (`mchp-mcp3204`, bit by bit) and the Thumbstick Click (`click-thumbstick`: joystick on CH0/CH1, switch on INT); qtests |
| 0029 | AVR8X TWI host (`avr8x-twi`; regenerated AVR64EA48 TWI tables), I2C on the Nano Base's mikroBUS sockets; ADXL345 and the Accel Click (`accel`); qtests |
| 0030 | MCP79411 RTCC with SRAM/EEPROM (`mchp-mcp79411`, two I2C addresses) and the RTC 6 Click (`rtc6`); qtests |
| 0031 | 8x8 R/Y/B and Button R/Y Clicks (colour variants of 8x8 G and Button G); qtests |
| 0032 | ATSAME51J20A (SAM E51, Cortex-M4F) through the generic SoC: instances with several NVIC lines, SAM D5x OSCCTRL/OSC32KCTRL/MCLK/NVMCTRL/TRNG, QSPI (serial memory mode, memory window), USB device controller with a built-in host (CDC ACM to a chardev), GCLK source numbering per family; SST26VF quad SPI flash; the `curiosity-circuitpython` board (PyKit Explorer); regenerated tables; qtest |
| 0033 | SAM D5x DMAC (descriptors, peripheral-paced triggers, write-back; transfers start at the next status read); ST7789V TFT driver on `pp_panel`; WS2812 chain decoder; the PyKit Ruler on `curiosity-circuitpython` (display, NeoPixels, I2C pull-ups); DMAC triggers in `MchpDeviceInfo`; qtests |
| 0034 | ICM-20948 (with AK09916) and BNO085 (SH-2/SHTP) I2C sensors; RNBD451 BLE module chardev (replies as from the kit); SAM D5x ADC (pins, supplies, temperature sensor); SERCOM I2C host keeps the next byte's SB when firmware clears SB right after a smart-mode read; machine option `bno085=on` |
| 0035 | SAM D5x DAC (START events, the `audio` property: the output as PCM for front ends) and EVSYS U2504 models; DMAC pulsed triggers (TC overflows; served without touching channels firmware has just enabled) and block events; TC serves every overflow while a DMAC channel waits for it; `mchp_event_time_ns()`, the time of a late event being served; the speaker on `curiosity-circuitpython`; regenerated DAC/EVSYS tables; qtest; board doc `docs/system/arm/curiosity-circuitpython.rst` |
| 0036 | PORT bench drive layer for the web view's parts bench: `pX-bench` (`"<mask> <level>"`, over the `port-in` drivers so Clicks and board buttons keep their pads) and `pX-pull` (`"<mask> <up>"`, the pads with a pull resistor on), in both the SAM/PIC32CM (U2210) and AVR8X PORT models |
| 0037 | EDBG data gateway (DGI) on `pic32cm-mc00-cpro`: the DGI host protocol on a chardev (`-M ...,dgi=<chardev>`, the bytes of a debugger's USB DGI endpoints; command layer checked against an nEDBG), I2C target 0x28, SPI target (SERCOM1, SS PA17), GPIO0-3 (PA10/PA11/PA20/PA21) with 2 MHz timestamps; `mchp_port_watch()` pad observers; SERCOM SPI ignores an idle DGI target when reading an open MISO |
| 0038 | PIC32CM JH/MC ADC (U2247): conversions on START and free-running, AIN0-11 from the board (`ain`), INTREF/VDDCORE/VDDANA inputs, the data sheet's references (INTVCC0 = VDDANA/1.48 pending silicon), 16-bit averaging, differential, correction, window monitor; `adc_u2247` overlay and regenerated tables |
| 0039 | U2247 ADC checked on MC00 silicon (`APP=adc`): INTREF is SUPC VREF (1.024 V at reset) and converts only with VREF.VREFOE (else START stays set), INTVCC0 = VDDANA/1.6 (DFP right, data sheet table wrong), REFCTRL enable-protected |
| 0040 | PIC32CM JH/MC DAC (U2214): 10-bit, INTREF/VDDANA/VREFA, VOUT on PA02 (`vout` property for front ends), read back by ADC0 AIN0 and used as the ADC's DAC reference; checked on MC00 silicon (`APP=dac`); `dac_u2214` overlay |
| 0041 | AVR8X 12-bit differential ADC (AVR64EA48): single/8-bit/series/burst with accumulation and scaling, differential, window, three vectors; AIN0-31 (`ain`), VDD/10, temperature sensor via SIGROW calibration; all references; overlay |
| 0042 | AVR8X ADC checked on AVR64EA48 silicon (`APP=adc`): an internal reference above VDD acts as VDD; the desk kit's SIGROW TEMPSENSE0/1 in the device descriptor |
| 0043 | PIC32CM MC00 sigma-delta ADC (SDADC U2260): three differential pairs (`ain`), INTREF/AREFB/DAC/INTVCC, 24-bit result with offset (added), gain and shift correction and saturation, window, free-running; checked on MC00 silicon (`APP=sdadc`); `sdadc_u2260` overlay |
| 0044 | mikroBUS AN (a Click's analog output in mV onto the ADC channels behind the pad; MC00 EXT1/EXT2) and UART (a UART Click is a chardev on the socket's UART, linked as `/machine/<socket>-click`; MC00 SERCOM3, Nano Base sockets 1/3 USART2); POT Click (`click-pot`, MCP1501 2.048 V, buffered onto AN); qtest |
| 0045 | GNSS Click: Quectel L86 (`chardev-quectel-l86`) on the socket's UART, 9600 baud paced; boot lines, NMEA 4.10 sentences in the module's order and talkers with and without a fix, PMTK220/251/314/161/101-104 with ACKs, RESET on RST; position, altitude, satellites as QOM properties |
| 0046 | Rotary G/R/B/Y Click (`click-rotary`: two 74HC595 for the 16-LED ring plus an EC12D encoder, quadrature on PWM and AN, A = B at detents, A leading clockwise, push switch on INT); mikroBUS AN as a digital pin (`an_pin`); four outputs per Click; qtest |
| 0047 | RN4871 Click (`chardev-rn4871`: the RNBD451 model with the RN4871's identity); the shared model follows DS50002466C closer: "$$$" only for close '$' (MikroElektronika's "$", pause, "$$$"), leading '$' dropped, SF/C/K,1/I/B/&/GN, %STREAM_OPEN% only with Transparent UART; MIKROBUS selects RNBD451 |
| 0048 | EEPROM 3 Click: AT24CM02 (`mchp-at24cm02`) at I2C 0x50-0x53 (A17:A16 in the address), 256-byte page writes wrapping in the page, write cycle at STOP without ACK, address counter kept between transfers; `view-at`/`view` for front ends |
| 0049 | OLED W Click: SSD1306 (`ssd1306`) on SPI with D/C# and RES#, three addressing modes, re-map, MUX, COM direction/offset/layout, inverse, charge pump; panel geometry as properties (MI9639BO-W 96x39 defaults); PpPanel `frame` |
| 0050 | OLED B Click: `ssd1306-i2c` (0x3C/0x3D by SA0 on D/C at each START, control bytes, an `ssd1306` on a private SSI bus inside); catalog `props` for device properties (the blue panel) |
| 0051 | Color 2 Click: ISL29125 (`isl29125`) at I2C 0x44, G/R/B conversions in mode order (101 ms at 16 bits, 1/16 at 12), 375/10000 lux range, threshold (with persistence) and conversion-done interrupts on the open-drain INT, cleared by reading STATUS, the 0x46 reset; the light as `red`/`green`/`blue`/`lux`; qtest |
| 0052 | Weather Click: BME280 (`bme280`, I2C) at 0x76, sleep/forced/normal with typical measurement and standby times, oversampling resolution, IIR filter, skipped readings, results held during a burst read, 0xB6 reset; typical calibration, raw readings by bisection over the data sheet's compensation so `temperature`/`pressure`/`humidity` read back exactly; qtest |
| 0053 | Fan Click: EMC2301 (`emc2301`) at 0x2F with a fan on it: Direct Setting and the RPM-based algorithm, spin-up, stall/spin/drive-fail status, power-up watchdog, software lock, TACH Reading by equation 4-2 from the fan's speed (`max-rpm`, `min-duty`, `tau-ms`, `poles`, `blocked`; `rpm`, `duty`); ALERT# on INT; qtest |
| 0054 | LR 2 Click: RN2903 (`chardev-rn2903`) on the UART at 57600: sys/mac/radio commands with their documented errors, OTAA/ABP joins after the join window, uplinks after RX1, radio tx after the LoRa time on air, radio rx with the radio watchdog; the network and the other radio as properties (`join-accept`, `downlink`, `peer-send`, `air`); CTS on INT pulled low |
| 0055 | DC Motor Click (`click-dcmotor`): the 74HC4053 routing and the DRV8833 truth table from PWM (duty timed on the virtual clock), SELECT1 (RST), SELECT2 (CS), nSLEEP (AN as a digital pin), nFAULT on INT (`fault`); a motor with lag (`max-rpm`, `tau-ms`; `rpm`, `drive`, `state`, `angle`); qtest |
| 0056 | Servo Click (`click-servo`): PCA9685 at 0x40 (All Call, sub-addresses, general-call SWRST, auto-increment, RESTART, PRE_SCALE only asleep, full on/off, INVRT, ALL_LED, EXTCLK only from sleep), OE# on CS; minimal LTC2497 at 0x14 reading each servo's shunt; `period-us`, `pulses`, `angles` (servo law `min-us`/`max-us`, MikroElektronika's by default), `load-ma`; qtest |
| 0057 | AVR64EA48 Curiosity Nano on the Nano Base: AN on PD4/PD5/PD7 (ADC0 AIN4/5/7) and socket 2's UART on USART1, shared with the virtual COM port through `chardev-mikrobus-share` (`mikrobus_uart_share()`) |
| 0058 | Regenerated tables: new input hashes after the copyright header rewrite |
| 0059 | PIC32CM JH01/MC00 AC (U2245, `mchp-ac-u2245`), from two silicon probe rounds: AIN pads (`ain`, or VDDANA/GND while the PORT drives the pad), VSCALE, INTREF, the DAC (needs IOEN); COMPCTRL locked by its own ENABLE, start-up and single-shot times, 60 mV hysteresis, INTSEL flags with the first-comparison rule, window pairs, COMP/WIN events, SOC start events, CMP pads. The DAC notifies its listeners; the ADC also reads PORT-driven pads (`ain-pads`, set by the SoC from the device's signals); SoC `vddana` for every analog model and the MC00 board's `vcc` option (VCC_SEL); qtest |
| 0060 | PIC32CM MC00 TSENS (U2261, `mchp-tsens-u2261`), from two silicon probe rounds: conversions of (2 GAIN + 2000) GCLK periods (GAIN 0 = 2^24) giving OFFSET + GAIN * D(T) / f_GCLK with D(T) from the factory calibration, so the `temperature` property reads back in hundredths of a degree; FREERUN, START and the START event (ignored while busy or disabled), the FREERUN restart after a disable, OVERRUN, 24-bit overflow, the signed window monitor and its event, SWRST keeping the calibration; qtest |
| 0061 | FREQM (U2257, `mchp-freqm`, all three ARM parts) from MC00 silicon: REFNUM * f_MSR / f_REF over REFNUM + 2.5 reference periods (REFNUM 0 = 512), the live count, 24-bit wrap with OVF (cleared by disabling), START ignored while busy or disabled, aborts on disable, waits for a missing reference; a second clock input `gclk-ref` wired from GCLK_ID_REF. GCLK generators now divide their source's period (exact for every divider, so 48 MHz / 2^17 is not rounded to 366 Hz); qtest |
| 0062 | PIC32CM MC00 Curiosity Pro: `xosc32k=off` leaves XIN32 without its 32.768 kHz oscillator, as on the desk board (its XOSC32K gives no clock); the board's oscillator clocks are now `xosc-clock` and `xosc32k-clock` |
| 0063 | PIC32CM JH01/MC00 DMAC (U2223, `mchp-dmac-u2223`) from two silicon probe rounds: the CHID window (12-15 alias 8-11), fetch at enable, one pending request per channel, beat-level arbitration by level with static or round-robin priority, write-back BTCNT only on loss of the arbiter, suspend, disable or a bus error, TCMPL always at the end of a transaction, BLOCKACT SUSPEND (also on the last block), RESUME and the skip, invalid descriptors (TERR + SUSP + FERR, channel stays enabled), bus errors, SWTRIG queuing, BTCNT 0 = 65536, CRC-16/CRC-32 in I/O and channel modes with silicon's raw and final checksum forms, events in and out, INTPEND, ACTIVE, the enable protections and SWRST keeping DBGCTRL; `mchp_dmac_set_trigger()` serves both DMAC types; qtest |
| 0064 | WDT (U2251) time-out, window mode and early warning on the 1.024 kHz clock with the MC00's sync delays (CTRLA 3-4 clocks, CLEAR 2-3, by phase), from `wdtprobe` on silicon: the count starts one clock before the enable completes and restarts when a CLEAR completes; a wrong key resets also while disabled; reserved PER/WINDOW/EWOFFSET count as 16384; ALWAYSON survives system resets; resets from a timer; qtest |
| 0065 | NVMCTRL 03929 flash and data flash programming from `nvmctrlprobe`/`nvmctrlprobe2` on silicon: the page buffer through PBLDATA, ER/WP/DFER/DFWP with the MC00's times, MANW = 0, region locks, BOOTPROT, PROGE rules, ADDR relative and 16 bits wide, 16-bit loads and faulting 8-bit loads; EAR/WAP/SSB from the data sheet; flash, data flash and NVM rows as ROM devices; `hw/core/loader.c` writes images into ROMD regions once, so programmed flash survives resets; qtest |
| 0066 | TC (U2249) waveform outputs on the pads (NFRQ, MFRQ, NPWM, MPWM, INVEN; low when stopped, floating when disabled) and capture from the event input (plain, STAMP with MAX at overflows, PPW, PWP, PW waiting for the first active edge) through the two-deep CCx FIFO with ERR; MCx at a start with COUNT = CCx; from `tcprobe2`..`4` on silicon; qtest |
| 0067 | TCC (U2213) waveform extension (OTMX, dead time, SWAP, pattern with PATTBUF, INVEN), DSCRITICAL, RAMP2/2A/2C, dithering, per-instance units, WAVE/PATT writes dropped while synchronizing, outputs at NRVx or released after STOP and one-shot, from `tccprobe2`..`7` on silicon; exact tick instants in the TC and TCC (the base time drifted 1 ns per event); mchp_regfile: no enable-protect report for SWRST; qtest |
| 0068 | TCC (U2213) faults from `tccprobe8`/`9` on silicon: recoverable faults A/B on the MC0/MC1 event inputs (MCEIx needed) with filter, blanking (not the first cycle for START), qualification, keep, restart, hardware and software halt and CAPT capture into a CPTENx channel, the channel clamped ahead of the output matrix; non-recoverable faults (EV0/EV1 FAULT, HALT = NR) holding the counter in the DRVCTRL state until STATUS.FAULTx is cleared; no output glitch on a running retrigger; qtest |
| 0069 | TCC (U2213) capture and circular buffers from `tccprobe10`..`12` on silicon: event capture into CPTENx channels (MCEIx) and PPW/PWP through EV1, through the CCx/CCBUFx FIFO with ERR and a two-cycle refill, the dual-slope capture MSB; circular PER/CC buffers swapping at the update conditions (DSBOTH: CCx at TOP and ZERO, PER at ZERO); no buffer copy at the enable; PER/CCx writes reach their buffers; qtest |
| 0070 | ADC (U2247) in silicon's time from `adcprobe`..`adcprobe5`: N x (sampling + bits) + 1 CLK_ADC after a 36-GCLK start, none within 10 us of the enable, SWTRIG.START until the start; free running and sequences (SEQCTRL, SEQSTATUS) back to back; START and SYNC (flush) events, RESRDY/WINMON event outputs; RESRDY as a DMA level trigger (TRIGSRC 36) with a DMAC kick; ADC1 as ADC0's client (BOTH, INTERLEAVE); event levels kept across SWRST (ADC, TCC); qtest |
| 0071 | The remaining DMA triggers but the DAC's, from `dmaprobe`: TCC OVF at each update and MCx at each compare match or capture (the DMA's CCx read clears MCx), SDADC and TSENS RESRDY as level triggers that kick the DMAC (`mchp_dmac_kick_machine()`); the DMAC serves a level request already set when a channel is enabled at once; qtest |
| 0072 | DAC (U2214) data buffer from `dacprobe`..`dacprobe3`: DATABUF moved by the START event (INVEI), EMPTY at every enable and per START, UNDERRUN, SYNCBUSY.DATA/DATABUF held until a START (writes meanwhile dropped), dithering (EMPTY every 16th START), the EMPTY event and DMA trigger; qtest |
| 0073 | Standby from `sleepprobe`/`sleepprobe2`: a WFI with PM.SLEEPCFG = STANDBY gates every GCLK channel no enabled RUNSTDBY peripheral asks for (sources and generators run on demand) and stops the CPU clock; `ARMCPU.sleep_hook` in target/arm, `MchpInstanceInfo.standby_*` from the ATDF, SysTick holds its count at 0 Hz, TC/TCC resume where their clock stopped; qtest |
| 0074 | PORT "func-in" and `pic32cm_connect_pad_inputs()`: a pad muxed to a function reaches the model input "pad-<group>-in"; CCL (U2225) from `cclprobe`/`cclprobe2`: LUTs on every INSEL source (TC/TCC/AC tapped without pads), SYNCH/FILTER edges, EDGESEL, DFF/JK/LATCH/RS sequencers, OUT pads and LUTOUT events, silicon's LUTCTRL protection; qtest |
| 0075 | PDEC (U2263) from `pdecprobe`/`pdecprobe2`: QDEC X4/X2 on pads or events with silicon's DIR, VLC and QERR rules, angular/revolution counters, MC0/MC1 on arrival, START/STOP/RETRIGGER, COUNTER mode, HALL codes, the CC buffer; the index not modelled; qtest |
| 0076 | The bench: `pp-cosim` (a circuit outside QEMU in lockstep: every pad's electrical state out, wired input pads and ADC inputs in), wired Clicks (`wired=name=click:role.PAD:...`, SPI/I2C reaching every SERCOM that can serve the pads through `pp-bus-tap`), `pp-trace` (pad levels, SERCOM traffic, NVIC pend/entry/return and resets as 16-byte records on the virtual clock; scheduled inputs; real-time pacing of `-icount` runs), injected faults (`pX-short`, `fault-nack`, `fault-miso`, `rx-inject`); qtest |
| 0077 | target/avr: SEI and SREG writes re-check a pending interrupt, taken after the instruction that follows SEI (a replay no longer takes a handler earlier than the recording) |
| 0078 | AVR64EA48 Nano: the event recorder (PORT pads, USART, TWI, SPI, interrupts through `avr_cpu_observe_irqs()`) and the injected faults, as on the PIC32CM boards; qtest |
| 0079 | ADC Click: the MCP3204 with `in0`..`in3` on its terminals, VREF 3.3 V, CS# pull-up R7; qtests on the MC00 and the Nano Base |
| 0080 | LED Ring R Click: four chained 74HC595 (LATCH on CS, MR# on RST), LED1-LED8 in bits 31:24 of `outputs`; qtests |
| 0081 | DAC Click: MCP4921 (`mchp-mcp4921`): 16-bit writes latched on CS# rising, short frames aborted, BUF/GA#/SHDN#, LDAC#, the VDD limit; `vout`, `code`, `readout`; qtests |
| 0082 | Expand 2 Click: the shared MCP23017/MCP23S17 core (both IOCON.BANK layouts, byte/sequential addressing, pull-ups, IPOL, interrupt on change with INTF/INTCAP, MIRROR, ODR, INTPOL, RESET#) and `mchp-mcp23017` on I2C (`levels`, `drive`, `pa0`..`pb7`; IO7 inputs logged as the rev D data sheet forbids them); qtests |
| 0083 | LCD mini Click (`click-lcdmini`): the MCP23S17 on SPI (INTB on INT) driving an ST7066U/HD44780 16x2 LCD in 4-bit mode (instruction set, CGRAM, cursor and blink, shifts), an MCP4161 for the contrast on AN, the backlight on PWM; a PpPanel picture, `text`; qtests |
| 0084 | Ambient 2 Click: OPT3001 (`opt3001`) at 0x44: automatic and manual ranges, 100/800 ms single-shot and continuous conversions, latched and transparent limits with fault counts, end-of-conversion mode, open-drain INT; `lux`; qtests |
| 0085 | Thermo K Click: MCP9600 (`mchp-mcp9600`) at 0x60: TH, TDELTA, TC, the raw ADC at 18-12 bits, normal/shutdown/burst, four alerts (ALERT1 on INT, ALERT2 PWM, ALERT3 RST, ALERT4 AN); `temperature`, `cold`; qtests |
| 0086 | Microchip kits as a table (`hw/arm/mchp_kit.c`): a kit that is a chip, crystals, an LED, a switch and a VCOM is one row of `mchp_kits[]`. PIC32CM JH01 Curiosity Nano+ Touch (`pic32cm-jh01-cnano`), MC00 Curiosity Nano (`pic32cm-mc00-cnano`) and SAM E51 Curiosity Nano (`same51-cnano`); devices PIC32CM5164JH01048 and PIC32CM1216MC00032 |
| 0087 | PIC32CM JH-VL Curiosity Nano+ Touch (`pic32cm-jh-vl-cnano`, EV16B95A; chip PIC32CM6408JH00064, JH00 family): NVMCTRL U2207 runs on the 03929 model (RWWEEER, RWWEEWP are DFER, DFWP); a kit row can have an active-high LED |
| 0088 | SAM C21, C21N and E54 Xplained Pro (`samc21-xpro`, `samc21n-xpro`, `same54-xpro`): rows of the kit table from `playbooks/kits`, a row can name XOSC1 |
| 0089 | SAM E54 Curiosity Ultra v2, PIC32CX SG41 and SG61 Curiosity Ultra (`same54-cultra`, `pic32cx-sg41-cultra`, `pic32cx-sg61-cultra`): rows of the kit table |
| 0090 | SAM E5x: OSCULP32K EN32K and EN1K on at reset (the ATDF says 0), so the RTC runs from ULP1K |
| 0091 | SAM L21, L22, R34 and WLR089 Xplained Pro: the L2x clock system (`hw/misc/mchp_l2x.c`), SUPC, GCLK source tables per family, PM performance levels, LPRAM; SysTick restarts when SYST_RVR is set while enabled at 0; a stopped TRNG keeps a word in DATA |
| 0092 | Twelve AVR kits as rows of `hw/avr/avr8x_kit.c` (ATmega4809, AVR128DA48, AVR128DB48, AVR64DD32, ATtiny1607, 3217, 3227, AVR32SD32, AVR32LA32, ATtiny817): cores avrxt128 and avrxt8k, TCA, RTC, PIT, ADC for I2132 and Dx, WDT, RSTCTRL |
| 0093 | The SAM D2x generation: SYSCTRL U2100, GCLK U2102, PM U2206, PAC U2211, EIC U2217, EVSYS U2208, WDT U2203, AC U2205, ADC U2204, TC U2212, RTC U2202, DAC and SERCOM 1.x; nine kits; DSU CRC32 on every U2209; SCR on ARMv6-M |
| 0094 | Classic SAM: `hw/arm/mchp_sam_soc.c` and `mchp_sam_kit.c`, PMC, PIO, UART, USART, TC, TWIHS, SPI, XDMAC, PDC, FLEXCOM; SAM V71, E70, PIC32CZ CA70, SAM G55 kits |
| 0095 | What the examples found: E5x PM, SUPC, AC, DSU, NVMCTRL programming and SmartEEPROM, ADC, DMAC CRC, sleep modes, RTC tamper, QSPI with its flash; DSU CRC32 on all chips; JH01 RTC; bench jumpers |
| 0096 | PIC32CK SG01, GC01, PIC32CZ CA80, CA90, CA91 Curiosity Ultra (`hw/misc/mchp_pic32c.c`); M33 and M7 through `pic32cm_soc.c`, boot and configuration flash |
| 0097 | WBZ451, WBZ450, WBZ451HPE, WBZ351 Curiosity (`hw/misc/mchp_bz.c`): CFG, CRU, RCON, GPIO, PPS, VCOM routing; the radio is status bits only |
| 0098 | PIC32-BZ6 Curiosity (`pic32-bz6-curiosity`, PIC32WM-BZ6204): port E, PPS tables, 128 MHz clock tree; only analog signals make a pin analog |
| 0099 | Cortex-M23 (`cortex-m23`, `cortex-m23-tz`), `hw/misc/mchp_lx.c`, NVMCTRL U2802; SAM L10, L11, PIC32CM LE00, LS00, LS60 Curiosity Pro and LS00 Curiosity Nano+ Touch; Secure state only |
| 0100 | Kits as data: the tables of `mchp_kit.c`, `mchp_sam_kit.c` and `avr8x_kit.c` become one generic machine each (`mchp-kit`, `mchp-sam-kit`, `avr8x-kit`) whose facts are properties, `chip=help` lists the chips; `tools/pp/kits.py` builds them from `board.json` |
| 0101 | What the fleet and the register sweep found: RSTC lookup after the generation check, DMAC INTPEND.ID and CRCSRC bounds, a WDT period of at least one tick, the PDC's bursts |
| 0102 | PIC32 WDT and DMT on the BZ parts, DSU CRC32 on six more chips, an RTC event years away saturates instead of wrapping |
| 0103 | NVMCTRL U2802: data flash takes the data sheet's erase and write times, READY low meanwhile; 22-bit ADDR |
| 0104 | Bare MCU machines without development-board wiring (`hw/arm/mchp_chip.c`, `hw/avr/avr64ea48_chip.c`, e.g. `avr64ea48-chip`): the existing SoCs with no LEDs, pulls, sockets or debugger; Serial0 a diagnostic transport |
| 0105 | `pp_cosim`: the analog co-simulation handshake names the exact chip, so generic data-driven kits connect their own ADC pins |
| 0106 | PIC32CZ CA91 Curiosity Ultra on the CA80/CA90 board; SQI 04044 (descriptor chains, PIO, XIP); the SST26VF032B(A) in `sst26vf.c` (SQI mode, BPR, configuration register); TRNG 03597 wired |
| 0107 | PIC32CM SG00 and GC00 Curiosity Pro: the PIC32CK's generation on a Cortex-M23 (OSCCTRL 03718, MCLK 04158, PORT 03720), the SG00 Secure at its boot flash |
| 0108 | Microprocessors, bare metal: `mchp-mpu-soc` and the `mchp-mpu-kit` machine; AIC 11051, PMC 44112, PIT, MATRIX remap, a PIO4 front end, FLEXCOM USART; SAM9X75, SAMA7D65, SAMA7G54 Curiosity Pro, started in DDR as the boot chain leaves them |
| 0109 | PIC32 MIPS: an M4K CPU model, working shadow register sets, EIC vectors and EICSS, the microMIPS reset fix; `pic32m-soc` and `pic32m-kit` (interrupt controller, oscillator from DEVCFG, UART, Timer1-5, the BZ GPIO and PPS); PIC32MX470 Curiosity |
| 0110 | `target/pic16` (`qemu-system-pic16`): the enhanced mid-range PIC16 CPU; `pic16-kit` with port and IOC, clock, NVMREG, EUSART, Timer0; five PIC16F1 Curiosity Nanos |
| 0111 | `target/pic18` (`qemu-system-pic18`): PIC18 cores `pic18v6` (Q and K42: vectored interrupts) and `pic18` (K40/Q10); `pic18-kit` with ports, PPS, UART and EUSART, Timer0; five PIC18 kits |
| 0112 | `target/pic24` (`qemu-system-pic24`): PIC24 and dsPIC33C, the DSP engine and DO loops; `pic24-kit` with UART, ports, the high-speed PLL; five PIC24 and dsPIC33CK kits |
| 0113 | GCLK on the SAM L1x and PIC32CM Lx: generator 0 resets onto OSC16M (SRC 5), SRC 4 is XOSC32K |
| 0114 | Armv8-M kits take the chip's SAU (none on any kit: the PIC32CK SG01/GC01 had QEMU's 8) and Security Extension: a `cortex-m33-notz` CPU for the PIC32CK GC01 (DS60001795H: GC without TrustZone); the generator emits `v8m_sau_regions` and `v8m_security` |
| 0115 | A read of RSWRST after SWRST resets a PIC32 BZ or PIC32MX (FRM DS60001118J register 7-2): `MCHP_F_READ_ACTION` lets that write-only register's read reach the model; the PIC32MX gets the BZ RCON model |
| 0116 | NVIC lines by the data sheet's interrupt line mapping: a peripheral with several lines drives each from the INTFLAG bits the generator assigns by line name and overlay `irq_lines` (`MchpInstanceInfo.irq_masks`); ADC, TCC, PDEC, DAC, SUPC, NVMCTRL, OSCCTRL/OSC32KCTRL and the PIC32C EIC were on the wrong lines |
| 0117 | PIC16 bits that read as 1 and SFRs that share an address: a register with a read hook returns its unimplemented bits from POR (PIC16F15376 TRISE<3>, DS40001866B), and the first SFR at a shared address owns it (PIC16F17146 CRCOUT/CRCSHFT/CRCXOR, DS40002343 19.6.1) |
| 0118 | Regenerated PORT tables: a one-bank PORT (ATSAMD11D14AM, ATSAML10E16A, ATSAML11E16A, PIC32CM1216MC00032) is named `GROUP[0]`, as the packs' `component/port.h` declares it; names only |
| 0119-0120 | EVSYS by the data sheets: a pending channel (INTSTATUS) raises the NVIC lines whose generated `irq_masks` hold it (overlay `irq_flags: INTSTATUS`), so the PIC32CM SG00/GC00 and PIC32CZ get a line per channel 0-11 and the WBZ EVSYS_0_3/EVSYS_4_11, where channels 4 and up had gone to line 4; and EVSYS 03601 (PIC32CZ, PIC32CK, PIC32CM SG00/GC00) reads CHANNEL.PATH 0 as asynchronous and 1 as resynchronized, where it ran 0 as synchronous and set EVD |
| 0121 | AVR8X Configuration Change Protection: CPU.CCP 0xD8 (IOREG) or 0x9D (SPM) opens a 4-instruction window, counted in executed instructions; outside it a CPU write to a protected register or field is dropped with LOG_GUEST_ERROR. The protected list comes from each data sheet's CCP table through the device profile (`ccp_regs`); silicon: AVR64EA48 Curiosity Nano ignores an unprotected CLKCTRL.MCLKCTRLB write |
| 0122 | Probed pads (`pp-trace.probe`): a model that reaches a probed pad draws each frame bit by bit in virtual time (`hw/misc/pp_wire.c`), and the recorder sends every edge of a probed pad, no PAD_BUSY; AVR8X USART and SERCOM USART first |
| 0123 | Probed pads: back-to-back frames start from the previous frame's nominal end, so `-icount` lateness never adds up |
| 0124 | Probed pads: classic SAM UART and USART frames, timed from BRGR (DS60001527J) |
| 0125 | Probed pads: SERCOM SPI host SCK and DO, pads from DOPO, with CPOL, CPHA and DORD |
| 0126 | Probed pads on the PIC18: `pic18-kit` takes `trace=` (pad levels, UART/EUSART bytes), and frames are drawn on RxyPPS-routed pads at Fosc/(div·(BRG+1)) (DS40002147H ch. 34, DS40002043F ch. 29), inverted by TXPOL/SCKP |
| 0127 | AVR LA USART frame timing: BAUD, CTRLC.SAMPR and CTRLD frame format, 64·f_per/(S·BAUD) (DS40002684 25.3.2.2.1) |
| 0128 | AVR SPI0 host frames on probed pads: MODE, DORD, PRESC/CLK2X (DS40002324); IF at the end of the byte, WRCOL on a write meanwhile |
| 0129 | SAM9X75 DBGU and FLEXCOM USART TXD on probed pads, routed through PIO functions A-D |
| 0130 | pp_wire: segments of any length; frames queue behind frames |
| 0131 | SERCOM I2C host transfers on probed pads: open-drain SDA/SCL with START, repeated START, STOP, ACK/NACK as answered; SCL low BAUDLOW+5, high BAUD+5 GCLK cycles |
| 0132 | pp_wire: the I2C drawing shared as `pp_i2c_*`, no change in output |
| 0133 | AVR TWI0 host transfers on probed pads, SCL low and high MBAUD+5 cycles (DS40002324); avr8x-port input `periph-drive` lets a peripheral own a pin's direction |
| 0134 | PIC16 probed pads: `pic16-kit` takes `trace=`; EUSART transmit timing (TXREG ahead of the shift register, Fosc/(64, 16 or 4·(SPBRG+1)) by BRGH/BRG16, DS40001985B ch. 35); TX through RxyPPS (generated `ppsval` codes) replaces LATx on the pad, SCKP inverts |
| 0135 | PIC24/dsPIC33C UART transmit timing: 4-deep FIFO, UTXBF/UTXBE/TRMT, Fcy/(16 or 4·(BRG+1)), PDSEL, STSEL, UTXINV, UTXISEL (DS30010118E ch. 19, DS70000582E); TX through the generated RPnR codes |
| 0136 | PIO 11004 functions E..H (`MCHP_PIO_FUNCS` 8, `mchp_pio_set_ext`), so the SAMA7's PIO 11264 front end routes E..G: the SAMA7G54 and SAMA7D65 consoles on probed pads |
| 0137 | PIC24FJ128GA204 RB5 and RB6 are RP5 and RP6 (regenerated; profile `pin_rp`, Microchip PIM DS50002244B Table 1; the EDC's pin list omits them) |
| 0138 | The event recorder on the PIC32 MIPS kits (`trace=`); PP_TRACE_PADS 128 to 256 (PIC32MX PF00 is pad 160) |
| 0139 | PIC32MX PPSOUT: the RPnR registers with the EDC's grouped output codes (MchpMipsPpsPin/MchpMipsPpsOut) |
| 0140 | PIC32 MIPS PPS hands U{n}TX pins over from the GPIO blocks (`mchp_bz_gpio_set_pps`) |
| 0141 | PIC32MX UART transmit timing: 8-level FIFO, UTXBF/TRMT, UTXISEL, PBCLK/(16 or 4·(UxBRG+1)) (FRM DS60001107H Eq. 21-1/21-2), PDSEL, STSEL, UTXINV; frames on probed pads |
| 0142 | Generated tables carry their device pack's notice (copyright and licence of the DFP each table derives from); comments only, no behaviour change |
| 0143 | PIC32CM bench: two Click models wired to one SERCOM get their own chip-select index (both took index 0), and wired Clicks are reset with the machine (the first encoder edge was lost) |

## Setting it up

The QEMU path must not contain spaces (QEMU's configure rejects them). Clone this repo somewhere
like `~/src/peripheral-pretender`, so the fork lands at `~/src/pp-qemu`.

```
qemu/setup.sh            # clone v11.1.2 to ../pp-qemu, apply patches, configure, build
qemu/setup.sh /path/qemu # or choose the location
```

Build dependencies:

- **Ubuntu/Debian:** `sudo apt install git build-essential ninja-build python3 python3-venv
  pkg-config libglib2.0-dev libpixman-1-dev libfdt-dev flex bison gcc-arm-none-eabi
  libnewlib-arm-none-eabi gdb-multiarch`
- **Windows (MSYS2, UCRT64 shell):** `pacman -S --needed base-devel git mingw-w64-ucrt-x86_64-toolchain
  mingw-w64-ucrt-x86_64-glib2 mingw-w64-ucrt-x86_64-ninja mingw-w64-ucrt-x86_64-pixman
  mingw-w64-ucrt-x86_64-python mingw-w64-ucrt-x86_64-dtc mingw-w64-ucrt-x86_64-arm-none-eabi-toolchain`.
  MSYS2 deprecated the MINGW64 environment in March 2026; QEMU's docs still mention it, but use UCRT64.
- **macOS:** `brew install ninja pkg-config glib pixman dtc` plus an Arm GNU toolchain.

Configure options used everywhere: `--target-list=arm-softmmu --without-default-features
--enable-fdt=system --disable-docs --disable-werror` in `build/`, and for the 8-bit AVR boards
`--target-list=avr-softmmu --without-default-features --disable-docs --disable-werror` in
`build-avr/`, and for the PIC18 boards `--target-list=pic18-softmmu --without-default-features
--disable-docs --disable-werror` in `build-pic18/` (one QEMU binary per CPU family; `tools.pp`
picks it from the ELF). `-Werror` is off because GCC 16 is newer than
anything QEMU 11.1 was tested with.

The workspace integration adds patch 0104 (bare MCU machines) and 0105 (exact
chip identity in the analog co-simulation handshake). The latter lets generic
data-driven kits connect their own ADC pins instead of relying on board names.

## Working on the fork

Edit and commit in `pp-qemu` on `pp/main`, then refresh the patches here:

```
rm qemu/patches/*.patch
git -C ../pp-qemu format-patch v11.1.2..pp/main -o "$PWD/qemu/patches"
```

Then check that the series replays to the same tree, as a new user gets it:

```
py scripts/check_qemu_replay.py --qemu-src ../pp-qemu
```

It runs `setup.sh --no-build` into a temporary folder and compares the tree after each patch
with the commit it was exported from (the `From <sha>` line). A few fork files have CRLF line
endings (`hw/arm/mchp_kit.c`, `hw/arm/meson.build`, `include/hw/arm/pic32cm_soc.h` and the two
PIC32CM Nano descriptors), so 22 patches carry CRs: `setup.sh` applies them with `git am
--keep-cr`, and `.gitattributes` keeps the patch files byte for byte (`-text`). Without
`--keep-cr` every patch applies but those files come out LF (patch 0086 was the first to differ).
`tests/test_qemu_replay.py` checks both rules on every run, and the full replay with
`PP_QEMU_REPLAY=1`.

Once the fork grows, it may be easier to keep it as its own private GitHub repo (a fork of
`qemu/qemu` with a `pp/main` branch) and drop the patch files.

## Running

```
../pp-qemu/build/qemu-system-arm -M pic32cm-jh01-cpro -kernel firmware/hello/build/pic32cm_jh01_cpro/hello.elf \
    -display none -serial stdio -d unimp,guest_errors
python -m tools.pp run firmware/hello/build/pic32cm_jh01_cpro/hello.elf     # runner: UART transcript + exit code
```

For a debugger, use `-gdb tcp:127.0.0.1:1234 -S`, not `-s`. On Windows, `-s` listens on every
interface and triggers a Windows Firewall prompt (an admin dialog) for each QEMU binary location.

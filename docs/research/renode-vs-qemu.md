# Renode and QEMU side by side

What the two engines do today with the same boards and images, what we would ship from Renode
and under which licences, and what AVR on Renode would take. Facts only, each with where it
came from; measurements say how they were taken. Measured on 2026-11-10 at commit 847434e plus
the `renode/tools` branch, Renode 1.17.0 portable for Windows (`C:/pp/renode/renode_1.17.0-portable`),
pp-qemu `E:/pp-qemu/build` (v11.1.2 plus the project's patches), on the shared development PC
(fourteen agents at work: timings are what a busy host gives, not a quiet one).

## 1. Speed

The same ELF files on the PIC32CM MC00 Curiosity Pro (EV15N46A), each engine as fast as it
goes with comparable virtual time: QEMU with `-icount shift=5,sleep=off` (32 ns an instruction,
31.25 MIPS; `py -m tools.pp run <elf> --machine pic32cm-mc00-cpro --icount 5`), Renode with the
CPU at 32 MIPS and idle time skipped (`SetGlobalAdvanceImmediately`; `py -m tools.pp_renode.speed
<elf>`). Images: `firmware/hello` built for `pic32cm_mc00_cpro`: `hello` (the board check, many
peripherals, 680 characters out), `spin` (2^24 rounds of a 32-bit LCG, no peripheral access) and
`chatter` (2000 lines, 130 kB, through the console SERCOM, polled). Wall seconds, three QEMU runs
and two Renode runs each.

| Image | QEMU: launch to PP:EXIT | Renode: launch to CPU start | Renode: CPU start to PP:EXIT |
|---|---|---|---|
| hello | 1.48 (runner's "after"; 1.70-1.86 with Python's start) | 12.2-12.6 | 4.2-5.7 |
| spin | 0.23 (0.58-0.62) | 12.6-12.9 | 0.31-0.34 |
| chatter | 1.72 (2.09-2.19) | 12.6-13.6 | 1.05-1.45 |

- **CPU alone is a match.** `spin` takes about a third of a second on both: Renode's tlib and
  QEMU's TCG both translate the loop once and run it.
- **Peripheral-heavy code is slower on Renode:** `hello`, which reads and writes registers of
  most peripherals, took 3-4 times QEMU's time. Not profiled; candidates are the call into a C#
  model at each access and `PP_RegBlock.NowNs()`, which brings time up to date at each access of
  a model with timers.
- **Console output is no slower.** `chatter`'s 130 kB came out as fast as QEMU's or faster;
  neither engine paces the UART at its baud rate here (QEMU only with `mchp-sercom.pace-tx=on`).
- **Start-up is Renode's main cost:** 12-14 s to compile the board's C# models and load
  the platform, every launch, against well under a quarter of a second for QEMU (the `spin` total
  bounds it).
- **Under the acceptance scenarios** (section 2's MC00 suite, the CPU at the chip's 48 MIPS,
  virtual-time waits, every access to a plain register file logged for the backlog): a firmware
  polling a PORT register in a tight loop (`port_led_on_off_polling`) ran its 2 virtual seconds
  in about 80 wall seconds; `usart_echo_interrupt`, which sleeps between interrupts, its 2.2 in
  about 6. QEMU, paced to real time, plays each row in 2-4 s. Times from the `seconds` and
  `virtual_s` fields of the fleet rows, less the 12.5 s a Renode launch takes (the skipped row).
- **CircuitPython** was not run on Renode: the SAM E51 platforms do not load at 847434e (two
  SRAM regions at 0x20000000, `acceptance/known/renode.yaml`).

## 2. What each engine models today

| | QEMU (pp-qemu) | Renode |
|---|---|---|
| Boards | 60 (`store.boards()`), every one with a machine | Generated from the same `board.json` and `devices/<chip>.json` by `tools/pp_renode/platform.py` when the core is in `CPU_TYPES`: Cortex-M0+ and Cortex-M4, 33 boards. Of the 32 with a hello image, 13 survive the tiny sleep image; the other 19 do not load or do not generate (`acceptance/known/renode.yaml` says why, board by board) |
| CPUs | Cortex-M0+, M4, M7, M23, M33 (QEMU's), AVR (QEMU's `target/avr`) | Renode's Cortex-M (tlib `translate-arm-m-le.so`), `cortex-m0+` and `cortex-m4f` used so far |
| Peripheral behaviour | 101 C files of this project's models in `hw/` (`mchp_*`, `avr8x_*`, `pic32*`); the rest of each chip a generated register file (`mchp_regblock.c`) | 23 IP versions with a C# model of behaviour (`platform.BEHAVIOUR`: AC, ADC, CCL, DAC, DIVAS, DMAC, EIC, EVSYS, FREQM, GCLK, NVMCTRL, PAC, PDEC, PM, RSTC, RTC, SDADC, SERCOM, SUPC, TC, TCC, TSENS, WDT of the PIC32CM MC00 class), the PORT, and the rest as `PP_RegBlock`, the C# port of the register file, driven by the same tables |
| Clicks | 38 in the catalog (`tools/pp_web/clicks.json`), modelled in QEMU | 1, the Thermo 8 (`platform.CLICK_MODELS`) |
| Checked against silicon | MC00, JH01, AVR64EA48, SAM E51 (CircuitPython) kits (`CLAUDE.md`) | MC00: 26 of 27 silicon-captured applications (`docs/design/packs.md` section 5, `py -m tools.pp_renode check`; the one left, `mpu`, differs in Renode's own core) |
| Bench | console, pads, buttons, Clicks, the event recorder (timeline), faults, exact replay, DGI, analog co-simulation | console both ways, pads (LEDs, levels), buttons, reset, Click properties (`tools/pp_renode/session.py`); no event recorder, faults, replay or DGI |
| Acceptance (MC00 Curiosity Pro, `acceptance/pic32cm_mc00_curiosity_pro.yaml`) | 4 pass, 1 nt | 1 pass (port_led_on_off), 1 nt (spi_eeprom, as QEMU), 2 FAIL on the backlog alone (sdadc_sample, usart_echo: their UART and LED expectations hold; MCLK is a plain register file on Renode, a model on QEMU, `hw/misc/mchp_clock.c`), 1 skip (spi_self_loopback needs `mchp-sercom.spi-loopback`; PP_Sercom has no `SpiLoopback`). `py -m tools.pp_accept fleet --engine renode --suites pic32cm_mc00_curiosity_pro --versus build/fleet/fleet.json` |
| Registers at reset (13 boards both load) | 47 findings against the tables, all in `acceptance/known/sweep.yaml` | 109; 38 the same as QEMU's, 71 Renode's alone: ready bits PP_RegBlock reads as 1 where pp-qemu reads 0 (OSCCTRL.STATUS XOSCRDY, OSCCTRL.DPLLSTATUS, OSC32KCTRL.STATUS, SUPC.STATUS on L2x, SYSCTRL.PCLKSR on D20/GV, USB EPSTATUS) and 9 of QEMU's not on Renode (SUPC.INTFLAG on L2x, GCLK.GENCTRL on D20/GV, EVSYS.CHSTATUS on D20). No write-mask findings on either. `py -m tools.pp_accept sweep --engine renode --kinds reset,mask --versus` |
| Random register writes (fuzz, seed 1) | the gate's 4000 writes a board (`tests/accept/test_every_kit.py`) | 2000 writes: the WLR089 Xplained Pro came through (16 s); on the MC00 Curiosity Pro writes to the MPU end Renode ("CpuAbortException: MPU: Trying to use non-existent MPU region", Renode's own core). `py -m tools.pp_accept sweep --engine renode --kinds fuzz` |

## 3. Licences of what we would ship from Renode

The `renode` engine pack is the portable folder (298 MiB on disk; 102 MiB zipped,
`docs/design/packs.md` section 1) plus our C# models (`tools/pp_renode/models/*.cs`) and the
platforms `tools/pp_renode/platform.py` generates. Read from the files in the folder:

| What | Licence | Source |
|---|---|---|
| Renode itself (`Renode.dll`, `Infrastructure.dll`, the monitor, the C# peripheral and CPU classes, `renode.exe`) | MIT, Antmicro | `licenses/renode-license`: "This software is distributed under the terms of the MIT license ... The libraries used by Renode are distributed under their own licenses" |
| tlib, the CPU emulation library: `platform-lib/win-x64/translate-*.so` (one per architecture and endianness: arm, arm-m, arm64, i386, ppc, ppc64, riscv, riscv64, sparc, x86_64, xtensa) | LGPL-2.1, "unless stated otherwise" | `licenses/tlib-license`: "This code is based on libqemu code and is LGPL licensed unless stated otherwise. The original author of libqemu is Fabrice Bellard." followed by the LGPL 2.1 text |
| tlib's TCG directory (the code generator inside those libraries) | "BSD like", per file | `licenses/tcg-license`: "All the files in this directory and subdirectories are released under a BSD like license (see header in each file)" |
| The web/control API client (`renode-ws-api`) | Apache-2.0 | `licenses/renode-ws-api-license` |
| GTK# bindings (`AtkSharp`, `CairoSharp`, `GdkSharp`, `GioSharp`, `GLibSharp`, `GtkSharp`, `PangoSharp` .dll): the GUI | LGPL-2.0 ("GNU Library General Public License, Version 2") | `licenses/GtkSharp-license` and siblings |
| `NetMQ.dll`, `PacketDotNet.dll` | LGPL-3.0 | `licenses/NetMQ-license`, `licenses/Packet.Net-license` |
| `AsyncIO.dll`; `lightningcss` (a web UI dependency) | MPL-2.0 | `licenses/AsyncIO-license`, `licenses/lightningcss-license` |
| The MinGW-w64 runtime linked into the native parts | mostly BSD-style notices; some parts LGPL | `licenses/mingw-license` ("Some parts of the runtime are under licenses which require that the copyright and license notices are included") |
| openlibm | MIT/BSD/public domain; its test files LGPL | `licenses/libopenlibm-license` |
| LLVM disassembler (`libllvm-disas`) | Apache-2.0 with LLVM exceptions | `licenses/llvm-license`, `licenses/libllvm-disas-license` |
| IronPython (the monitor's Python, our NVM-row peripheral runs in it) | Apache-2.0 | `licenses/IronPython-license` |
| Mono's C# compiler parts (`mcs`), used to compile our `.cs` models at run time | MIT, with named GPL build-time files | `licenses/mcs-license` |
| The rest (345 licence files in all) | by a keyword count of `licenses/`: 258 MIT, 34 Apache-2.0, 24 ISC, 7 BSD-3-Clause, 6 BSD-2-Clause, 1 0BSD-like | a count by the first licence phrase found in each file of `licenses/` (a heuristic: a file under several licences counts once) |

What is ours in the pack: the C# models, the generated `.repl`, register tables and the NVM-row
Python peripheral. Each `.cs` says "MIT License" in its header; they are compiled by Renode at
load (`include @...`), against Renode's MIT assemblies (`Infrastructure.dll`: `TranslationCPU`,
`NVIC`, the bus), and reach tlib only through those classes. No pp-qemu (GPL) code is linked
into Renode: the C# models are ports, written by this project, of this project's own pp-qemu
models (`tools/pp_renode/models/*.cs` headers name the C file each one ports).

So a Renode pack carries, besides MIT and permissive notices: LGPL-2.1 for the tlib libraries,
LGPL-2.0 for GTK#, LGPL-3.0 for NetMQ and Packet.Net, MPL-2.0 for AsyncIO and lightningcss.
Each LGPL and MPL part is its own file: the `.so` and `.dll` files named above, and lightningcss
inside the web UI (`platform-lib/win-x64/renode-ui.exe` contains the string). The LGPL texts
in the folder ask, for a binary distribution, that the library's source be available or
offered and that a user can use a modified version of the library (LGPL-2.1 section 6, LGPL-3.0
section 4); MPL-2.0 asks for the source of the MPL-covered files (section 3.2). The folder does
not say which source commits built 1.17.0 or where they are; Antmicro publishes Renode and tlib
on GitHub (not checked from this machine).

Against QEMU: pp-qemu is GPL-2.0-or-later as a whole (`qemu/` patches, `CLAUDE.md`); QEMU's
AVR CPU (`target/avr/*.c`) is LGPL-2.1-or-later by its file headers (`E:/pp-qemu/target/avr/translate.c`
lines 1-20), inside a GPL-2.0 program.

## 4. AVR on Renode

**Renode 1.17.0 has no AVR CPU.** Checked three ways in the install:

- Its CPU emulation libraries are `platform-lib/win-x64/translate-<arch>-<endian>.so`, 17 of
  them, for arm, arm-m, arm64, i386, ppc, ppc64, riscv, riscv64, sparc, x86_64 and xtensa. None
  for AVR (nor for MIPS, which the PIC32MX/MZ boards would need).
- The CPU types its own platform files use (`platforms/cpus/*.repl`, `platforms/boards/*.repl`):
  CortexM, ARMv7A/v7R/v8A/v8R, CortexA7, RiscV32/64 and its variants, X86/X86_64 (and KVM),
  Sparc, PowerPc/PowerPc64, Xtensa, MSP430X. No AVR, and no `.repl` mentions one (`grep -ril avr`
  finds only the ATSAMD21/SAMD51/SAM4S/SAM E70 Arm parts and an Xtensa sample).
- The class names in `Infrastructure.dll` include `BaseCPU`, `TranslationCPU`, `ExternalCPU`,
  `MSP430X` and no AVR.

Two facts from the install that bear on the options: Renode runs a CPU with no tlib library,
`MSP430X` (`platforms/cpus/msp430f2619.repl` uses `CPU.MSP430X`; there is no
`translate-msp430*.so`), so a CPU can be a C# class; and it has two ways to put an outside
process in its time: the co-simulation plugin (`CoSimulationPlugin.dll`: `CoSimulatedCPU`,
`CoSimulatedPeripheral`, socket and library connections; made for Verilated RTL,
github.com/antmicro/renode-verilator-integration per the install's scripts) and the external
control API (`tools/external_control_client`, MIT, Antmicro: `renode_run_for`,
`renode_get_current_time`, GPIO get/set and change callbacks, sysbus read/write, ADC, SPI and
CAN callbacks; started from the monitor with `emulation CreateExternalControlServer`).

The 13 AVR kits (`AVR8X` boards in `tools/pp_web/boards`) run on `qemu-system-avr`: QEMU's AVR
CPU (`target/avr`, 4 465 lines with its decoder, LGPL-2.1-or-later by its headers) and this
project's AVR peripherals (`hw/avr/*.c`, 2 763 lines, plus `avr8x_usart`, `avr8x_adc`,
`avr8x_port`, `avr8x_twi`, `avr8x_spi`, `avr8x_tca`, `avr8x_tcb`, `avr8x_rtc` elsewhere in `hw/`),
GPL-2.0-or-later. pp-qemu's `pp-cosim` port is wired on the Arm kits only (`hw/arm/mchp_kit.c`,
`pic32cm_mc00_cpro.c`, `pic32cm_jh01_cpro.c`), not on the AVR machines.

The options, with what each costs. Costs are estimates, from the sizes above and from what
the Arm port has cost so far (27 C# files in `tools/pp_renode/models`, for the PIC32CM MC00 class of chips); they are not
measurements.

| | A. An AVR core in tlib | B. A C# AVR core | C. QEMU-AVR beside Renode | D. AVR stays on QEMU |
|---|---|---|---|---|
| What | A new tlib target (`translate-avr-le.so`) written from Microchip's *AVR Instruction Set Manual* (DS40002198), with a `TranslationCPU` class for it | A `BaseCPU` subclass interpreting the instruction set, as `MSP430X` is | qemu-system-avr runs the whole chip (CPU and peripherals); Renode keeps the board; a broker steps both in lockstep and carries pads and the UART across | `runs_on: {qemu-avr: ...}` for the AVR boards, as today |
| Work | The instruction set as the manual gives it for AVRxt, flags, the 16-bit data and 22-bit program spaces in tlib's 32-bit-address model, interrupts, sleep, cycle counts; a Renode build from source to add the library (the portable release ships prebuilt `translate-*.so` only); then every AVR peripheral as C# (pp-qemu's AVR peripherals are this project's own code, so they port as the Arm ones did) | The same instruction set and peripheral work, no tlib, no Renode build: the core is one more `.cs` included at load. Speed is the open question: an interpreter in .NET for a 20-24 MHz part, to be measured before committing | A pp-cosim-style port on the AVR machines (GPL, in pp-qemu); a broker using Renode's external control API for time and GPIO; pad and UART mapping. No new CPU or peripheral code | None |
| Estimate | Largest: weeks for the core and its build, then the peripherals | Weeks for the core, then the peripherals; no build work | Days to a couple of weeks; AVR fidelity stays QEMU's | Zero |
| Licence of what we ship | The new target is linked into tlib, so the library is distributed under LGPL-2.1 (`licenses/tlib-license`); our own new files may carry an LGPL-compatible licence, the combined `.so` goes out under LGPL-2.1 with its source. The C# class and peripherals: ours (MIT) | All ours (MIT); nothing new from tlib | Unchanged: qemu-system-avr GPL-2.0-or-later as now (the `qemu-avr` pack, source offered), Renode MIT plus section 3; they talk over a socket as separate programs, as pp-qemu and ngspice do (`docs/design/analog.md`) | Unchanged: the `qemu-avr` pack, GPL-2.0-or-later |
| What it gets | AVR boards in Renode's world (Robot tests, Renode's tooling), at JIT speed | The same, at interpreter speed, all MIT | A Renode user can wire an AVR board into a Renode setup; nothing about the AVR changes | Nothing new; nothing lost |

Not an option: porting QEMU's `target/avr` into tlib or C#. Not done, not designed here.

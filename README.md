<div align="center">

# Peripheral Pretender

**Open-source Microchip MCU simulator, emulator, and board-level digital twin — run unmodified MPLAB, XC8/XC16/XC32, GCC, and CircuitPython firmware without the board.**

The electronics workspace has linked **Circuit**, **PCB**, and **Simulation**
views. Circuit draws schematic symbols and edits the bench's real connections;
Simulation retains firmware, wiring, instruments and the timeline. PCB starts
with an empty layout state. See [the shared project model](docs/design/electronics-project.md).

An open-source hardware simulator, firmware emulator, and digital twin for Microchip microcontrollers (`PIC16`, `PIC18`, `PIC24`, `dsPIC30F`, `dsPIC33`, `dsPIC33A`/`PIC32AK`, `PIC32MX`/`PIC32MZ` MIPS, `PIC32CM`/`PIC32CK`/`PIC32CX` & `SAM` Arm `SAMD21`/`SAME51`/`SAME70`, `AVR` `ATmega`/`ATtiny`/`AVR-Dx`/`AVR-Ex`, and `PolarFire`/`PIC64GX` RISC-V) with **MIT Renode 1.17** as the primary fleet engine (plus **6 native `tlib` CPU cores**) and **QEMU 11.1** as a cycle-deterministic reference and replay engine. Verified live across **`3,196 / 3,196` (`100.0%`) active Microchip silicon parts** spanning all **20 active CPU architectures**, **`840` dev boards** (`Curiosity Nano`, `Curiosity Pro`/`Ultra`, `Xplained Pro`), **`44` wings/carriers**, and **`149` MikroE Clicks** (`38` full C#/QEMU behavioral models + `111` primary-source catalog Clicks). A live board view, logic-analyzer timeline, SPICE co-simulation, fault injection and exact replay — in the browser, in VS Code, in CI, or driven by an AI assistant over MCP.

**[Live Board & Chip Simulator Catalog](https://clifford-swartz.github.io/peripheral-pretender/)** · **[Supported MCU Families](#supported-microchip-mcu-families)** · **[Quick Start](#quick-start)** · **[Architecture](#how-it-works)**

![Renode](https://img.shields.io/badge/Renode-1.17%20%2B%206%20tlib%20cores-00a896)
![QEMU](https://img.shields.io/badge/QEMU-11.1-ff6600)
![Silicon](https://img.shields.io/badge/Microchip%20chips-3%2C196%20%2F%203%2C196%20(20%20ISAs)-2ea44f)
![Boards](https://img.shields.io/badge/dev%20boards-840-2ea44f)
![Carriers](https://img.shields.io/badge/wings%20%26%20carriers-44-007acc)
![Click boards](https://img.shields.io/badge/Click%20boards-149-e4002b)
![VS Code](https://img.shields.io/badge/VS%20Code-extension-007acc?logo=visualstudiocode&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-bench%20tools-d97757)
![License](https://img.shields.io/badge/license-MIT%20%2B%20LGPL%2FGPL%20patches-8a92b2)

<img src="docs/media/bench.gif" alt="A PIC32CM MC00 Curiosity Pro twin with a Rotary R Click and an OLED C Click: turning the knob moves the LED ring and redraws the angle on the OLED" width="100%">

<sub>An MPLAB X project (Microchip's Harmony start-up code and a new <code>main.c</code>) on a PIC32CM MC00
Curiosity Pro twin. Turning the Rotary R Click's knob pulses its encoder into the EIC; the firmware
redraws the angle on the OLED C Click over SPI and points the knob's LED ring the same way through
two shift registers on the same bus. (Real time.)</sub>

</div>

## What it does

- **Runs your firmware unchanged.** The ELF you would program into the board (MPLAB X, MPLAB for
  VS Code, XC32, arm-none-eabi-gcc, XC8, avr-gcc, or stock CircuitPython) boots on QEMU models
  of the chip. Peripherals are probed on real boards, and the twin has to match the silicon
  transcripts byte for byte.
- **Shows the real board.** Rendered from Microchip's production Gerbers: LEDs follow the pins
  (PWM dims them), buttons click, the virtual COM port is a console.
- **Click boards.** 38 MikroE Clicks (OLEDs, a character LCD, sensors, ADCs and DACs, I/O
  expanders, rotary encoders, LED matrices, motors, radios…) plug into mikroBUS headers, or
  wire pin by pin to any pads; the bench checks that a SERCOM can reach them.
- **A logic analyzer on every pin.** Pad edges, UART bytes, SPI transfers, I2C transactions and
  interrupts, stamped with the firmware's own time, in a timeline that zooms from a minute down
  to microseconds.
- **Breaks things on purpose.** Short a pin to GND, make an I2C device stop answering, stick
  MISO, and watch how your error handling copes.
- **Exact replay.** Record a run with its button presses, knob turns and console input, replay it
  event for event, and get told where a replay first differs.
- **Analog in the loop.** SPICE circuits run in ngspice in lockstep with the chip: an RC on an
  ADC pin charges the way it would on the bench.
- **Debugging.** F5 in VS Code: breakpoints and stepping on the twin through gdb, with each new
  MPLAB build picked up as it lands.
- **An assistant can drive.** An MCP server gives AI assistants the bench: add boards, plug
  Clicks, run firmware, press buttons, read the console and the timeline, inject faults, record
  and replay.

## The timeline and fault injection

<img src="docs/media/faults.gif" alt="A Thermo 8 Click on EXT1: warming it past 30 °C trips the alert; an injected fault makes its I2C address NACK, shown in red on the timeline; removing the fault brings it back" width="100%">

<sub>A Thermo 8 Click (MCP9808) on I2C. Warming it past 30 °C trips its ALERT line and the firmware
reports it. Then the sensor is made to stop answering: every read on SERCOM2 turns into a red
`0x18 W NACK` on the timeline, the board's title shows ⚡ 1 fault, and the console goes quiet.
Removing the fault brings the readings back. (Real time.)</sub>

The timeline is a drawer under the bench. Rows come from the board (its LEDs, buttons and Click
pins) and from what happened (each bus that talked, the interrupts taken). Hover a transfer for
its bytes; the wheel zooms onto whatever is under the cursor.

| Fault | What the firmware sees |
|---|---|
| short (pad, GND or VDD) | the pad reads that level over every driver, its own output too |
| I2C not answering (address, or a Click) | that address NACKs before any device sees the start |
| MISO stuck (SPI host, value) | the host reads that value whatever the device sends |

## Exact replay

<img src="docs/media/replay.gif" alt="Recording a run with temperature changes, then replaying it: the timeline bar reports replayed exactly (684 events)" width="100%">

<sub>Record restarts the firmware from reset and keeps every input with the instant it took
effect. Replay runs it again and compares a hash of everything that happened, 10 ms at a time:
here all 684 events matched. (Real time.)</sub>

Under `-icount` the twin's clock is the firmware's own instruction count, so a run can repeat
exactly: the event recorder in QEMU applies each input at its recorded virtual instant, and
paces the run to real time by pausing the VM, which the guest can't notice. A replay that
differs names the first 10 ms where it parted, which turns a flaky bug into a reproducible one.

## Fleet & Boards

- **`3,196 / 3,196` active Microchip silicon parts (`100.0%`):** every active part across all **20 CPU architectures** (`Cortex-M0+/M23/M3/M4/M7/M33`, `Cortex-A5/A7`, `ARM926EJ-S`, `RV64GC` PolarFire/PIC64GX, `MIPS32` M4K/microAptiv/interAptiv, `AVR8`/`AVR8L`/`XMEGA`/`AVRxt`/`ATautomotive`, `PIC16` enhanced mid-range, `PIC18`, `PIC24F/H/E`, `dsPIC30F`, `dsPIC33F/E/C`, and 32-bit `dsPIC33A`/`PIC32AK` `33Axxx`). See [`docs/research/chips-renode-verified.md`](docs/research/chips-renode-verified.md).
- **`840` live development boards + `44` wings/carriers + `149` Clicks:** Curiosity Nano, Curiosity Pro/Ultra, Xplained Pro/Mini/Nano/Ultra, Audio/Motor-Control DIMs & PIMs, PolarFire Icicle, and ecosystem Microchip boards across 101 vendors. Missing `.atpack` device packs download and compile automatically on first boot into `~/.pp/cache/devices/`.
- **Bare chips:** the bench also offers modeled MCUs in their TQFP/VQFN packages, with numbered pins for direct wiring and no development-board attachments. See [chip packages](docs/chip-packages.md) for package coverage, clock settings and the electrical simulation boundary.

### Supported Microchip MCU Families

| Family | CPU / ISA | Verified Parts | Simulator Engine | Toolchains & IDEs |
|---|---|---:|---|---|
| **PIC16** (`PIC16F1xxx`, `PIC16F15xxx`, `PIC16F18xxx`) | 8-bit Enhanced Mid-Range (`16Exxx`) | 486 | Renode 1.17 (`tlib-pic16`) | MPLAB X, MPLAB VS Code, XC8 |
| **PIC18** (`PIC18F-Q`, `PIC18F-K`, `PIC18F-J`) | 8-bit PIC18 (`18xxxx`) | 590 | Renode 1.17 (`tlib-pic18`) | MPLAB X, MPLAB VS Code, XC8 |
| **PIC24, dsPIC30F & dsPIC33** (`PIC24F/H/E`, `dsPIC33F/E/C`) | 16-bit MCU / DSC (`24xxxx`, `30xxxx`, `33xxxx`) | 802 | Renode 1.17 (`tlib-pic24`) | MPLAB X, MPLAB VS Code, XC16, XC-DSC |
| **dsPIC33A & PIC32AK** (`dsPIC33AK`, `PIC32AK`) | 32-bit DSC (`33Axxx`) | 69 | Renode 1.17 (`tlib-dspic33a`) | MPLAB VS Code, MPLAB X, XC-DSC |
| **PIC32 MIPS** (`PIC32MX`, `PIC32MZ`, `PIC32MK`, `PIC32MM`) | MIPS32 M4K / microAptiv / interAptiv | 297 | Renode 1.17 (`tlib-mips`) | MPLAB X, MPLAB VS Code, XC32 |
| **PIC32C & SAM Arm** (`PIC32CM/CK/CX`, `SAMD21`, `SAME51`, `SAME70`, `SAMC21`, `SAML21`, `SAMA5/A7`) | Arm Cortex-M0+/M23/M4/M7/M33, Cortex-A5/A7, ARM926 | 597 | Renode 1.17 + `pp-qemu` 11.1 | MPLAB, XC32, `arm-none-eabi-gcc`, CircuitPython, Zephyr |
| **AVR** (`ATmega`, `ATtiny`, `AVR-Dx`, `AVR-Ex` / `AVR64EA48`, `XMEGA`) | 8-bit `AVR8`, `AVRxt`, `AVR8L`, `XMEGA` | 353 | Renode 1.17 (`tlib-avr`) + `pp-qemu` | MPLAB, XC8, `avr-gcc`, Arduino |
| **PolarFire SoC & PIC64GX** | 64-bit RISC-V (`RV64GC`) | 2 | Renode 1.17 (`riscv64`) | SoftConsole, MPLAB, `riscv64-unknown-elf-gcc` |

<img src="docs/media/workspace.png" alt="The bench with four boards: a PIC32CM MC00 Curiosity Pro with OLED C and Rotary R Clicks, an AVR64EA48 Curiosity Nano on its Nano Base with an 8x8 G Click, a PIC32CM JH01 Curiosity Pro, and the Curiosity PyKit Explorer running CircuitPython" width="100%">

<sub>Four boards on one bench, each running its own firmware. The palette on the left holds templates,
boards, Click boards and parts; the side panel follows the selected board (here the PyKit, with
its CircuitPython `code.py`).</sub>

| Board | MCU | Core | QEMU machine |
|---|---|---|---|
| PIC32CM MC00 Curiosity Pro (EV15N46A) | PIC32CM1216MC00048 | Cortex-M0+ | `pic32cm-mc00-cpro` |
| PIC32CM JH01 Curiosity Pro (EV81X90A) | PIC32CM5164JH01100 | Cortex-M0+ | `pic32cm-jh01-cpro` |
| AVR64EA48 Curiosity Nano (EV66E56A), on a Curiosity Nano Base | AVR64EA48 | AVRxt | `avr64ea48-cnano` |
| Curiosity CircuitPython (Curiosity PyKit Explorer) | ATSAME51J20A | Cortex-M4F | `curiosity-circuitpython` |

On the MC00, each of these was checked against the board on the desk: PORT, SERCOM (UART, and
SPI and I2C host), EIC, EVSYS, TC, TCC (with faults, capture and circular buffers), RTC, ADC,
SDADC, DAC, AC, TSENS, FREQM, DMAC, WDT, NVMCTRL, CCL, PDEC, the clock tree, and sleep and
standby.

## Quick start

**Just run it** (Windows x64): install the VS Code extension from
[Releases](https://github.com/Clifford-Swartz/peripheral-pretender/releases/latest). It carries
QEMU, Python and gdb, so there is nothing else to install.

```
code --install-extension peripheral-pretender-win32-x64-<version>.vsix
```

Reload VS Code and click the chip icon in the activity bar. The bench opens with templates: pick
one, or drop your own `.elf` on a board. [`vscode/README.md`](vscode/README.md) has the rest.

**Run from source with Renode 1.17 (~5 minutes):** unpack portable [Renode 1.17.0](https://github.com/renode/renode/releases/tag/v1.17.0) to `C:\pp\renode\renode_1.17.0-portable` (or set `PP_RENODE`), optionally run `renode/setup.sh --install C:/pp/renode/renode_1.17.0-portable` in MSYS2 UCRT64 to add the 6 non-Arm `tlib` CPU cores (`avr`, `pic16`, `pic18`, `pic24`, `mips`, `dspic33a`), and start the Web Bench:

```
py -m pip install -r requirements.txt
py -m tools.pp_web --port 8478 --board ev15n46a
```

Any board's Microchip `.atpack` not yet in `~/.mchp_packs` is fetched and compiled automatically on first boot (`py scripts/fetch_packs.py --all` pre-fetches all 136 DFPs offline). [`SETUP.md`](SETUP.md) covers the full QEMU + firmware developer build step by step:

```
py scripts/fetch_packs.py          # pinned device packs (or --all for all 136 DFPs)
renode/setup.sh --install C:/pp/renode/renode_1.17.0-portable
qemu/setup.sh                      # the QEMU fork, patched and built
py -m tools.pp_web --board ev15n46a --elf firmware/hello/build/pic32cm_mc00_cpro/blinky.elf
```

**Let an assistant drive:** the extension registers its MCP server with VS Code. For Claude
Code: `claude mcp add pp -e PYTHONPATH=<repo> -- py -m tools.pp_mcp`. Then ask, for example,
"put a Thermo 8 on EXT1 of the MC00, run thermo.elf, warm it to 35 °C and show me the I2C
traffic when the alert fires". The bench tools: `bench_status`, `bench_add_board`,
`bench_remove_board`, `bench_template`, `bench_plug`, `bench_run`, `bench_press`,
`bench_control`, `bench_uart`,
`bench_timeline`, `bench_faults`, `bench_record`, `bench_replay`, `bench_recordings`.

## How it works

```mermaid
flowchart LR
  ATDF["Microchip ATDFs<br/>+ behaviour overlays"] --> GEN["generator"]
  GEN --> REGS["register tables,<br/>device descriptors"]
  REGS --> QEMU
  subgraph QEMU["pp-qemu: QEMU 11.1 + patches"]
    MODELS["peripheral models"] --- BOARDS["board machines:<br/>LEDs, buttons, mikroBUS"]
    BOARDS --- REC["event recorder,<br/>input scheduler"]
  end
  QEMU <-->|"QMP, console, gdb,<br/>recorder stream"| ENGINE["engine<br/>tools/pp_web"]
  ENGINE <--> PAGE["board view"]
  ENGINE <--> VSC["VS Code extension"]
  ENGINE <--> MCP["MCP server"]
  QEMU <-->|"pp-cosim"| SPICE["ngspice"]
```

- **Generated, not hand-typed.** Register maps come from Microchip's ATDF files through a
  generator, with per-IP overlays for the behaviour an ATDF can't express.
- **Silicon is the referee.** Probe firmware runs on a real board and on the twin, and the
  transcripts in `golden/` must match. Where silicon and the data sheet disagree, silicon wins
  and the difference is written down.
- **Deterministic on demand.** The event recorder streams every pad, bus and interrupt event in
  virtual time, and schedules inputs at virtual instants for exact replay.
- **Headless first.** The engine is a plain process with HTTP and WebSocket APIs. The board view,
  the VS Code extension and the MCP server are all clients of it, so CI can do anything the IDE
  can.

More: [`docs/handoff.md`](docs/handoff.md) (status and next steps),
[`docs/design/`](docs/design) (timeline and replay, the workspace, analog co-simulation),
[`playbooks/`](playbooks) (adding a board or a Click board).

## Layout

| Path | What |
|---|---|
| `renode/` | the 6 custom `tlib` CPU cores (`avr`, `pic16`, `pic18`, `pic24`, `mips`, `dspic33a`) for Renode 1.17, and `setup.sh` to build & install them |
| `tools/pp_renode/` | the Renode 1.17 platform generator, C# behavioral peripheral/Click models, and on-demand ATDF/EDC DFP compiler |
| `catalog/` | the verified fleet catalogs (`840` boards, `44` wings/carriers, `149` Clicks, `3,196` chips) |
| `qemu/` | the pp-qemu fork, as patches on QEMU v11.1.2, and `setup.sh` to build it |
| `generator/`, `overlays/`, `profiles/`, `devices/` | from ATDFs and EDC `.PIC` files to register tables and device descriptions |
| `tools/pp_web/` | the engine and the board view |
| `tools/pp_mcp/` | the MCP server: the runner and the live bench |
| `tools/pp/` | the `pp` command-line runner and the recorder's decoders |
| `tools/pp_analog/` | analog co-simulation with ngspice |
| `vscode/` | the VS Code extension |
| `firmware/` | test firmware that runs unchanged on the twin and on silicon |
| `golden/`, `harness/` | silicon transcripts and the comparison harness |
| `examples/` | MPLAB projects that run on the twin |
| `tests/` | the pytest suites |

The QEMU fork is built next to this repository (`../pp-qemu`), because QEMU's configure script
rejects paths that contain spaces.

## Model coverage and the MC00 Nano reference

The **Model coverage** button, `GET /api/models`, MCP `model_coverage`, and
`python -m tools.model_registry --board ev10n93a` read the same versioned
`models/registry.json`. Entries identify exact devices, scoped evidence and
limitations. Unlisted features are unsupported. A software implementation,
generated register map or sibling-board measurement is not silicon validation.
Recorded example runs are separate from feature coverage; changed or missing
fingerprinted inputs make a recorded run stale. Runtime fingerprints identify
the tested binary, not an assurance about every installed QEMU build.

The **MC00 Nano: PWM → RC → ADC** template runs real-board-compatible firmware:
PA14 / TCC0 WO4 at 100 Hz, through 10 kohm to PA02 / ADC0 AIN0, with 10 uF
from PA02 to GND. At nominal 3.3 V it checks 40 ADC readings each at 25%,
50% and 75% duty after settling. Build and validate:

```
make -C firmware/hello BOARD=pic32cm_mc00_cnano APP=pwm_rc_adc
python -m tools.validate_pwm_rc_adc --output pwm-rc-report.json --record
```

The validator requires the ELF, QEMU and ngspice; missing dependencies fail
rather than skip. It checks firmware completion, model/solver errors, sample
identity/count/range, observed ripple and independent analytic RC envelopes.
`--require-silicon` intentionally fails while physical validation is pending.
This example retains the existing 40-ohm pad and ideal R/C model; it does not
qualify ADC loading/noise, voltage/temperature corners, supply/reset wiring or
absolute pin timing. Physical Nano comparison remains pending. Programming or
resetting a real board requires the owner's explicit authorization.

## Fine print

A personal side project by Clifford Swartz, not affiliated with or endorsed by Microchip
Technology Inc. or MikroElektronika, and built with heavy AI assistance. Board pictures are
rendered from Microchip's published design files.

MITNC-1.0 License (`MIT + No Claude`; see [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE)). The `tlib` CPU core patches in `renode/` are LGPL-2.1-or-later, and the QEMU fork's patches in `qemu/patches/` are
GPL-2.0-or-later, like QEMU; neither is for submission upstream.

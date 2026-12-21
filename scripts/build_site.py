#!/usr/bin/env python3
# Copyright (c) 2026 Clifford Swartz. MITNC-1.0 License (see LICENSE).
"""Static SEO & hardware catalog site generator for Peripheral Pretender.

Reads primary-source fleet catalogs:
  - catalog/chips-renode-verified.json  (3,196 verified Microchip MCUs)
  - catalog/devtools.yaml               (kits, carriers & wings)
  - catalog/clicks_catalog.json         (149 MikroE Click boards)
  - tools/pp_web/boards/*/board.json    (840 live board descriptors + SVGs/PNGs)

Outputs zero-framework, crawlable static HTML5 + JSON-LD + sitemap.xml to
build/site (or --out) for GitHub Pages deployment.
"""

from __future__ import annotations

import argparse
from datetime import date
import html
import json
from pathlib import Path
import shutil
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BASE_URL = "https://clifford-swartz.github.io/peripheral-pretender"
REPO_URL = "https://github.com/Clifford-Swartz/peripheral-pretender"
RELEASES_URL = f"{REPO_URL}/releases/latest"


FAMILY_PAGES: list[dict[str, Any]] = [
    {
        "slug": "pic16-pic18",
        "short": "PIC16 & PIC18",
        "title": "PIC16 & PIC18 Simulator & Emulator — Open-Source 8-Bit Microchip PIC",
        "h1": "PIC16 & PIC18 Simulator and Emulator",
        "lead": (
            "Run unmodified MPLAB X, MPLAB for VS Code, and XC8 ELF binaries across "
            "all 1,076 active 8-bit PIC16 enhanced mid-range and PIC18 microcontrollers "
            "on Renode 1.17 with native tlib-pic16 and tlib-pic18 JIT CPU cores."
        ),
        "description": (
            "Open-source PIC16 and PIC18 simulator & emulator for 1,076 Microchip 8-bit MCUs "
            "(PIC16F1xxx, PIC16F18xxx, PIC18F-Q, PIC18F-K, Curiosity Nano & Curiosity HPC). "
            "Run XC8 & MPLAB ELF firmware with live board views, SPICE, logic analyzer & CI."
        ),
        "keywords": "PIC16 simulator, PIC18 simulator, PIC16F emulator, PIC18F emulator, XC8 simulator, Curiosity Nano PIC18, open source PIC simulator",
        "archs": {"16Exxx", "18xxxx"},
        "board_cats": {"pic16", "pic18"},
        "toolchains": "MPLAB X, MPLAB Extensions for VS Code, MPLAB XC8",
        "engine": "MIT Renode 1.17 + native tlib-pic16 & tlib-pic18 JIT cores",
        "highlights": [
            "486 active PIC16 enhanced mid-range parts (16Exxx) and 590 active PIC18 parts (18xxxx) compiled directly from Microchip EDC .PIC device packs.",
            "Supports modern PIC18-Q (Q10, Q41, Q43, Q71, Q84), PIC18-K40/K42/K80, PIC16F15xxx, PIC16F17xxx, and PIC16F18xxx families alongside classic PIC16F877A/PIC18F4550.",
            "Interactive Curiosity Nano & Curiosity HPC board views, UART virtual COM console, SPI/I2C MikroE Click peripherals, pin fault injection, and headless CI testing.",
        ],
    },
    {
        "slug": "pic24-dspic33",
        "short": "PIC24 & dsPIC33",
        "title": "PIC24, dsPIC30F & dsPIC33 Simulator & Emulator — 16-Bit Microchip MCU/DSC",
        "h1": "PIC24, dsPIC30F & dsPIC33 Simulator and Emulator",
        "lead": (
            "Simulate 802 active 16-bit Microchip PIC24F/H/E microcontrollers and "
            "dsPIC30F / dsPIC33F / dsPIC33E / dsPIC33C digital signal controllers "
            "running unmodified XC16 and XC-DSC firmware on Linux and Windows."
        ),
        "description": (
            "Open-source dsPIC33, dsPIC30F, and PIC24 simulator & emulator covering 802 "
            "16-bit Microchip MCUs and DSCs. Run XC16 and MPLAB XC-DSC firmware in VS Code, "
            "browser, or headless CI with Renode 1.17 tlib-pic24."
        ),
        "keywords": "dsPIC33 simulator, PIC24 simulator, dsPIC33CK emulator, dsPIC33EP simulator, dsPIC30F simulator, XC16 simulator, XC-DSC simulator Linux",
        "archs": {"24xxxx", "30xxxx", "33xxxx"},
        "board_cats": {"pic24", "dspic33", "dspic30"},
        "toolchains": "MPLAB X, MPLAB Extensions for VS Code, MPLAB XC16, MPLAB XC-DSC",
        "engine": "MIT Renode 1.17 + native tlib-pic24 16-bit MCU/DSP JIT core",
        "highlights": [
            "Covers 325 PIC24 parts (PIC24FJ, PIC24HJ, PIC24EP), 29 dsPIC30F parts, and 448 dsPIC33 parts (dsPIC33FJ, dsPIC33EP, dsPIC33EV, dsPIC33CH, dsPIC33CK).",
            "Executes DSP accumulator, motor-control/power-conversion peripheral register maps, UART, SPI, I2C, timers, interrupts, and Curiosity / Explorer / PIM dev boards.",
            "Eliminates the Linux/CI gap where no standalone open-source 16-bit dsPIC33 / PIC24 simulator previously existed.",
        ],
    },
    {
        "slug": "dspic33a-pic32ak",
        "short": "dsPIC33A & PIC32AK",
        "title": "dsPIC33A & PIC32AK Simulator & Emulator — 32-Bit Microchip DSC",
        "h1": "dsPIC33A & PIC32AK 32-Bit DSC Simulator",
        "lead": (
            "First open-source instruction-set and board-level simulator for Microchip's "
            "32-bit dsPIC33AK and PIC32AK (33Axxx ISA) digital signal controllers, "
            "powered by a native tlib-dspic33a JIT CPU core in Renode 1.17."
        ),
        "description": (
            "Open-source simulator and emulator for Microchip 32-bit dsPIC33A (dsPIC33AK) "
            "and PIC32AK microcontrollers and Curiosity boards. Run XC-DSC ELF binaries "
            "with live peripheral tracing, GDB, and CI automation."
        ),
        "keywords": "dsPIC33A simulator, dsPIC33AK simulator, PIC32AK simulator, dsPIC33AK512MPS512, dsPIC33AK128MC106 emulator, 33Axxx simulator",
        "archs": {"33Axxx"},
        "board_cats": {"dspic33a", "pic32ak"},
        "toolchains": "MPLAB Extensions for VS Code, MPLAB X, MPLAB XC-DSC",
        "engine": "MIT Renode 1.17 + native tlib-dspic33a 32-bit DSC core",
        "highlights": [
            "69 verified 32-bit 33Axxx devices across dsPIC33AK128MC106, dsPIC33AK256MPS306, dsPIC33AK512MC510, dsPIC33AK512MPS512, and PIC32AK1216GC41064 families.",
            "Boots unmodified MPLAB XC-DSC ELF images on dsPIC33AK Curiosity Nano and audio/motor-control DIM evaluation boards.",
            "Full logic-analyzer timeline, UART capture, pin-level fault injection, and MCP automation.",
        ],
    },
    {
        "slug": "pic32-mips",
        "short": "PIC32MX / PIC32MZ (MIPS)",
        "title": "PIC32 Simulator & Emulator — PIC32MX, PIC32MZ, PIC32MK & PIC32MM (MIPS32)",
        "h1": "PIC32 MIPS Simulator (PIC32MX, PIC32MZ, PIC32MK, PIC32MM)",
        "lead": (
            "Simulate all 297 active MIPS32-based Microchip PIC32 microcontrollers "
            "(M4K, microAptiv, and interAptiv cores) with ATDF/EDC-generated peripheral "
            "maps, Curiosity/Starter Kit board views, and MPLAB XC32 firmware support."
        ),
        "description": (
            "Open-source PIC32 simulator & emulator for 297 MIPS32 Microchip MCUs: "
            "PIC32MX, PIC32MZ EF, PIC32MZ DA, PIC32MK, PIC32MM, and PIC32MZW1. "
            "Run MPLAB Harmony and XC32 ELF firmware without hardware."
        ),
        "keywords": "PIC32 simulator, PIC32MX simulator, PIC32MZ emulator, PIC32MK simulator, PIC32MM simulator, XC32 simulator, MIPS32 MCU emulator",
        "archs": {"MIPS"},
        "board_cats": {"pic32", "mips", "pic32mx", "pic32mz"},
        "toolchains": "MPLAB X, MPLAB Extensions for VS Code, MPLAB Harmony, MPLAB XC32",
        "engine": "MIT Renode 1.17 + custom tlib-mips core (M4K / microAptiv / interAptiv)",
        "highlights": [
            "297 verified MIPS32 parts: 120 PIC32MX, 72 PIC32MZ DA, 48 PIC32MZ EF, 31 PIC32MK, 21 PIC32MM, and 5 PIC32MZW wireless parts.",
            "Over 100 live PIC32 development boards including Curiosity, Explorer 16/32 PIMs, Starter Kits, MikroE Clicker, and chipKIT/Digilent/Olimex ecosystem boards.",
            "Live UART, SPI, I2C, GPIO, timer, and interrupt tracing on an interactive microsecond logic-analyzer timeline.",
        ],
    },
    {
        "slug": "pic32cm-pic32c",
        "short": "PIC32CM / PIC32CK / PIC32CX",
        "title": "PIC32CM, PIC32CK & PIC32CX Simulator & Silicon-Verified Digital Twin",
        "h1": "PIC32CM, PIC32CK & PIC32CX Arm Cortex-M Simulator",
        "lead": (
            "Silicon-probed digital twin and simulator for Microchip PIC32CM, PIC32CK, "
            "PIC32CX, and PIC32WM-BZ Arm Cortex-M0+/M23/M33/M4F microcontrollers on both "
            "Renode 1.17 and cycle-deterministic QEMU 11.1 (pp-qemu)."
        ),
        "description": (
            "Open-source PIC32CM, PIC32CK, and PIC32CX simulator & digital twin. "
            "Silicon-verified SERCOM, PORT, EIC, TC/TCC, ADC, DAC, NVMCTRL, DMAC & CCL "
            "on EV15N46A (PIC32CM MC00) and EV81X90A (PIC32CM JH01) with ngspice co-sim."
        ),
        "keywords": "PIC32CM simulator, PIC32CM JH01 simulator, PIC32CM MC00 simulator, PIC32CK simulator, PIC32CX emulator, EV15N46A, EV81X90A, Renode QEMU Microchip",
        "archs": {"CORTEX-M0PLUS", "CORTEX-M23", "CORTEX-M33"},
        "family_prefixes": ("PIC32C", "PIC32WM", "WBZ"),
        "toolchains": "MPLAB X, MPLAB VS Code, MPLAB Harmony CSP, XC32, arm-none-eabi-gcc, Zephyr",
        "engine": "MIT Renode 1.17 + cycle-deterministic pp-qemu (QEMU 11.1) + ngspice co-sim",
        "highlights": [
            "Byte-for-byte silicon transcript parity on PIC32CM MC00 Curiosity Pro (EV15N46A) and PIC32CM JH01 Curiosity Pro (EV81X90A): PORT, SERCOM (UART/SPI/I2C), EIC, EVSYS, TC, TCC, RTC, ADC, SDADC, DAC, AC, TSENS, FREQM, DMAC, WDT, NVMCTRL, CCL, PDEC, clock tree, and standby.",
            "Pinmux-aware ATDF pad routing connects SERCOM pads dynamically to 149 MikroE Click boards and custom netlists.",
            "Lockstep ngspice analog co-simulation (PWM -> RC filter -> ADC) and -icount instruction-exact event record & replay.",
        ],
    },
    {
        "slug": "sam-arm",
        "short": "SAM Arm (SAMD / SAME / SAMA)",
        "title": "Microchip SAM Simulator & Emulator — SAMD21, SAME51, SAME70, SAML21 & SAMA5/A7",
        "h1": "Microchip SAM Arm Simulator (SAMD21, SAME51, SAME70, SAMC21, SAML21, SAMA)",
        "lead": (
            "Run bare-metal C/Rust, MPLAB Harmony, Zephyr, Arduino, and stock CircuitPython "
            "firmware across ~400 Microchip/Atmel SAM Arm Cortex-M0+/M23/M4F/M7 and "
            "Cortex-A5/A7/ARM9 devices and Xplained Pro / Curiosity / Feather boards."
        ),
        "description": (
            "Open-source simulator and emulator for Microchip SAM microcontrollers: "
            "ATSAMD21, ATSAMD51, ATSAME51, ATSAME54, ATSAME70, ATSAMV71, ATSAMC21, ATSAML21, "
            "SAMA5D2, and SAMA7G5. Supports MPLAB, GCC, Zephyr, and stock CircuitPython."
        ),
        "keywords": "SAMD21 simulator, SAME51 simulator, SAME70 emulator, ATSAMD51 simulator, SAML21 simulator, SAMC21 simulator, Atmel SAM emulator, CircuitPython simulator",
        "archs": {"CORTEX-M0PLUS", "CORTEX-M23", "CORTEX-M33", "CORTEX-M4", "CORTEX-M7", "CORTEX-A5", "CORTEX-A7", "ARM926EJ-S"},
        "family_prefixes": ("SAM", "MEC", "CEC", "DEC", "EEC", "LAN", "WLR"),
        "toolchains": "arm-none-eabi-gcc, MPLAB XC32, MPLAB Harmony, CircuitPython, Arduino, Zephyr, Rust",
        "engine": "MIT Renode 1.17 + pp-qemu (QEMU 11.1)",
        "highlights": [
            "Silicon-checked ATSAME51J20A Curiosity PyKit Explorer running unmodified stock CircuitPython UF2/ELF images with live code.py reloads.",
            "Full coverage of SAMD (93 parts), SAML (36), SAMC (32), SAME (25), SAMV/SAMS (25), SAMG/SAMR/SAMH/SAMRH, SAMA5/SAMA7/SAM9 MPUs, and MEC/CEC embedded controllers.",
            "Hundreds of Microchip Xplained Pro, Curiosity Nano, Adafruit Feather/Metro/ItsyBitsy M0 & M4, Arduino Zero/MKR, and SparkFun SAMD boards ready out of the box.",
        ],
    },
    {
        "slug": "avr-curiosity-nano",
        "short": "AVR, ATmega, ATtiny & AVR-Ex",
        "title": "AVR Simulator & Emulator — ATmega, ATtiny, AVR-Dx & AVR64EA Curiosity Nano",
        "h1": "AVR, ATmega, ATtiny & Modern AVR-Dx / AVR-Ex Simulator",
        "lead": (
            "Simulate all 353 active Microchip/Atmel 8-bit AVR microcontrollers — from "
            "classic ATmega328P/2560 and ATtiny to modern AVRxt AVR-DA, AVR-DB, AVR-DD, "
            "AVR-EA (AVR64EA48), AVR-EB, tinyAVR 0/1/2, and XMEGA — on QEMU and Renode."
        ),
        "description": (
            "Open-source AVR simulator & emulator supporting 353 classic and modern AVRxt "
            "chips (AVR64EA48, AVR128DA48, AVR128DB48, ATmega4809, ATmega328P, ATtiny1616, XMEGA) "
            "and Curiosity Nano / Arduino boards with avr-gcc, XC8, GDB & SPICE."
        ),
        "keywords": "AVR simulator, AVR64EA48 simulator, AVR128DA48 simulator, AVR-Dx emulator, ATmega4809 simulator, ATtiny simulator, Curiosity Nano AVR simulator, simavr alternative",
        "archs": {"AVR8", "AVR8X", "AVR8L", "AVR8_XMEGA"},
        "board_cats": {"avr", "avr8", "avr8x", "xmega"},
        "toolchains": "avr-gcc, MPLAB XC8, MPLAB X, MPLAB VS Code, Arduino, PlatformIO",
        "engine": "pp-qemu AVR + MIT Renode 1.17 native tlib-avr core",
        "highlights": [
            "Bridges the modern AVRxt gap where classic simavr/avr8js stop: models modern PORT, Event System, TCA/TCB timers, USART/TWI/SPI, ADC, CCL, and NVMCTRL.",
            "Silicon-verified AVR64EA48 Curiosity Nano (EV66E56A) mounted on a Curiosity Nano Base for Click boards.",
            "353 verified AVR parts: 175 AVR8 (megaAVR/tinyAVR), 125 modern AVR8X (AVR-Dx/Ex, megaAVR 0-series, tinyAVR 0/1/2), 45 AVR XMEGA, and 8 AVR8L.",
        ],
    },
    {
        "slug": "polarfire-pic64-riscv",
        "short": "PolarFire & PIC64GX (RISC-V)",
        "title": "PolarFire SoC & PIC64GX RISC-V Simulator — Microchip 64-Bit RV64GC",
        "h1": "PolarFire SoC & PIC64GX 64-Bit RISC-V Simulator",
        "lead": (
            "Simulate Microchip's multi-core 64-bit RV64GC RISC-V processors — PolarFire SoC "
            "(MPFS) and PIC64GX — alongside 8/16/32-bit companion MCUs on a unified multi-board bench."
        ),
        "description": (
            "Open-source simulator bench for Microchip PolarFire SoC Icicle Kit and PIC64GX "
            "Curiosity Kit (64-bit RV64GC RISC-V) on Renode 1.17 with MikroE Click peripherals."
        ),
        "keywords": "PolarFire SoC simulator, PIC64GX simulator, PIC64GX1000 Curiosity simulator, Microchip RISC-V emulator, Renode PolarFire",
        "archs": {"RISCV64"},
        "board_cats": {"riscv", "riscv64"},
        "toolchains": "Microchip SoftConsole, MPLAB, riscv64-unknown-elf-gcc, Zephyr, Linux",
        "engine": "MIT Renode 1.17 RV64GC multi-hart engine",
        "highlights": [
            "Supports PolarFire SoC Icicle Kit, PolarFire SoC Discovery Kit, and PIC64GX1000 Curiosity Kit.",
            "Connects RISC-V boards directly to the same 149 MikroE Click models, virtual logic analyzer, and multi-MCU bench wiring as PIC, AVR, and SAM boards.",
        ],
    },
    {
        "slug": "mplab-vscode-ci",
        "short": "MPLAB, VS Code, Linux & CI",
        "title": "MPLAB Firmware Simulator for VS Code, Linux, Windows, CI & AI MCP",
        "h1": "Headless & VS Code Simulator for MPLAB Firmware, CI Pipelines & MCP",
        "lead": (
            "Debug unmodified MPLAB X and MPLAB VS Code ELF outputs with F5 GDB breakpoints, "
            "lockstep ngspice analog circuits, deterministic -icount replay, pin/bus fault "
            "injection, and an AI Model Context Protocol (MCP) server."
        ),
        "description": (
            "Run and test MPLAB firmware in VS Code, Linux, Windows, GitHub Actions CI, or "
            "via Claude/Cursor MCP. Includes GDB debugging, ngspice analog co-simulation, "
            "I2C/SPI/pad fault injection, and cycle-exact replay."
        ),
        "keywords": "MPLAB VS Code simulator, MPLAB Linux simulator, embedded firmware CI testing, hardware fault injection simulator, MCP server embedded hardware, ngspice MCU co-simulation",
        "archs": set(),
        "toolchains": "VS Code (F5 GDB), MPLAB Extensions for VS Code, MPLAB X, GitHub Actions CI, Claude Code / Cursor MCP",
        "engine": "Headless HTTP/WebSocket bench engine driving Renode 1.17 + pp-qemu 11.1 + ngspice",
        "highlights": [
            "Linked Circuit, PCB, and Simulation editors inside VS Code alongside Microchip's official MPLAB extensions.",
            "Programmatic fault injection: short any MCU pad to GND/VDD, force an I2C address to NACK, or stick SPI MISO high/low mid-transaction to verify error recovery.",
            "Instruction-exact -icount record & replay hashes execution in 10 ms windows and pinpoints the exact window where a regression diverges.",
            "Built-in MCP server (tools.pp_mcp) exposes bench_add_board, bench_plug, bench_run, bench_timeline, bench_faults, bench_record, and bench_replay to AI coding agents.",
        ],
    },
    {
        "slug": "mikroe-click-boards",
        "short": "149 MikroE Click Boards",
        "title": "MikroE Click Board Simulator — 149 Virtual Click Modules for mikroBUS",
        "h1": "MikroE Click Board Simulator (149 Modules)",
        "lead": (
            "Plug 149 virtual MikroElektronika Click boards — including 38 full C#/QEMU "
            "behavioral IC models (OLEDs, rotary encoders, sensors, CAN-FD, ADCs/DACs, I/O "
            "expanders, BLE/LoRa radios) — into mikroBUS sockets or wire them pin-by-pin."
        ),
        "description": (
            "Simulate 149 MikroE Click boards (OLED C SSD1351, Thermo 8 MCP9808, Rotary R, "
            "MCP2518FD CAN FD, ATECC608, PAC1934, MCP23017, RN4871) on Microchip Curiosity "
            "and Xplained boards with live I2C/SPI/UART logic-analyzer decoding."
        ),
        "keywords": "MikroE Click simulator, mikroBUS simulator, MCP9808 simulator, SSD1351 OLED simulator, MCP2518FD simulator, MCP23017 simulator, virtual Click boards",
        "archs": set(),
        "toolchains": "Any firmware driving I2C, SPI, UART, PWM, ADC, or GPIO over mikroBUS / Xplained EXT / Curiosity Nano Base",
        "engine": "38 behavioral Renode C# & QEMU C IC models + 111 primary-source Click schematics/DTS descriptors",
        "highlights": [
            "Pinmux-aware bus check verifies your MCU's SERCOM / TWI / SPI / USART peripheral can actually route to the wired header pads.",
            "Interactive controls on the live bench: turn rotary encoders, sweep temperature/light/pressure sliders, watch RGB OLED & 8x8 LED matrix framebuffers redraw in real time.",
            "Inject I2C NACKs or SPI MISO faults on any plugged Click module and inspect byte-level bus decodes on the zoomable timeline.",
        ],
        "is_clicks": True,
    },
]


ARCH_LABELS: dict[str, str] = {
    "18xxxx": "PIC18 (8-bit)",
    "16Exxx": "PIC16 Enhanced Mid-Range (8-bit)",
    "33xxxx": "dsPIC33 (16-bit DSC)",
    "24xxxx": "PIC24 (16-bit MCU)",
    "30xxxx": "dsPIC30F (16-bit DSC)",
    "33Axxx": "dsPIC33A / PIC32AK (32-bit DSC)",
    "MIPS": "PIC32 MIPS32 (M4K / microAptiv / interAptiv)",
    "CORTEX-M0PLUS": "Arm Cortex-M0+",
    "CORTEX-M23": "Arm Cortex-M23",
    "CORTEX-M33": "Arm Cortex-M33",
    "CORTEX-M4": "Arm Cortex-M4 / M4F",
    "CORTEX-M7": "Arm Cortex-M7",
    "CORTEX-A5": "Arm Cortex-A5",
    "CORTEX-A7": "Arm Cortex-A7",
    "ARM926EJ-S": "ARM926EJ-S",
    "AVR8": "AVR8 (megaAVR / tinyAVR)",
    "AVR8X": "AVRxt (AVR-Dx / AVR-Ex / megaAVR-0 / tinyAVR-0/1/2)",
    "AVR8_XMEGA": "AVR XMEGA",
    "AVR8L": "AVR8L (Reduced-Core tinyAVR)",
    "RISCV64": "64-bit RISC-V (RV64GC)",
}


CSS = """\
:root {
  --bg: #0b0e14;
  --panel: #121722;
  --panel-alt: #171e2c;
  --border: #253047;
  --text: #e6edf7;
  --muted: #9aa7bd;
  --accent: #38bdf8;
  --accent-2: #34d399;
  --warn: #fbbf24;
  --code-bg: #080b10;
}
* { box-sizing: border-box; }
html, body {
  margin: 0;
  padding: 0;
  background: var(--bg);
  color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, Roboto, Helvetica, Arial, sans-serif;
  line-height: 1.6;
}
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
code, pre {
  font-family: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 0.9em;
}
code {
  background: var(--code-bg);
  border: 1px solid var(--border);
  padding: 0.12em 0.38em;
  border-radius: 4px;
}
pre {
  background: var(--code-bg);
  border: 1px solid var(--border);
  padding: 1rem 1.15rem;
  border-radius: 8px;
  overflow-x: auto;
  line-height: 1.5;
}
pre code { border: 0; padding: 0; background: transparent; }
.wrap { max-width: 1180px; margin: 0 auto; padding: 0 1.25rem; }
header.top {
  border-bottom: 1px solid var(--border);
  background: rgba(11, 14, 20, 0.92);
  position: sticky;
  top: 0;
  z-index: 20;
  backdrop-filter: blur(8px);
}
.nav {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.8rem 1.25rem;
  padding: 0.85rem 0;
}
.brand {
  font-weight: 700;
  font-size: 1.05rem;
  color: var(--text);
  display: inline-flex;
  align-items: center;
  gap: 0.5rem;
}
.brand-dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: var(--accent-2);
  box-shadow: 0 0 10px var(--accent-2);
}
.nav-links {
  display: flex;
  flex-wrap: wrap;
  gap: 1rem;
  font-size: 0.93rem;
}
.nav-links a { color: var(--muted); }
.nav-links a:hover, .nav-links a.cta { color: var(--text); text-decoration: none; }
.nav-links a.cta {
  background: #1e293b;
  border: 1px solid var(--border);
  padding: 0.3rem 0.75rem;
  border-radius: 6px;
}
.hero {
  padding: 2.8rem 0 2rem;
  border-bottom: 1px solid var(--border);
}
.eyebrow {
  display: inline-block;
  font-size: 0.8rem;
  font-weight: 600;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--accent-2);
  margin-bottom: 0.5rem;
}
h1 {
  font-size: clamp(1.85rem, 3.4vw, 2.75rem);
  line-height: 1.18;
  margin: 0.2rem 0 0.9rem;
  letter-spacing: -0.02em;
}
h2 {
  font-size: 1.45rem;
  margin: 2.2rem 0 0.85rem;
  letter-spacing: -0.01em;
}
h3 { font-size: 1.08rem; margin: 1.1rem 0 0.45rem; }
.lead {
  font-size: 1.1rem;
  color: var(--muted);
  max-width: 880px;
  margin: 0 0 1.35rem;
}
.btns { display: flex; flex-wrap: wrap; gap: 0.75rem; margin: 1.2rem 0; }
.btn {
  display: inline-block;
  padding: 0.62rem 1.1rem;
  border-radius: 7px;
  font-weight: 600;
  font-size: 0.95rem;
  border: 1px solid var(--border);
  background: var(--panel);
  color: var(--text);
}
.btn.primary {
  background: var(--accent);
  color: #06121d;
  border-color: var(--accent);
}
.btn:hover { text-decoration: none; filter: brightness(1.08); }
.stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
  gap: 0.85rem;
  margin: 1.6rem 0 0.6rem;
}
.stat {
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: 9px;
  padding: 0.95rem 1.05rem;
}
.stat strong {
  display: block;
  font-size: 1.55rem;
  color: var(--accent-2);
  line-height: 1.2;
}
.stat span { font-size: 0.86rem; color: var(--muted); }
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(290px, 1fr));
  gap: 1rem;
  margin: 1rem 0 2rem;
}
.card {
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 1.1rem 1.15rem;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
}
.card:hover { border-color: var(--accent); }
.card h3 { margin-top: 0; }
.card p { color: var(--muted); font-size: 0.92rem; margin: 0.35rem 0 0.8rem; }
.meta-row {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
  font-size: 0.78rem;
}
.pill {
  background: var(--panel-alt);
  border: 1px solid var(--border);
  color: var(--muted);
  padding: 0.14rem 0.5rem;
  border-radius: 999px;
}
.pill.silicon { color: var(--accent-2); border-color: rgba(52, 211, 153, 0.4); }
.media-showcase {
  margin: 1.6rem 0;
  border: 1px solid var(--border);
  border-radius: 10px;
  overflow: hidden;
  background: var(--code-bg);
}
.media-showcase img { display: block; width: 100%; height: auto; }
.media-caption {
  padding: 0.75rem 1rem;
  font-size: 0.86rem;
  color: var(--muted);
  border-top: 1px solid var(--border);
  background: var(--panel);
}
.board-hero {
  display: grid;
  grid-template-columns: minmax(260px, 420px) 1fr;
  gap: 1.6rem;
  align-items: start;
  margin: 1.4rem 0 2rem;
}
@media (max-width: 800px) {
  .board-hero { grid-template-columns: 1fr; }
}
.board-preview {
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 1.1rem;
  text-align: center;
}
.board-preview img {
  max-width: 100%;
  max-height: 360px;
  width: auto;
  height: auto;
}
.board-thumb {
  height: 120px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--code-bg);
  border: 1px solid var(--border);
  border-radius: 7px;
  padding: 0.5rem;
  margin-bottom: 0.75rem;
}
.board-thumb img { max-width: 100%; max-height: 104px; object-fit: contain; }
table {
  width: 100%;
  border-collapse: collapse;
  margin: 1rem 0 2rem;
  font-size: 0.92rem;
}
th, td {
  text-align: left;
  padding: 0.6rem 0.75rem;
  border-bottom: 1px solid var(--border);
}
th {
  background: var(--panel);
  color: var(--text);
  font-weight: 600;
}
tr:hover td { background: rgba(255, 255, 255, 0.02); }
.search-box {
  width: 100%;
  max-width: 520px;
  padding: 0.65rem 0.9rem;
  border-radius: 7px;
  border: 1px solid var(--border);
  background: var(--panel);
  color: var(--text);
  font-size: 0.96rem;
  margin: 0.5rem 0 1.2rem;
}
.breadcrumbs {
  font-size: 0.86rem;
  color: var(--muted);
  padding: 1.1rem 0 0;
}
footer {
  border-top: 1px solid var(--border);
  margin-top: 3rem;
  padding: 2rem 0 2.6rem;
  color: var(--muted);
  font-size: 0.85rem;
}
"""


def esc(val: Any) -> str:
    return html.escape(str(val if val is not None else ""), quote=True)


def chip_matches_family(chip: dict[str, Any], page: dict[str, Any]) -> bool:
    archs = page.get("archs") or set()
    if archs and chip.get("arch") not in archs:
        return False
    prefixes = page.get("family_prefixes")
    if prefixes:
        fam = str(chip.get("family", "")).upper()
        dev = str(chip.get("device", "")).upper()
        return any(fam.startswith(p) or dev.startswith(p) or dev.startswith("AT" + p) for p in prefixes)
    return bool(archs)


def classify_board_family(board: dict[str, Any], chip_by_dev: dict[str, dict[str, Any]]) -> str:
    dev = str(board.get("device", "")).lower()
    dev_up = dev.upper()
    cat = str(board.get("category", "")).lower()
    chip = chip_by_dev.get(dev)
    arch = chip.get("arch", "") if chip else ""

    if arch == "33Axxx" or dev_up.startswith(("DSPIC33A", "PIC32AK")):
        return "dspic33a-pic32ak"
    if arch in {"16Exxx", "18xxxx"} or dev_up.startswith(("PIC16", "PIC18")) or cat in {"pic16", "pic18"}:
        return "pic16-pic18"
    if arch in {"24xxxx", "30xxxx", "33xxxx"} or dev_up.startswith(("PIC24", "DSPIC30", "DSPIC33")):
        return "pic24-dspic33"
    if arch == "MIPS" or dev_up.startswith(("PIC32MX", "PIC32MZ", "PIC32MK", "PIC32MM")):
        return "pic32-mips"
    if arch == "RISCV64" or "POLARFIRE" in dev_up or "MPFS" in dev_up or "PIC64" in dev_up or "riscv" in cat:
        return "polarfire-pic64-riscv"
    if arch in {"AVR8", "AVR8X", "AVR8L", "AVR8_XMEGA"} or dev_up.startswith(("ATMEGA", "ATTINY", "AVR", "ATXMEGA")) or "avr" in cat:
        return "avr-curiosity-nano"
    if dev_up.startswith(("PIC32C", "PIC32WM", "WBZ")):
        return "pic32cm-pic32c"
    return "sam-arm"


def render_shell(
    *,
    base_url: str,
    rel_root: str,
    canonical_path: str,
    title: str,
    description: str,
    keywords: str,
    body_html: str,
    json_ld: list[dict[str, Any]] | None = None,
) -> str:
    canonical = f"{base_url.rstrip('/')}/{canonical_path.lstrip('/')}"
    og_img = f"{base_url.rstrip('/')}/media/workspace.png"
    ld_blocks = ""
    if json_ld:
        for item in json_ld:
            ld_blocks += (
                '<script type="application/ld+json">'
                + json.dumps(item, ensure_ascii=False)
                + "</script>\n"
            )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{esc(title)}</title>
  <meta name="description" content="{esc(description)}">
  <meta name="keywords" content="{esc(keywords)}">
  <link rel="canonical" href="{esc(canonical)}">
  <meta property="og:type" content="website">
  <meta property="og:site_name" content="Peripheral Pretender">
  <meta property="og:title" content="{esc(title)}">
  <meta property="og:description" content="{esc(description)}">
  <meta property="og:url" content="{esc(canonical)}">
  <meta property="og:image" content="{esc(og_img)}">
  <meta name="twitter:card" content="summary_large_image">
  <meta name="twitter:title" content="{esc(title)}">
  <meta name="twitter:description" content="{esc(description)}">
  <meta name="twitter:image" content="{esc(og_img)}">
  <link rel="stylesheet" href="{rel_root}assets/style.css">
  {ld_blocks}
</head>
<body>
  <header class="top">
    <div class="wrap nav">
      <a class="brand" href="{rel_root}"><span class="brand-dot"></span>Peripheral Pretender</a>
      <nav class="nav-links" aria-label="Primary">
        <a href="{rel_root}#families">MCU Simulators</a>
        <a href="{rel_root}boards/">840 Dev Boards</a>
        <a href="{rel_root}simulators/mikroe-click-boards/">149 Click Boards</a>
        <a href="{rel_root}chips/">3,196 Chips</a>
        <a href="{rel_root}simulators/mplab-vscode-ci/">MPLAB &amp; VS Code</a>
        <a class="cta" href="{REPO_URL}">GitHub &rarr;</a>
      </nav>
    </div>
  </header>
  <main class="wrap">
{body_html}
  </main>
  <footer>
    <div class="wrap">
      <p><strong>Peripheral Pretender</strong> &mdash; open-source Microchip MCU simulator, firmware emulator, and digital twin (<a href="{REPO_URL}">GitHub repository</a> &middot; <a href="{RELEASES_URL}">VS Code VSIX Releases</a> &middot; MITNC-1.0 License).</p>
      <p>Personal open-source project by Clifford Swartz. Not affiliated with, sponsored by, or endorsed by Microchip Technology Inc., MikroElektronika, Antmicro, or the QEMU Project. Product names, part numbers, and board artwork belong to their respective owners and identify simulated hardware.</p>
    </div>
  </footer>
</body>
</html>
"""


def build_site(out_dir: Path, base_url: str) -> dict[str, int]:
    if out_dir.exists():
        shutil.rmtree(out_dir)
    (out_dir / "assets").mkdir(parents=True, exist_ok=True)
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")
    (out_dir / "assets" / "style.css").write_text(CSS, encoding="utf-8")

    # Copy hero GIFs / workspace screenshot
    media_src = ROOT / "docs" / "media"
    media_dst = out_dir / "media"
    media_dst.mkdir(parents=True, exist_ok=True)
    for fname in ("bench.gif", "faults.gif", "replay.gif", "workspace.png"):
        src = media_src / fname
        if src.is_file():
            shutil.copy2(src, media_dst / fname)

    # Load primary-source catalogs
    chips_doc = json.loads((ROOT / "catalog" / "chips-renode-verified.json").read_text(encoding="utf-8"))
    silicon_count = int(chips_doc["summary"].get("renode_117_verified_pass", 3196))
    chip_by_dev = {str(c["device"]).lower(): c for c in chips_doc["chips"]}

    devtools_doc = yaml.safe_load((ROOT / "catalog" / "devtools.yaml").read_text(encoding="utf-8"))
    kit_by_id = {str(k["kit"]).lower(): k for k in devtools_doc.get("kits", [])}

    clicks_doc: dict[str, dict[str, Any]] = json.loads(
        (ROOT / "catalog" / "clicks_catalog.json").read_text(encoding="utf-8")
    )

    # Load all 840 live board descriptors + copy board SVGs/PNGs
    boards: list[dict[str, Any]] = []
    board_img_dst = out_dir / "assets" / "boards"
    board_img_dst.mkdir(parents=True, exist_ok=True)

    for bjson in sorted((ROOT / "tools" / "pp_web" / "boards").glob("*/board.json")):
        bdir = bjson.parent
        bid = bdir.name
        data = json.loads(bjson.read_text(encoding="utf-8"))
        data["slug"] = bid
        kit_meta = kit_by_id.get(bid.lower(), {})
        dev = str(data.get("device") or kit_meta.get("device") or "").upper()
        data["device_upper"] = dev
        chip = chip_by_dev.get(dev.lower(), {})
        data["core_label"] = (
            kit_meta.get("core")
            or ARCH_LABELS.get(chip.get("arch", ""), "")
            or chip.get("arch", "")
            or data.get("category", "MCU")
        )
        data["pack_name"] = kit_meta.get("pack") or chip.get("pack") or ""
        fid = data.get("fidelity")
        data["fidelity_level"] = fid.get("level", "atdf") if isinstance(fid, dict) else "atdf"
        data["fidelity_note"] = fid.get("checked", "") if isinstance(fid, dict) else ""
        data["family_slug"] = classify_board_family(data, chip_by_dev)

        img_name = data.get("image", "")
        img_rel = ""
        if img_name and (bdir / img_name).is_file():
            ext = Path(img_name).suffix.lower()
            out_img_name = f"{bid}{ext}"
            shutil.copy2(bdir / img_name, board_img_dst / out_img_name)
            img_rel = f"assets/boards/{out_img_name}"
        data["img_rel"] = img_rel
        boards.append(data)

    boards_by_family: dict[str, list[dict[str, Any]]] = {}
    for b in boards:
        boards_by_family.setdefault(b["family_slug"], []).append(b)
    for fam_boards in boards_by_family.values():
        fam_boards.sort(key=lambda x: (0 if x["fidelity_level"] == "silicon" else 1, x.get("name", "")))

    family_by_slug = {p["slug"]: p for p in FAMILY_PAGES}
    sitemap_paths: list[str] = [""]

    # 1. Build 10 Architecture / Topic Landing Pages
    for page in FAMILY_PAGES:
        slug = page["slug"]
        p_dir = out_dir / "simulators" / slug
        p_dir.mkdir(parents=True, exist_ok=True)
        rel_root = "../../"
        cpath = f"simulators/{slug}/"
        sitemap_paths.append(cpath)

        matched_chips = [
            c for c in chips_doc["chips"]
            if chip_matches_family(c, page)
        ]
        fam_boards = boards_by_family.get(slug, [])

        highlights_html = "\n".join(f"<li>{esc(h)}</li>" for h in page["highlights"])

        extra_section = ""
        if page.get("is_clicks"):
            rows = []
            for cid, cinfo in sorted(
                clicks_doc.items(),
                key=lambda kv: (0 if kv[1].get("renode_modeled") else 1, kv[1].get("name", kv[0])),
            ):
                badge = (
                    '<span class="pill silicon">Behavioral IC Model</span>'
                    if cinfo.get("renode_modeled")
                    else '<span class="pill">Catalog / DTS</span>'
                )
                rows.append(
                    f"<tr><td><strong>{esc(cinfo.get('name', cid))}</strong><br><code>{esc(cid)}</code></td>"
                    f"<td><code>{esc(cinfo.get('chip', ''))}</code></td>"
                    f"<td>{esc(cinfo.get('bus', ''))}</td>"
                    f"<td>{badge}</td>"
                    f"<td>{esc(cinfo.get('description', ''))}</td></tr>"
                )
            extra_section = f"""
            <h2>All {len(clicks_doc)} Supported MikroE Click Boards</h2>
            <input class="search-box" type="search" id="q" placeholder="Filter Clicks by name, IC (MCP9808, SSD1351, MCP2518FD), or bus..." oninput="filterRows()">
            <table id="tbl">
              <thead><tr><th>Click Board</th><th>IC / Silicon</th><th>Bus</th><th>Tier</th><th>Description</th></tr></thead>
              <tbody>{''.join(rows)}</tbody>
            </table>
            <script>
            function filterRows() {{
              const q = document.getElementById('q').value.toLowerCase();
              for (const tr of document.querySelectorAll('#tbl tbody tr')) {{
                tr.style.display = tr.textContent.toLowerCase().includes(q) ? '' : 'none';
              }}
            }}
            </script>
            """
        else:
            if fam_boards:
                cards = []
                for b in fam_boards[:24]:
                    thumb = (
                        f'<div class="board-thumb"><img src="{rel_root}{esc(b["img_rel"])}" alt="{esc(b.get("name",""))}" loading="lazy"></div>'
                        if b["img_rel"] else ""
                    )
                    fid_pill = (
                        '<span class="pill silicon">Silicon-probed</span>'
                        if b["fidelity_level"] == "silicon"
                        else '<span class="pill">Renode 1.17</span>'
                    )
                    cards.append(
                        f'<a class="card" href="{rel_root}boards/{esc(b["slug"])}/">'
                        f'<div>{thumb}<h3>{esc(b.get("name", b["slug"]))}</h3>'
                        f'<p>MCU: <code>{esc(b["device_upper"])}</code> &middot; {esc(b["core_label"])}</p></div>'
                        f'<div class="meta-row">{fid_pill}<span class="pill">{esc(b["slug"].upper())}</span></div>'
                        f"</a>"
                    )
                more_link = (
                    f'<p><a class="btn" href="{rel_root}boards/">Browse all {len(fam_boards)} {esc(page["short"])} boards &amp; 840 total kits &rarr;</a></p>'
                )
                extra_section += f"<h2>Simulated {esc(page['short'])} Development Boards ({len(fam_boards)})</h2><div class='grid'>{''.join(cards)}</div>{more_link}"

            if matched_chips:
                packs_map: dict[str, list[str]] = {}
                for c in matched_chips:
                    packs_map.setdefault(c.get("pack", "Microchip_DFP"), []).append(str(c["device"]).upper())
                pack_rows = []
                for pk, devs in sorted(packs_map.items(), key=lambda kv: (-len(kv[1]), kv[0])):
                    sample = ", ".join(devs[:10]) + (f" (+{len(devs) - 10} more)" if len(devs) > 10 else "")
                    pack_rows.append(
                        f"<tr><td><code>{esc(pk)}</code></td><td><strong>{len(devs)}</strong></td><td>{esc(sample)}</td></tr>"
                    )
                extra_section += f"""
                <h2>Verified {esc(page['short'])} Device Packs ({len(matched_chips)} Silicon Parts)</h2>
                <table>
                  <thead><tr><th>Microchip DFP</th><th>Parts</th><th>Example Simulated Devices</th></tr></thead>
                  <tbody>{''.join(pack_rows)}</tbody>
                </table>
                """

        sample_board_id = fam_boards[0]["slug"] if fam_boards else "ev15n46a"
        body = f"""
        <div class="breadcrumbs"><a href="{rel_root}">Home</a> / <a href="{rel_root}#families">MCU Simulators</a> / {esc(page['short'])}</div>
        <section class="hero">
          <span class="eyebrow">Open-Source Microchip Hardware Simulator</span>
          <h1>{esc(page['h1'])}</h1>
          <p class="lead">{esc(page['lead'])}</p>
          <div class="btns">
            <a class="btn primary" href="{REPO_URL}">View on GitHub</a>
            <a class="btn" href="{RELEASES_URL}">Download VS Code Extension (.vsix)</a>
            <a class="btn" href="{rel_root}boards/">Browse 840 Boards</a>
          </div>
          <p><strong>Engine:</strong> {esc(page['engine'])}<br>
             <strong>Toolchains:</strong> {esc(page['toolchains'])}</p>
        </section>

        <section>
          <h2>What Works Out of the Box</h2>
          <ul>{highlights_html}</ul>
          <h2>Quick Start</h2>
          <pre><code>git clone {REPO_URL}.git
cd peripheral-pretender
python -m pip install -r requirements.txt
python -m tools.pp_web --port 8478 --board {esc(sample_board_id)}</code></pre>
        </section>
        {extra_section}
        """

        ld = [
            {
                "@context": "https://schema.org",
                "@type": "BreadcrumbList",
                "itemListElement": [
                    {"@type": "ListItem", "position": 1, "name": "Peripheral Pretender", "item": f"{base_url}/"},
                    {"@type": "ListItem", "position": 2, "name": page["short"], "item": f"{base_url}/{cpath}"},
                ],
            },
            {
                "@context": "https://schema.org",
                "@type": "SoftwareApplication",
                "name": f"Peripheral Pretender — {page['h1']}",
                "applicationCategory": "DeveloperApplication",
                "operatingSystem": "Windows, Linux",
                "license": f"{REPO_URL}/blob/main/LICENSE",
                "url": f"{base_url}/{cpath}",
                "downloadUrl": RELEASES_URL,
                "description": page["description"],
                "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
            },
        ]
        (p_dir / "index.html").write_text(
            render_shell(
                base_url=base_url,
                rel_root=rel_root,
                canonical_path=cpath,
                title=page["title"],
                description=page["description"],
                keywords=page["keywords"],
                body_html=body,
                json_ld=ld,
            ),
            encoding="utf-8",
        )

    # 2. Build All 840 Individual Board Pages + /boards/ Directory
    boards_dir = out_dir / "boards"
    boards_dir.mkdir(parents=True, exist_ok=True)
    sitemap_paths.append("boards/")

    board_index_rows = []
    for b in sorted(boards, key=lambda x: (0 if x["fidelity_level"] == "silicon" else 1, x.get("name", ""))):
        bid = b["slug"]
        bname = b.get("name", bid.upper())
        dev = b["device_upper"] or "Microchip MCU"
        part = b.get("part") or bid.upper()
        vendor = b.get("vendor") or "Microchip"
        fam_page = family_by_slug[b["family_slug"]]

        fid_badge = (
            '<span class="pill silicon">Silicon-probed</span>'
            if b["fidelity_level"] == "silicon"
            else '<span class="pill">Live Renode 1.17</span>'
        )
        board_index_rows.append(
            f'<tr><td><a href="{esc(bid)}/"><strong>{esc(bname)}</strong></a><br><code>{esc(bid)}</code></td>'
            f"<td><code>{esc(dev)}</code></td>"
            f"<td>{esc(b['core_label'])}</td>"
            f"<td>{esc(vendor)}</td>"
            f"<td>{fid_badge}</td></tr>"
        )

        # Individual board page
        b_out = boards_dir / bid
        b_out.mkdir(parents=True, exist_ok=True)
        rel_root = "../../"
        cpath = f"boards/{bid}/"
        sitemap_paths.append(cpath)

        title = f"{bname} Simulator & Emulator ({dev}) | Peripheral Pretender"
        desc = (
            f"Simulate the {bname} ({part}) with {dev} ({b['core_label']}) in Peripheral Pretender. "
            f"Run unmodified MPLAB / GCC / XC firmware on Renode 1.17 & QEMU with live board view, "
            f"logic analyzer, SPICE co-simulation, fault injection, VS Code GDB & MCP."
        )
        kw = f"{bname} simulator, {part} simulator, {dev} simulator, {dev} emulator, Microchip {part} digital twin"

        img_html = (
            f'<div class="board-preview"><img src="{rel_root}{esc(b["img_rel"])}" alt="{esc(bname)} interactive simulator board view"></div>'
            if b["img_rel"]
            else '<div class="board-preview"><p>Headless &amp; schematic board view</p></div>'
        )

        size_mm = b.get("size_mm")
        dims_str = f"{size_mm[0]:.1f} mm × {size_mm[1]:.1f} mm" if isinstance(size_mm, list) and len(size_mm) == 2 else "Standard module"
        leds_cnt = len(b.get("leds") or [])
        btns_cnt = len(b.get("buttons") or [])
        hdrs = b.get("pin_headers") or b.get("headers") or []
        hdr_names = ", ".join(str(h.get("name") or h.get("id") or "") for h in hdrs if isinstance(h, dict)) or "Package & expansion pads"
        vcom = b.get("vcom") or "UART Virtual COM"
        engine_str = "Renode 1.17 + pp-qemu 11.1 (cycle-deterministic)" if b.get("machine") else "MIT Renode 1.17 + on-demand DFP compiler"

        siblings = [s for s in boards_by_family.get(b["family_slug"], []) if s["slug"] != bid][:6]
        sib_links = "".join(
            f'<li><a href="{rel_root}boards/{esc(s["slug"])}/">{esc(s.get("name", s["slug"]))}</a> (<code>{esc(s["device_upper"])}</code>)</li>'
            for s in siblings
        )

        b_body = f"""
        <div class="breadcrumbs">
          <a href="{rel_root}">Home</a> /
          <a href="{rel_root}boards/">Boards</a> /
          <a href="{rel_root}simulators/{esc(fam_page['slug'])}/">{esc(fam_page['short'])}</a> /
          {esc(bname)}
        </div>
        <h1>{esc(bname)} Simulator &amp; Digital Twin</h1>
        <p class="lead">Run unmodified <code>{esc(dev)}</code> firmware ELF binaries on a virtual <strong>{esc(bname)}</strong> (<code>{esc(part)}</code>) — complete with interactive board view, UART console, zoomable logic-analyzer timeline, MikroE Click expansion, fault injection, and VS Code GDB debugging.</p>

        <div class="board-hero">
          {img_html}
          <div>
            <table>
              <tbody>
                <tr><th>Board / Kit</th><td>{esc(bname)} (<code>{esc(bid)}</code>)</td></tr>
                <tr><th>Microcontroller</th><td><code>{esc(dev)}</code></td></tr>
                <tr><th>CPU Architecture</th><td>{esc(b['core_label'])} (<a href="{rel_root}simulators/{esc(fam_page['slug'])}/">{esc(fam_page['short'])} Simulator</a>)</td></tr>
                <tr><th>Device Pack (DFP)</th><td><code>{esc(b['pack_name'] or 'Auto-fetched on boot')}</code></td></tr>
                <tr><th>Simulation Engine</th><td>{esc(engine_str)}</td></tr>
                <tr><th>Verification Tier</th><td>{fid_badge} {esc(b['fidelity_note'])}</td></tr>
                <tr><th>Virtual COM / Console</th><td><code>{esc(vcom)}</code></td></tr>
                <tr><th>Physical Board Scale</th><td>{esc(dims_str)} ({leds_cnt} LEDs, {btns_cnt} buttons modeled)</td></tr>
                <tr><th>Headers &amp; Buses</th><td>{esc(hdr_names)}</td></tr>
              </tbody>
            </table>
          </div>
        </div>

        <h2>Boot This Board in 3 Commands</h2>
        <pre><code># Launch interactive Web Bench for {esc(bname)}
python -m tools.pp_web --port 8478 --board {esc(bid)}

# Or run your MPLAB / GCC firmware headlessly in CI
python -m tools.pp_renode.run --board {esc(bid)} --elf path/to/firmware.elf</code></pre>

        <h2>Drive from VS Code or an AI Assistant (MCP)</h2>
        <p>Install the <a href="{RELEASES_URL}">Peripheral Pretender VS Code extension</a> to open linked <strong>Circuit</strong>, <strong>PCB</strong>, and <strong>Simulation</strong> views with <code>F5</code> GDB source-level debugging, or connect <code>python -m tools.pp_mcp</code> to Claude Code / Cursor to add <code>{esc(bid)}</code>, wire MikroE Clicks, inject I2C/SPI/pad faults, and inspect bus timelines automatically.</p>

        <h2>Related {esc(fam_page['short'])} Simulated Boards</h2>
        <ul>{sib_links}</ul>
        """

        b_ld = [
            {
                "@context": "https://schema.org",
                "@type": "BreadcrumbList",
                "itemListElement": [
                    {"@type": "ListItem", "position": 1, "name": "Peripheral Pretender", "item": f"{base_url}/"},
                    {"@type": "ListItem", "position": 2, "name": "Boards", "item": f"{base_url}/boards/"},
                    {"@type": "ListItem", "position": 3, "name": bname, "item": f"{base_url}/{cpath}"},
                ],
            }
        ]
        (b_out / "index.html").write_text(
            render_shell(
                base_url=base_url,
                rel_root=rel_root,
                canonical_path=cpath,
                title=title,
                description=desc,
                keywords=kw,
                body_html=b_body,
                json_ld=b_ld,
            ),
            encoding="utf-8",
        )

    boards_index_body = f"""
    <div class="breadcrumbs"><a href="../">Home</a> / Development Boards</div>
    <section class="hero">
      <span class="eyebrow">840 Live Hardware Twins</span>
      <h1>Simulated Microchip &amp; Ecosystem Development Boards ({len(boards)})</h1>
      <p class="lead">Every board below boots directly in Peripheral Pretender — including Curiosity Nano, Curiosity Pro/Ultra, Xplained Pro/Mini/Nano, Explorer PIMs, PolarFire Icicle, and 101 ecosystem vendors (Arduino, Adafruit, SparkFun, MikroE, Digilent, Olimex, Seeed).</p>
      <input class="search-box" type="search" id="bq" placeholder="Search 840 boards by name, order code (EV15N46A, EV66E56A), MCU (SAMD21, PIC18F, dsPIC33, PIC32MZ)..." oninput="filterBoards()">
    </section>
    <table id="btbl">
      <thead><tr><th>Board Name &amp; ID</th><th>MCU</th><th>Architecture</th><th>Vendor</th><th>Fidelity</th></tr></thead>
      <tbody>{''.join(board_index_rows)}</tbody>
    </table>
    <script>
    function filterBoards() {{
      const q = document.getElementById('bq').value.toLowerCase();
      for (const tr of document.querySelectorAll('#btbl tbody tr')) {{
        tr.style.display = tr.textContent.toLowerCase().includes(q) ? '' : 'none';
      }}
    }}
    </script>
    """
    (boards_dir / "index.html").write_text(
        render_shell(
            base_url=base_url,
            rel_root="../",
            canonical_path="boards/",
            title="840 Simulated Microchip Development Boards (Curiosity, Xplained, Arduino) | Peripheral Pretender",
            description="Searchable catalog of all 840 Microchip and ecosystem development boards simulated in Peripheral Pretender across PIC16, PIC18, PIC24, dsPIC33, PIC32, SAM, AVR, and RISC-V.",
            keywords="Microchip Curiosity Nano simulator, Curiosity Pro simulator, Xplained Pro simulator, Microchip dev board emulator",
            body_html=boards_index_body,
        ),
        encoding="utf-8",
    )

    # 3. Build /chips/ Catalog Page (all 3,196 verified silicon parts grouped by DFP)
    chips_dir = out_dir / "chips"
    chips_dir.mkdir(parents=True, exist_ok=True)
    sitemap_paths.append("chips/")

    packs_grouped: dict[tuple[str, str], list[str]] = {}
    for c in chips_doc["chips"]:
        dev = str(c["device"])
        key = (c.get("pack", "Microchip_DFP"), c.get("arch", ""))
        packs_grouped.setdefault(key, []).append(dev.upper())

    chip_rows = []
    for (pk, arch), devs in sorted(packs_grouped.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        devs_sorted = sorted(devs)
        chip_rows.append(
            f"<tr><td><strong><code>{esc(pk)}</code></strong><br><span class='pill'>{esc(ARCH_LABELS.get(arch, arch))}</span></td>"
            f"<td><strong>{len(devs_sorted)}</strong></td>"
            f"<td><code>{'</code>, <code>'.join(esc(d) for d in devs_sorted)}</code></td></tr>"
        )

    chips_body = f"""
    <div class="breadcrumbs"><a href="../">Home</a> / Verified Silicon Matrix</div>
    <section class="hero">
      <span class="eyebrow">100.0% Active Silicon Coverage</span>
      <h1>All {silicon_count:,} Simulated Microchip Microcontrollers (20 CPU ISAs)</h1>
      <p class="lead">Every active Microchip MCU, DSC, and MPU part below compiles from official ATDF / EDC device packs and boots verified firmware in Peripheral Pretender on Renode 1.17 (+ 6 native <code>tlib</code> cores) and <code>pp-qemu</code>.</p>
      <input class="search-box" type="search" id="cq" placeholder="Search 3,196 part numbers (e.g. PIC16F877A, PIC18F47Q10, dsPIC33CK, PIC32CM, ATSAMD21G18A, AVR64EA48)..." oninput="filterChips()">
    </section>
    <table id="ctbl">
      <thead><tr><th>Device Pack &amp; ISA</th><th>Count</th><th>Simulated Part Numbers</th></tr></thead>
      <tbody>{''.join(chip_rows)}</tbody>
    </table>
    <script>
    function filterChips() {{
      const q = document.getElementById('cq').value.toLowerCase();
      for (const tr of document.querySelectorAll('#ctbl tbody tr')) {{
        tr.style.display = tr.textContent.toLowerCase().includes(q) ? '' : 'none';
      }}
    }}
    </script>
    """
    (chips_dir / "index.html").write_text(
        render_shell(
            base_url=base_url,
            rel_root="../",
            canonical_path="chips/",
            title=f"All {silicon_count:,} Simulated Microchip MCUs (PIC, AVR, SAM, PIC32, dsPIC) | Peripheral Pretender",
            description=f"Complete part-number matrix of {silicon_count:,} Microchip microcontrollers simulated by Peripheral Pretender across PIC16, PIC18, PIC24, dsPIC30F, dsPIC33, dsPIC33A, PIC32, SAM, AVR, and PolarFire/PIC64 RISC-V.",
            keywords="Microchip MCU simulator list, PIC simulator supported chips, dsPIC simulator supported devices, SAM simulator supported parts, AVR simulator chip list",
            body_html=chips_body,
        ),
        encoding="utf-8",
    )

    # 4. Build Home Page (index.html)
    fam_cards = []
    for page in FAMILY_PAGES:
        slug = page["slug"]
        cnt = len([
            c for c in chips_doc["chips"]
            if chip_matches_family(c, page)
        ])
        bcnt = len(boards_by_family.get(slug, []))
        pills = []
        if cnt:
            pills.append(f'<span class="pill silicon">{cnt} chips</span>')
        if bcnt:
            pills.append(f'<span class="pill">{bcnt} boards</span>')
        if page.get("is_clicks"):
            pills.append(f'<span class="pill silicon">{len(clicks_doc)} Clicks</span>')
        fam_cards.append(
            f'<a class="card" href="simulators/{esc(slug)}/">'
            f'<div><h3>{esc(page["short"])} Simulator</h3><p>{esc(page["lead"])}</p></div>'
            f'<div class="meta-row">{"".join(pills)}</div></a>'
        )

    featured_ids = ["ev15n46a", "ev81x90a", "ev66e56a", "curiosity-circuitpython", "ac164160", "dm320113"]
    board_map = {b["slug"]: b for b in boards}
    featured_boards = [board_map[i] for i in featured_ids if i in board_map]
    if len(featured_boards) < 6:
        for b in boards:
            if b not in featured_boards:
                featured_boards.append(b)
            if len(featured_boards) == 6:
                break

    feat_cards = []
    for b in featured_boards:
        thumb = (
            f'<div class="board-thumb"><img src="{esc(b["img_rel"])}" alt="{esc(b.get("name",""))}" loading="lazy"></div>'
            if b["img_rel"] else ""
        )
        fid_pill = (
            '<span class="pill silicon">Silicon-probed</span>'
            if b["fidelity_level"] == "silicon"
            else '<span class="pill">Renode 1.17</span>'
        )
        feat_cards.append(
            f'<a class="card" href="boards/{esc(b["slug"])}/">'
            f'<div>{thumb}<h3>{esc(b.get("name", b["slug"]))}</h3>'
            f'<p><code>{esc(b["device_upper"])}</code> &middot; {esc(b["core_label"])}</p></div>'
            f'<div class="meta-row">{fid_pill}<span class="pill">{esc(b["slug"].upper())}</span></div></a>'
        )

    home_body = f"""
    <section class="hero">
      <span class="eyebrow">Open-Source Hardware Simulator &amp; Digital Twin</span>
      <h1>Microchip MCU Simulator &amp; Emulator — Run Real Firmware Without the Board</h1>
      <p class="lead">Boot unmodified MPLAB, XC8/XC16/XC32, GCC, and CircuitPython ELF binaries across all <strong>{silicon_count:,} active Microchip microcontrollers</strong> (<code>PIC16</code>, <code>PIC18</code>, <code>PIC24</code>, <code>dsPIC33</code>, <code>dsPIC33A</code>, <code>PIC32</code>, <code>SAM</code>, <code>AVR</code>, <code>RISC-V</code>), <strong>{len(boards)} dev boards</strong>, and <strong>{len(clicks_doc)} MikroE Clicks</strong> — with live Gerber board views, lockstep <code>ngspice</code> analog co-sim, zoomable logic analyzer, fault injection, exact replay, VS Code <code>F5</code> debugging, and MCP.</p>
      <div class="btns">
        <a class="btn primary" href="{REPO_URL}">GitHub Repository</a>
        <a class="btn" href="{RELEASES_URL}">Install VS Code Extension (.vsix)</a>
        <a class="btn" href="boards/">Explore 840 Boards</a>
        <a class="btn" href="chips/">Search {silicon_count:,} Chips</a>
      </div>
      <div class="stats">
        <div class="stat"><strong>{silicon_count:,} / {silicon_count:,}</strong><span>Active Microchip MCUs (20 CPU ISAs)</span></div>
        <div class="stat"><strong>{len(boards)}</strong><span>Simulated Dev Boards (Curiosity, Xplained, Ecosystem)</span></div>
        <div class="stat"><strong>{len(clicks_doc)}</strong><span>MikroE Click Modules (38 Full IC Models)</span></div>
        <div class="stat"><strong>Renode + QEMU</strong><span>6 Native tlib Cores + Cycle-Exact Replay + ngspice</span></div>
      </div>
    </section>

    <div class="media-showcase">
      <img src="media/bench.gif" alt="PIC32CM MC00 Curiosity Pro simulator running unmodified MPLAB Harmony firmware with Rotary R Click and OLED C Click">
      <div class="media-caption">Unmodified MPLAB Harmony firmware running live on a virtual PIC32CM MC00 Curiosity Pro (<code>EV15N46A</code>): turning the Rotary R Click encoder triggers EIC interrupts and redraws the angle on an SSD1351 OLED C Click over SPI in real time.</div>
    </div>

    <section id="families">
      <h2>Microchip Architecture Simulators &amp; Capabilities</h2>
      <div class="grid">{''.join(fam_cards)}</div>
    </section>

    <section>
      <h2>Featured Silicon-Probed &amp; Popular Dev Boards</h2>
      <div class="grid">{''.join(feat_cards)}</div>
      <p><a class="btn" href="boards/">View all {len(boards)} simulated development boards &rarr;</a></p>
    </section>

    <section>
      <h2>Fault Injection &amp; Deterministic Replay</h2>
      <div class="media-showcase">
        <img src="media/faults.gif" alt="Injecting an I2C NACK fault on a Thermo 8 MCP9808 Click board in Peripheral Pretender" loading="lazy">
        <div class="media-caption">Break hardware on purpose: short any MCU pad to GND/VDD, make an I2C sensor NACK mid-poll, or stick SPI MISO, and inspect how your firmware recovers on the microsecond bus timeline.</div>
      </div>
      <h2>Why Engineers Use Peripheral Pretender</h2>
      <table>
        <thead><tr><th>Capability</th><th>Classroom 8-Bit Simulators (PICSimLab / Wokwi / simavr)</th><th>Peripheral Pretender</th></tr></thead>
        <tbody>
          <tr><td><strong>Microchip Silicon Coverage</strong></td><td>~33 classic 8-bit PICs or classic ATmega328P/2560 only; zero PIC32, SAM, dsPIC33A, or PIC64</td><td><strong>{silicon_count:,} / {silicon_count:,} (100%)</strong> active parts across all 20 CPU ISAs</td></tr>
          <tr><td><strong>Development Boards</strong></td><td>3–10 fixed bitmap boards, single-MCU limits</td><td><strong>{len(boards)} boards</strong> (physical-mm Gerber SVGs) + multi-MCU benches + bare TQFP/VQFN chips</td></tr>
          <tr><td><strong>Hardware Verification</strong></td><td>Hand-approximated registers</td><td>ATDF/EDC-generated + byte-for-byte silicon probe transcript verification</td></tr>
          <tr><td><strong>Analog &amp; Fault Testing</strong></td><td>Slider widgets only</td><td>Lockstep <code>ngspice</code> SPICE circuits + programmatic pad shorts, I2C NACKs &amp; stuck SPI lines</td></tr>
          <tr><td><strong>CI, VS Code &amp; AI Agents</strong></td><td>Desktop GUI / browser-only</td><td>Headless CLI/CI runner, linked VS Code Circuit/PCB/Sim workspace (<code>F5</code> GDB), and built-in MCP server</td></tr>
        </tbody>
      </table>
    </section>
    """

    home_ld = [
        {
            "@context": "https://schema.org",
            "@type": "SoftwareApplication",
            "name": "Peripheral Pretender",
            "alternateName": "Peripheral Pretender Microchip MCU Simulator & Digital Twin",
            "applicationCategory": "DeveloperApplication",
            "operatingSystem": "Windows, Linux",
            "license": f"{REPO_URL}/blob/main/LICENSE",
            "url": f"{base_url}/",
            "codeRepository": REPO_URL,
            "downloadUrl": RELEASES_URL,
            "author": {"@type": "Person", "name": "Clifford Swartz", "url": "https://github.com/Clifford-Swartz"},
            "description": (
                f"Open-source Microchip MCU simulator, firmware emulator, and board-level digital twin "
                f"covering {silicon_count} PIC16, PIC18, PIC24, dsPIC33, dsPIC33A, PIC32, SAM, AVR, and RISC-V parts "
                f"and {len(boards)} development boards on Renode 1.17 and QEMU 11.1."
            ),
            "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
        }
    ]

    (out_dir / "index.html").write_text(
        render_shell(
            base_url=base_url,
            rel_root="",
            canonical_path="",
            title="Peripheral Pretender — Open-Source Microchip MCU Simulator & Emulator (PIC, AVR, SAM, PIC32, dsPIC)",
            description=(
                f"Open-source Microchip microcontroller simulator, emulator & digital twin for all {silicon_count:,} "
                f"PIC16, PIC18, PIC24, dsPIC33, dsPIC33A, PIC32, SAMD21/SAME51, and AVR chips + {len(boards)} boards "
                f"and {len(clicks_doc)} MikroE Clicks on Renode 1.17 + QEMU + ngspice."
            ),
            keywords=(
                "Microchip simulator, Microchip emulator, PIC simulator, PIC16 simulator, PIC18 simulator, "
                "PIC24 simulator, dsPIC33 simulator, dsPIC33A simulator, PIC32 simulator, PIC32CM simulator, "
                "SAMD21 simulator, SAME51 simulator, AVR simulator, Curiosity Nano simulator, MPLAB VS Code simulator, "
                "MikroE Click simulator, Renode Microchip, Peripheral Pretender"
            ),
            body_html=home_body,
            json_ld=home_ld,
        ),
        encoding="utf-8",
    )

    # 5. 404.html, robots.txt, and sitemap.xml
    (out_dir / "404.html").write_text(
        render_shell(
            base_url=base_url,
            rel_root=f"{base_url.rstrip('/')}/",
            canonical_path="",
            title="Page Not Found | Peripheral Pretender",
            description="Explore all 840 simulated Microchip boards and 3,196 MCUs in Peripheral Pretender.",
            keywords="Peripheral Pretender, Microchip simulator",
            body_html=(
                '<section class="hero"><h1>404 — Board or Page Not Found</h1>'
                '<p class="lead">Jump straight to the full simulated hardware catalog:</p>'
                f'<div class="btns"><a class="btn primary" href="{base_url}/">Simulator Home</a>'
                f'<a class="btn" href="{base_url}/boards/">Browse 840 Boards</a>'
                f'<a class="btn" href="{base_url}/chips/">Search 3,196 Chips</a></div></section>'
            ),
        ),
        encoding="utf-8",
    )

    today = date.today().isoformat()
    url_entries = []
    for rel in sitemap_paths:
        loc = f"{base_url.rstrip('/')}/{rel}" if rel else f"{base_url.rstrip('/')}/"
        prio = "1.0" if rel == "" else ("0.9" if rel.startswith("simulators/") or rel in {"boards/", "chips/"} else "0.7")
        url_entries.append(
            f"  <url><loc>{esc(loc)}</loc><lastmod>{today}</lastmod><priority>{prio}</priority></url>"
        )
    sitemap_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(url_entries)
        + "\n</urlset>\n"
    )
    (out_dir / "sitemap.xml").write_text(sitemap_xml, encoding="utf-8")
    (out_dir / "robots.txt").write_text(
        "User-agent: ClaudeBot\nDisallow: /\n\n"
        "User-agent: Claude-Web\nDisallow: /\n\n"
        "User-agent: Claude-User\nDisallow: /\n\n"
        "User-agent: Claude-SearchBot\nDisallow: /\n\n"
        "User-agent: anthropic-ai\nDisallow: /\n\n"
        "User-agent: *\nAllow: /\n"
        f"Sitemap: {base_url.rstrip('/')}/sitemap.xml\n",
        encoding="utf-8",
    )

    return {
        "pages": len(sitemap_paths),
        "boards": len(boards),
        "chips": silicon_count,
        "clicks": len(clicks_doc),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Peripheral Pretender static catalog & SEO site.")
    parser.add_argument("--out", type=Path, default=ROOT / "build" / "site", help="Output directory")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="Canonical site base URL")
    args = parser.parse_args()
    stats = build_site(args.out.resolve(), args.base_url.rstrip("/"))
    print(
        f"Built static site at {args.out}: {stats['pages']} HTML pages "
        f"({stats['boards']} boards, {stats['chips']} chips, {stats['clicks']} Clicks) + sitemap.xml"
    )


if __name__ == "__main__":
    main()

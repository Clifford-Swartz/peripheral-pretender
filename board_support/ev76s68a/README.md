# SAM E51 Curiosity Nano — EV76S68A, PCBA R3

The first manifest-driven development board. Reuses the **exact ATSAME51J20A**
model already used by the PyKit board; this is not inferred family-wide support.
Board machine: `same51-cnano`. Firmware board: `same51_cnano`.

`manifest.json` records reviewed schematic facts and pins the Microchip user guide
DS70005432B and R3 design archive by URL and SHA-256. LED D200 is PA14, active low;
SW200 grounds PA15 and requires the MCU pull-up. VCOM is SERCOM5 PB16/PB17 mux C,
RXPO 1, IRQ 66. The external crystal is 32.768 kHz; no fast crystal is fitted.
The 56 header holes use the drill file's staggered centers. Castellated pads
alias their corresponding header pins. Debug, VBUS and regulator control
references are displayed without pretending to be simulated GPIOs.

## Generate and validate

From the repository root, after installing the normal Python dependencies:

```
python scripts/onboard_board.py board_support/ev76s68a/manifest.json --generate --qemu-out ../pp-qemu
python scripts/onboard_board.py board_support/ev76s68a/manifest.json --check --sources <download-dir> --validate-runtime --report <report.json>
```

The source directory contains `user-guide.pdf` and `design.zip`, downloaded from
the exact manifest URLs. Source verification also checks LED/button positions
against the archived pick/place file. Generated outputs are the QEMU facts
header, firmware board header/make fragment, and web board descriptor. Board C
wiring and firmware clock initialization remain reviewed implementations.
The generation template intentionally supports only this exact device/UART so
a different family cannot silently inherit incompatible wiring.

Build `hello`, `blinky`, and `uart_echo` using `firmware/hello/Makefile`, with
`BOARD=same51_cnano`, the pinned SAME51 DFP 3.9.267 and CMSIS 6.1.0. `CROSS`
can point to an Arm GNU-compatible toolchain (also tested with Zephyr SDK 0.17.4).
Then run:

```
python -m tools.pp_accept suite acceptance/same51_curiosity_nano.yaml --elves firmware/hello/build/same51_cnano --strict --json results.json
python -m pytest tests/web/test_same51_nano.py
```

The acceptance suite is project-authored: hello checks interrupt-driven UART and
exit; blinky checks 2 Hz and button-selected 8 Hz; echo checks UART RX and TX.
Every scenario requires zero unimplemented-access backlog. Strict mode rejects
missing ELFs and unchecked examples. QEMU also has `same51-cnano-test` for device
identity and the button's pull-up/pressed/released states.

## Artwork

Extract the design archive and its Gerbers ZIP. Install `gerbonara==1.6.3`, then
run `python board_support/ev76s68a/render_art.py <gerber-directory>`.
Copper, solder mask, silkscreen and drill geometry come from official Gerbers;
part bodies are illustrative, positioned from pick/place. The viewport uses the
documented rectangular 83.82 by 20.32 mm board envelope.

## Support boundary

Tested: project firmware, GPIO LED/button, UART, SysTick, board crystal, visible
header wiring and a 3.3 V voltmeter connection in the editor. Existing SAME51
peripheral implementations remain available, with their existing limitations.
An overlay entry is not evidence that every peripheral mode works.

Not validated: physical board comparison, the full Microchip example suite, or
all peripheral modes. nEDBG firmware/USB debug transport, DGI, adjustable
regulator and power sequencing are not emulated; the rail is fixed at 3.3 V.

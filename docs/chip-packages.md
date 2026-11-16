# Bare chips and packages

The **Chips and packages** palette contains the package options for the four
devices already modelled. These are independent MCU machines, not development
board pictures with their components hidden.

| Device | Package views | QEMU machine | Diagnostic serial0 |
|---|---|---|---|
| PIC32CM1216MC00048 | TQFP48, VQFN48 | `pic32cm1216mc00048-chip` | SERCOM0 |
| PIC32CM5164JH01100 | TQFP100 | `pic32cm5164jh01100-chip` | SERCOM4 |
| AVR64EA48 | TQFP48, VQFN48 | `avr64ea48-chip` | USART1 |
| ATSAME51J20A | TQFP64, VQFN64 | `atsame51j20a-chip` | SERCOM3 |

Temperature grades, wettable-flank finishes and tray/reel options do not create
different pin maps. Other memory sizes and pin-count siblings are not included.

Add a package, wire its numbered pins to bench parts, then upload an ELF built
for that exact MCU. GPIO pins reach the same PORT/ADC/peripheral models the
development boards use. The timeline, faults and deterministic inputs work on
the bare machines. Existing development-board examples remain available.

## Electrical boundary

Bare targets have no board LEDs, switches, pull-ups, debugger data gateway,
Click sockets, attached sensors, QSPI flash, USB-host console or bootloader
vector fix-up. Internal MCU circuitry and model limitations are unchanged.

External clocks default to absent (0 Hz). **Chip setup** sets their input
frequencies and, on Arm, the analog supply; applying settings restarts the
firmware. These settings are saved with the workspace. The diagnostic serial
transport is explicit and is not an on-board debugger.

Power, reset, debug, oscillator and EP terminals can be wired as distinct circuit
nodes. They are **not GPIO aliases or ideal voltage sources**. Their wiring does
not currently gate CPU power, assert reset, implement SWD/UPDI, or generate an
oscillator clock. Use Chip setup for modeled external clocks and supply. The
AVR model retains its existing supply assumptions. Mixed supply domains in one
bench are not yet modeled independently by the DC solver.

QFN exposed pads are shown separately as EP; they are never silently shorted
to a ground rail. Follow the referenced datasheet for their PCB connection.
The view has nominal body dimensions and pitch, with expanded space for labels;
it is a wiring illustration, **not a manufacturing footprint**.

## Pin-map provenance and regeneration

`tools/pp_web/chips/catalog.json` is the reviewed source. It records the device
pack version, ATDF hash, datasheet reference, physical pin order, package body
size and pitch. The AVR pin map comes from AVR-Ex DFP 2.11.221; the old generated
device description has incomplete package variant metadata. The shared TQFP /
VQFN numbered map is checked against DS40002443A §2.4. Other device sources and
datasheet URLs are recorded alongside their maps.

Run `python scripts/build_chip_packages.py` to regenerate the seven board-view
definitions and SVGs. Do not hand-edit generated views. Tests check regeneration,
pin counts and known pin numbers, wiring to GPIO, special-terminal isolation,
configuration validation/persistence, and the live QOM tree of all four bare
machines. Rebuild QEMU with patch 0086 before using these targets.

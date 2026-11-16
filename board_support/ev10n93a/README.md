# PIC32CM MC00 Curiosity Nano — EV10N93A, PCBA R2

Machine `pic32cm-mc00-cnano`, firmware board `pic32cm_mc00_cnano`, exact
PIC32CM1216MC00032-I/PT (TQFP32). This adds a new device descriptor and SoC,
not an alias for the existing 48-pin MCU. The manifest pins DS70005445A and
the R2 design archive by URL and SHA-256.

## Reviewed wiring

- D200: yellow LED on PA23, active low. SW200: PA22 to ground, internal pull-up.
- nEDBG UART: SERCOM1 PA00 TX/PAD0, PA01 RX/PAD1, mux D, IRQ 10.
- XC200 is present in the design but **disconnected by default**: J207/J208
  are normally open, leaving PA00/PA01 for UART. External clock inputs are 0 Hz.
- Header J200 has 34 pins with staggered drill centers and castellated aliases.
  R2 fixes the DBG0/DBG2 swap: pin 6 is PA22, pin 31 is PA31. Follow the R2
  schematic rather than the older pinout figure's DBG2 label.
- Board viewport: 55.88 by 20.32 mm. Artwork uses official copper, mask, silk
  and drill geometry; component bodies are illustrative at pick/place centers.
- The simulated target rail is fixed at 3.3 V. VBUS, reset, ID and regulator
  control references do not pretend to be target GPIOs.

## Exact-device comparison and evidence

The pinned PIC32CM-MC DFP 1.4.67 describes the same Cortex-M0+ architecture,
128 KiB flash, 16 KiB RAM, interrupt map and peripheral IP IDs/versions as the
48-pin PIC32CM1216MC00048. Differences include DSU DID 0x11070100 (48-pin:
0x11070106), one PORT bank instead of two, fewer pads and timer output counts.
The onboarding report records instance parameter differences rather than
declaring family-wide compatibility. The SoC uses the exact generated tables.

Reset/calibration rows inherited from the established MC00 reference model
remain assumptions for this 32-pin device, with provenance in its profile.
They have not been measured on an EV10N93A. Serial data is synthetic.

## Reproduce

Install the pinned DFP and CMSIS 6.1.0. Generate **all five** device ATDFs together
as described in `generator/README.md`; the new device belongs at the end of the
existing canonical sequence. Then:

```
python scripts/onboard_board.py board_support/ev10n93a/manifest.json --generate --qemu-out ../pp-qemu
python scripts/onboard_board.py board_support/ev10n93a/manifest.json --check --sources <downloads> --validate-runtime --report report.json
```

Downloads are `user-guide.pdf` and `design.zip` from the manifest URLs. Source
verification checks both hashes and LED/button pick/place positions. Generate
the artwork with `render_art.py <extracted-Gerbers_R2-directory>` and
`gerbonara==1.6.3`.

Build `hello`, `blinky`, `uart_echo` with `BOARD=pic32cm_mc00_cnano` in
`firmware/hello`. Run the project-authored acceptance suite:

```
python -m tools.pp_accept suite acceptance/mc00_curiosity_nano.yaml --elves firmware/hello/build/pic32cm_mc00_cnano --strict --json results.json
python -m pytest tests/web/test_mc00_nano.py tests/generator/test_mc32.py
```

Hello requires correct identity/clock reads and interrupt-driven UART; blinky
requires LED transitions and a button-selected speed change; echo checks UART
RX/TX. All require zero unimplemented-access backlog. QEMU has separate identity
and button wiring checks in `mc00-cnano-test`.

## Pipeline fixes exercised here

Single-bank PORT generation keeps `GROUP[0]` in reset and alias keys. Live
sessions discover available PORT properties before polling, so absence of PORT B
does not stop all pin updates. An invalid bench bank raises an explicit error.
The manifest generator now supports this reviewed MC00/SERCOM1 arrangement as
well as the E51 Nano; other device/UART templates still require explicit work.

Not validated: physical comparison, the full vendor example suite, every
peripheral mode, or crystal solder-bridge reconfiguration. nEDBG USB/debug
firmware, DGI and adjustable regulator/power sequencing are outside this model.

# Twin vs. instruments (2026-11-10)

Found while wiring a Saleae logic analyzer and sigrok into a twin-vs-silicon workflow, so that the bench
can compare what the twin's pins do with what a real board's wires do. Tools: `tools/instruments/`.

## Tools

- **Saleae Logic 2** (2.4.48 checked) with `pip install logic2-automation`. Run it as
  `Logic.exe --automation` with `ELECTRON_RUN_AS_NODE` unset (VS Code's shell sets it, and Logic then
  starts as plain Node: "bad option: --automation"). `Manager.launch()` fails from a sandboxed shell
  (AssignProcessToJobObject denied); start Logic yourself and `Manager.connect(port=10430)`.
  - Simulated devices: F4241 Logic Pro 16, F4243 Logic 8, F4244 Logic Pro 8. They exercise the API
    (capture, analyzers, exports, .sal save and reload) but their data is noise, so decoded SPI/I2C/UART
    on them proves nothing. Decode tests need .sal captures of known traffic from real hardware.
  - Sample rates must be an exact (digital, analog) pair the device allows; `InvalidRequestError` lists
    them. `tools/instruments/saleae_export.py`: `nearest_sample_rates()` picks the nearest allowed
    pair from that error's text or a list of pairs (unit-tested without a Saleae).
  - Logic 2 cannot import data and calls .sal undocumented and unstable, so the twin is compared
    with Saleae's documented binary export: `saleae_export.read_digital()` reads digital version 0
    (Logic 8, Logic Pro 8, Logic Pro 16) and version 1 (the 2025 format, in chunks with gaps), and
    `compare_uart_edges()` lines a capture up with a probed twin pad on the first start bit and
    reports each edge's timing error and any bit that differs. Tested on files written to the
    published layouts; no real capture has been through it yet.
  - `tools/instruments/saleae_smoke.py`: 8/8 on a simulated Logic Pro 16.
- **sigrok-cli** (0.7.2): decodes a VCD (`-I vcd`) with 112 decoders; an independent decoder for twin
  pads. VCD timescale sets sigrok's sample rate, so use the coarsest that resolves a bit (1 us for 9600
  baud). The Windows build is unsigned; Claude Code's auto mode refuses to run it ("Code from External").
- `tools/instruments/twin_vs_sigrok.py`: runs an ELF on the twin with the recorder writing to a file
  (`-chardev file,...`, `trace=` on the machine), reads it with `tools.pp.trace.Store` and compares the
  model's UART_TX bytes with sigrok's decode of the TX pad.

## Findings

1. **CCP is not enforced on AVR8X, and silicon disagrees.** `hw/avr/avr8x_soc.c`: "CCP (CPU.CCP) is
   stored, but protected registers accept writes without it." With `CLKCTRL.MCLKCTRLB = 0x00;` and no
   `_PROTECTED_WRITE` on the AVR64EA48 Curiosity Nano (`tools/instruments/repro/avr64ea48_ccp`,
   `py build.py` there with XC8 2.50 and AVR-Ex DFP 2.8.189):
   - silicon: the write is ignored and CLK_PER stays 20 MHz / 6. COM8 shows garbage at 115200, clean
     text at 19200, one line every 6.0 s (measured 6.031 s and 6.016 s).
   - twin: the write lands. Clean `hello N` at 115200, one line every 1.00 s.

   The twin hides every missing CCP unlock, a common bug. Fix: CPU.CCP = 0xD8 (IOREG) opens a
   4-instruction window for the protected I/O registers and 0x9D (SPM) for the NVM ones; outside it a
   protected write is dropped with LOG_GUEST_ERROR. The protected registers come from the data sheet's
   Configuration Change Protection table (check whether the ATDF marks them). A golden test: this repro's
   line period must be 6 s.

   **Fixed** (branch `fu/ccp`). The ATDF and EDC do not mark the protected registers, so each AVR8X
   profile lists them from its data sheet (`ccp:` in `profiles/<device>.yaml`) and the generator turns
   the list into the device descriptor's `ccp_regs`. The CPU counts the window in executed
   instructions. Any data write or SLEEP closes it, and interrupts wait while it is open.
   `tests/golden/test_avr64ea48_ccp.py` runs this repro (`make -C firmware/avr-hello APP=ccp`) and
   expects 6.0 s lines. It also runs `ccpwin`, which checks the window. Silicon has confirmed the
   unprotected write only. The window edge and the other checks rest on DS40002324 alone.

2. **The twin's UART is byte-level: no bit timing and no pad waveform.** At 9600 baud the USART model
   emitted a line's bytes 0.1-24 us apart (a character takes 1041.7 us), and the TX pad (PC0) changed twice
   in 5 s, both at init. So a logic analyzer on a twin pin sees nothing on UART, and a baud error (wrong
   BAUD or a wrong clock) cannot garble the twin's console the way it garbles silicon's. SPI and I2C pads
   are probably the same. Twin-vs-Saleae comparison at the waveform level needs the models to serialize
   onto the pads with the timing the BAUD register and the clock give, at least in a probe mode on the
   pads being probed. Pacing bytes at the baud rate would also make throughput realistic.

   **Fixed for probed pads (2026-11-10).** `-global pp-trace.probe=PC0` (or the recorder line
   `probe PC0`): a model that reaches a probed pad draws each frame on it bit by bit in virtual
   time (`hw/misc/pp_wire.c`; docs/design/timeline.md, Probes). Done: AVR8X USART (TxD through
   PORTMUX), SERCOM USART (TXPO, DORD, parity, stop bits), SERCOM 1.x, the classic SAM UART and
   USART, and the SERCOM SPI host (SCK and DO: DOPO, CPOL, CPHA, DORD). `tests/instruments/
   test_probe_wire.py`: on the AVR64EA48 Nano, MC00 Pro, SAM D20 and SAM E70 the decode of the TX
   pad (in-test, and sigrok) equals the model's UART_TX bytes, with the bit time the registers
   give within 1 ns; a BAUD poked to 95.9 kbaud by GDB garbles a 115200 decode and decodes clean
   at 95923 baud; the OLED C demo's SPI decodes to the model's bytes at 8 MHz. Edges land on the
   first instruction at or after their time (-icount: up to 2^shift ns late, not accumulated).
   Since then (same day): the PIC18 UART and EUSART (pic18-kit got the recorder), the AVR LA
   USART, AVR SPI0, the G55's FLEXCOM USART, the SAM9X75's DBGU, and I2C on the SERCOM and AVR
   TWI0 hosts (open drain on pull-ups; START/Sr/STOP, ACK/NACK as the bus answered; SCL low and
   high from BAUD/BAUDLOW and MBAUD). Found on the way: avr-hello on the AVR32LA32 never sets
   USART CTRLD, whose reset is 5-bit characters (ATDF), so its console frames carry 5 bits; the
   G55 hello's CD/FP assume a 32.768 kHz slow clock but run from the 32 kHz RC (2.4 % slow).
   Round 3: the PIC16 EUSART (pic16-kit got the recorder) and the PIC24/dsPIC33C UART now time
   their transmitters (TXREG/FIFO, TRMT) and reach their pads through PPS (TX codes from the
   EDC's ppsval, matching the data sheet tables the firmware cites); the PIO 11264's functions
   E..G route, so the SAMA7G54 console (FLEXCOM3, function F) reaches its pad. The PIC24F
   Curiosity's console writes RP6R for RB6, but the PIC24FJ128GA204's EDC gives RB6 no RPn.
   Round 4: the EDC is the one that is wrong (Microchip's PIM sheet DS50002244B Table 1 lists
   RP6 on RB6 and RP5 on RB5; `docs/research/microchip-data.md`), so the device profile puts
   them back and the PIC24F Curiosity's console reaches RB6. The PIC32MX UART is drawn too:
   pic32m-kit got the recorder (`trace=`), the RPnR registers route outputs by the EDC's
   grouped codes (`ppsgroup`: an RPnR takes outputs of its pin's group only), the BZ GPIO hands
   a pin to UART TX while its RPnR selects it, and the UART times its transmitter (8-level
   FIFO, UTXBF, TRMT, UTXISEL, PBCLK / (16 or 4 (UxBRG + 1))). Not drawn yet: SPI and I2C
   clients, I2C clock stretching (no modelled target stretches) and Hs mode.
   Pacing outside probe mode stays opt-in (`pace-tx` on the SERCOM and the AVR8X USART; the SAM
   UART and the PIC18 UART always pace). Measured with it on by default: the gate passed as
   without it (1230 passed, the 2 known failures; 21:47 against 22:40 off, within the machine's
   noise), but the fleet moved one example: `avr64ea48-digital-filters-mplab-mcc__iir` writes
   TXDATAL without waiting for DREIF and loses 1975 characters (`backlog 1350 > 9`), where it
   passes unpaced. The silicon capture of that example got 7 bytes, so pacing may be the faithful
   one; deciding needs the board.

3. **The recorder summarises a pad above 64 edges per ms** (`pp_trace.c`: PP_TRACE_BURST,
   PP_TRACE_WINDOW_NS). With finding 2 fixed, SPI and fast UART would still arrive as PAD_BUSY windows. A
   probe mode should lift the limit on the probed pads.

   **Fixed (2026-11-10):** a probed pad's edges always come singly; unprobed pads keep the
   summary (`test_recorder_lifts_the_burst_limit_on_probed_pads`: probing PC4, another pad
   USART1 can reach, draws the frames on PC0, which is then summarised).

## What works now

- The twin runs XC8-built AVR64EA48 firmware from outside the repository; clock and TCB timing are right
  (1.00 s lines) when the firmware does unlock CCP.
- The recorder can stream to a file and be read with `Store` outside the web engine.
- Byte-level comparison works today: the twin's model bytes against a Saleae decode of the real wire.
- Waveform-level comparison on probed pads: `twin_vs_sigrok.py` reports MATCH on the AVR64EA48 Nano's
  hello (it reported 1 edge and MISMATCH before), and `saleae_export.compare_uart_edges()` compares a
  Saleae binary export with the twin bit by bit. Comparing real .sal captures needs silicon.

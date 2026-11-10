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
    them. A helper should pick the nearest pair.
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

3. **The recorder summarises a pad above 64 edges per ms** (`pp_trace.c`: PP_TRACE_BURST,
   PP_TRACE_WINDOW_NS). With finding 2 fixed, SPI and fast UART would still arrive as PAD_BUSY windows. A
   probe mode should lift the limit on the probed pads.

## What works now

- The twin runs XC8-built AVR64EA48 firmware from outside the repository; clock and TCB timing are right
  (1.00 s lines) when the firmware does unlock CCP.
- The recorder can stream to a file and be read with `Store` outside the web engine.
- Byte-level comparison works today: the twin's model bytes against a Saleae decode of the real wire.
  Waveform-level comparison needs findings 2 and 3.

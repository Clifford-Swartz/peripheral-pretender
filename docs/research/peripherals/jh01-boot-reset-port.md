# JH01 C0 boot, reset and LED-pad acceptance

Reviewed sources: DS60001632H sections 20.5–20.7 and 27.5–27.7;
DS70005552 board schematic (LED1/PA19, active low); PIC32CM-JH DFP
1.3.221 `rstc.h` and `port.h`. The saved goal records the source hashes.

`boardboot` is an optional workflow case, selected with `--include-workflows`.
It verifies the board initialization register checks, exact device bits,
initial BSS/data values and PA19 DIR/OUT/IN with its input buffer enabled.
It checks two on/off cycles, requests an architectural software reset and
repeats the startup/readback checks. A reserved RAM cookie carries the failure
count across reset; BSS and initialized data must return to their startup
values. Both initial and post-reset phases must appear in the saved recipe's
transcript. No flash, fuse or persistent lock writes are used.

The first same-ELF comparison passed on silicon and failed on Renode:
software reset produced RCAUSE.SYST (0x40) on silicon and EXT (0x10) in the
model. Renode's NVIC already performed the reset, but RSTC did not know its
origin. The exact PIC32CM5164JH01048 revision-2 platform now records SYST
before a full AIRCR write with the valid key and SYSRESETREQ. It does not
schedule a second reset. Invalid keys and writes without the request bit
must leave the recorded cause unchanged. Other devices/revisions retain
their previous behavior pending separate review.

The platform also supplies Renode's reset callback to restore the flash
vector base. It does not reload the ELF or clear RAM. This replaces the
previous missing-reset-macro warning with an explicit reset action.

Coverage gaps must remain visible alongside a failing check. The paired
comparison now prioritizes observed divergence/failure over coverage gaps;
passing checks with gaps still report `coverage_gap`.

The LED test measures its digital pad readback, not emitted light, current,
voltage thresholds, brightness or thermal behavior. PA19 is already the
board's output; no external wiring is needed. Optical/electrical validation
requires a suitable measurement fixture.

This is not complete RSTC or PORT qualification. In particular, Table 20-1
retains RTC, OSC32KCTRL and write-locked GCLK state across user resets.
Renode's general machine reset is not evidence that those reset domains
are correct. A follow-up must configure those blocks before a reset and
sample them before board initialization changes them. WDT, reset-pin,
power/brownout and halted/sleep reset behavior remain separate modes.

PORT still needs its alias/width/WRCONFIG and mux rules, input/pull/INEN
combinations, APB versus IOBUS synchronization, event priorities, gating,
sleep and debug behavior reviewed against exact bonded pins and board
loads. UART/probe and loaded touch/I2C pins cannot be reassigned blindly.

The initial debugger audit found a software gap: interactive Renode
sessions advertise no GDB support and the server falls back to QEMU for a
debug request. Renode itself supports GDB; PP needs an owned, validated
endpoint and paused attach path, followed by the same source breakpoint,
register/memory/watch/step/reset/reconnect acceptance as silicon. Its socket
provider's address binding must be handled explicitly before claiming a
loopback-only debugger. Existing explicit QEMU selections must be preserved.

An isolated exact-C0 GDB probe (`jh01-renode-gdb-probe1.json` in the acceptance
artifacts) has now verified main/checkpoint breakpoints, instruction step,
register/memory/disassembly reads and reset back to main using the real
Renode 1.17.0 and GDB. The owned process was closed. Its observed listener
was `0.0.0.0`, so this is feasibility evidence only. The production PP DAP,
endpoint binding and production session acceptance were still pending then.
The subsequent core PP DAP audit passed on Renode and the exact C0 board,
with owned loopback binding, breakpoint hits, inspection, stepping, reset and
reconnect. Pending simulator startup cancellation and lost upload responses
also clean up successfully. Physical launch cancellation and backend/worker
fault recovery during pending reads have since passed a separate native audit.
Renode/HTTP loss during startup and pending debugger reads has also passed its
own Windows audit; broader debug acceptance remains open. See
`docs/design/simulator-debug-recovery.md`,
`docs/design/hardware-debug-recovery.md`, `docs/design/renode-debugger.md` and
`models/evidence/jh01-debug-core-2026-11-15.json` for the scoped evidence.
Renode documents its attach/autostart flow in the
[official GDB guide](https://renode.readthedocs.io/en/latest/debugging/gdb.html);
the default binding follows its
[SocketServerProvider](https://github.com/renode/renode-infrastructure/blob/master/src/Emulator/Main/Utilities/SocketServerProvider.cs).

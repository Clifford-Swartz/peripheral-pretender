# MCRAMC03727 on the JH01 C0 Nano

Exact target: EV29G58A, PIC32CM5164JH01048 C0, DID `0x11060202`.
Sources: DS60001632H chapter45, DFP1.3.221 exact descriptor/SDK,
DS80001000H2.7.1, and retained same-ELF physical observations.
The prior DSU/memory checkpoint contains the 14 prospective MCRAMC modes.
This checked CPU scratch subset does not complete the controller or board.

## Generated fixture and firmware

`tools.pp.ram_fixture.sram_ecc_plan()` requires the exact reviewed IP/version,
single 64KiB SRAM at 0x20000000, IRQ5, PAC12 and initialization/error mode
reviews. The factory emits `pp_mcram_plan.h`, `pp_device_plan.h` and JSON
plans. SDK assertions and a runtime exact-DID check reject drift before
injection. Unsupported revisions/geometries need explicit adaptation.

`APP=ramecc` uses one owned, word-initialized BSS scratch word with two
checked neighbor guards. Injection never targets code, the stack, arbitrary
memory or NVM. It honors the FLTCTRL completion read and turns injection
off before corrected reads so scrub does not inject another error.

The default C0 suite now includes:

- 234 single-error cases: all 32 data and seven parity positions, six data
  patterns, raw decoder-disabled data, corrected data, stored scrub result,
  flags, capture offset/syndrome and parity.
- 24 selected double-error cases across three data patterns: data/data,
  data/parity and parity/parity pairs, actual guarded HardFault recovery,
  DERR/capture and repair by a clean word store.
- Four byte and two halfword corrected reads; three rejected protected
  configuration writes; actual single-error IRQ delivery; reversible PAC
  rejection of INTSTA per erratum2.7.1; W1C capture behavior; interface SWRST
  and final injection/decoder/IRQ/error/guard cleanup.

## Source conflicts and parity observations

The first experiment retained four hardware failures caused by expectations
from the datasheet: three protected-write CPU aborts were expected but none
occurred, and clearing flags was expected to clear capture registers.
C0 instead ignores the protected pointer/address/mode writes, records a PAC
error, and retains capture data after clearing INTSTA. SWRST clears captures.
The checked follow-up tests these observed rules; the original failure stays.

The syndrome matrix is the published Table45-1. The first two data patterns
show an affine parity constant of 0x1F and SEC capture parity after repair.
Four additional data patterns, including zero/all-ones, independently pass
all 39 positions with that rule. DED captures retain the stored injected
parity: eight observations supplied the candidate, then two further data
patterns supplied 16 holdouts. This is an observed C0 contract, not a claim
about every IP revision, arbitrary multi-bit errors or electrical behavior.

The final original generic-register model reports 146 failures while hardware
passes. Its unchanged ELF passes the new model; the fresh paired transcript
is exactly equal, including the checked and observation fields. Transcript
agreement does not establish cycle accuracy or complete qualification.

## Renode implementation and remaining work

Only exact-part C0 enables `PP_Mcramc`; other parts/revisions retain their
previous model selection. The mapped SRAM remains in place. The controller
installs typed data-access hooks when accessed, using the existing Renode
memory-hook mechanism also used by the flash model. Sparse parity metadata
tracks injected words. Single errors correct and scrub; double errors set
capture/flags and raise the CPU abort at the faulting load. Captures survive
W1C and the controller interface reset clears its register state.

Untracked data is assumed to have valid ECC. Uninitialized/reset SRAM and
instruction-fetch ECC are not modeled. Debugger/other-master
fault propagation, all word addresses, all DED pairs, partial control writes,
broader narrow write/RMW error paths, re-injection/races/capture priority, mask and
DERR-ISR combinations, bus gating, reset retention, sleep/debug and exact
timing/PVT remain work. Complete bus error propagation remains work. The
tested CPU scratch path and the DSU/DMA subset below do not qualify these paths.

The current source inventory remains 40/53 instances, with657 catalog modes
and four retained manual CCL entries. The standard suite has24 cases; an
affected subset is not a uniformly fresh full24-case matrix. Physical
ALWAYSON/WRTLOCK/security/fuse writes remain excluded.

## DSU/DMA and narrow-write follow-up

`rammasters` uses the shared SRAM/identity plans plus a generated DSU U2209
and DMAC U2223 binding plan. SDK base, PAC, channel-count and IRQ assertions
reject an incompatible build. All injection stays in owned aligned scratch
arrays; no flash/fuse/security writes occur. It checks18 internal CRC cases,
28 DMA0 data cases,16 descriptor/writeback cases and26 CPU write/readback
cases. DMA metadata includes all four aligned descriptor/writeback words.
Source DED holdouts cover all four source-word positions at all three widths.

Physical C0 observations establish these scoped rules:

- DSU corrects SEC, but DED ends with DONE+BERR, preserving the prefix CRC,
  faulting address and unconsumed length; it does not abort the CPU.
- A DMA source DED stops the channel with TERR. Preceding destination bytes
  committed, but writeback retains the fetched initial count and ABUSY remains
  latched. This differs from the generic data-bus-error writeback prose.
- A descriptor DED stops with TERR, leaves writeback untouched and does not
  set FERR/SUSP. Aligned writeback words overwrite previous SEC/DED without
  an ECC read. Full-word destination stores likewise replace old ECC.
- Narrow destination RMW with DED records DERR and commits data. A CPU narrow
  DED write commits the raw merged bytes without a write abort, but poisons
  the new ECC: a later read faults with syndrome0x60. Two data patterns and
  mixed data/parity and parity-only DED holdouts confirm that rule.

The first readback expectation incorrectly assumed valid newly generated ECC;
its physical failure is retained. The final physical-passing88-case ELF fails
the original model and passes the corrected model unchanged. The prior80-case
ELF and earlier CPU ECC ELF also pass with exactly equal recorded hardware UART.
Explicit master reads return an error to DSU/DMAC rather than inferring master
identity from the currently executing CPU. CPU hook errors use Renode's
[bus-access error contract](https://github.com/renode/renode-infrastructure/blob/master/src/Emulator/Main/Peripherals/Bus/BusAccessException.cs).
The old direct exception request could record a read error without delivering
the CPU fault after master traffic; retained probes expose that failure.

Only these initialized scratch/aligned paths are checked. Other DMA channels,
arbitration/IRQ/error combinations, chained or malformed descriptors, unaligned
and boundary accesses, post-DMA ECC readback, all DED pairs, debugger/other
masters, flash-master ECC, gating/reset/sleep and timing remain open.

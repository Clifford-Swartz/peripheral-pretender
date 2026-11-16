# DIVAS U2258 on PIC32CM5164JH01048 C0

This is a reviewed mode plan and a partial paired qualification, not a
completed instance qualification. The exact device has no DIVAS IRQ, event,
DMA or PAC endpoint in its descriptor. No external fixture is needed for
the internal work still pending.

Sources are DS60001632H chapter 21 and the Microchip PIC32CM-JH DFP 1.3.221
device/component headers. The saved board queue records the source hashes.
[Official datasheet](https://ww1.microchip.com/downloads/aemDocuments/documents/MCU32/ProductDocuments/DataSheets/PIC32CM-JH00-JH01-Family-Data-Sheet-DS60001632.pdf).

## Reviewed mode plan

| Mode | Required checks | Current evidence |
| --- | --- | --- |
| Arithmetic | Unsigned/signed quotient and remainder, signs, zero, overflow, square-root boundaries and random inputs | Paired subset passed |
| Register access | Reset, masks, read-only fields, shared input latch, both bus views, narrow lanes | Paired subset passed; reset during operation is separate |
| Flags | Divide-by-zero quotient/remainder, sticky DBZ, write-zero preservation and write-one clearing | Paired subset passed |
| Bus protection | AHB read completion, IOBUS BUSY, AHB precise faults, observed IOBUS retained stores | Paired subset passed; invalid trigger effects remain separate |
| Timing | Leading-zero and DLZ latency, signed normalization, square-root latency, elapsed bus stalls | Pending; nominal timer is insufficient evidence |
| Clocks | Main/AHB versus CPU divider relationships, MCLK masks, pause/resume, clock changes | Pending software/tests |
| Sleep | Idle/standby retention/progress and internal wakeup | Pending software/tests |
| Reset | Reset state and cancellation of pending completion | Pending software/tests |
| Invalid IOBUS triggers | Busy DIVISOR/SQRNUM writes, retained operand, restart/partial-result effects | Pending characterization/model work |

## Findings from silicon

The AHB address is `0x48000000`; IOBUS is `0x60000200`. In the RAM observation
sequence, AHB status reads returned after completion, while IOBUS exposed
BUSY. Both views access the same accelerator. Legal DIVISOR and SQRNUM reads
share one physical input latch: writing DIVISOR=7 reads SQRNUM=7; writing
SQRNUM=81 reads DIVISOR=81 and produces root 9/remainder 0. DIVIDEND remains
separate. The original model incorrectly stored the inputs independently.

Protected AHB writes to CTRLA, DIVIDEND, DIVISOR and SQRNUM produce precise
HardFaults and retain the previous state. The same IOBUS stores do not fault.
Observed CTRLA/DIVIDEND/DIVISOR values remain unchanged. An invalid busy
IOBUS SQRNUM write has additional side effects, including a changed result;
it must not be treated as a simple ignored AHB store. The model explicitly
reports this unimplemented invalid-operation path. The paired checked case
does not qualify that path or DIVISOR restart timing.

Byte and halfword writes retain other register lanes. DBZ remains set after
a later ordinary divide and a write of zero; writing one clears it. The
unsigned square-root operation ignores the signed-division selection.

## Implementation and evidence

The exact C0 platform opts into the repaired `PP_Divas` and a separate
`PP_DivasIOBus` view. Results commit asynchronously; the AHB view waits and
protected writes raise faults. SkipTime waits are rounded upward to whole
Renode CPU cycles. The default MC00/B0/sibling behavior is preserved and a
real-Renode MC00 arithmetic regression checks that boundary.

`APP=divas` uses independent bitwise long-division and binary-search
square-root oracles. The identical ELF passes on Renode and the board:
768 division vectors, 384 square-root vectors, reset values, masks,
read-only fields, lane retention, shared inputs, sticky/W1C DBZ, BUSY views
and protected writes. Diagnostics are zero for that declared subset.
`models/evidence/jh01-divas-2026-11-14.json` contains both UART captures,
ELF/runtime/report hashes and the earlier observation captures.

The checked case is regenerated in the standard board matrix with explicit
revision 2. `--include-characterization` also prepares `APP=divasprobe`.
Probe completion checks its DID and finite waits; a successful probe exit
does not mean its printed observations agree between simulator and board.

## Remaining fidelity work

The short BUSY traces still differ. The nominal timer models a 2–16-cycle
operation, but Renode's CPU timing and instruction costs do not reproduce
the physical short trace. The trace must remain failing timing evidence;
do not tune a per-board poll count to hide it. Determine the main/AHB and
CPU clock relationships, measure the latency separately from access costs,
and inspect the runtime's fractional-time reporting before qualifying DLZ
or cycle timing. MCLK gating, sleep/wakeup, pending reset and invalid IOBUS
trigger effects are feasible pending engineering tasks, not fixture gaps.

A read-only probe of the installed runtime records CPU-cycle conversion
results in the DIVAS evidence: at 48 MIPS, 16 cycles become 250 ns plus
four retained cycles; at 100 MIPS, 16 cycles become 160 ns exactly. Those
conversion measurements alone do not establish the cause of the short
trace mismatch. A temporary lazy-completion experiment did not improve it
and was removed; the checked source hash was restored. The next timing
experiment must measure progress during the unrolled MMIO trace and audit
translation-block accounting/precision options and actual CPU execution
rate, rather than infer a fixed time quantum for every MIPS setting.

A subsequent controlled experiment kept the same ELF and restored model,
changing only CPU block size and execution rate. Default blocks retained
BUSY throughout all eight samples at both 100 and 48 MIPS. With
`MaximumBlockSize=1` and 48 MIPS, the optimized small and wide division
traces matched the sampled hardware trace. Fixed-DLZ traces still differed.
The evidence retains all four control configurations. Build a reusable,
explicit verification execution profile and bind it into planning, runtime
identity and reports; then test remaining fixed-latency and clock behavior.
Do not silently change interactive demo pacing or claim cycle accuracy.

The execution profile is now implemented in saved recipes, CLI, runtime
planning/attestation and fixture generation. The fresh production timing
probe under 48 MIPS / maximum block size 1 retained these IOBUS BUSY bits:

| DLZ | Dividend class | Hardware | Renode | Observation |
| --- | --- | --- | --- | --- |
| 0 | 100 | 11000000 | 11000000 | Same sampled trace |
| 0 | 0xFFFFFFFF | 11111100 | 11111100 | Same sampled trace |
| 1 | 100 | 11111100 | 11111111 | Different |
| 1 | 0xFFFFFFFF | 11111100 | 11111110 | Different |

Both before/after execution receipts match. The run is `coverage_gap`
because the known invalid IOBUS SQRNUM-while-busy path emits unimplemented
diagnostics. This remains characterization evidence, not full timing
qualification. Investigate instruction/memory access costs and device clock
relationships before changing fixed-latency behavior; keep clock/sleep/reset
and invalid-trigger work pending. The raw run is
`jh01-execution-divas-observation1.json` in the qualification artifacts.

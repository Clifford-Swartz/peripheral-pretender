# NVMCTRL (03929) on the PIC32CM1216MC00048: research notes

Gathered for the twin. Sources, most authoritative first: silicon (section 5), the data sheet
(DS60001638E chapter 26, electrical 43.28), the DFP headers, the twin's code
(`hw/misc/mchp_sysctrl.c`, `hw/arm/pic32cm_soc.c`).

## 1. Instance facts

| | |
|---|---|
| Base | 0x41004000 |
| NVIC line | 6 |
| GCLK channel | none |
| Events | none |
| Pads | none |
| Arrays | main 0x00000000 (128 KiB, 16 regions of 8 KiB), data flash 0x00400000 (4 KiB), NVM rows 0x00800000 (user row 0x00804000) |
| Geometry | 64-byte pages, 4 pages to a 256-byte row (PARAM 0x04030800: 2048 pages, PSZ 64, 64 data flash pages) |

## 2. Register map

| Offset | Register | Bits | Notes |
|---|---|---|---|
| 0x00 | CTRLA | 16 | CMD (6:0), CMDEX (15:8, key 0xA5, reads 0) |
| 0x04 | CTRLB | 32 | RWS, MANW (reset 1), SLEEPPRM, READMODE, CACHEDIS |
| 0x08 | PARAM | 32 | read-only geometry |
| 0x0C | INTENCLR | 32 | READY, ERROR |
| 0x10 | INTENSET | 32 | |
| 0x14 | INTFLAG | 32 | READY (read-only), ERROR (W1C) |
| 0x18 | STATUS | 16 | PRM, LOAD, PROGE, LOCKE, NVME (W1C), SB |
| 0x1C | ADDR | 32 | halfword address; 16 bits on this part |
| 0x20 | LOCK | 16 | region lock bits (1 = unlocked), from the user row |
| 0x28 | PBLDATA0 | 32 | the 64-bit page buffer load register |
| 0x2C | PBLDATA1 | 32 | |

## 3. Behaviour (data sheet)

- Writes to an array load the page buffer (one page, shared by both arrays) through PBLDATA, 64
  bits at a time; crossing a 64-bit boundary resets PBLDATA to ones. Only 32-bit writes are
  allowed; 8- and 16-bit writes cause a system exception (26.5.4.3).
- ER/DFER erase a row, WP/DFWP write the page buffer to a page, EAR/WAP do so for the user row,
  LR/UR lock and unlock a region until reset, SPRM/CPRM set and clear power reduction mode
  (cleared by any AHB access too), PBC clears the page buffer, SSB sets the security bit, SCEHL
  the permanent chip-erase hard lock, INVALL invalidates the cache (26.6.1).
- A command needs CMDEX = 0xA5 and READY; otherwise PROGE. Locked regions refuse with LOCKE.
  ADDR "uses 16-bit addressing". MANW = 0 writes a page when its last word is loaded.
- BOOTPROT (user row word 0, bits 2:0; 7 = none, 6 = 512 bytes, ... 0 = 32 KiB) protects the
  start of the main array from the next reset on.
- Times (43.28, maxima): write page 2.5 ms, erase row 6 ms, chip erase 260 ms.

## 4. Silicon test plan (nvmctrlprobe.c, nvmctrlprobe2.c)

| # | Experiment | Data sheet prediction |
|---|---|---|
| E0 | Reset values | PARAM per the memory sizes |
| E1 | No key, reserved command, CTRLA readback | PROGE |
| E2 | Page buffer loads: PBLDATA, ADDR, LOAD; read before the write; DFER/DFWP | 26.5.4.3 example |
| E3 | Random-access loads | 26.5.4.3 second example |
| E4 | Writing over programmed bits | not stated |
| E5 | PBC | LOAD cleared |
| E6 | MANW = 0, full and partial page | write at the last word |
| E7 | A command while busy | PROGE |
| E8 | Repeat DFER/DFWP times | ≤ 6 ms / 2.5 ms |
| E9 | Main array ER/WP on the last row; ADDR after a load | |
| E10 | LR, ER and WP on a locked region, UR | LOCKE |
| E11 | SPRM | PRM, cleared by an AHB access |
| E12, E14 | 8- and 16-bit loads | system exception |
| E13 | ADDR written by hand, its width | 22 bits |
| P2 E1–E3 | PRM with the cache on, off, from RAM | |
| P2 E4–E6 | A command right after DFER, from flash and RAM, gaps of 0–64 cycles | PROGE |

Never probed: SSB and SCEHL (SCEHL is permanent), EAR/WAP (the user row holds the desk board's
configuration), BOOTPROT (needs a user row write), chip erase.

## 5. Answers from silicon

Runs on the desk board (EV15N46A), 2026-10-21; times in CPU cycles at 48 MHz, from SysTick over
24 bits (a main array operation stalls the CPU's flash fetches).

1. **Command keys** (E1): no key or a reserved command sets STATUS.PROGE and INTFLAG.ERROR and
   leaves CTRLA as it was; a keyed command leaves CMD readable (0x0044 after PBC), CMDEX 0.
2. **Page buffer** (E2, E3): as the data sheet's examples, word for word. Reading the array
   before the write gives the old contents. LOAD is set by a load and cleared by WP/DFWP and PBC;
   PBLDATA reads ones after a write or PBC.
3. **ADDR** (E2, E9, E13): the halfword address **from the start of the array**: 0 for a load at
   0x00400000 (the data sheet suggests 0x200000), byte address / 2 in the main array (0xFF82 for
   0x0001FF04). **Only 16 bits** (writing 0xFFFFFFFF reads 0xFFFF): the data sheet's ADDR[21:16]
   do not exist on this part. DFER through ADDR alone erases the data flash row at offset
   ADDR × 2.
4. **Programming clears bits only** (E4): 0x11111111 written with 0x0F0F0F0F gives 0x01010101.
5. **MANW = 0** (E6): READY drops at the 16th word of a page and the page is written; four words
   of the next page stay in the buffer (LOAD = 1, page still erased).
6. **Busy** (E7, P2 E4–E6): READY is 0 right after the command. A command written while one runs
   sets PROGE and ERROR and is ignored (a PBC leaves LOAD set), back to back from flash and from
   RAM with gaps of 0 to 64 cycles. In one layout of `nvmctrl.c` a PBC written from flash 30
   cycles after a DFER set no PROGE at all; the checked app therefore issues the pair from RAM.
7. **Times** (E2, E8, E9, E6): DFER 36852–36938 cycles (768 µs), DFWP 6228–6346 (131 µs), ER
   37326–37360 (777 µs), WP 8200–8216 (171 µs); LR/UR about 100 cycles including the code around
   them. A MANW = 0 data flash write took 6263 cycles in one build and 8047–8063 in later ones
   (same data, different code layout).
8. **Locks** (E10): LR clears the region's LOCK bit (0x7FFF for region 15); ER and WP there set
   LOCKE and ERROR and change nothing; a refused WP leaves LOAD set. UR restores the bit.
9. **Narrow loads** (E12, E14): a **16-bit write loads** its halfword (the data sheet says it
   faults). An **8-bit write is a bus error (HardFault) and still loads** its byte on both lanes
   of its halfword: 0x5A at offset 1 gives 0xFFFF5A5A.
10. **PRM** (E11, P2 E1–E3): SPRM sets PRM a few cycles later (from RAM, the first read right
    after SPRM shows 0, the second 1); a data read of either array clears it. From flash code the
    first STATUS read after SPRM showed PRM in three code layouts out of five, later reads never.
11. **Reprogrammed code** (nvmctrl.c exec): code written into flash, erased and written again runs
    the new version: the commands invalidate the cache.
12. **A sticky PROGE breaks the next programming**: after one run the debugger's flash algorithm
    failed to erase sector 0 ("result code 0x1") with STATUS.PROGE set, because pyOCD halted the
    part without a reset. `harness/hw_run.py` now resets and halts before programming.

## 6. Open questions

- What sets the PROGE that broke programming in 5.12; leaving PRM set did not.
- Why the MANW = 0 write time moved with the build (5.7), and why one build's PBC-while-busy set
  no PROGE (5.6).
- EAR, WAP, SSB, SCEHL, BOOTPROT, and an out-of-range data flash ADDR (the model wraps it) are from
  the data sheet only.
- The user row's ADDR for EAR/WAP (the model takes the user row whatever ADDR says, and the page
  from ADDR's low bits).

## JH01 Nano unexpected fault isolated (2026-11-14)

The failure after `loads` was a read in `check_words` at PC 0x138, reading
data flash 0x00400000 after the test programmed that ECC word twice. The
physical report records INTFLAG=0x301 (SERR, DERR, READY), ECCCTRL=0. This
is an ECC double-error read fault, not a programming-command timeout.

The test now catches that deliberate read at an explicit assembly recovery
label, checks the fault count and ECC flags, then disables **data-flash** ECC
for the remaining raw NOR semantics checks and clears the latched ECC flags.
This setting lasts until reset; main-flash ECC is left enabled. Ordinary
expected narrow stores retain their existing explicit 16-bit instructions.
The full test can therefore reach automatic writes, lock/unlock, narrow
accesses and reprogrammed-code execution rather than stopping at that read.
Renode does not yet reproduce the ECC fault, and the MC00-derived erase and
write timing windows still differ on silicon. Those remain failing evidence;
no timing tolerance was widened.

Source: [DS60001632H, NVMCTRL 26.5.10](https://ww1.microchip.com/downloads/aemDocuments/documents/MCU32/ProductDocuments/DataSheets/PIC32CM-JH00-JH01-Family-Data-Sheet-DS60001632.pdf).

## C0 data-flash ECC implementation and comparison (2026-11-14)

`APP=nvmecc`, explicit Renode revision 2, now passes the identical ELF on
Renode and PIC32CM5164JH01048 C0: all 72 injected single-bit positions (64
data and 8 parity), the published 0x8C parity example, corrected 8/16/32-bit
reads, double-error HardFault, parity/syndrome/address capture, SEC counter
and IRQ, write injection, protected-register stores and one-way data ECC
disable. The raw pair and hashes are in
`models/evidence/jh01-nvm-ecc-2026-11-14.json`. MCU-data ECC uses the exact
syndrome columns from DS60001632H Table 26-5, not a generic assumed bit order.

Three measured C0 rules differ from the manual wording: injection modes
update capture registers without setting FLTCAP (capture-only mode does set
it); enabled pointer/address stores are ignored without a CPU HardFault; and
FLTMD remains writable while FLTEN is set. These are opt-in parameters for
this exact part/revision; other devices and the B0 default do not inherit them.

The first test incorrectly ORed the entire two-bit CACHEDIS mask. Value 3
enables the data-flash cache; corrected cache entries then hid later faults.
The checked app explicitly selects value 1, disabling both caches. Counter 2
decrements to 1, then 0 without SERR; the following SEC event raises SERR.
An ARM PC-state setter fix also removes a spurious Thumb-patching warning
when the model raises an intentional data abort.

`APP=nvmbench` measures from a verified SRAM function, with finite deadlines,
only two guarded scratch rows, data readback, observed READY-low and the
published maximum cycle times. Sixteen retained physical samples gave
median cycles: DF erase 22928, DF program 12203, main erase 23948 and main
program 10568. Those measurements are not a fitted timing qualification.
Notably, DF program is about 254 us in this last-row benchmark versus about
216 us in the earlier test. Compare row, payload and cache settings before
choosing a timing contract or model; do not widen the old MC00 windows merely
to pass the simulator. No timing tolerance has been changed.

Direct instruction-fetch ECC, NVM-row ECC, cache modeling, debugger access
modes/errata, capture/reset persistence and power-reduction/AHB effects remain
separate qualification work. The dedicated ECC pass does not qualify the
whole NVM controller or the board.

## C0 timing characterization and independent holdout (2026-11-14)

`APP=nvmtiming` collected 240 retained measurements on each side of the pair:
first/last data row, 1/3/16 loaded words, four patterns, cache settings 0/1,
five repeats after a warm-up. It checks readback, status and manufacturer
maximum times; successful exits here do not assert close timing agreement.
Data cache is disabled in both settings. Main-cache selection and payload
length did not explain the approximately 216 versus 254 us program times.

`APP=nvmscan` then measured all 128 data-flash pages, ordinary and all-ones
payloads, two retained repeats after warm-up: 512 samples per stream.
Ordinary physical writes ranged from 8443 to 12253 cycles (176–255 us).
Different pages and some repeats took different numbers of approximately
39 us steps. This is consistent with variable programming/verify pulses,
but the experiment does not establish the internal mechanism. A fixed
first-half/second-half address rule would be incorrect. All-ones writes
took 898–913 cycles (about 19 us).

The exact PIC32CM5164JH01048 C0 Renode platform now explicitly supplies
nominals: main erase 499 us, main program 220 us, data erase 478 us and data
program 215 us. An empty/all-ones data-page buffer uses 18.75 us, including
ECC write injection in the emptiness decision. MC00 and JH B0 keep their
existing defaults. Main-array empty-write timing has not been changed.
These are nominal values on one observed board at USB power and ambient
temperature, not a cell-level, population or PVT timing model.

The existing `nvmctrl` test now uses narrow, location-specific C0 windows:
DF row 0 erase 470–485 us and program 210–225 us; automatic row 2 program
210–230 us; last main row erase 490–510 us and program 215–230 us.
MC00's existing windows are unchanged. The Nano firmware checks the exact
C0 DID before issuing commands; its manifest requires explicit revision 2.

Before fresh physical holdout measurements, `APP=nvmprofile` fixed these
expectations and an empty-write window of 15–25 us. Independent RAM timing
code and different payloads gave eight retained samples for each of four
cases. Hardware median cycles were: DF erase 22958/program 10343;
load-all-ones write 908; cleared-buffer write 908; main erase 24008/program
10583. Renode medians were 22947/10324, 902, 902 and 23953/10561 respectively.
All internal checks passed in both runs of the identical ELF. The original
NVMCTRL and ECC tests also passed in the targeted three-case pair.

`models/evidence/jh01-nvm-timing-2026-11-14.json` retains raw UART, grouped
statistics, source/report/ELF hashes and explicit limitations. The two
measurement apps and the holdout check the exact DID and guard every NVM
command. The scan only modifies data flash. The holdout touches DF row 0
and the last main row, erasing them before and after use. No user-row,
security or persistent lock operation is permitted. Advanced ECC/cache,
debug, power and AHB-stall coverage remains open.

The measurement recipes can be regenerated directly with
`scripts/prepare_firmware_peripheral_fixture.py ... --revision 2 --include-characterization`;
select `nvmtiming,nvmscan` in the native suite runner. No recipe editing is
needed. Default preparation includes the independent `nvmprofile` acceptance
case and omits the two measurement-only experiments.


## Frozen-audit timing counterexamples (2026-11-16)

The fresh 32-case audit retained a hardware `nvmctrl` main-page write of 12533
cycles against the empirical 10320..11040 window. The independent RAM-timed
`nvmprofile` measured two main-row erases at 40328 and 40388 cycles against
23520..24480. Its inspected data-error and status checks stayed zero. Renode
passed both images. These are current nominal-timing divergences.

A first fresh repeat passed both byte-identical ELFs. A second passed `nvmctrl`
and reproduced a 40358-cycle main erase in `nvmprofile`. Passing repeats do not
cancel the failures. The cause is unresolved: silicon/cell/PVT variation and
measurement/debug interference need controlled experiments. Console output in
these measurements is polling; the holdout times its operation from RAM.

DS60001632H section 46.29, Table 46-36 (printed page 1154), lists 2.5 ms page programming
and 10.5 ms row erase maxima at 3.3 V. Note 2 says these timing values are based on
simulation and are not covered by test or characterization. This table does
not justify the historical narrow empirical windows, nor does comparing with
its numbers establish electrical compliance. Clock/power/temperature conditions
remain part of the qualification boundary.

The nominal model and historical acceptance windows were not changed. The
[new audit record](../../../models/evidence/jh01-frozen-board-audit-2026-11-16.json)
retains the completed audit with 30 passes and 2 divergences matrix, original failures, repeated
identical images, implementation hashes and the previous primary evidence by
hash. Both NVM issues remain open, and the timing mode is in progress.

## Main-flash measurement controls (2026-11-16)

The optional `APP=nvmmain` diagnostic interleaves 32 ordinary and 32
interrupt-masked erase/program pairs on the last main row. The command loop
and TC read synchronization execute from RAM. SysTick measures the inner
command-to-observed-READY interval; TC0/TC1 COUNT32 snapshots bracket it.
TC DBGRUN is set while disabled, following DS60001632H sections 34.6.8 and
34.9.11 (printed pages 735 and 795). Both timers use GCLK0, so agreement does
not establish absolute clock accuracy. Each run checks its timer rate before
modifying flash, verifies the whole scratch row, and erases it afterward.
The command allowlist permits only main erase, main program and page-buffer
clear at the guarded row. No lock or user-row command is accepted.

Two fresh sessions used the identical diagnostic ELF, with 128 observations
per hardware run and per Renode run. Hardware retained ten nominal outliers:
six erases around 40400 cycles and four writes around 12480 cycles. Four
outliers occurred with interrupts masked. All 256 hardware measurements have
TC minus SysTick equal to 69 cycles, within the 143-cycle read brackets.
Data, status, interrupt-mask controls and both job/probe cleanups passed.
Renode retained its fixed nominal timings and had no nominal outlier.

This evidence argues against interrupt service time or a SysTick-only error
for these samples. It does not identify the internal flash mechanism or
exclude status-bus stalls, other debugger effects, clock/power/temperature
variation or electrical causes. Historical `nvmctrl`/`nvmprofile` limits and
model version 26 remain unchanged. The diagnostic reports nominal outliers
explicitly; its successful exit means observation/data/control completion,
not nominal timing agreement. Both timing issues remain open.

The current record is
[`jh01-nvm-main-control-2026-11-16-r2.json`](../../../models/evidence/jh01-nvm-main-control-2026-11-16-r2.json).
It retains the frozen 30-pass/2-divergence matrix and links raw paired reports,
the source snapshot and the independently checked observation analysis.
Preparation with `--revision 2 --include-characterization` includes `nvmmain`;
it remains absent from the standard 30-case suite. Select `--cases nvmmain`
in the native peripheral runner. Analyze its saved **child** report paths:

```powershell
python scripts/analyze_nvm_main_control.py <first-child-report.json> <second-child-report.json> --output <fresh-analysis.json>
```

The analyzer verifies raw transcript hashes, unique control/sample coverage,
byte-identical ELF snapshots, target identity, firmware completion and empty
kernel jobs. It preserves nominal outliers and timer disagreement. The READY
comparison below implements the RAM-vector and event-timestamp experiment
without repeated NVM status reads in the intervening RAM progress loop.

## READY-interrupt completion controls (2026-11-16)

`APP=nvmready` interleaves RAM status-poll and RAM READY-interrupt completion
measurements for the same payloads at the last main row. It checks timer rate
and READY delivery through its RAM vector table before modifying flash. The
handler timestamps SysTick before touching an NVM register. The IRQ wait reads
only SRAM and SysTick, recording progress without repeated NVM status reads.
Afterward it verifies the whole scratch row, erases it, and restores VTOR,
interrupt enables and priority. Its command allowlist remains erase, program
and page-buffer clear at the guarded row; no lock or user-row write is allowed.

Two fresh sessions used the identical diagnostic ELF. Among 256 hardware
observations, 29 exceed the historical nominal windows, including 17 IRQ-mode
observations. All 128 IRQ-mode waits have zero repeated status reads, positive
RAM-loop progress, exactly one interrupt and the expected IPSR22. Both timers
agree within their read brackets on every sample. Data/status, vector delivery
and restoration, timer controls and probe/kernel-job cleanup passed. Renode
again has fixed nominal timings and zero nominal outliers.

The variability is observable at the NVM READY interrupt, so repeated status
polling does not explain all the tails. The earlier masked-IRQ and dual-timer
controls also remain valid. Internal flash/cell/PVT mechanisms, other debugger
effects and electrical causes are still unresolved. This is an explicit gap
in the fixed nominal timing model; no random delays were fitted, no historical
acceptance window was changed, and both recorded NVM issues remain open.
The full 32-case matrix remains its dated 30-pass/2-divergence result.

The current record is
[`jh01-nvm-ready-control-2026-11-16.json`](../../../models/evidence/jh01-nvm-ready-control-2026-11-16.json).
Prepare with `--revision 2 --include-characterization`, select `--cases nvmready`
and pass its saved child report paths to the same analyzer:

```powershell
python scripts/analyze_nvm_main_control.py --diagnostic nvmready <first-child-report.json> <second-child-report.json> --output <fresh-analysis.json>
```

The analyzer requires the READY pre-control, correct vector/hit count, positive
RAM progress and zero polling in every IRQ observation. It retains nominal
outliers and counter disagreement. The earlier `nvmmain` format remains the
default and its original raw pairs replay with unchanged samples and groups.
Characterization completion is not nominal timing parity or full NVM interrupt
qualification. The next timing-model work is a source-reviewed bounded
nominal/worst-case scenario contract for firmware robustness, keeping this
unsupported variation explicit while continuing other feasible board modes.

## Named timing scenarios (2026-11-16)

The exact C0 part now has two opt-in profiles under `pp-nvm-timing-v1`:
`observed-nominal` reproduces the existing constructor inputs;
`published-max` uses the write-page and erase-row maxima from DS60001632H
Table 46-36 as deterministic stress inputs. The latter retains the table's
3.3 V condition and simulation-only timing note. Applying those inputs to
both arrays and empty writes is a stress configuration, not new per-array
electrical characterization. Neither profile models the measured timing
distribution. Default generation remains unchanged.

Saved recipes accept `simulation.nvm_timing_profile` with explicit Renode
revision 2 and exact PIC32CM5164JH01048 target identity. Other devices,
revisions and QEMU reject this setting. The approved plan includes the
canonical profile and source/runner fingerprints; configuration drift or
recipe edits require a new plan. Runtime evidence checks the unchanged
generated platform loaded with readonly constructor parameters. This is
configuration verification, not physical timing attestation.

The factory can save the setting without hand-editing recipes:

```powershell
python scripts/prepare_firmware_peripheral_fixture.py FRESH_WORKSPACE --board ev29g58a --serial YOUR_PROBE_SERIAL --revision 2 --include-characterization --nvm-timing-profile published-max
```

Select `nvmready` for the validated main-row stress workflow. The factory
applies the explicit profile to all generated recipes; the historical nominal
timing tests deliberately keep their own windows and are not maximum-scenario
acceptance tests. A maximum-scenario comparison retains `simulation_scenario`
as a coverage gap even when hardware and simulator firmware checks complete.
It cannot become a passing hardware-timing claim.

One unchanged, previously paired ELF completed both profile runs through the
production Node/Python transport. Its independent firmware timers observed
the selected command durations, with zero unimplemented-model diagnostics.
The real native maximum-profile pair completed both firmware sides and
correctly reported `coverage_gap`; its outer acceptance `ok=false` is retained
as expected, not rewritten into a passing hardware comparison. Five default
platform/register/setup outputs (C0, B0, MC00, sibling JH01 and AVR) match the
previous staged generator byte for byte. This does not physically reverify AVR.

The current record is
[`jh01-nvm-timing-scenarios-2026-11-16.json`](../../../models/evidence/jh01-nvm-timing-scenarios-2026-11-16.json).
Analyze a saved maximum-profile child report explicitly:

```powershell
python scripts/analyze_nvm_main_control.py --diagnostic nvmready --nvm-timing-profile published-max CHILD_REPORT --output FRESH_ANALYSIS
```

Without the scenario option the normal analyzer refuses the gap result.
The scenario analysis verifies profile/configuration identity and retains
`physical_timing_equivalence=false`. The standalone real-transport acceptance
is `node vscode/test/nvm-timing-runtime.js CHILD_REPORT FRESH_OUTPUT`; it
runs both simulations against the saved immutable ELF and performs no new
physical programming. The Renode and unified PP CLIs expose the same
`--nvm-timing-profile` selection.

That checkpoint exercised main-row readiness, IRQ, data and control paths under
both profiles. The robustness exercise below extends data-flash, empty-write
and deadline/error checks. The C# model, historical acceptance windows and
original NVM failures remain unchanged. No additional mode is promoted by the
scenario checkpoint.

## Main/data robustness and deadline controls (2026-11-16)

The optional `APP=nvmrobust` case covers DF row 0 and the last main row, with
four repeats of full-page payload, explicit all-ones and cleared-buffer writes
on both arrays. It checks the entire scratch row before/after operations and
erases both rows before finishing. Exact C0 identity and timer-rate checks run
before NVM commands. The valid command allowlist is ER/WP, DFER/DFWP and PBC;
the only literal negative probes are missing-key PBC and reserved keyed 0x03.
No security, lock or user-row command is permitted.

The RAM deadline helper must succeed immediately when already ready, even
with zero budget. During erases and nonempty writes, a one-microsecond budget
must return while still busy; independent SysTick/TC snapshots establish that
the early return precedes completion. The same command is then drained with
a bounded longer deadline before any next command or flash access. This
tests software timeout reporting and recovery, not controller cancellation
or a permanently stuck device. Error observations retain PROGE/ERROR/READY
and cleared-state evidence separately for both arrays and both negative probes.

A fresh same-ELF physical/Renode pair passes all 48 operation observations,
32 short-deadline controls and four distinct error/recovery controls per engine.
Both counters agree within their read brackets. The unchanged ELF also
completes both named simulation profiles through the production transport,
including the configured empty-data-write delay. These are functional/control
checks; the analyzer explicitly reports nominal timing as unevaluated.

The observations also expose a main-empty timing gap:

| Write case | Hardware cycles | Default Renode cycles |
| --- | ---: | ---: |
| Main payload | 12492..12543 | 10567..10568 |
| Main all-ones | 1160..1177 | 10564..10565 |
| Main cleared buffer | 1160..1194 | 10564..10565 |
| Data payload | 10367..10384 | 10324 |
| Data all-ones | 922 | 907 |
| Data cleared buffer | 922 | 907..908 |

The current model has a data-empty fast path but uses the nonempty main-page
nominal for empty main writes. This is a newly observed timing-scope defect,
not something the robustness pass closes. An independent RAM READY-interrupt
holdout across scratch-row pages/cache settings is required before selecting
a C0 main-empty nominal and implementing a scoped fast path. Other part and
revision defaults must retain their prior behavior. The original strict NVM
timing failures remain open; no timing window or model value was changed.

The record is
[`jh01-nvm-robustness-2026-11-16.json`](../../../models/evidence/jh01-nvm-robustness-2026-11-16.json).
Prepare with `--revision 2 --include-characterization`, select `nvmrobust`,
and analyze a saved child report with
`scripts/analyze_nvm_main_control.py --diagnostic nvmrobust ... --output ...`.
The analyzer requires complete array/mode coverage, the idle positive control,
real early-busy deadline evidence and all four error/recovery observations.
`vscode/test/nvm-timing-runtime.js` recognizes both `nvmready` and `nvmrobust`
saved reports; both profiles are simulation-only replays of the saved ELF.

Earlier main/READY raw analyses replay with identical samples and groups,
and the earlier READY firmware still completes both profile replays. Relevant
regressions pass 78 tests with one expected absent-PIC18-build skip. Automatic
writes, other rows/widths/boundaries, IRQ/error/busy races, ECC/cache/power
interactions and full electrical or per-mode qualification remain work.

## Independent main-empty holdout and scoped fast path (2026-11-16)

`APP=nvmempty` independently measures main-empty completion through the RAM
READY interrupt. Its preregistered matrix has four last-row pages, CACHEDIS
values 1 and 3, cleared/all-ones buffer forms and four repeats: 64 observations.
The empirical 1056..1440-cycle interval includes instrumentation and was saved
before collection, together with the proposed 23750 ns controller nominal.
Both counters, LOAD, IRQ identity, SRAM progress, full-row readback and restore
controls must pass. Only guarded ER/WP/PBC commands are allowed.

One frozen ELF passes all physical observations before and after the fix.
The old model misses all 64 timing observations at 10560 cycles; the corrected
model passes all 64 at 1140 cycles. Physical ranges are 1181..1192 and
1180..1188 cycles. The override defaults to zero and is supplied only for the
exact C0 target. B0, MC00, sibling JH01 and AVR generated defaults are unchanged.
Nonempty/data timings and historical windows are unchanged.

The current `pp-nvm-timing-v2` contract includes main-empty timing in both
profiles; maximum stress cannot bypass that path. Both scenarios complete
48 robustness observations with independent timer/configuration checks on
one unchanged saved ELF. Historical v1 analysis retains its original values;
current execution requires a newly approved v2 plan.

The frozen 34-case attempt stopped with 30 passes, one missing-diagnostic-marker
gap and one Windows Access-denied startup failure. Fresh-host resume verified
30 rebuilt, identical retained cases and ran four remaining cases successfully.
This is a completed selection across sessions, not a uniform fresh 34-case
pass. The original RAM-master marker gap and older nvmctrl/nvmprofile timing
failures remain open despite passing repeats. No full mode is promoted.

The current record is
[`jh01-main-empty-fastpath-2026-11-16.json`](../../../models/evidence/jh01-main-empty-fastpath-2026-11-16.json).
Generate with `--revision 2 --include-characterization`, select `nvmempty`, and
retain the before/after default-profile child reports. Analyze them with:

```powershell
python scripts/analyze_nvm_empty_holdout.py BEFORE_REPORT AFTER_REPORT --output FRESH_ANALYSIS
```

The analyzer requires distinct runs on one probe, identical ELF bytes, all
64 combinations, raw UART integrity, explained failure counts and idle/empty
kernel-job cleanup. One-board ambient observations establish neither PVT
limits nor internal programming pulses. Wider command/width/error/ECC/cache
coverage and nonempty READY variability remain work.

The later diagnostic-drain checkpoint repairs the missing end marker observed
in the nominal robustness replay. Both profile replays now require complete
diagnostics and pass with the same saved ELF. Fresh unchanged-ELF robustness
and RAM-master physical pairs pass as well. See
[`jh01-diagnostic-drain-2026-11-16.json`](../../../models/evidence/jh01-diagnostic-drain-2026-11-16.json).
This changes runner logging, with no NVM model, timing input or acceptance-window
change. Earlier nominal timing failures and wider mode/PVT work remain open.

## Read-side timing controls retain both tails (2026-11-16)

`APP=nvmread` freezes the exact C0 identity,512KiB geometry,last-main-row
unlocked read guard and unchanged48MHz CPU/GCLK. The matrix uses READMODE0/1/2,
CACHEDIS0/1 (main cache enabled/disabled; DF disabled), RWS2/3, RAM READY IRQ
versus polling and four permuted repeats:192 observations per run. RWS0/1
at48MHz and reserved READMODE3 are excluded by DS60001632H26.6.2 and Table46-36.
Commands remain ER/WP/PBC only. RAM code, calls, literal pools and fault/timeout
loops are checked before physical execution; the loaded image ends at4624B,
far below scratch row0x7FF00. Final erase/readback, CTRLB, vectors and IRQ
controls pass. Both timers share GCLK0, so this is not an absolute-clock test.

Two byte-identical physical/Renode pairs complete. Silicon retains30 then68
original-window outliers:96 erases and2 writes across384 observations. Erase
tails appear in all12 read-side configurations, through both IRQ and polling.
The hardware erase range is23975..40464 cycles and write range10578..12498;
all384 paired counter readings agree within the measurement brackets. Renode
has no nominal outliers. These controls therefore do not eliminate the observed
tails, but four samples per path/configuration do not establish a distribution
or prove that read-side controls have no effect. No internal pulse mechanism,
timing-rule correction, maximum/PVT or electrical qualification is inferred.

The repeatable factory includes this optional characterization recipe with
`--revision 2 --include-characterization`. Validate retained child reports with
`scripts/analyze_nvm_read_control.py REPORT... --frozen PRERUN --output FRESH`.
The parser binds target/probe/ELF/model, the complete ordered matrix, full raw
capture, original windows, counters and owned cleanup. It retains disagreements
and outliers. Historical `nvmctrl`/`nvmprofile` failures stay authoritative.
Next isolate command history/payload/row state and a separate-clock completion
reference. The current chained record is
[`jh01-nvm-read-control-2026-11-16.json`](../../../models/evidence/jh01-nvm-read-control-2026-11-16.json).

## Separate-clock READY control (2026-11-16)

`APP=nvmref` uses TC0/1+SysTick from unchanged OSC48M and TC2/3 COUNT32
from GCLK1/OSCULP32K. The always-running internal reference needs no oscillator
configuration write (DS60001632H16.6.5). The exact C0 image owns only the last
main row, with ER/WP/PBC, RWS2 and main cache disabled. RAM command/ISR/wait,
literal pools and calls are reviewed before collection. Two50ms calibrations
bracket the matrix; each command records both reference-read spans. For each
calibration the ratio interval is inner/(ticks+1)..outer/(ticks-1). The hull of
pre/post intervals is used conservatively. Command lower/upper bounds are
max(0,(reference_ticks-1)*ratio_low-ref_pre-ref_post) and
(reference_ticks+1)*ratio_high. Exact rational comparisons classify a lower
bound above the unchanged historical maximum. Floats are display values only.

Two accepted byte-identical pairs complete256 physical observations; all96
erase outliers have separate-clock lower bounds above24480 cycles. Both fast
counters and all separate-reference intervals agree, through IRQ and polling.
No write outlier appears in these runs; the historical write failure remains
open. The internal reference is uncalibrated in absolute units, and pre/post
ratio agreement does not prove instantaneous clock stability or an internal
NVM pulse mechanism. No timing model/window is changed.

The first fixture failed cleanup. A preliminary correction passed, but review
found enabled timers were reset before disabling them. Both earlier runs and
their frozen images are retained and excluded from accepted verification. The
accepted fixture follows34.6.2.2: disable,synchronize,verify,then SWRST. Silicon
preserves DBGCTRL=1 on both TC0 and TC2; model30 returns0. The fixture explicitly
clears its owned debug bits and verifies restoration. This is an open digital
model discrepancy, separate from NVM timing; low-clock READSYNC delay also
remains approximate. Fix it with scoped regression evidence before calling
the timer reset mode qualified.

Generate with `--revision 2 --include-characterization`; analyze child reports
using `scripts/analyze_nvm_reference.py REPORT... --frozen PRERUN --output FRESH`.
The shared paired-report validator binds probe,ELF,model and owned cleanup.
The dedicated parser checks all128 ordered observations, clock routes, two
calibrations, legal-reset marker and full raw capture; disagreements remain
visible. Current chained evidence:
[`jh01-nvm-reference-clock-2026-11-16.json`](../../../models/evidence/jh01-nvm-reference-clock-2026-11-16.json).

The subsequent [TC software-reset checkpoint](../../../models/evidence/jh01-tc-software-reset-2026-11-16.json)
fixes the reference probe's DBGCTRL discrepancy with an independent all8-timer
holdout. A fresh frozen-reference pair agrees on reset state but retains59
separately resolved long erase intervals. Both original NVM timing failures,
low-clock synchronization timing and the broader NVM scopes remain open.

## Row-state and command-history controls (2026-11-16)

`APP=nvmhist` adds a reusable exact-C0 characterization recipe. Its 96 records
cover six raw row states (blank, an all-ones page write, the prior sparse
pattern, a zero word, zero page and zero row), explicit 0/240000-cycle quiet
intervals, RAM polling/IRQ completion and four rotated repeats. All data and
status checks stay active. Only the last main row at 0x7FF00 is writable;
commands are ER/WP/PBC, with no lock/security/configuration-row operations.
WP accepts ADDR within its page because page-buffer stores update that register;
ER requires the exact scratch-row base. The initial simulation rejection of an
overly strict page-alignment guard is retained as preflight development.

Measurements are stored in SRAM, with no UART output during collection.
Preparation erases also retain their two fast-counter values and separate-clock
read spans. The first preparation's prior raw contents are not asserted; later
preparations follow a verified erased row. A passing final erase/readback and
owned control/vector/IRQ/timer-clock restoration are required. The independent
OSCULP32K reference uses the same conservative pre/post calibration and sampling
intervals as `nvmref`; it is not an absolute clock or PVT qualification.

Two unchanged-ELF physical/Renode pairs complete. In the 192 target and 192
preparation erase samples, silicon retains 189 and 187 original-window outliers
respectively; all 376 are independently resolved long intervals. No fast-counter
or separate-reference disagreement is discarded. Long intervals survive all
six states, both quiet intervals and both completion paths. The unchanged
frozen `nvmref` control adds 64 long erases and one write outlier in 128 samples.
Four or eight samples per condition cannot establish a distribution or exclude
other state/history effects. No internal NVM mechanism or timing correction
is inferred, and the Renode timing profiles remain unchanged.

Analyze completed child reports with:

```powershell
python scripts/analyze_nvm_history.py FIRST_CHILD_REPORT SECOND_CHILD_REPORT --frozen FROZEN_RECEIPT --output NEW_ANALYSIS
```

The analyzer requires exact probe/revision, the frozen source archive and ELF,
complete diagnostics, raw UART integrity, every scheduled case and verified
idle/empty-job cleanup. It retains preparation outliers separately from the
target erases. The current record is
[`jh01-nvm-history-2026-11-16.json`](../../../models/evidence/jh01-nvm-history-2026-11-16.json).
The suite now contains 30 standard cases, 49 with characterization, 32 with
workflows and 51 with both. The 44 dated case rows contain 42 diagnostic/subset
passes and the same two historical timing divergences, rather than a fresh full
matrix. No full NVM mode is promoted.

All these measurements run with a debugger attached. Next implement and verify
autonomous execution/serial acquisition after official probe release, including
proof that the target runs and the same firmware is loaded, then compare this
state matrix. Debug attachment is a remaining acquisition variable, not an
identified cause. Continue clock/reset/PAC/ECC master/access modes independently.
The reviewed NVMCTRL debug errata describe debug ECC correction and debugger-only
DBGCTRL writes; they do not identify a mechanism for these observations
([DS80001000H, sections 4.3.1–4.3.2](https://ww1.microchip.com/downloads/aemDocuments/documents/MCU32/ProductDocuments/Errata/PIC32CM-JH00-JH01-Family-Silicon-Errata-and-Data-Sheet-Clarifications-DS80001000.pdf)).

The next [debug-release control](../../../models/evidence/jh01-debug-release-2026-11-16.json)
proves fresh UART challenge/progress after the public PP detach action and
verified empty-job cleanup. It performs no NVM commands. The stimulus must now
be bound into saved firmware recipes, with a reviewed startup gate, before the
NVM matrix can be compared after release. Both original timing failures and
all wider NVM acceptance scopes remain open; debugger attachment is still an
acquisition variable rather than an established cause.

The later saved-acquisition record
(`models/evidence/jh01-saved-acquisition-2026-11-16.json`) verifies this protocol
through the production firmware recipe/suite runner, with same-ELF Renode and
physical attached/released controls. Fresh-host resumption retains both cases
after rebuild/evidence checks without reprogramming. The acceptance image still
issues no NVM commands. The next experiment is a reviewed nonce-gated NVM
history image using these saved acquisition policies; both historical timing
failures and the original expectations remain open.

The [released-history record](../../../models/evidence/jh01-nvm-released-acquisition-2026-11-16.json)
now runs the original matrix behind that gate on one identical ELF. Four fresh
pairs alternate attached/released order. Hardware retains 192/192 long target
erases in each mode; preparation counts are 191/192 attached and 192/192
released. All 767 long intervals are supported by the separate clock, with zero
counter/reference disagreements. Renode remains nominal. The original timing
windows, model constants and both historical timing failures are unchanged.
Owned-backend release alone does not remove the difference in this setup;
physical probe absence and core-debug state remain unattested.

The optional gate precedes every NVM command, restores its startup SysTick and
flushes the echo before the buffered matrix. The ungated application's loadable
segments match its previous frozen image exactly. Analysis preserves the raw
bytes and removes only the three declared startup lines for the original strict
parser. A late-snapshot development run is retained separately and excluded
from the accepted four pairs. Normal hello firmware is restored.

Next make snapshot generation and its prelaunch enforcement a portable repository
command, then test a separately reviewed unoccupied main-flash row versus the
repeatedly used last row. Verify exact geometry, no image overlap and read-only
lock state; keep command, independent-clock and cleanup guards. Neither row
history nor a physical timing mechanism has been established as the cause.

The [repository freeze gate](../../../models/evidence/jh01-qualification-freeze-2026-11-16.json)
now supplies that step through a CLI/task in the current source checkout. It
checks source/workspace/ELF archives before native host launch; PP binds the
snapshot into approval and checks after build and before programming. Missing
snapshots are rejected before opening a host. Default challenge pairs and
fresh-host reuse pass on the board; NVM snapshot geometry/RAM checks pass without
probe I/O. This adds no physical NVM timing samples and changes no nominal
window/model constant. The earlier findings and both timing failures remain
open. Refresh the clean-clone checkpoint before publication, then pursue the
separately reviewed reserved-row comparison.


### Linker-reserved row comparison (2026-11-16)

The [two-row record](../../../models/evidence/jh01-nvm-row-comparison-2026-11-16.json) reserves the final 512 bytes from the linked
image and explicitly selects either 0x7FE00 or 0x7FF00. An ELF selector and
ROM_LENGTH symbol must match the frozen plan. Firmware requires an erased row
and an unlocked region 15 before commands, permits only ER/WP/PBC, and retains
all previous independent-reference, timeout, data and restoration guards.
DS60001632H 405-406 and 435 establish the 256-byte row/64-byte page and read-only
lock-bit semantics; the exact ATDF supplies the 512KiB main-array geometry.
Neither User Row nor security/lock commands are used.

Four fresh same-ELF Renode/silicon pairs keep the original windows. The adjacent
row has 12/96 attached and 29/96 released measured-ER outliers; its preparation
counts are 11/96 and 19/96. The last row has 96/96 measured and 96/96 preparation
outliers in both modes. All 455 long intervals are independently resolved with
zero counter/reference disagreements. Renode has no nominal outliers. All seven
RAM function addresses/bytes match between row images. Original gated and
ungated loadable segments remain byte-identical to their earlier controls.

This associates location with different observed frequencies in this run;
two images, sequential blocks, startup/physical conditions and unknown cumulative
erase history remain confounders. Debugger programming may erase both rows;
the adjacent row is not asserted virgin. Do not infer a wear mechanism, fit a
population distribution or close the original NVM timing failures. Next use
one ELF with balanced row interleaving and the same guards.

Preparation and freezing perform no probe operations (Windows/MSYS2 build):

```powershell
py scripts/prepare_firmware_acquisition_fixture.py build/row-neighbor/p --board ev29g58a --serial SERIAL --revision 2 --app nvmrowrelease --scratch-row 0x7FE00 --first-acquisition attached
py scripts/prepare_firmware_acquisition_fixture.py build/row-last/p --board ev29g58a --serial SERIAL --revision 2 --app nvmrowrelease --scratch-row 0x7FF00 --first-acquisition released
py scripts/freeze_firmware_acquisition.py build/row-neighbor/p --preserve-pid PID
```

Use `--packs-dir ROOT` when packs are elsewhere. Freeze each workspace, recording
every protected PID. Run physical workspaces sequentially through saved
`firmware_suite_plan`/`firmware_suite_verify`, or the native `peripherals` suite
with that workspace, exact device/serial, Code executable, report path and the
same protected PID list. Analyze each native result with
`scripts/analyze_nvm_acquisition.py NATIVE --frozen SNAPSHOT --output ANALYSIS`.
An integrity pass retains timing outliers; it does not mean nominal agreement.
Restore the reviewed normal hello recipe through the positive acceptance path
(`board-paired --reuse-recipe` for an existing saved recipe). The default
fault/repair harness expects a deliberately broken fixture. Explicit fixture
revision now travels through setup and is asserted in its plan.

142 software cases pass. Final normal hello passes on silicon and Renode with
DID 0x11060202 and verified empty-job cleanup. A worker-startup failure and an
operator's wrong fault/repair invocation are retained; the latter's B0 model
run is excluded from C0 qualification. No startup reliability fix is claimed.
All six protected process identities/HTTP endpoints survive, without visual
requalification. All 832 mode statuses and both historical timing failures stay
unchanged. The checkpoint is local/unpushed and not newly clean-clone-qualified.


### Single-image balanced row pairing (2026-11-16)

The [interleaved record](../../../models/evidence/jh01-nvm-interleaved-2026-11-16.json) removes the separate-image control:
`APP=nvminterleaverelease` runs 96 buffered observations, 48 per reserved row.
For each of the 24 physical state/gap/method combinations, each row goes first
once. Two repeats per condition/row retain the total observation budget while
pairing adjacent samples. A schema 2 row plan binds both ordered addresses in
an ELF manifest, excludes both from the linker ROM, checks both erased before
commands, refuses an invalid active selector, and erases/readbacks both at exit.
All original timing windows, clock/reference checks and deferred UART remain.

Four fresh same-ELF Renode/silicon pairs use attached/released/released/attached
acquisition. Last-row measured and preparation outliers are 192/192 each.
Adjacent measured counts are 14, 20, 39, 46 of 48 across runs (119/192 total), with
11, 18, 37, 46 preparation outliers (112/192). All 615 long intervals are independently
resolved with zero counter/reference disagreements. Renode has no outliers.
The difference persists within one image; its mechanism is unresolved. Increasing
adjacent-row counts retain history/time/physical-condition questions. Do not
infer wear or a population distribution. Paired cycle differences retain the
existing uncertainty brackets; a small signed difference is not a speed verdict.

The reviewed source schedule implies 97 ER, 64 WP and 112 PBC commands per row/run,
including final erase. These are expected command budgets, not hardware wear
counters; debugger chip erase and unknown prior use remain excluded.

```powershell
py scripts/prepare_firmware_acquisition_fixture.py build/row-pairs/p --board ev29g58a --serial SERIAL --revision 2 --app nvminterleaverelease --repeats 2
py scripts/freeze_firmware_acquisition.py build/row-pairs/p --preserve-pid PID
```

Use the same saved suite/native runner and strict acquisition analyzer as the
two-image workflow above. The analyzer reports each row/policy and each adjacent
pair; its integrity success does not imply nominal agreement. 159 software cases
pass, legacy gated/ungated loadable segments remain unchanged, and normal hello
is restored with matching silicon/model DID 0x11060202 and empty-job cleanup.
All six protected identities/HTTP endpoints survive without visual requalification.

Both historical timing failures and all 832 mode statuses remain unchanged.
Before changing timing behavior, review a further less-exercised control row or
independent flash-timing documentation, retaining chronology and expanding all
linker/manifest/runtime guards before any new address. Continue feasible CCL
truth/pair1 modes while that source/experiment work remains open; do not repeat
this unchanged matrix as a substitute for new evidence. Local checkpoint only,
without new clean-clone or GitHub publication claims.

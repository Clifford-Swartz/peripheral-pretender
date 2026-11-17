# Repeatable board qualification

The goal is to finish the feasible board work without requiring a person to
choose the next task after each test. The work queue covers the exact device,
the board's electrical constraints, firmware/build/programming, Renode,
debugging, signal inspection, integration cases and the PP chat user workflow.

The first goal is EV29G58A, PIC32CM5164JH01048 revision 2, probe
MC020093005RYN000804. Its saved queue is
`acceptance/qualification/ev29g58a.goal.json`. The initial inventory has 53
peripheral/core instances and 63 work items. The nine historical paired passes
remain scoped baseline evidence; they do not mark every instance/mode done.

## Start another exact board

```
python scripts/prepare_board_goal.py --board <catalog-id> --serial <probe> --revision <observed-number> --output <new-goal.json>
python scripts/prepare_board_goal.py --check <new-goal.json>
python scripts/prepare_board_goal.py --next <new-goal.json>
```

Creation reads the exact board/device descriptors, the reviewed self-test
manifest when available, and evidence belonging to that board. It never builds,
connects, programs, overwrites an existing queue, or inherits sibling evidence.
The reported revision must be checked against the physical device before use.
An omitted revision is unknown, not an inferred match.

The active agent reads this queue, reviews the device modes and board facts,
and records progress in it. The generator is the initial inventory and validator;
it is not yet a complete autonomous implementation or a physical qualification
certificate. PP's saved matrix tools already execute the paired tests; the
board goal coordinates the engineering work that creates and repairs those tests.

### Carry board constraints into each new queue

A reviewed board can name `qualification_facts: "qualification.json"` in its
catalog entry. `tools.pp.board_facts.load()` validates that board-local file
against the exact device, package, every bonded GPIO, numbered edge contact,
and the catalog's header nets. Goal preparation fingerprints the file and
copies its loaded/reserved-pad constraints, candidate unloaded GPIOs and source
conflicts into `board.facts.catalog_facts`. A change invalidates the saved queue
until it is reviewed and reconciled. Boards without facts keep an unreviewed
inventory; they do not inherit the first board's constraints or evidence.

The first board's [facts](../../tools/pp_web/boards/ev29g58a/qualification.json)
account for the QFN48 package's 38 GPIOs, its separate exposed ground pad, all
48 J5 edge contacts, and the UART, SWD, LED, button, I2C pull-ups, touch, CAN and
LIN loads. The 23 candidate unloaded edge GPIOs are planning candidates, not
electrically qualified pins. Touch population and cut straps need inspection.
Four source conflicts remain explicit: CDC directions, touch rework resistor
references, LED polarity, and the fitted LIN transceiver. Firmware GPIO readback
does not resolve optical LED polarity. Do not automatically follow conflicting
touch resistor rework instructions.

J5's 48 catalog contacts now provide 96 drill/castellation anchors in the shared
project graph. The two PA27 contacts share one MCU signal. NC, ID, RESET, VOFF
and VBUS have labels but no invented GPIO or ideal supply connection; VTG uses
the existing target-VDD bench rail. Image-derived coordinates have a declared
0.2 mm estimate of position uncertainty and are not manufacturing coordinates.
Full board UI, electrical fixture and peripheral-mode acceptance remain open.

### Carry reviewed mode plans into each new queue

A board can name `qualification_mode_plan: "mode-plan.json"`. The generic
`tools.pp.board_modes.load()` validates the exact board/device, descriptor
hash, declared silicon revisions, source hashes and every instance of each
reviewed IP/version family. It expands the family review into separate
instance work items, with exact bases, IRQs, clocks, DMA triggers and mux
alternatives. Modes start as `todo`; a review supplies no passing evidence.

The C0 Nano plan adds 18 modes to each of six SERCOMs, 17 modes to each of two
CAN controllers, 18 modes to each of eight TCs and 22 modes to each of three
TCCs. RSTC's seven, PORT's eight and DIVAS's nine previously manual modes
are now catalog data too. EIC adds 15 modes, EVSYS 14, and each ADC 25.
WDT's 16, RTC's 17 and DMAC's 22 bring this to 510 prospective entries across
29 instances. Clock/power/FREQM reviews add seven more, bringing the current
plan to 36 reviewed instances and 596 prospective entries. Access/memory
reviews brought the catalog to40 instances and657 entries. The AC/DAC/CCL
review brought it to43 instances and717 entries. The remaining core, trace,
PTC, ICM, PDEC, SMBIST and fuse reviews bring the exact C0 catalog to all53
descriptor instances and832 prospective entries. NVMCTRL retains its five
prior IDs/scopes, and CCL's four manual IDs/scopes are retained within its
source plan. All717 prior entries are retained; the ten new families add115.
An unknown revision or B0 does not inherit this C0 review. The saved queue
validator rejects silently removed modes, reduced acceptance, changed bindings
or missing fixture constraints. Descriptor/plan changes require explicit
review and reconciliation, preserving prior work and evidence.

The three migrated reviews retain their mode IDs and original scopes, with
explicit acceptance/actions and source hashes. PORT's LED scope now says
digital readback, keeping the unresolved optical-polarity conflict explicit.
Bindings include alias ranges, bus, PAC identity and flags alongside clocks,
events and instance parameters. A fresh C0 queue inherits all53 reviews;
passing statuses/evidence are never copied from the old manual queue.
Every mode-plan reference names the actual `mode-plan.json` and its hash;
the prior expansion accidentally substituted the instance name in that path.

Bindings include exact instance parameters and event IDs. Optional modes can
declare `requires_params`; the loader records whether that unit is present
for this instance and retains explicit absence/negative-test work when it is
not. TCC0 dead time/swap/matrix must not be copied to TCC1/2, nor TCC0/1
dithering/pattern behavior to TCC2. TC0/1 and TC2/3 paired roles differ from
standalone TC4..7. TC0/5, TC1/6 and TC2/7 share IRQs; shared clock channels
also remain explicit. Descriptor presence/absence never counts as a passing
hardware test, and queue validation rejects invented optional units.

Every pending task must retain a concrete `next_action`. Unreviewed instances
carry an explicit source-review/software gap; reviewed modes carry an
unverified-implementation/test gap. Neither is an external blocker. Fuse and
security work starts with read-only definitions/identity and offline checks;
the goal never authorizes programming persistent locks, security or fuses.

Apply the board facts before selecting pins. SERCOM1 can be tested in another
mode by buffering observations in RAM and restoring VCOM before printing.
Documented same-pad SPI loopback is feasible initial software work; it is not
an external-fixture blocker. I2C peers, high-speed pin restrictions and fitted
CAN/LIN paths still need their own reviewed fixtures. The DFP CAN
`MSG_RAM_ADDR=0x200000000` conflicts with the exact device's 32-bit memory map;
message RAM uses its real SRAM at `0x20000000..0x2000FFFF`.

### Validate digital pull-stimulus fixtures

For boards with reviewed facts, fixture preparation validates `TEST_PIN_GROUP`,
`TEST_PIN` and `TEST_EXTINT` before creating a workspace. The pin must be an
unloaded, bonded GPIO with the exact function-A EXTINT route. The EIC and EVSYS
recipes require a firmware route line and save `.pp/gpio-test-route.json`,
including descriptor/facts/header hashes. The Nano defaults to PA04/EXTINT4;
the old PA16/EXTINT0 default was connected to LIN TX and is rejected.

Use `--gpio-test-pad PA10` to prepare a validated PA10/EXTINT10 alternative.
The factory changes only the isolated workspace header, requires reviewed
facts and an exact EIC mapping, and rejects loaded/reserved/unbonded choices.
The emitted line identifies the actual numeric group/pin/EXTINT used by the
firmware. Both CONFIG0 and CONFIG1 paths have separate passing paired EIC/EVSYS
captures; EVSYS/probe sense setup now selects the correct bank for EXTINT8..15.
Legacy boards without facts retain their current default behavior and cannot
use this override until facts are supplied. These are digital path tests, not
full EIC/EVSYS or electrical qualification.

### Generate ADC sequence bindings

The standard C0 manifest now includes `adcseq` with
`fixture_generator: "adc-sequence"`. The factory validates compatible reviewed
ADC/EIC/EVSYS/DMAC IP versions, ADC0 host/ADC1 client roles, the 48 MHz firmware
clock, exact silicon DID/revision and an unloaded EIC route. It writes
`src/pp_adcseq_plan.h` and `.pp/adcseq-plan.json` before building. The firmware
rejects another DID before test-peripheral changes; a Nano ADCSEQ build without
the generated plan fails at compile time. Legacy MC00 defaults remain local to
the old board path.

Named descriptor events provide ADC0 RESRDY 68, START/SYNC users 28/29 and
result DMA trigger 42 (ADC1 is 43). The old MC00 constants were RESRDY 67 and
DMA36. PA04 selects EXTINT4/EIC event20; `--gpio-test-pad PA10` selects
EXTINT10/event26 and CONFIG1 automatically. Both routes have scoped paired
passes using the same ELF for simulation and silicon in each pair. Their
required diagnostic line identifies the selected route and IDs.

The probe checks internal timing deltas, scan/free-run/overrun state, event
start/inversion/flush, RESRDY output, six ADC0 result DMA beats and dual-converter
flags. Timing windows are unchanged from the original U2247 probe and passed
the C0 experiment. They do not establish CPU cycle accuracy or analog/PVT
qualification. ADC1's independent modes, full IRQ/DMA, external inputs,
calibration, filters/debounce, sleep and debugger behavior remain separate
prospective work. See [ADC C0 notes](../research/peripherals/adc-u2247-jh01-c0.md).

The EVSYS source counts are retained as a review issue: datasheet feature
prose says 100 generators/50 users, DFP parameters say 101/51, and its tables
contain 99/49 named rows. Generator indices omit 2 and 86 in 1..101; named
user indices omit 0 and 42 in 0..50. Generate only exact named bindings;
do not fill the holes or turn the counts into an assumed valid ID range.

### Generate identity guards and watchdog reset checks

`fixture_generator: "dsu-identity"` supplies a shared exact-device guard to
reviewed tests that need no pin fixture. It requires an applicable revision
review and a DSU signature mask covering every non-revision bit, then writes
`src/pp_device_plan.h` and `.pp/device-identity-plan.json`. Firmware verifies
the DID before test-peripheral changes. This is an identity guard, not a
peripheral qualification result or an assumed identity for another board.

The standard C0 manifest now includes `wdt`. The Nano build requires the
generated guard and refuses an initially set ALWAYSON bit. The existing U2251
checked test passes on C0 without widening its timing windows: register masks,
write synchronization/protection, early warning/restarts/IRQ, legal window
clear and six retained-SRAM reset paths. Each reset checks RCAUSE.WDT.
All CTRLA test writes mask to ENABLE/WEN; ALWAYSON and UserRow/fuses are never
written. All period encodings, oscillator/PVT limits, sleep/debug, clock gating
and broader reset retention remain separate modes, not implicit passes.

The RTC/DMAC reviews preserve source conflicts rather than invent features.
RTC's DFP declares timestamp trigger62 and one tamper input, while chapter23's
dependency table has no DMA request and all three register views omit
timestamp/tamper controls; the exact descriptor has no RTC pins. The GP
prose/table buffer assignment also conflicts, and only GP0EN is defined in
CTRLB. DMAC's generic event prose names CHEVCTRLx where U2223 uses CHCTRLB.

Optional `rtcgp` originally collected 21 disabled-RTC GP/compare observations;
15 phases differed. The original collector and difference receipt remain
unchanged. Collection success was not alias conformance, and its arbitrary
raw ALARM encodings proved no calendar behavior.

The standard `rtcgpcheck` follow-up uses valid calendar baselines, asserts the
observed enable/buffer rules, and adds 48 GP patterns and six live compare
gates across all three views. The original model fails 36 checks while the
same ELF passes silicon. After the scoped correction, that unchanged ELF
passes both targets and its UART matches exactly. The corrected model gates
GP reads/writes with GP0EN, stages a GP0 write through GP1, permits independent
GP1 writes and suppresses compare/alarm while GP is enabled. It is selected
only for PIC32CM5164JH01048 C0 with RTC03608; unknown/B0/other parts retain
their prior behavior. The generated RTC table supplies hooks for these
accesses. Full source-mode acceptance remains open.

GP busy onset and completion within a bounded wait are checked. The model's
nominal two-source-clock completion is not a measured phase/latency contract.
Partial accesses, busy/enable/write races, untested shared-buffer sequences,
retention and wider RTC modes need their own evidence. See the
[watchdog/RTC checkpoint](../research/peripherals/wdt-rtc-jh01-c0.md).

Current board/model limitations now summarize active scoped gaps. A saved
reconciliation maps every former history paragraph to the current summary;
dated records and negative evidence remain available. Fixed subset defects
must not keep appearing as unfixed in current PP coverage data, nor erase
the modes that still need work.

The mode-family validation bound is now 64: the former limit of16 would stop a
whole-board source review before accounting for the first board's 53 instances.
Exact IP/version matching, one review per instance and source/hash validation
still apply; increasing the bound supplies no extra review or pass.

## Work loop

1. Inspect current evidence and choose the highest-priority feasible item.
2. Review authoritative device/board sources and define the item’s per-mode
   acceptance checks. Include relevant clocks/reset, synchronization, protected
   writes, errors, interrupts, DMA/events, pin paths and timing limits.
3. Reproduce missing or failing behavior with a small test. Decide whether the
   cause belongs to firmware, the model, the test, board data or a physical fixture.
4. Implement the feasible fix. Keep exact-device, board and revision rules
   scoped; do not loosen expectations to accommodate incorrect behavior.
5. Run the same immutable ELF in Renode and on the approved exact board. Run
   affected existing-target regressions and retain the raw result/hash evidence.
6. Save the result, unresolved uncertainty and next experiment, then continue.

Use `workspace_firmware_suite_plan` and `workspace_firmware_suite_verify` for
paired matrices. The reviewed manifest lives in `acceptance/selftests`; fresh
isolated workspaces can be generated with
`scripts/prepare_firmware_peripheral_fixture.py`. The normal workflow retains
per-case reports and partial matrix results and checks probe cleanup.

### Resume a saved matrix

Pass the same `resume_report` workspace path to both
`workspace_firmware_suite_plan` and `workspace_firmware_suite_verify`, alongside
the new approved `plan_id`. Use the saved `suite-report.json`, including a
cancelled or incomplete report. A report still marked running is accepted only
when its recorded owner process is confirmed absent; a live or uncheckable
owner is refused.

The resume plan binds the source report, per-case reports and immutable ELF
snapshots into approval. Every selected case is rebuilt once. A case can retain
its original passing pair only when the rebuilt ELF, exact target, recipe,
task, simulator runtime/revision/profile and declared case scope match. Both
raw transcripts are rechecked against the current expectations. Changed ELFs
or plans run again; changed saved evidence requires replanning or repair.

Retained cases have status `reused`, `fresh_hardware_run: false`, and a hashed
`reused_from` reference to the original pair. They do not reconnect or program
the board. The matrix reports `counts.reused` and `uniform_fresh_run: false`;
it is not a fresh qualification of those cases. Omit `resume_report` for a
uniformly fresh matrix. Original reports stay unchanged across repeated resumes.

The isolated native acceptance fixture can be reproduced with
`scripts/prepare_firmware_resume_fixture.py`: its first reviewed case finishes,
then `matrixwait` deliberately waits in simulation. Run the peripherals harness
with `--cancel-case matrixwait`, release the documented test macro, and run a
separate host with `--resume-report <saved-suite-report>`. This tests process
cleanup and recovery; the workflow control case is not peripheral coverage.

## Evidence and completion

Every present descriptor instance stays on the queue. A passing instance needs
a reviewed, nonempty mode plan and hashed paired-run evidence covering every
mode in that plan. A paired report must pass simulation and hardware checks on
the goal's exact board/device/probe and attest to the same ELF. Workflow checks
can reference hashed JSON check reports with `ok: true`. These are dated records;
final acceptance still requires fresh runs after relevant implementation changes.

The validator checks identities, hashes, queue completeness and evidence shape.
The agent must inspect the test/report and assess whether its declared scope
actually proves the acceptance criteria. A nonempty evidence field alone is
not sufficient. If board, descriptor, suite or baseline evidence inputs change,
review and reconcile the existing queue, retaining history and invalidating
affected conclusions; do not silently replace progress with a fresh checklist.

A missing software model, missing test, failing assertion or difficult bug is
pending engineering work. It cannot be used as an external blocker to finish
the goal. Genuine fixture, physical-access, external-service, missing-source or
irreversible-action constraints require a concrete reason, attempted
alternatives, and an action that would unlock progress. Continue other feasible
items while a fixture is unavailable. Report externally blocked coverage as a
remaining qualification boundary, never as passing.

Completion requires the reviewed inventory to be accounted for, all feasible
checks passing with reproducible evidence, fresh PP-chat acceptance and a tested
procedure for the next supported board. The goal must remain active while
feasible engineering work remains. This does not claim electrical qualification
across every voltage, temperature, production tolerance or silicon revision.

Preserve user demo sessions, use Renode as the primary engine, leave parked AVR
physical re-verification parked, never set security/persistent lock bits, and
clean up only owned runtimes. Finish physical runs on a known passing image with
the probe idle.

## Current first-board progress

The exact-C0 standard manifest now contains25 scoped cases,
including the original NVMCTRL commands/geometry/lock/execution checks,
data-flash ECC, a separately characterized nominal-timing holdout, ADCSEQ, WDT
and the checked RTC GP subset. Internal FREQM/PLL and measured-rate-step
checks now run by default; their source-derived routes preserve core/VCOM.
The step test retained an original-model failure and unchanged-ELF fix; see
[clock/FREQM scope](../research/peripherals/clocks-freqm-jh01-c0.md).
`dsucheck` adds generated exact-identity CRC, mailbox, reversible PAC and
state-restoration checks; its original-model failure and unchanged ELF
are retained. See [DSU/PAC memory scope](../research/peripherals/dsu-pac-memory-jh01-c0.md).
`ramecc` now adds initialized CPU scratch SEC/DED/scrub, parity holdouts, narrow
reads, guarded faults, IRQ and cleanup checks. Its original generic-model
failure and same-ELF correction are retained; see
[MCRAMC scope](../research/peripherals/mcramc-jh01-c0.md).
`rammasters` adds generated DSU/DMA bindings and initialized scratch error
integration:18 CRC cases,28 DMA data cases,16 descriptor/writeback cases and
26 CPU narrow/full-word write cases. Physical holdouts include mixed and
parity-only DED; a narrow DED write commits bytes while preserving an error
for the later read. Master errors do not raise a CPU abort. The test has its
own original-model failure and same-ELF comparison; wider master paths remain
separate work.
`aclogic` adds768 internal DAC/AC/CCL observations across all four comparators,
all12 AC-to-LUT input routes, both truth polarities,16 independent state
patterns and two DAC operating points. Generated free output pins observe
LUT0..2, with LUT3 linked into LUT2. The initial physical clock-restoration
failure is retained; restoration now waits for exact saved clock values.
The older AC case also requires a generated free-pin plan: PA12 CMP0 and
PA10 event output on this Nano, leaving PA18 LIN untouched. Unknown/B0 Nano
profiles expose a revision/fixture gap instead of using that old hard-coded
loaded-pin route; their default suite now has seven cases. Legacy MC00
remains a separate route and is checked against its recorded silicon contract.
See [AC/DAC/CCL C0 scope](../research/peripherals/ac-dac-ccl-jh01-c0.md).
The earlier uniformly fresh full matrix contains 16 cases. The ADCSEQ route
pairs and current affected-case regression are separately dated evidence,
not a new uniformly fresh25-case full matrix. The later WDT subset, RTC/DMA/ADCSEQ
regression and board-boot workflow are also separately dated; RTCGP observation
collection is not a conformance pass.
The recorded CCL and NVMCTRL self-test issues are closed with hashed paired
evidence. Their broader instance mode inventories remain in progress.

`canloop` checks both CAN controllers using four internal frames each: classic
standard/zero-byte, classic extended/eight-byte, FD standard/12-byte and FD+BRS
extended/64-byte. It checks SRAM payloads, FIFO0/event acknowledgments,
TX/RX interrupts, bit-timing configuration and rejected protected writes.
The same immutable ELF passes Renode and silicon. The Renode adapter delegates
message handling to its built-in MCAN engine and applies exact C0 register
masks, CREL/MRCFG and local NBTP/DBTP storage/protection. Selection is limited
to PIC32CM5164JH01048 revision 2; B0 and other parts retain their prior model.
No PORT mux or transceiver is changed. Configured rates are not measured bit
timing, and this subset does not qualify full CAN filtering, FIFO/queue/error,
clock/sleep/debug, external bus or electrical behavior.

Self-test manifests can restrict a case with `revisions: [2]`. Fixture
preparation selects it only with a matching explicit `--revision`; an
unknown/other revision produces a visible revision requirement rather than
silently running a C0-specific test. Simulator plans resolve the default
revision, preserve explicit selections, reject undeclared revisions, bind
the selection into the run, and prohibit mixed revisions within one matrix.

Optional measurement recipes belong in `characterization_cases` in the same
board manifest. Prepare them with `--include-characterization`; otherwise
the standard acceptance matrix remains unchanged. The Nano's current
characterization apps, `nvmtiming`, `nvmscan` and `divasprobe`, collect
controlled/whole-data-flash timing samples and DIVAS bus observations. The scan modifies all data flash. A passing
measurement run means its declared data/status/specification-limit checks
passed; timing agreement requires analysis and an independent holdout.
`nvmprofile` is the separate acceptance case for the characterized C0
nominal locations and empty-write behavior.

For example, to reproduce the C0 characterization with fresh saved recipes:

```powershell
python scripts/prepare_firmware_peripheral_fixture.py E:\pp-jh01-characterization\p --board ev29g58a --serial MC020093005RYN000804 --revision 2 --include-characterization
python scripts/run_hardware_recovery_test.py --code <Code.exe> --workspace E:\pp-jh01-characterization\p --serial MC020093005RYN000804 --device PIC32CM5164JH01048 --suite peripherals --cases nvmtiming,nvmscan --report <fresh-report.json> --timeout 900
```

Omit `--include-characterization` to prepare the standard25-case C0 matrix.
Add `--include-workflows` to also prepare reviewed board workflow cases.
For this exact C0 Nano it adds `boardboot`: startup, PA19 digital LED-pad
readback, system-reset cause and BSS/data reinitialization. The recipe requires
both boot phases. It also adds `debugprobe`, with six deterministic function
visits and volatile RAM writes for debugger acceptance. These are separate
workflow checks. The standard matrix contains25 cases; with both reviewed
workflow cases it has27. Optional characterization cases can be selected
independently. Earlier recorded 15-case matrices predate `debugprobe` and retain
their original scopes.

Omit `--cases` when running that workspace to execute its entire saved
matrix. Keep training samples separate from fresh holdout samples, retain
the exact revision and ELF/runtime hashes, and never fit a timing model
merely by broadening an existing passing window. Other revisions do not
inherit the C0 timing contracts.

### Generate serial routes from the reviewed board data

The standard `spiloop` case uses `fixture_generator: "sercom-spi-loopback"`.
Fixture preparation calls `tools.pp.serial_fixture.spi_loopback_plan()`, checks
the exact revision/mode review, board loads, DSU identity and supported APBC
clock layout, then writes `src/pp_spi_plan.h` and `.pp/spi-loopback-plan.json`.
The recipe consumes this header; it needs no per-workspace hand-written pin map.
Boards without the required reviewed data are refused before workspace creation.

The generator selects unloaded PAD0/PAD1 data/clock pairs for five SERCOMs.
SERCOM1 has no unloaded alternatives. Its explicit board-data exception uses
only the existing PA00 target-TX line for SPI data, unmaps probe-driven PA01
from SCK, keeps it a GPIO input, buffers observations in RAM and restores the
UART before reporting. Every configuration checks that this RX pin remains
unmuxed/input before writing SPI DATA. Pin configuration, mux, DIR and OUT
state are saved and checked after restoration.

Each instance exercises 32 combinations of CPOL/CPHA, data order, 8/9-bit size
and two configured rates, with eight vectors each, plus enable-protected writes
and an RX-disabled control. That is 1,536 checked returned values across six
instances. Same-pad data loopback does not measure clock/data edges, external
peer interoperability, electrical limits or complete SPI IRQ/DMA/buffer modes.
SERCOM1 has no physical SCK output in this fixture.

The same fixture now adds four receive-buffer cases per instance: 8/9-bit
characters with immediate/delayed overflow notification, FIFO order, delayed
zero marker, W1C status/error clearing, disable with unread/overflowed data and
fresh receive after re-enable. Nine masked-NVIC pending checks per instance
exercise DRE/RXC/TXC enables, already-set flags, masking and clearing. This is
24 buffer cases and 54 pending checks, not interrupt-handler or DMA qualification.

The first wider probe passed silicon and exposed two shared Renode SPI defects:
IBON was ignored and RX disable retained unread data. `PP_Sercom` now reports
immediate overflow without an in-band marker, and flushes unread/overflow state
on RX disable while preserving the separate ERROR W1C latch. The unchanged
ELF passes afterward. The existing MC00 I2C/SPI app still matches its physical
golden transcript exactly; no fresh MC00 or AVR physical claim is made.

SPI traffic on VCOM TX appears as raw UART noise on silicon. The first attempt
completed every firmware check but failed acceptance because the noise and
the first post-restore diagnostic shared one line. The firmware now emits a
CRLF boundary before its required diagnostic; raw noise remains in the capture.
The earlier 15-case and scoped three-case runs retain their original scopes.
A subsequent fresh 16-case matrix passes with the receive-buffer correction.
Its separate report retains every case's own immutable ELF and raw evidence.

### Explicit simulator execution conditions

A saved Renode recipe can add `simulation.execution`:

```json
{"mips":48,"max_block_size":1}
```

Both integers are required: MIPS is 1–10000; maximum translation-block size
is 1–2047 instructions. Unknown, partial, null or QEMU execution profiles
are rejected. Profiles are optional; omission preserves existing defaults
and does not create an execution attestation for that legacy run.

The recipe/approval identity and simulator runtime plan bind the profile.
Every selected matrix case must use the same profile, including whether
one was explicitly supplied. The isolated runner reads both actual CPU
properties before and after the run and refuses missing, clamped or
changed settings. Reports retain `runner.execution.requested`, `before`,
`after` and `verified`. Source fingerprints include the execution code,
common runner and isolated worker. Replanning is required after changes.

Prepare a whole matrix under explicit conditions without editing recipes:

```powershell
python scripts/prepare_firmware_peripheral_fixture.py E:\pp-jh01-execution\p --board ev29g58a --serial MC020093005RYN000804 --revision 2 --mips 48 --max-block-size 1
```

The standalone runner also accepts these controls:

```powershell
python -m tools.pp run firmware.elf --engine renode --machine pic32cm-jh01-cnano --revision 2 --mips 48 --max-block-size 1 --timeout 60 --json
```

MIPS controls simulated instruction execution rate; it does not configure
the device's clock registers or reproduce CPU pipeline/memory access costs.
An explicit profile improves reproducibility, not qualification by itself.
Select it from reviewed experiment conditions and keep silicon timing
comparisons separate. Interactive simulator pacing is unchanged.

The earlier 12-case matrix and targeted CCL repair are retained as history.
The earlier 13-case matrix passed all selected cases using one explicit-C0
runtime snapshot, with exact ELF/runtime/report hashes and zero reported
simulator diagnostics. The evidence is
`models/evidence/jh01-c0-qualified-cases-2026-11-14.json`.

NVM characterization and independent holdout evidence are saved separately
in `models/evidence/jh01-nvm-timing-2026-11-14.json`. Cell/payload-dependent
program-pulse variation, PVT behavior, advanced ECC/cache/debug/power paths,
loaded CCL pads and the remaining board instance modes remain open. The
saved queue still has 58 work items requiring completion or a concrete
external dependency. The persistent goal remains active.

The first DIVAS record covered 1,152 arithmetic vectors and the declared
access/flag/protection subset separately. It is now also included in a fresh
14-case matrix with one explicitly attested execution profile. The reviewed DIVAS mode plan retains timing,
clock gating, sleep, pending reset and invalid IOBUS triggers as engineering
work. See `docs/research/peripherals/divas-u2258.md` and
`models/evidence/jh01-divas-2026-11-14.json`. The standard factory selects
14 cases for explicit C0; optional characterization adds three (17 total).

The earlier explicit-execution matrix record is
`models/evidence/jh01-c0-execution-2026-11-14.json`: all 14 declared cases
passed under 48 MIPS and maximum block size 1, with before/after receipts
and zero simulator diagnostics. Its fixture gaps remain explicit. A separate
DIVAS characterization run reports a coverage gap and two fixed-DLZ trace
differences; the passing arithmetic case does not qualify those paths.

The next-board procedure has also been exercised on a read-only MC00
inventory: 45 instances/53 pending items, unknown physical revision retained,
no JH01 evidence inherited, existing-file overwrite refused, and check/next
commands preserving saved state. This closes the procedure-validation task,
not MC00 physical qualification or the complete board goal. See
`models/evidence/board-workflow-repeatability-2026-11-14.json`.

The saved-matrix workflow has now passed its native cancellation and
fresh-host resume audit. TC completed before cancellation during the owned
Renode process for a deliberate workflow control case. Earlier evidence was
unchanged, the owned processes exited, the probe was idle and protected user
runtimes survived. A separate host rebuilt both cases, retained the identical
TC pair and executed one fresh control pair. Its declared fixture gaps remain
`coverage_gap`, and `uniform_fresh_run` is false. The control case adds no
peripheral coverage. The evidence is
`models/evidence/board-matrix-recovery-2026-11-14.json`.

On November 15 the boot workflow audit found and repaired a C0 software-reset
cause mismatch (Renode EXT versus silicon SYST). A fresh matrix then passed
all 14 peripheral cases and `boardboot` under one attested 48 MIPS/block-1
runtime, with zero simulator diagnostics. A separate host rebuilt and repeated
`boardboot` with the same ELF/runtime. Both initial and post-reset BSS/data,
board startup and PA19 digital LED-pad checks passed. The board was restored to
passing hello with the probe idle. This closes the boot workflow task, with
58 pending items; RSTC/PORT instances remain partial. The new primary record is
`models/evidence/jh01-c0-boot-workflow-2026-11-15.json`.

The paired report now preserves failures/divergence ahead of coverage gaps.
Digital pad readback does not establish emitted light or electrical limits.
Reviewed RSTC/PORT mode plans include the remaining reset-domain retention,
pin/mux/IOBUS/event/sleep and measurement work. Core production PP debugger
acceptance now passes on Renode and the exact C0 silicon, including explicit
loopback ownership, source breakpoint hits, inspection, stepping, reset and
reconnect. Simulator cancellation during startup and lost upload responses
also clean up and permit a fresh launch. Physical worker-preparation and DAP
launch cancellation, plus backend/worker crash recovery during pending reads,
have passed native acceptance. Owned Renode/HTTP process loss during upload
and pending debugger reads has also passed a separate native audit. Broader
adapter capabilities remain open;
the debug task stays in progress and 58 board work items remain. See
`docs/design/renode-debugger.md` and the scoped core record
`models/evidence/jh01-debug-core-2026-11-15.json`.
Physical recovery can be repeated with `--debug-recovery all`; see
`docs/design/hardware-debug-recovery.md` for ownership and evidence requirements.
Simulator process-loss acceptance uses `--simulator-recovery all`; see
`docs/design/simulator-debug-recovery.md` for the Windows ownership contract.
Shared function breakpoint and controlled write/readback/restore acceptance
uses `--debug-capabilities all`; see `docs/design/shared-debugger-edits.md`.
The saved debugger capability plan keeps conditional/hit-count and
instruction/data breakpoint work separate from these scoped checks.
`--suite board-breakpoints --breakpoint-phase target` exercises actual instruction
and RAM-write stops, native-list preservation and PP's manual breakpoint
commands. The `conditions` phase uses the fixture's iteration counter to check
the requested visit. See [target breakpoint design and procedure](target-breakpoints.md)
for adapter limitations, the reviewed isolated MPLAB correction and the
difference between binding, observed execution and a complete comparator audit.

The `access` phase distinguishes the fixture's read and write accesses and
checks a write at the SRAM base. The exact-C0 physical run passes these 32-bit
watch checks with the unchanged ELF. The `capacity` phase combines four code
and two data comparators, rejects overflow and tests independent removal.
Retain missing stopped-event runs alongside the passing instrumented probe;
immediate update/continue still reproduces a missing event and stale PC, with
the visit counter advanced. Target halt versus event/cache behavior remains
under investigation. The v2
isolated MPLAB correction fixes overlapping DAP IDs and discarded zero-address
DWARF entries in addition to instruction comparator release. Read-side `main`
source locations now agree with the independent ELF lookup, while raw data-stop
reasons and a return-line discrepancy remain open. The full debugger task,
instance/mode inventories and real-model PP-chat acceptance remain unfinished.

The next debugger audit made vendor user/cache directories private to each
owned worker and added opt-in native event/thread diagnostics. The reviewed v3
agent also joins an old run-loop interrupt helper before reuse. Tests of the
actual installed class reproduce the unjoined-helper assertion without the
agent and pass five lifecycle checks plus four diagnostic identity/nonce checks
with it. Ordinary physical debugging and backend-crash recovery pass afterward.
The current traced capacity probe passes all six visits, but a no-trace holdout
still missed an event after the lifecycle correction, and another run returned
an inconsistent symbol value. These findings do not close the debugger task.
The saved next action distinguishes native halt processing, controller state
and expression cache behavior using the retained failures and raw-RAM/PC
diagnostics. All 58 remaining board work items stay on the queue.

The subsequent v4 audit reproduces two lost-transition defects in the installed
debugger class: a memory read can overwrite a newer state on exit, and a native
HALT can be ignored during `READING`. The exact-class correction preserves newer
states under the original monitor and lets the existing HALT processing run.
Thirteen deterministic installed-class checks pass without controller I/O. A
fresh physical capacity run with diagnostic mode off passes all six visits,
then repeats them after three restarts in the same session: 24 visits total.
Fresh physical read/read-write/base-write checks also pass; the Renode adapter
still explicitly supports only the write watch mode. These scoped passes do
not establish the cause of every historical missing stop or expression mismatch.
Raw data-stop provenance, remaining PC/line cases, access widths and the broader
debugger, peripheral and PP-chat acceptance remain pending. The queue retains
all 58 remaining work items and the earlier failed reports.

The next exact-C0 audit qualifies the controller debug-status path with an
explicit `--debug-status-probe` access run. It verifies a halted DHCSR, two DWT
comparators, DFSR clear/readback before execution, fresh DWTTRAP on all four
read/read-write/write stops, and comparator match consumption on a second read.
After removing each watch, an ordinary manual pause sets HALTED without
DWTTRAP. The adapter's memory read agrees with the controller DFSR value in
these cases. The active `ArmV7DebuggerModule` inherits a default halt-cause
method that returns no control point; DAP still reports generic entry/pause.
Post-halt comparator addresses have already been cleared, so the next fix must
capture fresh status and comparator/control-point correspondence at the native
run/halt boundary and carry the result through DAP. It must preserve the negative
pause controls and identify the actual data breakpoint. This audit qualifies
the status path, not complete data-stop reporting or the full debugger task.

The v5 correction carries the captured native control-point cause and registered
watch ID into DAP. Fresh physical word read/read-write/write stops now report
`data breakpoint` with the matching ID; the explicit probe verifies the saved
capture after production has consumed MATCHED. Three pauses after watch removal
report pause without old IDs. A diagnostics-off mixed four-code/two-data run
passes 24 firmware visits and 25 individually checked data stops, including
two-to-one watch replacement and three restarts with fresh watches after reset.
A pause with a watch still installed also carries no hit IDs.

The acceptance retained and corrected three distinct failures: protocol ID
serialization, stale pending ENTRY state on a later pause, and a retired
comparator whose address was cleared while FUNCTION was retained. Twenty-one
strict-proxy/installed-method cases cover cause capture, event serialization,
identity removal, pending-entry consumption and retired-slot handling. Nine
native class hashes are guarded. Broader widths/ranges, instruction address
variants, expression/unwind work, complete reliability and PP-chat/board mode
coverage remain open; the queue still has 58 pending work items. The current
Renode cppdbg front end advertises write watches only. Its read/read-write gap
needs a backend/product support audit rather than a board limitation label.

That [backend audit](../../models/evidence/jh01-debug-renode-watch-backend-2026-11-15.json)
now passes direct-GDB word write, read and access watches on the same immutable
fixture ELF in installed Renode 1.17.0. All three watches are removed before a
second-visit negative control. Exact DID/revision, stop IDs/types/order, source
and runtime fingerprints, unchanged inputs and owned-process cleanup are checked.
Eighteen validator tests reject plausible values with incorrect provenance.
The reusable command is documented in the [target-breakpoint procedure](target-breakpoints.md).
PP's cppdbg read/read-write path remains an implementation task, not a physical
board blocker or a passed product feature. The saved queue remains at 58 pending
work items and keeps the full debugger workflow open.

### Complete individual modes with evidence

Individual mode completion is validated even while its parent instance is
in progress. A passed mode must name its own hashed paired-run evidence and
appear in that reference's `covered_modes`. The report must pass on this
exact board/device/probe/revision, retain the unchanged ELF snapshot and
matching simulator hash, and complete both firmware self-checks with zero
exit codes. A parent observation, check-only receipt or stale ELF cannot
qualify a mode. Fresh queues continue to start every mode as untested.

The C0 standard suite now contains30 cases, or35 with the five optional
characterizations and32 with the two workflows. The `icmhash` recipe
uses a generated exact-device guard, independent padded SHA vectors and
bounded descriptor lists. The additional `icmctrl` recipe checks finite
compare/writeback memory, descriptor flag suppression, IRQ controls, ISR
consumption and observed idle-controller reset retention. Its fresh five-case
PP matrix passes both ICM probes, SRAM-master, core and corectx. Other dated
case results stay explicitly retained; this is not a fresh30-case matrix.
Three SHA known-answer modes and one finite writeback/compare mode have
scoped paired evidence; the other ICM modes and the whole instance remain open.
See the [ICM procedure](../research/peripherals/icm-u2010-jh01-c0.md).

### Reuse the CCL input/event fixture

At the CCL event checkpoint, the exact-C0 standard suite had26 peripheral cases, including `cclevent`.
Use the existing peripheral-fixture entry point; `--gpio-test-pad PA10` gives
an independently validated high-bank EIC source. The generated
`.pp/ccl-extended-plan.json` and `src/pp_ccl_extended_plan.h` bind mixed APBC/APBD
timer clocks, named LUT event users, a separate PORT source monitor and unloaded
observation pins. The same generator serves the optional `cclx` diagnostic.

`cclevent` accepts only the checked TC/ALTTC and event subset. `cclx` retains
the documented ALT2 routing expectations and currently fails on physical C0
and Renode; it is deliberately outside standard acceptance. Characterization
selection now gives31 combined cases; workflows give28. Unknown/B0 default
selection remains7 and cannot inherit the C0 fixture. Evidence is individually
dated and scoped, not a fresh full26-case or electrical qualification matrix.
See [CCL experiment notes](../research/peripherals/ac-dac-ccl-jh01-c0.md).

### Attest unrelated runtimes after outer cleanup

`run_hardware_recovery_test.py --preserve-pid <live-pid>` is supported for
ordinary peripheral matrices and board boot runs as well as debugger and
cancellation acceptance. Repeat the option for each reviewed unrelated demo
or backend. Resolve current process identities before starting; a historical
PID is not proof that the same process still exists.

The external runner refuses a missing protected process before launching a
host, saves PID/name/creation time, and checks again after its own profile
cleanup. `external_process_guard` retains both observations, changed/missing
identities, native completion and cleanup status. A reused PID, failed
observation or failed cleanup cannot produce an overall pass, even if the
native paired checks passed. A watchdog timeout stays a failure when the
protected processes survive. The guard covers only the explicitly selected
processes; HTTP and UI behavior remain separate checks. Do not silently
rebaseline a replacement process during a run.

The native suite also checks these identities before its disposal. The
external check closes the previous gap after the outer watchdog's cleanup.
Cleanup still selects only the unique generated Code profile and descendants,
with creation-time checks; the guard never terminates a protected process.

The simulation helper reads Node's request as UTF-8 bytes. Locale decoding
of a redirected Windows pipe can otherwise turn a tolerance symbol or a
non-ASCII firmware path into different text, falsely failing the unchanged-plan
guard. Keep that guard: the correction is the protocol encoding. A subprocess
regression forces a cp1252 pipe locale, sends Unicode coverage and a Unicode
ELF path, and must reach the intentional ELF-hash rejection before execution.

### Complete inventory and core characterization

All53 exact-C0 descriptor instances now have source-reviewed plans:832
prospective checks, with all717 previous scopes retained and115 added.
Source review does not qualify a mode. The saved queue preserves its prior
passing workflow evidence and observations while refreshing source/binding
hashes and appending the newly reviewed modes.

The `core` case adds complete descriptor-derived flash/SRAM MPU
mapping, validated fault recovery, all32 NVIC enable/pending aliases,
priority/masking/nesting, VTOR and bounded SysTick/SVC/PendSV controls.
The exact silicon and default stable Renode now pass both bounded `core`
and `corectx` probes using the separately named PP native contract. Standard
selection is28, combined characterization33 and workflows30. A fresh28-case
paired matrix passes every selected case while retaining four declared
inventory/fixture gaps and overall `coverage_gap`; a separate fresh boardboot
pair checks reset behavior. Earlier failed pairs and the rejected isolated
nightly remain evidence. No complete core/board/electrical qualification is
inferred. See the
[core inventory and experiment notes](../research/peripherals/core-remaining-jh01-c0.md)
for sources, retained invalid-probe correction, runtime boundaries and
PTC/ICM/PDEC/MTB/SMBIST/fuse fixture requirements.

Build the pinned native contract with `scripts/build_armv6m_core.py`; it
adds `translate-pp-armv6m-le.so` without replacing the stock core. Re-entering
its destination checks source pins and patch identity before rebuilding.
Saved plans include the selected native library hash, and missing/changed
libraries require a new plan. Source-only bootstrap compiles dependencies
together and rejects errors explicitly. The saved-suite catalog, selection,
resume validator and chat schemas share a128-case bound, with the64KiB file
limit retained.

Protected-process observations use direct process start times. Parent/owner
discovery validates its CIM snapshot against the live process before using
that same full start-time representation, avoiding false disappearance due
to different timestamp precision. Stale owner snapshots fail closed, and
the conversion is culture-independent. These are selected-process checks,
not full UI/session reliability qualification.


### Private debugger frontend checkpoint (2026-11-16)

The saved C0 goal now includes
`models/evidence/jh01-debug-private-mi-2026-11-16.json`. Its Windows x64 private
MI adapter passes native word read/write/read-write watches, registered stop
identity, replacement/removal/manual preservation, core inspection/mutation and
four Renode/HTTP loss-and-recovery cases. A fresh pinned-source build and cached
replay work without changing Microsoft's installed adapter. The reusable builder
and local-build boundary are in `debug/mi-engine/README.md`.

This adds scoped debugger evidence, with no peripheral-model version or passed
mode changes. The queue remains active: 58 of 63 top-level tasks are pending,
and the 832 mode entries retain 4 scoped passes. Release/notice integration,
wider watches, function/data setting limitations and full UI/real-model chat
acceptance remain work. Physical-only comparator capacity is not counted by a
simulator-only test selection.


### Frozen full-board audit and reopened timing issues (2026-11-16)

The current primary record is
`models/evidence/jh01-frozen-board-audit-2026-11-16.json`. A fresh 32-case
standard/workflow matrix completed with 30 paired passes and 2 NVM nominal
timing divergences. All 32 build/program actions used the identical ELF on
Renode and silicon, all 32 Renode runs exited cleanly, and all hardware jobs
returned to an empty kernel job and idle probe. The implementation fingerprints
remained frozen. This is an audit completion, not a 32-case passing result.

Both failed images passed on the first byte-identical targeted repeat; a second
repeat reproduced a main-flash erase outlier in `nvmprofile`. Historical tight
nominal windows and model timings were left unchanged. Timing variability versus
measurement/debug interference remains unresolved; clean inspected data/status
checks do not establish full flash or electrical qualification.

The queue reopens `issue.nvmctrl` and adds `issue.nvmprofile`, retaining the old
resolution evidence. Its current counts are 60 pending tasks out of 64, with
832 modes: 738 todo, 90 in progress and 4 scoped passes. The NVM timing mode is
now in progress. The peripheral model remains version 26; no C# behavior change
was made to obtain these results.

Private Windows worker startup/release now uses kernel-job ownership. Scoped
cancellation, backend/worker/controller loss, benign early-crash schedules and
quarantine checks have evidence in the same record. See
`hardware-process-supervision.md` for the contract and remaining limits. Release
packaging, wider debug/UI/chat coverage, other physical targets and electrical
qualification remain work.

### Simulator request framing and final restoration (2026-11-16)

Publishing the richer audit metadata exposed a separate simulator transport
defect: a valid request exceeded the helper's old 32 KiB read limit and was
truncated before JSON parsing. Both sides now enforce a 1 MiB UTF-8 frame,
including its newline. Oversize requests fail before spawning a helper; stdin
stays open for parent-death monitoring.

`models/evidence/jh01-simulation-transport-2026-11-16.json` records the retained
failure, implementation hashes, boundary and real-helper checks, and a fresh
same-ELF hello pass on Renode and physical C0 hardware. The probe returned idle
with an empty kernel job. Focused Python checks passed 60 tests with one expected
missing-PIC18-build skip; the real Node-to-Python transport check passed too.
Both existing demo HTTP sessions and the regular MPLAB backend were preserved.

This transport fix has not received another full 32-case run. The frozen audit
keeps its original fingerprints and 30-pass/2-divergence result. Its intermittent
NVM timing issues remain open, the model stays at version 26, and no additional
mode has been promoted. The work queue remains at 60 pending tasks out of 64.

### Reproducible main-flash timing controls (2026-11-16)

The current primary record is
`models/evidence/jh01-nvm-main-control-2026-11-16-r2.json`. It retains the frozen
32-case result without rerunning or promoting it. Two fresh byte-identical
`nvmmain` diagnostic runs add 256 physical command observations with ten
nominal outliers. SysTick and a separate TC counter agree within their read
brackets on every observation; four outliers occur with interrupts masked.
This narrows the measurement diagnosis without proving the flash mechanism.

`nvmmain` is an optional, exact-C0 characterization recipe. It does not change
the standard cases, their historical timing limits or the Renode model.
`scripts/analyze_nvm_main_control.py` checks saved raw UART, ELF identity,
complete control coverage and probe/job release, then retains outliers and
counter disagreement. A diagnostic pass establishes its declared observation
and data/control checks. It does not establish nominal timing parity.

The [NVM research notes](../research/peripherals/nvmctrl-03929.md) describe the
controls, reproduction command and next READY-interrupt experiment. The queue
retains both open NVM issues, 60 pending tasks and four scoped mode passes.
The normal hello firmware was restored in a separate fresh same-ELF pair;
its report is linked from the saved goal's restoration history.

### READY-interrupt timing comparison (2026-11-16)

The current primary record is
`models/evidence/jh01-nvm-ready-control-2026-11-16.json`. Two fresh byte-identical
`nvmready` runs retain 256 hardware observations with 29 nominal outliers,
including 17 through the READY interrupt. RAM-vector pre-controls pass; every
IRQ wait records positive SRAM progress, zero repeated NVM status reads, one
interrupt and IPSR22. Dual timers agree within their read brackets. The long
intervals therefore reach observable READY completion; repeated status polling
does not explain all the timing tails. The internal/electrical cause remains
unresolved, and the fixed nominal model does not represent this variability.

The optional characterization recipe and shared analyzer retain raw evidence
and independently checked control identities. Earlier `nvmmain` raw pairs
replay unchanged. Relevant regressions pass 67 tests, with one expected skip
for the absent PIC18 build. No model behavior, historical timing acceptance
or mode status was changed. The original frozen matrix retains 30 passes,
2 divergences and four declared gaps. Both NVM issues remain open; the saved
goal still has 60 pending tasks and four scoped mode passes.

Normal hello firmware was restored in a fresh hardware/Renode same-ELF pair;
its separate receipt is linked in the goal history. Timing-model scenario work
and other reviewed board modes remain pending rather than external blockers.

### Explicit NVM timing scenarios (2026-11-16)

`models/evidence/jh01-nvm-timing-scenarios-2026-11-16.json` records the
`pp-nvm-timing-v1` contract. Exact C0 saved recipes, both CLIs and the factory
accept `observed-nominal` or `published-max`; the selection is optional and
bound into approval and runtime configuration evidence. Maximum-profile
results always retain a simulation-scenario gap. Matching firmware completion
under a stress scenario does not establish hardware timing equivalence.

One unchanged ELF completes both scenarios through the production transport,
with independently observed timer inputs and zero unimplemented diagnostics.
The native maximum-profile pair completes its firmware checks and correctly
retains `coverage_gap`/outer `ok=false`. Five preexisting default platform,
register and setup contracts remain byte-identical. The C# model and default
timing inputs are unchanged; opt-in scenario behavior is explicitly different.

The [NVM notes](../research/peripherals/nvmctrl-03929.md) contain the repeatable
factory/analysis commands and the remaining data-flash, empty-write and error
scenario work. Relevant gates passed 140 broad tests, 113 final focused tests,
43 analyzer/profile checks, and 54 publication checks with one expected missing
PIC18-build skip. These overlapping gates are not a unique-test total or a new
full hardware matrix. The frozen matrix, open NVM issues and qualification
mode counts retain their existing boundaries.

### Main/data robustness extension (2026-11-16)

The current record is `models/evidence/jh01-nvm-robustness-2026-11-16.json`.
The optional `nvmrobust` case checks main/data payload, all-ones and empty-buffer
operations, real short-deadline busy returns followed by bounded drain, idle
zero-budget success, and four safe command-error/recovery controls. A fresh
same-ELF hardware/Renode pair passes 48 observations and 32 deadline controls
per engine; the same image completes both named simulation profiles. This
extends firmware/control evidence without claiming nominal timing agreement.

The data expose another timing defect: hardware main-empty writes complete
around 1160..1194 cycles, while the model retains its nonempty-page nominal
around 10564..10565. The [NVM notes](../research/peripherals/nvmctrl-03929.md)
retain raw-derived ranges and the independent page/cache holdout required
before a scoped model fix. No timing was retuned or window widened. Both NVM
issues, the frozen 30-pass/2-divergence matrix and four scoped mode passes stay
unchanged. Current regressions pass 78 tests with one expected PIC18-build skip;
earlier analyzer and READY scenario replays retain their contracts.

### Scoped main-empty repair and interrupted audit (2026-11-16)

The current primary is
`models/evidence/jh01-main-empty-fastpath-2026-11-16.json`. A preregistered
64-sample RAM READY-interrupt holdout reproduces the main-empty model defect
and verifies its exact-C0 repair with the same ELF and unchanged interval.
Other-target defaults remain byte-identical. Timing contract v2 includes the
new parameter in both profiles; historical v1 reports retain their definitions.

A frozen 34-case audit stopped after 30 passes, a RAM-master diagnostic-marker
gap and a Windows helper-startup Access-denied error. Saved resume rebuilt and
verified 30 identical retained cases and completed four fresh cases. Both v2
robustness scenarios also pass. Reports distinguish retained evidence, fresh
execution and unresolved qualification failures. A passing retry does not
close an intermittent reporting or timing defect.

The saved goal retains the two NVM timing issues and adds the RAM-master
diagnostic issue: 61 pending tasks and four scoped mode passes across the same
832 planned modes. The missing end marker suggests asynchronous logging versus
level/backend teardown ordering; it still needs an independent reproduction
and regression. Windows startup reliability also remains open. Normal-image
restoration and protected-session checks are separate hashed receipts.

### Diagnostic end-marker drain (2026-11-16)

The current primary is `models/evidence/jh01-diagnostic-drain-2026-11-16.json`.
The missing-marker issue was reproduced with the owned logger consumer paused:
restoring Info before draining discarded both a queued Debug diagnostic and
the Debug end marker. A later flush could not recover those entries.

Production now drains the final marker and preceding evidence before restoring
the level. The controlled test verifies all three diagnostic classes and
excludes a warning after the boundary. An initial candidate also drained the
begin marker; two platform-load timeouts rejected that placement. The final
code preserves begin behavior and uses the public flush API only at the end.
That rejected candidate and the legacy loading control remain in the evidence.

Five diagnostic tests, 89 runner/portability tests, eight fresh production
helper replays and both timing scenarios pass. Fresh RAM-master/robustness
physical pairs also pass with unchanged ELF hashes and complete logs. The
earlier 34-case interrupted/resumed audit was not rerun under this runner
change. Its original failures remain immutable.

The reusable simulation-only replay accepts saved paired reports and derives
the board/device/revision from each reference:

```powershell
node vscode/test/diagnostics-runtime.js FRESH_OUTPUT CHILD_REPORT...
```

It performs four fresh helper runs per reference, checks unchanged ELF/report
hashes, requires both markers and rejects unexpected coverage gaps. These runs
add no physical evidence. The timing-profile helper now enforces the same
diagnostic requirement, retaining the intentional maximum-scenario gap.

Only the recorded logging issue is closed. The saved queue has 60 pending
tasks and the same four passed scopes across 832 planned modes. Historical
NVM nominal-window failures and Windows Access-denied startup remain open;
broader backend/version/schedule reliability and electrical qualification
are not established.

### Windows identity exit race (2026-11-16)

`models/evidence/jh01-process-identity-exit-race-2026-11-16.json` is the current
primary. A stressed native kernel probe reproduced a metadata-query failure
after an initial live-handle check. The repair accepts exit only when that same
handle becomes signaled; live denial, timeout and failed-wait controls retain
errors. Future job failures include API/PID/wait-state or bounded bootstrap
command/traceback context.

The final-source holdout has zero aborted snapshots in 1577 observations,
with all 149 raw metadata misses confirmed as exits. The 60-test Python gate,
nine native job cases, six bridge scripts and 18 bounded early-crash schedules
pass. Four fresh unchanged-ELF RAM-master, robustness and workflow pairs pass
on hardware and Renode. The earlier 34-case selection was not rerun.

This closes a reproduced generic Windows race. It does not retrospectively
attribute the old untraced startup Access-denied error or establish full startup
reliability. The saved queue retains that distinction, both NVM nominal timing
issues, 60 pending tasks and four passed scopes across the same 832 modes.
Continue feasible peripheral work and capture any startup recurrence using
the new context. See [process supervision](hardware-process-supervision.md)
for the policy, controls and qualification boundary.

### NVM page-buffer observations and strict UART comparison (2026-11-16)

The current primary is
`models/evidence/jh01-nvm-width-divergence-2026-11-16.json`.
The optional generated `nvmwidth` recipe collects 6016 snapshots: main last row
and data-flash row0, four pages, all four CACHEDIS values and every within-page
start offset for byte, halfword and word stores. ECC remains enabled and MANW
is checked before every store. Its command allowlist is ER, DFER and PBC;
it never issues page programming, security, fuse or persistent-lock commands.
The raw record captures fault count, STATUS, INTFLAG, ADDR and both PBL words.
Completion proves collection and restore controls, not model agreement.

Two fresh physical sessions with the same frozen ELF reproduce identical
matrices. All byte and aligned stores agree with Renode; all 2432 unaligned
halfword/word stores differ in status or buffer side effects despite agreeing
fault occurrence. The pinned native slow IO-store path decomposes unaligned
stores into bytes, consistent with the observed NVM byte-hook effects. This is
a CPU-path hypothesis pending an independent SRAM/register control and isolated
native fix. Neither the native core nor NVM model was changed for this result.
[Arm DUI0662B](https://documentation-service.arm.com/static/5f04abc8dbdee951c1cdc9f7),
sections3.3.4 and4.3.6, requires unaligned accesses to fault; the next probe must
check fault PC and unchanged canaries before any core promotion.

Deterministic observation recipes can now require the generic policy:

```json
"comparison": {"uart": "normalized-bytes"}
```

This compares complete raw captures after CRLF/CR normalization only. It
preserves invalid UTF-8 bytes, validates raw hashes/lengths and records the
first differing byte and normalized hashes. Differing bytes produce `diverged`
even when all declared completion checks pass. Missing or corrupt raw evidence
produces `incomplete`. The policy is approval-bound and rechecked before saved
evidence can be reused. Recipes without it retain declared-check comparison.
The generated `nvmwidth` recipe opts in automatically; a fresh production pair
reports the reproduced divergence without manual report editing.

The normal capture bound remains65536 bytes. A recipe can explicitly set
`serial.max_bytes` to1024..262144; the factory carries a reviewed case's
`serial_max_bytes` into that field. Both capture helpers and Node transports
enforce the bound, which is included in the approval plan. nvmwidth uses262144
and completes a roughly201KiB capture within the existing60-second timeout.

For a saved child report, independently verify every matrix entry with:

```powershell
python scripts/analyze_nvm_width.py CHILD_REPORT --frozen PRERUN_JSON --output FRESH_OUTPUT
```

The analyzer rejects missing/duplicate records, bad identity/ECC/restore
controls, changed ELF, missing diagnostics and unverified debugger/job release.
Its semantic comparison remains authoritative over the original observation-only
receipt. That original receipt is retained unchanged. No NVMCTRL or core mode
is promoted; historical nominal timing failures remain open.

Cache-scope correction: the historical nvmempty timing holdout used CACHEDIS1
and3, which both disable the main-array cache and toggle the data-flash cache.
It did not establish main-cache-enabled timing. The new all-four-cache buffer
observations do not extend that timing claim.

### C0 native alignment repair (2026-11-16)

`models/evidence/jh01-armv6m-alignment-2026-11-16.json` records this repair.
The previous width divergence remains retained as pre-fix evidence. An
independent frozen `corealign` image proves the CPU-path defect: silicon passes
216 SRAM/register cases with90 precise alignment faults; native v1 completes
those90 accesses without fault. It also reports CCR.UNALIGN_TRP as clear.

Contract v2 enforces ordinary halfword/word data alignment before both direct
memory access and IO decomposition, with the original fault PC preserved. The
C0 NVIC exposes the architectural read-only trap bit. The exact-C0 selector
requires the separately named v2 library and hashes its bytes; missing v2 cannot
fall back to v1. Both v1 and stock cores remain unchanged. The NVM peripheral
model and all nominal timing windows remain unchanged.

The same frozen216- and6016-vector images now match their saved physical
captures completely in candidate replays and fresh physical pairs. The strict
UART policy reports the NVM pair as passed automatically, and the full parser
checks zero mismatches. Fresh core/corectx controls and debugger-probe pairs
pass. Simulator instruction/write-watch hits and preservation of native
breakpoint entries pass. The older MPU initial-RNR difference is retained;
that recipe restores its observed initial value and does not assert equality.

The reusable analyzer for the independent alignment fixture is:

```powershell
python scripts/analyze_core_alignment.py CHILD_REPORT --frozen PRERUN_JSON --output FRESH_OUTPUT
```

It checks every case identity, original fault PC/exception, firmware error mask,
data expectation, canaries, restore controls, raw evidence and failure count.
The original interrupted fixture setup and native compilation failure remain
available. The native build command and both versioned source contracts are
documented in [Renode build instructions](../../renode/README.md).

This closes the measured simple-access alignment/width issue. It does not
qualify all ARMv6-M instructions/access variants or a complete NVMCTRL/core mode.
Historical nvmctrl/nvmprofile READY timing failures, other core/board modes and
electrical/PVT work remain open. Current C0 preparation yields30 standard
recipes,45 with characterization or32 with workflows; using both options
yields47 after the main-ECC addition below. Successful collection or growth
of that catalog is not qualification.

### C0 NVM busy-command boundaries (2026-11-16)

`models/evidence/jh01-nvm-busy-boundaries-2026-11-16.json` records this subset.
The optional `nvmbusy`
characterization fixture checks64 combinations of main/data flash, row erase or
nonempty page write, four secondary-attempt controls, error clear/no-clear and
two minimum delay budgets. Both delay budgets include snapshot overhead; they
do not measure exact command-to-command timing.

Only DF row0 and the last main row are modified. Busy code, literal pools and
timeout loops execute in SRAM with interrupts masked. Secondary attempts are
no command, valid PBC, missing-key PBC or keyed reserved03. No lock, security,
User Row or fuse commands are issued. MANW is required and both caches are
disabled; ECC/fault-injection and interrupt-enable controls remain zero.

A fresh same-ELF physical/Renode pair agrees on all320 snapshots/1920 register
fields. All48 secondary attempts set PROGE/ERROR while busy;24 early clears
remove those errors without disturbing the original erase/write. The other24
retain the errors through READY. Every case checks the full original row and
positive recovery, and the fixture finally erases both scratch rows. No model
or timing-window change was needed.

The reusable parser rejects incomplete matrices, wrong identities, unobserved
busy states, failed data/recovery controls and invalid error/clear semantics:

```powershell
python scripts/analyze_nvm_busy.py CHILD_REPORT --frozen PRERUN_JSON --output FRESH_OUTPUT
```

The unchanged ELF also passes the explicit observed-nominal and published-max
simulation scenarios. The maximum scenario retains its declared simulation
gap; these state-trace checks do not establish physical timing equivalence.
A timeout records a diagnostic and stays in SRAM; permanent-stall recovery is
not qualified. Historical nvmctrl/nvmprofile timing divergences remain open.
That checkpoint added only this new case:35 of37 dated case rows passed and two
diverged, without a fresh full-matrix rerun or any complete-mode promotion.

### C0 NVM interrupt and pending-state boundaries (2026-11-16)

`models/evidence/jh01-nvm-irq-boundaries-2026-11-16.json` records this subset.
The optional `nvmirq`
fixture checks eight ERROR enable/clear/mask sequences across both scratch
arrays and erase/nonempty manual write:32 cases. Its command path, handler,
literal pools and bounded timeout loops execute from SRAM. The source allowlist
is ER/WP/DFER/DFWP/PBC; only DF row0 and the last main row are modified. Both
caches are disabled and ECC/fault injection remains off.

Each case captures seven register/IRQ snapshots and two handler slots, checks
the entire original row and positive recovery, and finally enables READY as a
delivery control. The first image checked counts/data in firmware and all
states through the saved parser. A second frozen image moves all1536 captured
state expectations into firmware, so ordinary PP runs enforce the same rules.
Its fresh physical pair agrees with Renode on all224 snapshots and64 handler
slots. There are52 actual handler entries:20 early and32 READY controls.

On this C0 board, source ERROR W1C or masking alone leaves the already-latched
CPU interrupt pending. Those cases deliver an ISR with the cleared flag or
disabled source visible. Explicitly clearing NVIC pending too suppresses the
early ISR; late enable/re-enable of a sticky error delivers it. These are
observed bounded sequences, not every IRQ priority/timing/power/reset behavior.

The physical trace is retained as a parser test fixture. Mutation tests reject
lost pending state, ineffective explicit clears, wrong mask mirrors, spurious
handlers, wrong IPSR, missing sticky errors, incomplete matrices, changed target
bindings and unverified cleanup. Re-run the complete capture checks with:

```powershell
python scripts/analyze_nvm_irq.py CHILD_REPORT --frozen PRERUN_JSON --output FRESH_OUTPUT
```

The final ELF passes both explicit timing scenarios with configuration receipts
and the expected maximum-scenario gap. No timing equivalence, permanent-stall
recovery or complete NVM mode is claimed. SERR/DERR/FLTCAP, ECC counter/capture
interactions, simultaneous enabled sources and other command/automatic-write
boundaries remain work. The two relevant mode rows now show partial work in
progress; only the same four ICM mode scopes are passed. The dated baseline is
38 cases:36 pass, two historical timing divergences remain open, and no full
matrix was rerun for this addition. No model or timing-window change was needed.

### C0 data-flash ECC counter and syndrome repair (2026-11-16)

`models/evidence/jh01-nvm-ecc-counter-2026-11-16.json` records the DF repair.
The optional `nvmeccirq`
recipe combines all32 READY/ERROR/SERR/DERR/FLTCAP enable masks with ten flag
stimuli and selective W1C/READY-RO controls. It also checks all256 SEC counter
starts:33,152 threshold reads and1,024 reload/DED/capture-interaction reads.
Every captured state is checked in firmware; the saved Python parser verifies
the complete trace, target/image binding and owned cleanup.

The original model failed the independently reduced C0 observations. Positive
pre-read SECCNT suppresses newly generated SERR even for DED. It also suppresses
the captured SERR-kind bit, while capture address/parity and the low syndrome
still update. At count zero a DED generates both kind bits (3). SEC decrements a
positive count; DED leaves it unchanged. Sticky flags and capture locks retain
their separate behavior. The datasheet's unconditional DED/SERR description is
retained as a source discrepancy, not silently treated as measured C0 behavior.

An independent seven-start diagnostic established the rule before updating the
acceptance fixture. The final frozen ELF passes silicon while model28 fails.
Model29 adds an opt-in `dataCounterGatedSerr` constructor argument selected only
for PIC32CM5164JH01048 revision2; it affects data-flash reads only. Explicit
default-off and main-array backend controls preserve the old rules. This does
not qualify physical debugger ECC or main-array counter behavior.

The unchanged final ELF now matches a fresh physical pair on all32,256 captured
fields:320 mask cases,2,560 snapshots and256 counter sequences. There are1,212
IRQ6 handler entries and352 precise recovered DED faults. Fresh nvmecc, nvmirq,
nvmbusy and nvmwidth pairs also pass. Both explicit timing scenarios pass the
state checks with the maximum scenario's intentional gap; no timing acceptance
window or command duration changed. The first failed fixture, reduced trace,
old-model failure and initially stale packaged-runtime replay remain saved.

The fixture owns DF row+0xC00. It seeds clean/SEC/DED pages, then erases and reads
back the entire row. Only DFER/DFWP/PBC and a missing-key PBC error stimulus are
used. Busy commands and handlers run from SRAM. No main/User Row, security,
lock, fuse or ECC-disable writes are issued. The recipe saves its262,144-byte
capture limit. Canonical base64 packets retain all32 bits of every captured
field; this reduces UART traffic without truncating values.

```powershell
python scripts/analyze_nvm_ecc_irq.py CHILD_REPORT --frozen PRERUN_JSON --output FRESH_OUTPUT
```

That checkpoint has39 dated cases:37 pass and the same two historical NVM
timing divergences remain open. Only the five named cases were freshly rerun.
The full NVM mode remains in progress: main-array ECC/counter behavior, other
locations/payloads/error pairs, debugger/master paths, reset/power/PVT and
electrical qualification remain separate work. No complete mode is promoted.

### Independent main-ECC verification and IRQ/counter scope (2026-11-16)

The current primary is
`models/evidence/jh01-nvm-main-ecc-counter-2026-11-16.json`. `nvmeccirq` and
`nvmmainirq` now use one shared implementation,
`firmware/hello/tests/nvm_ecc_irq_probe.h`. Each wrapper selects its array,
scratch row, name and command allowlist. The factory copies the shared header;
the parser binds its hash along with the wrapper and generated device plan.
An array cannot reuse another array's banner, row or passing trace.

The data refactor reproduces the saved DF trace exactly. The main wrapper
first tests the DF-observed rule as an independent, frozen holdout. Only the
last main row is modified, with ER/WP/PBC. The loaded image ends below6KB,
well before that row at0x7FF00; its region must be unlocked. Busy code, literal
pools and handlers are in SRAM without branch-link calls. Both fixtures erase
their scratch row and verify the whole erased row before completion. Neither
issues User Row, security, lock, fuse or ECC-disable writes.

Silicon passes the entire main holdout while model29 fails160 mask cases and
all256 counter/capture sequences. This independently verifies the pre-read
counter/SERR-kind rule on main flash. Model30 adds a separate
`mainCounterGatedSerr` argument; it and `dataCounterGatedSerr` default false.
The exact part/revision2 selects both only after their respective physical
evidence. Backend controls exercise neither/data-only/main-only/both policies;
other parts/revisions keep their prior defaults.

Fresh unchanged-ELF main and DF pairs agree on64,512 fields,640 flag/mask cases,
512 counter sequences,2,424 IRQ6 entries and704 precise recovered DED faults.
Fresh nvmecc, nvmirq and nvmwidth controls also pass. Four named-scenario replays
check both arrays under observed-nominal and published-max, retaining the two
intentional maximum-scenario gaps. No timing acceptance window or command
duration changed.

`jh01-eccarrays-mode-audit4.json` binds the reviewed `interrupt-counter` scope
to both array pairs and the32 busy/source/NVIC-pending sequences. It records
the original acceptance criteria and evidence for actual delivery, simultaneous
flags, W1C/READY-RO and counter/capture interactions. This one NVM mode scope
is passed; the four existing ICM scopes remain passed. Other NVM/ECC decoding,
address/access, master/debugger, cache/clock/reset/power/timing/PVT and electrical
acceptance remain separate and unqualified. This is not complete NVMCTRL.

The existing parser command works for both arrays. The frozen receipt selects
the exact array and geometry; main evidence additionally requires the complete
shared source binding. The current baseline has40 dated cases:38 pass and the
same two historical timing divergences remain open. Only the five named cases
were freshly rerun for this update, not the full matrix.

### Read-side timing checkpoint (2026-11-16)

The current primary record is
[`jh01-nvm-read-control-2026-11-16.json`](../../models/evidence/jh01-nvm-read-control-2026-11-16.json),
chaining the independently accepted both-array IRQ/counter evidence. The saved
suite has30 standard cases,46 with characterization,32 with workflows and48
with both. Its new `nvmread` recipe is an observation/control check: two runs on
one frozen ELF complete384 physical samples but retain98 original-window
outliers. Both timers agree, with erase tails in all12 read-side configurations
and both RAM IRQ/poll paths. No simulator behavior, nominal windows or mode
status is changed. The41 dated case rows are39 diagnostic/subset passes and the
two retained timing divergences, rather than a new full-matrix run. All832
prospective mode entries and60 remaining tasks stay intact. Next isolate command
history/row state and use a separate-clock completion reference. This checkpoint
does not qualify read performance, an internal NVM mechanism or electrical/PVT
behavior. Normal hello firmware is restored after the measurements.

### Separate-clock checkpoint (2026-11-16)

Current primary:
[`jh01-nvm-reference-clock-2026-11-16.json`](../../models/evidence/jh01-nvm-reference-clock-2026-11-16.json).
The reusable suite has30 standard cases,47 with characterization,32 with
workflows and49 with both. `nvmref` is an observation/control recipe: two
accepted identical-image runs independently resolve96 long erase intervals
in256 samples using OSCULP32K, with measured read-latency/quantization bounds.
The42 dated scopes retain40 diagnostic/subset passes and two historical timing
divergences; this is not a new full matrix or timing qualification. TC0/TC2
reset-enable-protection modes are now in progress because disabled-SWRST
DBGCTRL retention differs from silicon. Their full scopes/acceptance criteria
remain unchanged, with no passed mode promotion. All832 modes and60 remaining
tasks remain; model30 is unchanged. Preserve the failed/preliminary probe runs,
review reset preconditions, and verify each owned state before accepting a
measurement. Normal hello firmware is restored after collection. Next repair
the measured timer reset rule, then isolate NVM command history/row state.

### Timer software-reset checkpoint (2026-11-16)

Current primary:
[`jh01-tc-software-reset-2026-11-16.json`](../../models/evidence/jh01-tc-software-reset-2026-11-16.json).
An independent64-case all8-timer holdout exposes32 model30 DBGCTRL losses before
repair; model31 and three fresh physical pairs pass. The standard `tc` reset
helper also now disables/synchronizes before reset. Original main/DF ECC traces
replay unchanged. The43 dated scopes are41 diagnostic/subset passes and two
retained timing divergences, rather than a uniform fresh matrix. The suite has
30 standard cases,48 with characterization,32 with workflows and50 with both.
All8 TC reset-enable-protection modes are in progress, with their original full
scope/acceptance retained; all832 modes and60 remaining tasks remain. No passed
mode is promoted, and the two historical timing failures stay open.

Windows source handoff now has a read-only
`scripts/check_qualification_setup.py` and [setup instructions](../../SETUP.md#windows-qualify-another-board-from-a-source-checkpoint).
The checker verifies local software prerequisites without probe operations or
provider-credential access. It passed on the existing Windows checkout; a clean
clone, GitHub checkpoint publication and portable historical-evidence export
remain separate incomplete work. API credentials are configured per machine.

### Windows source checkpoint (2026-11-16)

The clean-clone software check is now complete for code commit
`de41fb2f556d921caee1a6e4942f6aa67a209c55`, on the local
`checkpoint/windows-renode-qualification-20261116` branch. A source-only snapshot
was committed and cloned through Git. Fresh virtual-environment and npm
installs, TypeScript compilation, web/MCP imports, the embedded supervisor
bootstrap and 61 setup/factory tests pass. The setup checker reports all software
prerequisites available, with hardware/provider verification explicitly false.

The clone generated a new fake-probe goal and isolated 48-case recipe suite.
Its saved `tcrst` and `corealign` build tasks pass with only basic Windows paths
inherited: both MSYS2 tool directories are saved in the task environment.
The same newly built images pass Renode's 64 timer-reset and 216 alignment
checks, with no reported unimplemented/unmapped accesses. Vendor headers were
downloaded into an isolated pack root, models compiled into a new cache, and
the native contract rebuilt from its pinned upstream sources beside a fresh
upstream Renode runtime. No existing staged PP application was borrowed. These
checks exercise the process on this Windows host; they do not establish a
bit-for-bit native build or qualify the work computer's physical probe.

The earlier source export's nine Windows job-lifecycle checks also pass, with
the protected demo/backend identities retained. The tested model/job sources
are unchanged in this code checkpoint. Raw software receipts are local
`windows-checkpoint-*` / `windows-clone-*` artifacts; their workstation paths
are not dependencies for generating new board recipes. GitHub publication and
a full portable historical-evidence export remain separate work. No additional
physical cases, modes or completed board-goal tasks are claimed here.

### NVM row-state checkpoint (2026-11-16)

Current primary:
[`jh01-nvm-history-2026-11-16.json`](../../models/evidence/jh01-nvm-history-2026-11-16.json).
The reusable `nvmhist` recipe adds six verified row states, two quiet intervals,
RAM IRQ/poll and four rotated repeats, with UART deferred until collection ends.
Two identical-image pairs retain 376 independently resolved long intervals in
384 target/preparation erase samples. Long intervals occur across every tested
state and completion path, including already-erased rows and the 5ms delay.
The unchanged reference control retains 64 long erases and one write outlier.
No counters/references disagree; the original timing windows and model timings
remain unchanged. This narrows the experiment without establishing a cause.

The catalog has 30 standard cases, 49 with characterization, 32 with workflows
and 51 with both. The 44 dated scopes are 42 diagnostic/subset passes and two
retained timing divergences, not a uniform fresh matrix. All 832 modes, five
previously passed scopes and 60 pending tasks remain. Normal hello firmware is
restored, with owned jobs idle and existing demo/backend identities retained.
Next implement a verified autonomous execution/capture control after official
probe release; debugger attachment remains an unseparated acquisition variable.
Other feasible NVM and peripheral modes remain on their existing queues.

### Verified owned-debugger release (2026-11-16)

Current primary:
[`jh01-debug-release-2026-11-16.json`](../../models/evidence/jh01-debug-release-2026-11-16.json).
The public `workspace_debug_control` detach action is available only for a live
owned hardware session with `supportTerminateDebuggee`. It sends
`disconnect(terminateDebuggee=false, restart=false)` and verifies an ended
session and idle/empty owned job. Unsupported suspend selection is not sent.
The action reports target execution as unverified: disconnect alone is not
evidence that firmware continues running.

A new opt-in UART start stimulus is bounded to 1–1024 bytes and transmitted
only when its capture handle is explicitly armed. Default capture sends no
bytes. The challenge fixture waits for 32 fresh hex bytes and newline, echoes
the nonce and reports three positive progress intervals. The native suite opens
the exact physical UART before resume, verifies public detach/owned cleanup,
then transmits the challenge. Its attached control uses the same frozen ELF.
The same firmware also passes Renode with its independently recorded input.
Renode's input is a monitor console queue; no UART electrical/throughput parity
is inferred. Existing no-input execution is retained and regression checked.

For this Windows/VS Code/MPLAB combination, VS Code follows the adapter's
termination and successful disconnect response with one further non-terminating
disconnect. The already-closed adapter rejects it as uninitialized. The trace
is retained; no terminate request or terminateDebuggee=true request is accepted.
The fresh response after empty-job confirmation proves progress after PP's
owned backend release. The unrelated protected backend remains running.
Physical probe removal and cleared core-debug state are not established.
Cortex-M0+ core debug registers are not processor-accessible
([CMSIS 6.1.0 Cortex-M0+ header](https://raw.githubusercontent.com/ARM-software/CMSIS_6/v6.1.0/CMSIS/Core/Include/core_cm0plus.h)).

Repeat the separate acceptance workflow in a new isolated workspace:

```powershell
python scripts/prepare_firmware_release_fixture.py C:\PP-Qualification\release --board ev29g58a --serial LOCAL_PROBE --revision 2
python scripts/run_release_reference.py C:\PP-Qualification\release
python scripts/run_hardware_recovery_test.py --code C:\Path\To\Code.exe --workspace C:\PP-Qualification\release --device PIC32CM5164JH01048 --serial LOCAL_PROBE --suite board-release --report release-result.json --timeout 600
```

Use the local prerequisite checker and native Code path, optional explicit
vendor `--packs-dir`, and actual local `--preserve-pid` values. Changing firmware
invalidates the prepared ELF hash; prepare a new reviewed image. A repeat of the
same frozen image can use a fresh `--output` for the Renode reference; successful
references update the fixture's hash-bound reference pointer. Capture and release
artifacts remain immutable.

The new workflow observation brings the dated baseline to 45 rows: 43 scoped
diagnostic/workflow passes and two historical timing divergences. The ordinary
catalog remains 30 standard / 49 characterization / 32 workflow / 51 combined
cases; this release workflow is not an ordinary fixed-UART matrix case. No mode
or task is promoted. Next bind the host-generated stimulus and after-release
acquisition phase into saved firmware recipes, preserve all cleanup/cancellation
guards, then run the NVM history matrix under both acquisition methods. This
acquisition prerequisite does not identify or repair the NVM timing mechanism.

### Saved challenge acquisition (2026-11-16)

Current primary:
[`jh01-saved-acquisition-2026-11-16.json`](../../models/evidence/jh01-saved-acquisition-2026-11-16.json).
The production `firmware_plan` / `firmware_verify` and suite tools accept an
explicit recipe field:

```json
"acquisition": {
  "debugger": "released",
  "echo_prefix": "release-echo nonce=",
  "delay_ms": 200,
  "simulation_delay_ms": 10
}
```

`debugger` selects `attached` or `released`. Both delays are required integers
from 1 to 1000ms: `delay_ms` is host settling time after physical resume, while
`simulation_delay_ms` is virtual time before Renode queues input. PP generates
one random 128-bit lowercase hex nonce plus newline per fresh paired run. The
same bytes are used in Renode and on hardware. The firmware must wait for that
challenge and print one complete `echo_prefix + nonce` line. The report retains
the nonce, payload hash, model/physical transmission receipts and phase times.
Firmware self-checks, full device identity and ordinary UART expectations still
apply. Changing acquisition policy invalidates the approval plan fingerprint.

For `released`, capture opens before resume; PP waits the declared settling
interval, calls the public non-terminating detach action, independently checks
its ended-session/idle-empty-owned-job result and current status, then arms the
UART challenge. A failed release or cancellation before arming sends no bytes.
The detach result retains `target_execution: not_verified`; only the subsequent
fresh echo supports the acquisition's target-progress claim. Debug expressions
after release are rejected. Challenge simulation currently requires Renode;
there is no automatic switch to QEMU input. Omitting `acquisition` preserves the
existing no-transmit capture sequence.

Generate and run the acceptance pair through the ordinary saved-suite runner:

```powershell
python scripts/prepare_firmware_acquisition_fixture.py C:\PP-Qualification\acquisition --board ev29g58a --serial LOCAL_PROBE --revision 2
python scripts/run_hardware_recovery_test.py --code C:\Path\To\Code.exe --workspace C:\PP-Qualification\acquisition --device PIC32CM5164JH01048 --serial LOCAL_PROBE --suite peripherals --cases release-attached,release-released --report acquisition-result.json --timeout 600
```

Preparation is currently reviewed for this exact native Windows/C0 fixture;
the production host recipe path contains no board-specific acquisition rule.
Use local prerequisite paths and protected process IDs, as above. The fixture
saves `.pp/peripheral-suite.json` plus both recipes. Each case rebuilds once and
runs one immutable snapshot on Renode and silicon. A fresh native host can use
`--resume-report` with the saved suite-report path inside the workspace. It
rebuilds, checks artifact/plan/raw transcript/nonce/release evidence, and records
`reused` with `fresh_hardware_run: false`. The verified resume performed two
builds and zero physical executions; it does not count as a fresh board test.
`scripts/analyze_firmware_acquisition.py` separately audits the frozen source,
ELF, exact identities, raw UART/progress, release ordering and optional resume.

The dated baseline now has 46 rows: 44 scoped diagnostic/workflow passes and
two retained NVM timing divergences. The ordinary catalog remains 30 / 49 / 32 /
51 cases, with 832 mode scopes and 60 pending tasks unchanged. No mode or task
is promoted. The acceptance firmware issues no NVM commands. Next add the
challenge barrier to a reviewed NVM history acquisition image, then compare its
attached/released measurements under unchanged timing windows. Backend release
is observed; physical probe removal, cleared core-debug state, a timing cause
and full electrical/peripheral qualification are not established.

### NVM history after owned debugger release (2026-11-16)

Current primary:
[`jh01-nvm-released-acquisition-2026-11-16.json`](../../models/evidence/jh01-nvm-released-acquisition-2026-11-16.json).
`prepare_firmware_acquisition_fixture.py --app nvmrelease --repeats 2` saves
four recipes in attached/released/released/attached order. Every case uses the
same frozen ELF, the original six row states, 0/5ms quiet intervals, RAM
IRQ/poll completion and separate-clock brackets. The opt-in firmware hook waits
after full DID validation and before any NVM command. It restores its temporary
SysTick setup and flushes the exact challenge echo before measurement begins;
the measurement loop still buffers every observation until collection ends.
Only ER/WP/PBC target the last main-flash row. Security, lock and User Row
configuration writes remain excluded.

Both acquisition modes retain 192/192 independently resolved long target erases.
Attached preparation erases retain 191/192 long intervals, released preparation
192/192, for 767 long intervals in 768 target/preparation observations. All
counter and independent-reference disagreement counts are zero. Renode retains
the existing nominal timing, with no outliers in either mode. These are
diagnostic completions; both `nvmctrl` and `nvmprofile` timing failures remain
open. No timing window/model constant was changed. Releasing the owned backend
alone is insufficient to remove the difference in this setup; physical probe
removal and cleared core-debug state are not established.

The ungated `nvmhist` application still produces the same loadable memory
segments as its earlier frozen image; only debug/file metadata changes in its
ELF. Existing `nvmref` source is unchanged. The new analyzer validates the exact
startup protocol and records original UART and derivative parser-input hashes.
It removes only the three declared startup challenge lines before applying the
existing strict history parser, including every original timing classification.

An initial runner was launched before its snapshot check completed. That matrix
is retained as development evidence, with acceptance explicitly false. The
accepted four-pair repeat uses a completed snapshot before programming. Analysis
now rejects snapshots whose timestamp follows a case's programming phase, with
a regression covering that sequencing error. The board has normal hello
firmware restored and its owned runtime is idle/empty.

The dated baseline has 47 scopes: 45 diagnostic/workflow passes and two retained
timing divergences. The ordinary catalog remains 30 / 49 / 32 / 51; all 832 modes
and 60 pending tasks remain, with no promotion. The saved recipes and ordinary
matrix runner are reusable. Snapshot generation still needs a checked-in
portable command and a prelaunch enforcement gate; that is pending engineering
work before this stricter acceptance procedure can run unchanged elsewhere.
Then compare a separately reviewed, unoccupied reserved main-flash row against
the repeatedly used last row, checking geometry, image overlap and read-only
locks first. Row-specific history is a hypothesis, not an established cause.

### Repository source/ELF freeze gate (2026-11-16)

Current primary:
[`jh01-qualification-freeze-2026-11-16.json`](../../models/evidence/jh01-qualification-freeze-2026-11-16.json).
The source-checkout procedure now has a repository snapshot command:

```powershell
python scripts/prepare_firmware_acquisition_fixture.py C:\PP-Qualification\acquisition --board ev29g58a --serial LOCAL_PROBE --revision 2
python scripts/freeze_firmware_acquisition.py C:\PP-Qualification\acquisition
python scripts/freeze_firmware_acquisition.py C:\PP-Qualification\acquisition --check
python scripts/run_hardware_recovery_test.py --code C:\Path\To\Code.exe --workspace C:\PP-Qualification\acquisition --device PIC32CM5164JH01048 --serial LOCAL_PROBE --suite peripherals --report frozen-acquisition.json --timeout 600
```

For the NVM history image add `--app nvmrelease --repeats 2` to preparation.
Freeze creation performs no probe I/O. Its NVM checks retain exact C0 geometry,
the last scratch row, image separation and direct RAM-call checks. This
milestone tested NVM snapshot generation software-only; the preceding history
record retains the physical timing findings. Use local Windows prerequisites.

Generated recipes declare
`"qualification_freeze": ".pp/qualification-freeze.json"`. Missing/changed
snapshots cause a structured native failure with `launch_started: false` before
a host opens. PP binds pointer/snapshot hashes into approval, checks after build
(also before retaining a resume candidate), and checks immediately before
programming. Changed source, recipes, simulator identity, pointer or ELF cannot
inherit the old approval. Reports record validation before the programming phase.
Recipes without this field preserve their existing workflow.

The mutable pointer names an immutable JSON/ZIP pair under
`.pp/qualification-freezes/`. The archive captures workspace compilation inputs,
prepared ELF, PP host/model implementation and simulator identities. The pointer,
build intermediates, run outputs and earlier snapshots are excluded from source
maps to avoid cycles. Inputs are checked again after archive creation before
the pointer is published. Refreshing creates new files and retains old evidence;
changes to frozen qualification metadata also require refresh. Reused results
require the same snapshot, approval plan and rebuilt ELF.

The generated **PP qualification freeze** task exposes the command through PP's
existing task tools. For native tests that explicitly protect unrelated
processes, pass the same `--preserve-pid` arguments to freeze creation and the
runner. Exact recorded kernel identities are required. The task has no protected
PID arguments by default. Always use fresh result paths.

The actual default fixture refused an unfrozen launch, then passed both attached/
released same-ELF pairs after freeze. A fresh native host rebuilt twice and reused
both results with zero physical sessions. Existing recipe/transport/host checks
pass; normal hello is restored. Scope is the matching source-checkout workflow
on one Windows C0 board, not an arbitrary installed VSIX or full peripheral,
debug-domain or electrical qualification.

The dated baseline has 48 scopes: 46 diagnostic/workflow passes and two retained
timing divergences. All 832 modes and 60 pending tasks remain unchanged; ordinary
case counts remain 30 / 49 / 32 / 51. Next prepare a newer source-only Windows
checkpoint and clean-clone-check the added pipeline before publication.
Independently review an unoccupied reserved main-flash row for the next timing
comparison. No NVM timing constant/window is changed.

### Ordinary PP chat acceptance on an exact board

The hello fixture can now save its reviewed recipe directly. This keeps board
selection, UART expectations and confirmed revision out of repeated model setup:

```powershell
python scripts/prepare_firmware_board_fixture.py C:\PP-Qualification\chat\p --board ev29g58a --serial LOCAL_PROBE --revision 2 --packs-dir C:\PP-Tools\device-packs --fault --save-recipe
```

Use the source-extension/Python paths described in `SETUP.md`. Revision is an
observed input validated against the exact device descriptor. Omitting the new
options preserves the previous fixture behavior. Preparation never programs.

For a real model, `vscode/test/openrouter-acceptance-proxy.js` reuses the existing
authorized JAC connection in memory. Set `PP_PROXY_READY` to a fresh JSON path
and run it in a separate terminal. An optional `PP_PROXY_MODEL` selects an
explicit available provider model without changing the user's configuration.
Set `PP_LIVE_ENDPOINT` and `PP_LIVE_MODEL` from that ready file. The API key is
not copied into fixtures or reports. Bound requests with `PP_PROXY_MAX_REQUESTS`.

```powershell
python scripts/run_hardware_recovery_test.py --code C:\Path\To\Code.exe --workspace C:\PP-Qualification\chat\p --device PIC32CM5164JH01048 --serial LOCAL_PROBE --suite board-chat --chat-mode repair --report chat-repair.json --timeout 590
python scripts/run_hardware_recovery_test.py --code C:\Path\To\Code.exe --workspace C:\PP-Qualification\chat\p --device PIC32CM5164JH01048 --serial LOCAL_PROBE --suite board-chat --chat-mode cancel --report chat-cancel.json --timeout 590
python scripts/run_hardware_recovery_test.py --code C:\Path\To\Code.exe --workspace C:\PP-Qualification\chat\p --device PIC32CM5164JH01048 --serial LOCAL_PROBE --suite board-chat --chat-mode reuse --report chat-reuse.json --timeout 590
```

Run in that order, using fresh report paths and any locally identified unrelated
`--preserve-pid` guards. The repair must observe a failing same-ELF Renode/physical
pair with the declared third UART line missing before editing; the firmware's
own failure counter/exit code may still be zero and are retained as observations.
It must fix source,
retain the recipe/expectations and pass both targets with a zero failure count.
The cancellation case stops during the actual named build and retains its
cancelled report/source/recipe. The last case opens a fresh host and runs the
same saved recipe without editing. Unlike matrix evidence reuse, this rerun
performs a fresh physical verification. Reports retain recoverable tool-input
errors; those never substitute for the required target evidence.

Scope is the production AgentChat backend and native tools with a real model,
plus an isolated empty bench MCP catalog. These cases do not establish pointer/
click interaction, arbitrary model reliability or whole-board qualification.
The public setup schema now exposes the already-supported confirmed revision
and reviewed execution settings as well as board/engine selection.

Large firmware replies are summarized before entering chat's text cap. A hashed,
complete JSON result is retained under `.pp/runs/details/`; approval IDs, result
statuses and explicit omissions survive in valid JSON. Native tool consumers and
the approved full plan remain unchanged. This avoids losing a plan's approval ID
behind accumulated historical model limitations.


### Generated routing qualification profiles

The same saved-matrix/freeze/native procedure also accepts selected ordinary
profiles. For the reviewed EV29G58A C0 routing contract:

```powershell
python scripts/prepare_firmware_peripheral_fixture.py C:\PP-Qualification\routing\p --board ev29g58a --serial LOCAL_PROBE --revision 2 --cases ccllink --freeze-ready --packs-dir C:\PP-Tools\device-packs
python scripts/freeze_firmware_acquisition.py C:\PP-Qualification\routing\p
python scripts/run_hardware_recovery_test.py --code C:\Path\To\Code.exe --workspace C:\PP-Qualification\routing\p --device PIC32CM5164JH01048 --serial LOCAL_PROBE --suite peripherals --timeout 240 --report FRESH_REPORT_JSON
python scripts/analyze_ccl_link.py FRESH_REPORT_JSON --frozen IMMUTABLE_SNAPSHOT_JSON --output FRESH_ANALYSIS_JSON
```

Use the immutable snapshot path emitted by freeze creation. Where unrelated
sessions must be protected, identify their local PIDs and pass the identical
`--preserve-pid` list to freeze creation and the native runner. Never copy PIDs
or a probe serial from another computer. Keep failures and prior archives;
refresh after source/image changes and use fresh output paths. Restore and
verify a known normal image after experiments.

The generated header, numeric contract, recipe and source/image archive make
reruns reproducible. Adding another board still requires its exact-revision
source review and safe fixture routes; a smoke pass does not inherit C0 mode
qualification. The routing checkpoint has a fresh source-checkout physical
pair, not a new clean-clone or arbitrary installed-VSIX acceptance.


The comparator-routing profile uses the same procedure with `--cases cclac`
and `scripts/analyze_ccl_ac.py`. Its generated contract includes independent
DAC midpoint guards, all source patterns and low/high disable holdouts. Raw
numeric capture decoding is shared with the routing profile; source-specific
oracles and validity masks remain explicit. STATE is masked only while its
expected READY is zero. A retained diagnostic cannot become acceptance by
selecting `--diagnostic`. The exact-C0 synchronous output rule is opt-in; a
new board/revision needs its own source review and paired acceptance.


### Generated static TCC-to-CCL routes

The `ccltcc` profile adds 3000 reviewed cases, 6048 raw functional words and
9972 independently reconciled native absent-register responses. Exact unit
geometry, opposite-level background sources and raw PAC state prevent a
wrong source or blanket error clearing from passing. Use the same prepared,
built ELF for negative and positive frozen runs; never fit the firmware to
a model change. Native-width/model options remain exact-device/revision/IP
scoped. See `models/evidence/jh01-ccl-tcc-2026-11-17.json` for retained failures, commands and acceptance limits.


### Characterize an unsupported transmit source

`cclserial` records physical frames while keeping source peripheral functions
unmuxed, holding VCOM TX at GPIO idle and buffering results until restoration.
Preserve the logical-UART transport distinction in Renode explicitly; require
its exact known payload rather than ignoring arbitrary extra bytes. Keep
initially unjudged levels separate from expected values, then turn discoveries
into a new frozen held-out contract. A working physical fixture with a failing
model is progress and evidence, but never a passing source mode. See `models/evidence/jh01-ccl-serial-discovery-2026-11-17.json`.


### Turn discoveries into checked source contracts

The v2 `cclserial` fixture adds explicit wrong-PAD0 low controls from the
prior discovery, then uses the same ELF against failing model36 and passing
model37 plus a fresh physical pair. Standard preparation now includes the
case. Keep earlier raw observations distinct from newly judged expectations,
and preserve unrelated defaults through scoped model options and regressions.
An older MC00 I2C STOP failure is retained with identical pre/post output; it
does not become a passing regression. See `models/evidence/jh01-ccl-serial-2026-11-17.json` for commands and limits.


### Selected SPI idle gap retained after frame acceptance

Additional raw review: the qualified frame/wrong-pad masks still agree, but all 768 selected-SPI pre-frame words and 384 post-frame words differ in previously unjudged idle bits. Silicon reads high; model37 starts low or retains a zero last data bit. This known gap is retained, not counted as agreement. Positive SPI idle holdouts and a scoped correction are now the next step.

Next: Before filter/edge work, turn the measured selected-SPI idle-high observations into explicit initial/post-frame holdouts with both terminal data bits and polarities on every LUT/input. Capture the model37 negative, implement the scoped idle-level correction, then verify the unchanged ELF on fixed Renode and a fresh physical pair. Afterwards continue the independent TC/CCL filter/edge width/phase controls; retain queued/mid-frame, clock/reset/sleep/debug, ALT2 and NVM timing gaps.

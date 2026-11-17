# AC, DAC and CCL on the exact JH01 C0 Nano

This review is for EV29G58A, PIC32CM5164JH01048 C0/revision2 and the QFN48
package. DS60001632H chapters36,38,39, AC electrical sections46.21/47.16,
DAC electrical sections46.19/47.14, DS80001000H and DFP1.3.221 are retained
with hashes in the board mode plan and evidence. The source plan now covers
43 of53 instances and717 prospective mode entries. The former four manual
CCL IDs/scopes remain, now within its19-entry source plan. AC has21 entries
and DAC20. Source review supplies no passing mode or electrical qualification.

| Instance | IP/version | Base | PAC | IRQ | GCLK | Reviewed events/DMA |
| --- | --- | --- | --- | --- | --- | --- |
| AC | U2245/1.1.1 | 0x42004C00 |83|27|42| COMP0..3 generators72..75, WIN0..1 76..77; SOC0..3 users32..35; no DMA |
| DAC | U2214/2.1.0 | 0x42005000 |84|28|38| EMPTY generator78/DMA45, START user36 |
| CCL | U2225/2.0.0 | 0x42005800 |86| none |40| LUTOUT0..3 generators81..84; LUTIN0..3 users38..41; no DMA |

AC has four comparators and two windows; CCL has four LUTs and two sequencers.
AIN0..5 are bonded here. Pair1's AIN6/7 have no QFN48 pins. The DFP parameter
COMPCTRL_MUXNEG_OPAMP7 does not supply an OPAMP instance: the documented mux7
is DAC. CMP2/3 alternatives PA00/01 collide with VCOM; PA18/19 carry LIN/LED
loads. DAC VOUT is PA02 and the external reference is PA03 (VREFA in the
chapter, VREFP in DFP signal metadata). LUT3 has no package input9..11 or
output3 pin; its internal logic remains observable through LINK or events.

The DFP explicitly assigns PTC_STCONV user37 to module-instance DAC. This is
retained raw source metadata, not another DAC event. Chapter39's dependency
table supplies only DAC_START36; PTC owns STCONV37. Generated DAC fixtures
select by the exact reviewed name and refuse the PTC row as a DAC start.

The old generic CCL notes incorrectly described JH01 as having only five TCs.
Exact C0 has TC0..7. The source assigns ALT2TC to TC4..7, but the physical
experiment below does not confirm that route. ASYNCEVENT bypasses EVENT's
edge detector. TCC2 WO0 feeds both IN0 and IN2, while LUT3 selects TCC0;
those TCC extensions still need independent functional checks.

CCL's initialization prose says global CTRL.ENABLE protects setup, while its
register notes use the local LUT and even LUT for the sequencer. Existing
exact-C0 observations support local protection. The event-input figure also
resembles the filter figure; prose and bounded independent timing checks must
resolve strobes/levels rather than inferring them from that picture. RS S=R=1
stays forbidden/diagnostic. CCL continues while the CPU is halted.

AC errata2.1.1 requires internal input selection when measuring shared PTC
pins, to avoid PTC accuracy problems. Errata4.1.1 says AC DBGCTRL unexpectedly
resets on SWRST. Both affect C0 and remain in acceptance; the MC00 INTREF
erratum is not silently applied to this part. AC majority filtering, shared
IRQ causes, both window pairs, clock/SleepWalking/debug behavior, synchronization
races and electrical/PVT limits remain separate work. DAC's FIFO, sixteen-event
dither/DMA cadence, busy-access errors, reference/output/pump/standby/debug and
electrical limits likewise remain open. The pump prose compares a frequency
to a sampling period; resolve the units from operating limits before tests.

## Generated internal integration probe

`analog_logic_plan` requires applicable exact-device reviews, compatible IP,
four comparators/four LUTs/two sequencers and reviewed board facts. It selects
unloaded legal CCL outputs deterministically: PA07, PA11 and PA25 on this board.
LUT3 is observed by LINK into LUT2. SDK base/PAC/GCLK/APBC/geometry assertions
and the shared DID guard prevent use on incompatible firmware or silicon.
No external analog output, SWD/VCOM or loaded pad is remuxed.

`aclogic` enables DAC IOEN with AVDD reference and uses each comparator's
independent VSCALE. It checks all12 AC-to-LUT input-selector routes, pass and
inverted truth, all16 comparator-state patterns and two safely separated DAC
codes384/640:768 state/output observations. The second DAC code is an
independent operating-point control, not analog calibration. Only internal
steady-state comparisons and safe digital output observations are checked.

The initial run passed every signal observation on both targets but failed
physical cleanup at three immediate readbacks. That receipt and source remain
retained. Clock restoration now polls exact saved values with a bounded wait;
restoration must pass before the integration case is accepted.

The older `ac` test had a hard-coded CMP0 output on PA18, which is connected
to LIN on this Nano. Its `ac-pins` generator now validates unloaded PA04/05
inputs and selects free PA12 CMP0 and PA10 PORT-event observation. The Nano
requires the generated plan and DID guard before peripheral actions; unknown
or B0 revisions expose an explicit fixture/review gap. The MC00 legacy defaults
remain local to the old board path. Its UART labels retain the legacy names.

Register review also retains DAC DATA/DATABUF's write-only access tables;
observed readback needs separate characterization. DAC DBGCTRL is documented
to survive peripheral SWRST, unlike AC's erratum. AC INTREF needs the specified
10-microsecond bandgap stabilization before interrupts/events are enabled.
These acceptance clarifications were added after probe preparation; the exact
source-plan version used by the frozen workspaces is retained alongside the
current plan. Bindings and tested operating points did not change.

The generated plan saves raw bindings, excluded DAC users, observer routes,
board-facts and mode-plan hashes, identity and scope alongside each workspace.
Broader AC/DAC/CCL modes, external fixtures, transceivers, calibrated analog
accuracy/PVT and complete board/electrical qualification remain unfinished.

## Generated CCL timer/event subset

`ccl_extended_plan` validates CCL U2225/2.0.0, TC0..7, GCLK/MCLK,
EIC/EVSYS and PORT against the applicable exact-revision review. Mixed
bridges matter: TC0..4 use APBC, TC5..7 APBD. Named LUTIN users38..41 and
an independent PORT_EV_0 user1 source monitor are emitted with SDK assertions.
The EIC pull source defaults to free PA04/EXTINT4/event20; PA10/EXTINT10/event26
is the high-bank holdout. Observers use PA07/PA11/PA25, with LINK for LUT3.
Only each owned PMUX nibble is restored, including shared PA10/PA11.

`cclevent` checks1,536 TC/ALTTC one-hot/one-cold observations over all LUTs,
inputs and pass/invert truth,384 ASYNCEVENT level observations,192 EVENT
pulse experiments at four offsets and48 disabled-event controls. All eight
timers provide independent WO0/WO1 patterns; no timer pad is muxed. A spare
GEN2 divides OSCULP32K by32; no core/VCOM generator or persistent lock is
changed. The exact DID is checked before test-peripheral actions. Setup,
source monitor and restoration must pass.

The physical C0 ASYNCEVENT input honors INVEI regardless of LUTEI. This
contradicts the blanket LUTEI gate in the initialization/event prose. EVENT
is gated by LUTEI and produces a bounded one-clock pulse, unlike the legacy
zero-duration model. `observedEventInputs` is enabled only for the measured
part/revision/IP version. The finite pulse ends one scheduled GCLK after
activation; a late CPU observation does not extend it. Other targets retain
their previous model behavior. The unchanged failing ELF now matches silicon's
remaining ALT2-only failures after the event fixes.

`cclx` retains the documented ALT2 expectations as a failing characterization,
not a passing capability. Selector0xA reads back, but every LUT/input/truth
combination decodes low across both WO outputs of all eight timers. This
holds with fast CCL clock and with six slow-clock periods at all-low/all-high
levels. TC4 WO0 passes through LUT3 ALTTC in the same test, so at least that
source is independently live. This establishes a source/experiment discrepancy,
not proof that ALT2 is physically absent. Investigate further prerequisites,
exact C0 source/errata and an independent waveform-control experiment before
adding a guessed route or declaring the feature qualified.

The pulse check retains the existing977±100us window and a five-cycle latency
bound. The RC oscillator and exact synchronization phase are not calibrated.
These tests do not cover clock loss, event pressure/overlap, short-pulse
rejection, all truth tables, both sequencer modes/pairs, sleep, debug or PAC.
No whole CCL mode or whole-board electrical qualification follows from them.

## Independent dynamic TC4 control

The optional `cclx` fixture now requires a generated free TC4 WO0 pad, PA14
functionE on this board. The standard `cclevent` source selection remains
usable when that optional pad is unavailable; requesting the diagnostic then
fails before workspace creation. No TC7 PA00/PA01 control is invented because
those pins carry VCOM. Existing source and failed experiments remain retained.

Twenty-four dynamic cases compare TC4 through LUT3 ALTTC and LUT0 ALT2TC,
all three input positions and both truth polarities, first with the TC4 pad
mux disabled and then enabled. TC4 runs COUNT8 NPWM, PER31/CC0=16, prescale1024.
The10ms scope checks activity only (10..50 transitions), not calibrated rate.

Physical ALTTC outputs showed30 transitions in every case. With the PA14 pad
mux enabled, the independent TC4 pad also showed30 transitions, including
while ALT2 stayed constant. All12 ALT2 dynamic checks failed; the twelve
ALTTC controls, twelve enabled-pad activity checks and cleanup passed. The
same ELF on the unchanged CCL model gives the same failure groups:24 static
ALT2 rows,12 dynamic ALT2 rows and24 slow-hold rows, exit60. Other event and
source controls pass. Enabling the timer output pad does not unlock ALT2 in
this experiment. This strengthens the source/experiment discrepancy without
proving physical absence or defining a portable ALT2 behavior.

Further work should distinguish exact C0 integration/source prerequisites and
independent upper-timer controls. All-LUT truth, pair1 sequencing, other CCL
modes and the ten remaining descriptor source reviews remain feasible work;
this unresolved route does not stop the rest of the board queue.


## C0 synchronous output hold (2026-11-17)

The new `cclac` routing contract passes 336 cases/5328 raw observations in a
fresh frozen same-ELF pair. SYNC/FLEN0 holds its last driven CCL signal across
local/global AC disable; ASYNC goes low. Both initial levels are held out.
Model34 misses 144 checks while silicon passes; the unchanged image passes
exact-C0 opt-in model35. Other parts keep defaults. STATE is judged only when
READY, and DAC write-only DATA is never used as readback; per-case midpoint
guards distinguish the stimulus codes. No AC input/CMP pad function is muxed.

Only CCL comparator-routing acceptance is promoted. Full AC/DAC filter, phase,
reset, clock/sleep/debug, external pad and electrical/PVT scopes remain open.
See `models/evidence/jh01-ccl-ac-2026-11-17.json` and the dated CCL research section for failures, raw captures,
regressions, restoration and the repeatable recipe/analyzer commands.

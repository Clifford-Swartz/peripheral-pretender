# Watchdog, RTC and DMA review on JH01 C0

Exact target: EV29G58A, PIC32CM5164JH01048 C0/revision2, DID `0x11060202`,
probe `MC020093005RYN000804`. Primary sources: Microchip DS60001632H chapters
22/23/24 and PIC32CM-JH_DFP1.3.221's exact ATDF/headers. Their fingerprints
are retained in `mode-plan.json` and the checkpoint. The three reviews add
16 WDT, 17 RTC and 22 DMAC prospective modes:29 reviewed instances and510
entries overall. None of these complete mode inventories is passed here.

## Watchdog checked subset

The existing [MC00 U2251 test](wdt-u2251.md) runs with a generated exact DSU
identity guard on C0. The first immutable ELF passes both Renode and physical
execution with the original strict timing windows. No WDT model behavior
change or fitted timing adjustment was required.

Seven non-reset checks cover masks, synchronization, enable protection,
normal early warning, restarts, IRQ1 and legal window clears. Six retained-RAM
checks cover normal timeout, EW later than timeout, bad key while disabled,
bad key while enabled, early window clear and total window timeout. Every
reset returns RCAUSE `0x20`. Representative physical intervals are34.390ms
for32-clock timeout,18.629ms for16-clock timeout and66.235ms for32+32 window
timeout. These are observations on one board/condition, not oscillator/PVT
limits or exact instruction timing.

The app refuses another DID before test-peripheral writes and refuses a set
ALWAYSON bit. `ctrla()` masks all test writes to ENABLE/WEN. It never writes
ALWAYSON or NVM/UserRow/fuses. The Nano build requires the generated plan;
unreviewed boards/revisions do not inherit it. Fresh MC00 WDT firmware still
passes in Renode against recorded silicon self-check structure; no physical
MC00 or AVR verification is implied.

The first C0 receipt is `jh01-wdt-pair1.json`. The later affected matrix keeps
WDT, RTC, DMAC, ADCSEQ and board boot separately scoped. The standard manifest
at that checkpoint had18 cases; earlier full16-case evidence is not relabeled
as a fresh full18-case run. Complete periods, synchronization phases/busy-key races,
clock/APB masking, sleep, debug halt, reset-domain retention and analog clock
accuracy remain work. ALWAYSON-setting behavior is offline/simulator-only.

## RTC source conflicts

The exact RTC is `rtc_03608` v3a1, base `0x40002400`, IRQ2, PAC9, no GCLK.
It has one32-bit comparator, two16-bit comparators, one alarm, eight periodic
outputs and two GP registers. The descriptor and DFP instance header declare
`DMAC_ID_TIMESTAMP=62` and `NUM_OF_TAMPERS=1`, but the component register
definitions and all three documented views have no timestamp/tamper controls.
No RTC pad is bonded in the descriptor signal list. DS60001632H page264's
dependency table explicitly shows no DMA request. These are conflicting
source surfaces, not evidence to invent a timestamp register or connect
trigger62 to arbitrary data. The raw DFP parameters remain preserved for review.

Section23.5.3.3 prose assigns even GP to the compare/alarm read buffer and odd
GP to the write buffer; Table23-1 reverses the labels. Its enable prose names
GPn enables, while the exact component header defines only GP0EN. A bounded
silicon observation is therefore required before implementing the sharing.

## RTC GP observation and known simulator gap

`rtcgp` resets/disables RTC, selects ULP1K and surveys seven phases in each
COUNT32/COUNT16/CLOCK view. It checks identity and bounded synchronization,
but labels alias fields as observations. The first survey uses arbitrary
raw ALARM encodings while disabled; it does not qualify calendar values,
counting, alarm delivery or live reconfiguration.

On C0, each view shows:

| Phase | GP0 | GP1 | Compare/alarm |
|---|---|---|---|
| GP0EN off |0|0|ordinary programmed value|
| GP1 write with GP0EN off |0|0|unchanged|
| GP0EN on, GP0 written |new value|same new value|0|
| GP1 then written |GP0 retained|independent new value|0|
| GP0 rewritten |new GP0 value|same new value|0|
| GP0EN off, compare rewritten |0|0|new compare value|
| After SWRST |0|0|0|

GP0 writes show immediate SYNCBUSY `0x00030000`, while GP1 writes show zero.
The original Renode model used independent register storage and differed in15
of21 phases. Both collectors finished, but **that observation was diverged**;
`jh01-rtcgp-observation-difference1.json` retains every different line.

## Checked follow-up and scoped correction

`rtcgpcheck` keeps the seven state phases, uses valid calendar baselines and
adds16 GP patterns per view plus two live compare controls per view. It checks
GP access disabled/enabled, GP0 staging into GP1, independent GP1 writes,
immediate busy flags and bounded synchronization, restored compare readback,
SWRST cleanup, suppressed compare/alarm while GP0EN is set and ordinary
compare/alarm flags after reset with GP disabled. The accelerated calendar
control is a functional alarm check, not a1Hz real-time/accuracy result.

The initial checked run passes silicon but the original model exits with36
failed checks. Its unchanged ELF subsequently passes the corrected Renode
model and a fresh paired run, with exactly equal checked UART output. Original
failed reports and pre-fix C#/platform sources remain retained. The case is now
in the standard manifest, bringing it to19 cases.

`PP_Rtc` has an opt-in `observedGpSharing` behavior. The generator selects it
only for exact PIC32CM5164JH01048 C0, RTC03608 and the RTC instance, and supplies
read/write hooks in that RTC table. Unknown/B0 and other parts/IPs keep the
prior behavior. GP0 writes expose a staging value in GP1 and complete the GP0
update with both GP busy bits set; GP1 remains independently writable. GP
accesses read zero/ignore writes when GP0EN is off, and compare reads/events
are gated when it is on. Legacy MC00 and JH01 Pro RTC and the wider portability
suite pass; no new physical MC00/AVR test is implied.

The nominal GP synchronization delay is two source clocks. Only busy onset
and bounded completion are tested; exact latency/phase remains unqualified.
Partial accesses, writes during busy, other enable/compare-buffer sequences,
live reconfiguration races, reset retention, debug/sleep and the remaining
RTC modes remain open. These observations establish visible behavior, not
the internal read/write-buffer nomenclature in the contradictory source table.
No behavior is generalized to other MC00/SAM RTC families from this C0 result.

## DMAC scope

U2223 v2.4.0 exposes12 channels, four arbitration levels, four event inputs
and outputs, single IRQ7 and QoS reset0x2A. The22 prospective entries cover
registers/descriptors/addressing/counts, trigger maps, arbitration/preemption,
chains/live edits, suspend/abort, events/interrupts/errors/writeback, both CRC
polynomials, QoS, clocks/sleep and debug. Existing memory/event/CRC checks and
ADC0 result-DMA evidence cover subsets. RTC timestamp62 remains a source
conflict, and the generic CHEVCTRLx prose is not a register-layout definition
for this exact U2223 block.

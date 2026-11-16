# JH01 C0 internal clock/FREQM checked subset

Target: EV29G58A, PIC32CM5164JH01048 C0, DID `0x11060202`.
Sources: DS60001632H chapters 14–19, 41 and electrical sections 46.12,
46.16/46.18; DS80001000H sections 2.6 and 2.8; DFP 1.3.221 exact ATDF.
The mode plan retains their hashes. These are prospective inventories,
not complete clock, power, electrical or peripheral qualification.

## Reusable fixture

`tools.pp.clock_fixture.internal_freqm_plan()` validates the exact reviewed
IP versions, identity, named source encodings, channel IDs, generator widths,
limits and board policy. The firmware fixture factory emits the plan JSON,
SDK assertions and exact-DID guard. Unknown/B0 revisions cannot inherit it.

The default C0 suite includes `freqmint` and `freqmstep`. They use OSC48M,
GCLK1 as reference, GCLK2 as measurement and GCLK8 as PLL reference.
FREQM MSR/REF channels are 3/4; PLL reference is channel 0. GCLK0, VCOM,
SWD and all clock output pins are preserved. Firmware rejects occupied
spare generators, active PLL or write-locked channels, restores owned state,
and checks the restored state. It never sets physical WRTLOCK or writes fuses.

The PLL target is 72 MHz from nominal 1 MHz internal reference. OSC48M's
specified 49.5 MHz upper limit then gives at most 74.25 MHz, below the 96 MHz
GCLK2 limit. Nominal 96 MHz from an uncalibrated RC could exceed that limit.
GCLK0..2 allow 96 MHz; GCLK3..8 allow 66 MHz; CPU/AHB/APB remain 48 MHz.
LBYPASS and bounded CLKRDY polling address erratum 2.8.1. These awake tests
do not qualify standby or the PLL ONDEMAND erratum 2.8.2.

## Observations and retained failed experiments

The first internal experiment failed on hardware and simulation. It wrongly
treated every absent MSR condition as the stalled-measurement erratum.
This C0's disabled MSR channel instead completes with zero and DONE. That
does not resolve the very-slow/stopped input-signal cases of erratum 2.6.3.
The corrected source plan distinguishes them and leaves the latter pending.

Two other hardware failures were fixture sequencing: ENABLE/SWRST was
attempted without both required clocks, and a generator was disabled after
its PLL source had stopped. The fixture now provides both clocks before
synchronization and disables consumers before their source. Timeouts count
as test failures. Original source, mode plans and failing reports are retained.

The corrected static subset passes register/reset checks, linear/exponential
ratios, divider masks, nonzero windows, live count, abort, missing reference,
MSR-channel-off, overflow/clear/recovery, masked NVIC pending and 72 MHz PLL.
REFNUM0 is reserved characterization, not documented portable behavior.
Pending NVIC state is not actual ISR dispatch or event/DMA acceptance.

The separate `freqmstep` probe exposed a model defect. With a 64-period,
1 kHz reference window, it switches measured rate 48→24 MHz and 24→48 MHz.
Hardware preserves monotonic VALUE and integrates both rates. The original
model rescales the entire window using the final rate: a downstep even
rewinds the live count. The unchanged hardware-passing ELF failed three
checks in the original model.

`PP_Freqm` now accumulates Q32 measured cycles, sampling elapsed time at the
cached old rate before accepting a clock-tree change. Completion retains
fractional-nanosecond window length to preserve static integer ratios.
This is shared U2257 counting behavior, checked on C0 and regressed with a
fresh MC00 FREQM build against its recorded silicon self-check structure.
No new physical MC00/AVR run is implied. Reference-rate changes still lack
an observed contract; reference-loss whole-window restart remains unchanged.

Step bounds are derived from counter samples around the transition rather
than fitting a hardware timestamp. The 4-count allowance and elapsed-time
windows were set before the first paired run and were not widened for the fix.
The original ELF, failing model output and physical output remain immutable.

## Remaining work

The seven new source reviews cover GCLK, MCLK, OSC32KCTRL, OSCCTRL, SUPC,
PM and FREQM: 36 reviewed instances and 596 prospective mode entries in all.
PM's descriptor SYSTEM interrupt metadata conflicts with its documented
register surface; generic power-domain metadata also needs exact-part care.
GCLK source-count prose conflicts with the eight named encodings. Neither
conflict authorizes inventing controls, sources or passing behavior.

Reference-rate transitions, stopped/very-slow signal errata, full generator/
channel/consumer coverage, requests/synchronization, actual IRQ dispatch,
clock faults, external crystals/inputs, calibrated accuracy/jitter/PVT,
core division, sleep/debug/reset retention and power-controller behavior
remain pending. MCLK, OSC32KCTRL, SUPC and PM gained source plans, not new
mode passes. The standard suite's 21 cases do not imply every mode passes.

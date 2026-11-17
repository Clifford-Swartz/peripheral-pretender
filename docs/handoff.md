# Handoff: moving to a new machine (2026-10-12; updated 2026-10-13)

**Next-step correction after raw review:** model37 passes all qualified
serial frame/wrong-pad bits, but selected SPI idle levels remain a known gap:
768 initial and 384 post-frame bits read 1 on silicon and 0 in model37.
They were explicitly unjudged, so whole raw words are not identical and no
idle agreement is claimed. Artifact `jh01-ccl-serial23/positive-idle-differences.json`.
Add independent pre/post idle-high holdouts with both terminal data bits,
retain model37 negative evidence, then prove a scoped correction with the
same ELF and fresh physical pair. Do this before the filter/edge work below.


**2026-11-17 SERCOM-to-CCL waveform acceptance:** v2 `cclserial` passes a
fresh frozen same-ELF C0 silicon/model37 pair: 1896 cases/5688 raw words,
1104 positive frames and 792 explicit wrong-PAD0 before/frame/after controls.
Every LUT/input and both polarities have USART format/pinout and SPI mode/
order/pinout vectors. Model36 misses all 1896 while silicon passes; unchanged
firmware proves exact-C0 opt-in waveform cells/taps. Other parts/revisions
preserve defaults; logical UART bytes are unchanged and frame timing is
demanded while observed by CCL. Positive idle/post levels remain unjudged.

155 software checks and five MC00/C0 CCL regressions pass. A separate MC00
SERCOM I2C STOP timing check fails identically on models36/37; its exact
same-ELF/identical-UART baseline is retained, never counted passing. Normal
hello and six protected PID/birth/HTTP states are restored/preserved.
Evidence `models/evidence/jh01-ccl-serial-2026-11-17.json`; artifacts `jh01-ccl-serial23`.
Code `a435f5157792256bfb0e5ecdf76d6dfbf81dff39` on `checkpoint/jh01-ccl-serial-20261117` is local/unpushed;
the following commit records evidence/checklist/docs. `cclserial` is standard:
prepare `--cases cclserial --freeze-ready`, freeze, run the native suite and
use strict `analyze_ccl_serial.py`; `--diagnostic` cannot promote a failure.
Catalog 37/56/39/58. Only `sercom-pad0-routing` is promoted: modes now
721 todo / 98 in progress / 13 passed; tasks still 7/66,59 unfinished.

Next generate independent TC/CCL clock filter/edge width/phase controls on
all LUTs. Full serial/CCL/board/electrical, exact phase, queued/mid-frame
attach, external pins, clock/reset/sleep/debug, ALT2 and NVM timing remain open.


**2026-11-17 SERCOM-to-CCL discovery:** optional `cclserial` has 1896 cases/
5688 raw words across every LUT/input, USART formats/pinouts and SPI modes/
orders/pinouts. The frozen same-ELF physical run passes all 1104 PAD0-positive
frames and cleanup guards; model36 misses all 1104 (336 USART,768 SPI) because
CCL returns idle high. All 792 initially unjudged non-PAD0 cases are observed
low before/during/after. Next add those held-out negative expectations, then
implement exact-C0 transmit streams/taps and prove an unchanged-ELF fix.

USART PAD0 TXPO=0/2/3; SPI PAD0 DOPO=0/3, per current DFP/datasheet. No source
SERCOM function is physically muxed during collection. PA00 is held at GPIO
UART idle, PA01 remains input, and VCOM is restored before buffered reports.
Renode's exact 90-byte logical-UART stimulus is verified separately. 56
fixture/preparation/freeze checks pass. First incomplete launch/cleanup error
and later successful revalidation are excluded; fresh retry is a complete
divergent pair. Normal hello and all six PID/birth/HTTP states are preserved.

Evidence `models/evidence/jh01-ccl-serial-discovery-2026-11-17.json`; artifacts `jh01-ccl-serial22`.
Code `d671b963c20e99cd3115f88465475a2788cdbb78` on `checkpoint/jh01-ccl-serial-discovery-20261117` is local/unpushed;
the following commit records evidence/checklist/docs. No model behavior is
changed; no mode promoted. `sercom-pad0-routing` is in progress. Counts:
721 todo / 99 in progress / 12 passed mode scopes; tasks still 7/66,59 unfinished.
Catalog 36/56/38/58; `cclserial` requires `--include-characterization`.
Full source/board/electrical, phase/handshake/queued-stream, ALT2 and NVM timing
work remains open. See the CCL research section for the next exact steps.


**2026-11-17 TCC-to-CCL routes / absent-register PAC:** `ccltcc` passes
3000 cases/6048 raw functional words and 9972 native access responses in a
fresh frozen same-ELF C0 silicon/model36 pair. Every LUT/input selector,
TCC2 WO0 alias, LUT3 wrap, opposite-level background source, static matrix,
polarity, pattern/inversion, settled DTI/SWAP and consumer controls are covered.
Model35 already matches all functional words but misses six absent-register
PAC contexts; the identical firmware proves the scoped model36 fix.
Only exact C0 TCC U2213 v4a0 opts in; other widths/parts/revisions keep defaults.

149 software checks and four MC00/C0 CCL regressions pass. Base logic/routing
loadable images are unchanged. Normal hello and all six protected PID/birth/
HTTP sessions are restored/preserved, without visual requalification. Earlier
PAC discovery and an incomplete Windows EPERM report are excluded from passes.
Evidence `models/evidence/jh01-ccl-tcc-2026-11-17.json`; artifacts `jh01-ccl-tcc21`.
Code `016b5a684e31b0cf1ccac0723c85cce22f705b55` on `checkpoint/jh01-ccl-tcc-20261117` is local/unpushed;
the following commit records evidence/checklist/docs. Catalog 36/55/38/57.
Repeat with `--cases ccltcc --freeze-ready`, a frozen native peripheral run and
`analyze_ccl_tcc.py` against the immutable snapshot.

Only `tcc-source-routing` is promoted: 722 todo / 98 in progress / 12 passed
mode scopes; tasks remain 7/66 passed, 59 unfinished. Next review/implement
SERCOM PAD0 routing while preserving VCOM SERCOM1. Full TCC/CCL/board/electrical,
precise phase/dead time, floating sources, ALT2 and NVM timing remain open.


**2026-11-17 comparator routing / SYNC hold:** `cclac` passes 336 cases/5328
raw observations in a fresh frozen same-ELF C0 silicon/model35 pair. All LUTs,
input selectors, independent patterns, polarities and OUT0/1/2 have low/high
source/consumer controls. SYNC/FLEN0 retains its last driven level across local/
global AC disable; ASYNC drops low. Model34 misses 144 high hold checks while
hardware passes; the unchanged image passes exact-C0 opt-in model35. Other
parts/revisions keep defaults. STATE is judged only when READY; DAC DATA is
write-only and is replaced by readable CTRLB plus per-case midpoint guards.
Both initial mistakes/discovery captures are retained and excluded.

132 software checks, prior routing reanalysis and four MC00/C0 AC/CCL simulator
regressions pass. Base analog loadable segments remain identical; profiles
have separate headers. Normal C0 hello and six protected PID/birth/HTTP states
are restored/preserved, without visual requalification. Shared numeric capture
decoding retains strict hash/frame/self-check and paired-run gates.

Evidence `models/evidence/jh01-ccl-ac-2026-11-17.json`; artifacts `jh01-ccl-ac20`.
Code `8b023175f3a56e79437cfe944d0472fb0bcd4222` on `checkpoint/jh01-ccl-ac-20261117` is local/unpushed;
the following commit records evidence/checklist/docs.
Prepare `--cases cclac --freeze-ready`, freeze, run the suite, then analyze with
`analyze_ccl_ac.py` and the immutable snapshot. Catalog: 35/54/37/56.

Only `ac-input-routing` is promoted: modes now 722 todo / 99 in progress /
11 passed; tasks still 7/66 passed, 59 unfinished. Continue TCC source matrices,
including TCC2 WO reuse and LUT3 wrap. Full AC/DAC/CCL/board/electrical, ALT2
and both NVM timing failures remain open. No new full-matrix/clean-clone claim.


**2026-11-17 CCL routing/tap acceptance:** `ccllink` passes 300 cases/453
observations in a fresh frozen same-ELF C0 silicon/Renode pair on unchanged
model34. All LUT/input MASK/LINK/disabled-SEQ FEEDBACK rotations, LUT3 wrap,
post-filter/edge/SEQ LINK and both-pair stored-state FEEDBACK have bounded
controls. Forced non-inverting loops include disable/global/reset; no undefined
oscillation or global-disable retention is claimed.

The first simulation reference's 18 failures were an enabled-LUT fixture
configuration mistake, retained and excluded. The corrected fixture uses a
4096Hz CCL clock, periodic TC4 primary/SysTick deadman WFI waits and an
intentional missing-primary guard. All ranges and IRQ/PAC/pin/bus/clock cleanup
pass. 134 software checks pass; combined headers build separately and the base
logic image retains identical loadable segments. Normal C0 hello is restored;
all six protected PID/birth/HTTP identities survive, without visual recheck.

Evidence `models/evidence/jh01-ccl-link-2026-11-17.json`; artifacts `jh01-ccl-link19`.
Code `aea8d908322af2fed42c1155c9970f8970da2a4b` on `checkpoint/jh01-ccl-link-20261117` is local/unpushed;
the following commit records evidence/checklist/docs. No full-matrix or new
clean-clone acceptance. Prepare `--cases ccllink --freeze-ready`, freeze, run the
existing native peripheral suite, then `analyze_ccl_link.py` with its snapshot.
Catalog: 34 standard / 53 characterization / 36 workflows / 55 both.

Only `mask-link-feedback` is promoted: modes now 722 todo / 100 in progress /
10 passed; tasks still 7/66 passed, 59 unfinished. Full CCL/board/electrical,
ALT2 and both NVM timing failures remain open. Next independently check AC CMPn
on all CCL LUT/input selectors using DAC/scaler states and safe observers.


**2026-11-17 CCL CTRL/equal access:** A separate `cclctrl` profile now passes
6535 observations/816 scenarios in a fresh frozen same-ELF pair. All 256 CTRL
patterns, populated-neighbour/SWRST controls, both sequencers and every valid
SEQSEL mode confirm quiet CTRL/LUT masking versus reporting protected SEQ
accesses, even when values are unchanged. Model33 misses 104 checks; unchanged
firmware passes exact-C0 opt-in model34. The initial 16-failure CTRL prose
diagnostic is retained and excluded from acceptance.

Failed-pair diagnostics now identify the scenario/read/preceding write while
keeping hashes, source/identity/same-ELF/order/cleanup gates and `ok:false` for
failed results. Default acceptance stays strict. 151 selected software cases,
eight diagnostic gate checks and four MC00/C0 CCL simulator regressions pass;
14 broad contract cases are deselected. Combined profiles build separately;
the new base ELF has identical loadable segments and passes Renode. Normal
C0 hello and six protected PID/birth/HTTP states are restored/preserved, without
visual requalification.

Together with the prior 6111-observation pair, the reviewed digital register/
reset-protection mode is now passed. Mode counts: 722 todo / 101 in progress /
9 passed; tasks remain 7/66 passed, 59 unfinished. Broader access/system-reset/
clock/sleep/debug/electrical and full CCL/board scopes stay open. Next continue
MASK/LINK/FEEDBACK wrap/tap controls. ALT2 and both NVM timing failures remain.

Evidence `models/evidence/jh01-ccl-control-2026-11-17.json`; artifacts `jh01-ccl-control18`. Code `a64d3faba26a5e97549bbbec7d8f4eed4b292771` on
`checkpoint/jh01-ccl-control-20261117` is local/unpushed; the following commit records evidence,
queue, registry descriptions and docs. No full prior-matrix/clean-clone rerun.
Prepare `--cases cclctrl --freeze-ready`, then use the existing native suite
and `analyze_ccl_registers.py --case cclctrl`. Catalog: 33/52/35/54. RTL folder
still unknown; continue independent feasible work.


**2026-11-17 CCL register/PAC contract:** 6111 observations/612 scenarios pass
in a frozen same-ELF silicon/Renode pair. 512 local topology cases include two
distinct configurations; aligned LUT lanes, both sequencer locks, native masks,
reset and reversible PAC86 rejection/error/read/recovery are checked. Model32
fails 90 observations while silicon passes; unchanged firmware passes opt-in
model33. Enabled-LUT ignored changes are quiet; protected sequencer changes
report PAC. Keep this exact-C0 distinction from blanket PAC prose explicit.

Retain all excluded fixture mistakes, especially the loop-variable PAC-mask
bug and cleanup detection; explicit mask/header regressions now guard it.
135 selected software cases and MC00 CCL/C0 logic/C0 event simulator regressions
pass; 14 broad contract cases are deselected. Normal C0 hello is restored with
empty-job cleanup. All six protected PID/birth/HTTP identities survive, without
visual requalification. Evidence `models/evidence/jh01-ccl-registers-2026-11-17.json`; artifacts `jh01-ccl-registers17`.

Only `pac-access` is promoted. The register/reset mode remains in progress:
add independent CTRL reserved masks and equal-value/global-CTRL PAC error
controls next. Mode counts: 722 todo / 102 in progress / 8 passed; tasks still
7/66 passed, 59 unfinished. ALT2, phase/filter/routing/loaded-pin and both NVM
timing failures remain open. No full CCL/board/electrical qualification.

Use `--cases cclregs --freeze-ready` and the new strict register analyzer with
the existing snapshot/native procedure. Catalog: 32 standard / 51 with
characterization / 34 with workflows / 53 with both. Code `6da33564de81a0b9c4604f5af36e47a0ee1cf049` on
`checkpoint/jh01-ccl-registers-20261117` is local/unpushed; following commit records evidence, queue,
registry descriptions and docs. No full prior-matrix/clean-clone rerun. The RTL
folder remains unknown; continue feasible work without waiting for it.


**2026-11-17 all-LUT CCL / two-pair sequencers:** `ccllogic` now passes one frozen
same-ELF hardware/Renode pair: 8192 truth observations, 24 masked/disabled
controls, 56 defined sequencer states, feedback/restoration/even-disable and
two bounded JK pulse trains. The initial unchanged image proves a model31 RS
initialization defect on both pairs; refreshing newly selected timer inputs
before latch evaluation fixes it without changing expectations. Model32 is
recorded in `models/evidence/jh01-ccl-logic-2026-11-17.json`; external artifacts `jh01-ccl-logic16` retain negative and
positive snapshots/captures. The first positive launch was rejected before
programming because the bundled model/registry were stale; staged copies were
synced and verified before the successful run.

83 software cases and MC00 CCL/TC plus C0 cclevent simulator regressions pass.
The broader MC00 TCC check times out at `events:` with identical model31/fixed
UART; keep it unresolved and audit its event/reset wait separately. Normal
exact-C0 hello is restored with empty-job cleanup. All six protected PID/birth
identities and HTTP endpoints survive, without visual requalification.

Two narrow CCL modes are now passed: full truth and valid JK/RS transitions.
Mode counts are 724 todo / 101 in progress / 7 passed; tasks remain 7/66 passed,
59 unfinished. DFF/latch phase/filter/races, wider routing/taps, ALT2, loaded
pins and full CCL/board/electrical qualification remain open. Both NVM timing
failures stay open. Continue bounded CCL register/protection or LINK/FEEDBACK
wrap/tap controls; do not repeat unchanged NVM matrices without a new control.

`--cases ... --freeze-ready` prepares a selected standard subset and binds all
images to the existing snapshot/pre-program gates; see the CCL research notes.
Catalog counts: 31 standard, 50 with characterization, 33 with workflows, 52
with both. No full prior-matrix or clean-clone rerun. Code `da11937445a0dd531d0c15bb39228b0477c8fc81` on
`checkpoint/jh01-ccl-logic-20261117` is local/unpushed; the following commit records only evidence,
registry descriptions, queue and documentation. The RTL folder remains unknown.


**2026-11-16 single-ELF NVM row pairing:** The new interleaved fixture pairs
identical payload/gap/poll-or-IRQ conditions, with each row first once.
Both ordered row selectors are ELF-bound; the linker excludes both, firmware
checks both erased before commands and verifies both again during cleanup.
Four fresh exact-C0 pairs share one image in attached/released/released/attached
order. Last-row measured/preparation outliers are 192/192 each; adjacent measured
119/192 and preparation 112/192. Adjacent measured counts rise 14, 20, 39, 46 of 48
over runs. Every one of 615 long intervals is independently resolved; zero
counter/reference disagreements. Renode remains nominal. Different firmware
images are not a sufficient explanation; wear/internal mechanism/PVT are unproven.

159 software cases pass, and legacy gated/ungated loadable segments are unchanged.
Normal hello is restored with silicon/Renode DID 0x11060202 and empty-job cleanup.
All six protected PID/birth/HTTP endpoints survive, without visual requalification.
Evidence: `models/evidence/jh01-nvm-interleaved-2026-11-16.json`; external artifacts `jh01-nvm-interleave15`.
Code `3032d2e37252a3cf26f9c007458ace39135a6def` on `checkpoint/jh01-nvm-interleave-20261116`; next commit records
evidence/docs/queue only. Local/unpushed; no new clean-clone acceptance.

Both NVM timing failures, CCL ALT2 and wider board gaps stay open; all 832 mode
statuses unchanged; 7/66 tasks passed, 59 unfinished. Keep the row chronology;
before changing timing behavior review a further less-exercised control row or
independent flash-timing documentation, expanding all guards before new addresses.
Take feasible CCL all-LUT truth/pair1 coverage next instead of repeating the
unchanged NVM matrix. The RTL folder question remains unanswered.


**2026-11-16 frozen NVM row comparison:** A reusable exact-C0 plan now reserves
both final flash rows outside the linked image and binds its selected row into
the ELF/freeze. Initial erased state and read-only region 15 lock checks precede
ER/WP/PBC; all original windows, independent clocks and cleanup checks stay.
Four same-ELF physical/Renode pairs pass diagnostic integrity. Adjacent row
0x7FE00 has 41/192 measured and 30/192 preparation outliers; last row 0x7FF00 has
192/192 of each. Every outlier is independently resolved with zero disagreements;
Renode remains nominal. All seven RAM functions match across images, and legacy
gated/ungated loadable segments remain unchanged. 142 software cases pass.

Normal hello is restored with a passing exact-C0 positive pair and empty-job
cleanup. Retain the worker-startup failure and the operator's wrong fault/repair
invocation; its B0 model is excluded. The harness now forwards explicit revision
and asserts it before verification; full fault/repair setup was not rerun.
All six protected PID/birth/HTTP endpoints are unchanged, not visually requalified.

Evidence: `models/evidence/jh01-nvm-row-comparison-2026-11-16.json`; artifacts `jh01-nvm-row14` in the external PP folder.
Code `e08d693362d423aa905f00d8fe28e8914188d81e` on `checkpoint/jh01-nvm-rows-20261116` (NVM code parent
`2331d75ffbb5cb5b668ed44f0663fc9d019022a9`); following commit records evidence/docs/queue only.
Local/unpushed; no new clean-clone claim. Both timing failures and CCL ALT2 remain
open. All 832 mode statuses are unchanged; 7/66 tasks passed, 59 unfinished.
Next use one ELF with balanced row interleaving before changing timing behavior;
location association is not a demonstrated wear mechanism. Continue feasible
CCL/peripheral work. No RTL folder has yet been supplied.


**2026-11-16 native U5B KiCad/Rust acceptance:** Native import, rotate,
undo/redo, saved-workspace reload and source re-export now retain the exact
MCU identity, all 49 copper pads and sixteen paste-only windows. Canonical
device identity travels through KiCad MPN; human-readable Value keeps its
package label. Matching accepts only exact devices, ATDF ordercodes and
source-backed catalog aliases. Unrelated explicit MPNs and duplicate matches
remain unbound. Cu-only reports no longer count stencil objects as terminals.

The browser caught and verified fixes for an import snapshot race and
zero-height capsule hit boxes. All 49 QFN pads were selected; PA19 reads live
Renode state and EP stays explicitly unmodeled. The two-part fixture reports
51/51 copper pads mapped. Rotation undo restores the exact imported Rust
design; the downloaded review ZIP preserves it and contains source only.
Fabrication export stays blocked. Fresh-server import has no browser errors.
95 Python and 12 Rust format cases pass; four QEMU cases excluded. Node probe
and syntax checks pass. MC00 routed cut/undo/reload software regression passes.

JH01 routed peripheral acceptance still needs a reusable complete product/
support circuit and circuit-model role definition. The bare chip/resistor
fixture explicitly refuses routed mode. Physical power/support-circuit,
electrical and manufacturing review remain pending. Do not promote the board
or peripheral ledger: 7/66 tasks passed, 59 unfinished; all 832 modes unchanged.
Return to priority NVM/CCL work with a fresh source freeze before physical
acquisition. No firmware/model/timing expectation or physical device changed.

Evidence: `models/evidence/jh01-native-kicad-2026-11-16.json`. Artifacts: `jh01-native13` under the external PP folder.
Both temporary servers and their tab were stopped/closed; all six protected
process identities/HTTP endpoints remain unchanged (not visually requalified).
Keep the existing preview at http://127.0.0.1:56645/ and earlier demos alive.
Code `4858864dea5d4d109ce683b83e559c570919b50b` on `checkpoint/jh01-native-kicad-20261116`; following commit records
evidence/handoff/queue only. Local and unpushed. Other checkouts must rebuild
the Rust extension: `py scripts/build_eda.py --test`. No later clean-clone
dependency acceptance is implied.


**2026-11-16 generated U5B PCB footprint/probes:** The existing chip-catalog
generator now writes the reviewed manufacturer land pattern as well as package
views, preserving existing bytes on repeat runs. Its 49 copper pads stay separate
from 16 paste-only windows; both Rust and Python CAM retain the stencil pattern.
Capsule contacts and 70.24% paste-window coverage are explicit engineering choices
for assembly/process review. EP has no internal ground tie or power-gating model.

81 Python cases pass, including independent CAM readback of both exporters; four
QEMU cases were deliberately excluded. All 38 GPIO pad identities were clicked
in the browser. Pad 28 shows live PA19 and its routed copper path; explicit EP
grounding reads 0 V and removal restores the unmodeled-terminal message. Layout,
graph, mappings and route survive a full owned-server restart; Stop/Run recovers
the selected value. One browser wait expired during startup, then the same live
process showed the signal. No restart was triggered by that timeout and no
reliability fix is claimed. The downloaded review ZIP passes independent CAM
checks and remains a review artifact, not an orderable complete circuit.

Next validate native edited KiCad/Rust board import/re-export and routed digital
simulation with the layered footprint, including copper/paste distinction and
EP identity. The complete support circuit, physical power entry, electrical and
manufacturing review remain independent. GPIO levels/solver frame averages are
separate samples, not phase-aligned analog measurements. All 832 mode statuses,
NVM timing and CCL ALT2 gaps remain unchanged; 7/66 tasks passed and 59 remain.

Evidence: `models/evidence/jh01-qfn48-pcb-2026-11-16.json`. All five earlier protected processes/preview
sessions remain unchanged. Also preserve the new PCB preview at
http://127.0.0.1:56645/ (PID 67720, creation `2026-11-17T04:38:53.6467700Z`).
Its workspace is `C:/Users/Black Mamba/Documents/ChatGPT/PP/jh01-pcb12/workspace.json`.
The superseded owned server PID 36788 was stopped only for the recovery check.
No physical device action occurred. CAM QA dependencies were isolated under the
external artifact folder and are not application runtime requirements.

Code `407c7d741f9616b41f4a4de38ea4358f2770c5ac` on `checkpoint/jh01-qfn48-pcb-20261116`;
the following commit adds only this handoff, evidence and queue update. Local
and unpushed, with no new clean-clone dependency acceptance for the later PCB work.


**2026-11-16 exact QFN48 view and recovered browser acceptance:** Browser
control recovered. Shared net Stop/Run, three-view history, unavailable ID versus
NC feedback and actual disconnection now pass. The exact JH01 QFN48 part can be
added from the palette and runs the unchanged blinky image on Renode C0. All 48
CMJH48 signal/system pins match the reviewed ATDF; there are 38 GPIOs and a
separate terminal 49 EP. The die attach pad is isolated internally; the dev
board's external ground connection is not carried into the bare part.

An API-configured 1 kohm-to-ground fixture exercises physical pin 28 PA19. The
live stream contains both levels and actual solver samples. Its first GUI view
exposed a package-margin routing failure and cramped title. The router now
uses the physical package body, preserving the full dev-board boundary; both
jumpers route clearly. Bare-chip titles retain screen size across zoom, and
changed Inspector selections return to the top. 79 Python cases and three Node
suites pass. Four QEMU cases were deliberately excluded; this new part is
Renode-only. Initial kit-metadata/test-expectation and line-ending failures are
retained. Legacy catalog data/views remain unchanged.

The QFN48 PCB view explicitly has no footprint. The generic KiCad candidate's
contact dimensions differ from Microchip's U5B land drawing, and paste-only
apertures must stay separate from copper pads. Next review/build that land
pattern and accept actual copper-pad mapping, special-terminal feedback, EP
isolation, routing and export. The complete support circuit, manufacturing and
physical/electrical review remain independent. No task or peripheral mode is
promoted: 7/66 tasks passed, 59 remain, and all 832 mode states are unchanged.
NVM timing and CCL ALT2 remain open. The NVMCTRL queue no longer repeats the
completed Windows checkpoint preparation; refresh the acquisition source freeze
before the next physical experiment.

Evidence: `models/evidence/jh01-qfn48-ui-2026-11-16.json`. The original four protected sessions remain unchanged.
The owned net-test server PID 46368 was stopped after creation-time verification;
the separate exact-chip preview remains at http://127.0.0.1:55367/ (PID 62076,
creation `2026-11-17T03:54:01.9322406Z`). Preserve it as well. Workspace:
`C:/Users/Black Mamba/Documents/ChatGPT/PP/jh01-ui11/chip-workspace.json`.

Tested behavior commit `fe6a0e0242f18f98823fd6203196d67d52a8daff`; final code
`0bc34103a65b4937f98c2c84a2591c98053cc71c` only restores the legacy catalog's formatting. Branch:
`checkpoint/jh01-qfn48-ui-20261116`. The following commit adds only this handoff,
the receipt and queue reconciliation. All remain local/unpushed, with no new
clean-clone dependency claim for the later UI work.


**2026-11-16 shared net telemetry (partial browser acceptance):** Selecting a
net now shows simulated GPIO/peripheral values, available solver voltages and
bounded sampled history in the shared Inspector. Bindings use net/endpoint
identities and existing bench solver definitions. Already-running workspace
snapshots no longer remain falsely stopped; missing/malformed port masks cannot
invent LOW or wrap invalid bit indices. Non-NC unavailable terminals retain that
distinction. No MCU model, native runtime or physical firmware changed.

58 Python cases and the probe suite pass. A read-only exact-C0 Renode stream
contains both PA19 levels, and the browser DOM showed LOW with 40 observed
changes over ten seconds. Screenshot capture timed out, reset browser control
and left its transport disconnected. No screenshot/layout, GUI Stop/Run,
cross-view history or unsupported-terminal interaction acceptance is claimed.
Recover browser control and use a new isolated preview from
`C:/Users/Black Mamba/Documents/ChatGPT/PP/jh01-net10/workspace.json`, then finish
those checks and the exact QFN48 component/pad path. The temporary server PID
74748 was stopped after creation-time verification; all four earlier protected
sessions, including C0 preview PID 25784 / port 65468, remain untouched.

Evidence: `models/evidence/jh01-net-probe-2026-11-16.json`. The ledger remains 7/66 tasks passed and
59 pending/in progress; all 832 mode statuses are unchanged. NVM timing, CCL ALT2
and physical/electrical qualification remain open. Code checkpoint
`f7b31995bfb00a8ba038f5c0ba935611a774b3a4` on `checkpoint/jh01-net-probe-20261116` is local and unpushed;
the following commit adds only this receipt, handoff and queue update. No new
clean-clone dependency acceptance is claimed.


**2026-11-16 C0 UI and firmware uploads:** The normal board view previously
defaulted to B0 while qualification recipes explicitly used C0. Inspector now
offers exact-descriptor silicon revisions per board instance. C0 is saved in
workspace v4 and survives process restart; legacy defaults/explicit engine
choices remain. The browser-selected C0 image reports DID 0x11060202 (before:
0x11060102). Pending/active debugger launches block revision changes. An explicit
revision cannot silently fall back from Renode to QEMU.

A real browser ELF upload exposed a first-network-chunk bug: 36,404 bytes became
16,384. Bounded reads now consume through EOF, and constructor failures clear
the running state. Full upload, oversized refusal, failed-launch recovery,
shared PA27 selection across all three views and a real GUI SW0 acknowledgement
pass. 52 current software cases pass; retain the initial MC00 Renode timing
outlier (4.829 transitions/s outside the existing window), followed by a passing
repeat. No cause, timing-window adjustment or reliability fix is claimed.

Record: `models/evidence/jh01-ui-revision-upload-2026-11-16.json`. The isolated preview at
http://127.0.0.1:65468 remains open, running the fresh blinky image on C0. Preserve its
server PID 25784 / creation 2026-11-17T03:18:07.0853428Z as well as the
existing demo/backend identities. This milestone performs no physical action;
the physical board retains the last accepted normal hello image. Full UI,
physical wiring and all 832 mode scopes remain incomplete; 59 tasks remain.
Next add net/pad telemetry and explicit unsupported-terminal feedback, including
the exact QFN48 chip/component path. NVM timing and CCL ALT2 remain open.

Local code checkpoint `edf98a5e11af42fdcc903439bb72fdc3afcf7608` on `checkpoint/jh01-ui-revisions-20261116`;
the final commit adds only this handoff, evidence and queue reconciliation.
These changes are unpushed and have no new clean-clone dependency claim.


**2026-11-16 PP chat workflow accepted:** A real configured Claude Sonnet 4.5
request observed the deliberate missing-third-blink failure in Renode and on
the exact JH01 C0 board, fixed only firmware, retained the saved expectations,
and passed both targets. Cancellation during the real build retained a cancelled
report before any physical session; fresh native hosts reran the saved recipe.
The final snapshot explicitly identifies the physical target and the chat
attributes it correctly. Normal hello is on the board and owned jobs are empty.
See `models/evidence/jh01-chat-acceptance-2026-11-16.json` and the ordinary-chat procedure in
`docs/design/board-qualification.md`. All three workflow cases pass; 59 work
items and the unchanged 832 mode scopes remain. NVM timing and CCL ALT2 stay open.

Chat had been slicing oversized firmware plans at 24,000 characters, losing
their approval IDs. Firmware replies now retain complete hashed JSON under
`.pp/runs/details/` and send a bounded valid summary with control IDs and explicit
omissions. Saved hello recipes can be generated with `--save-recipe`, confirmed
`--revision` and explicit `--packs-dir`. Public setup exposes revision/execution.
Earlier model/development failures are retained, including a corrected overly
specific acceptance gate and the initial snapshot-attribution error. This is
backend/native-tool acceptance, not arbitrary model or pointer/click reliability.

Local source branch: `checkpoint/jh01-chat-acceptance-20261116`. Tested code
commits are `b4effb503818a7af90f8b2dab313e7dceeb8ebf7` and `595dc8f34f880e0aa8a8e809ecfc4668c5f61e02`;
the final commit adds only this handoff, the evidence receipt and saved queue.
This later chat code has not had a new clean-clone dependency run. The preceding
Windows checkpoint below retains its separate clean-clone proof. Neither branch
has been pushed to GitHub. No new peripheral mode is promoted.


**2026-11-16 refreshed Windows source checkpoint:**
`checkpoint/windows-renode-qualification-20261116-r2` contains the frozen
acquisition workflow. Tested code commit:
`593393e84844a86ac064c0b9b2792bbe9c905113`. A clean local clone with fresh Python,
npm and embedded-supervisor dependencies passed 409 Python tests, 11 Node suites
and nine Windows job-lifecycle cases. It built its Renode model from source using
an existing independently installed Renode/native core and explicit vendor packs.
Attached/released UART acquisition passed on the exact C0 board; a fresh-host
resume rebuilt both cases and reused the evidence with zero programming sessions.
NVM history simulation passed 96 observations; this clone performed no NVM
programming. Normal hello was restored through the main checkout.

One initial sequential launch failed with MPLAB's "No tools ... was found".
Partial resume and a subsequent complete pair passed; the cause is unknown.
Keep this failure visible and inspect probe readiness before adding any retry.
See `models/evidence/windows-frozen-source-checkpoint-2026-11-16.json` for hashed
receipts and boundaries. This checkpoint is local and unpushed; older entries
below describe earlier states. The final checkpoint adds only this handoff and
that validation receipt after the tested code commit.

**Next product acceptance:** Run one ordinary PP chat request that builds,
simulates and verifies this board, observes a deliberate failure, fixes the
implementation while preserving the expectations, and reruns the saved recipe.
The clean Windows checkout procedure is documented in `SETUP.md`. Keep the full
qualification ledger (60 pending tasks / 832 mode scopes); these priorities do
not replace its completion criteria. NVM timing and CCL ALT2 remain open.
ATDF metadata already feeds the generator; inspect matching RTL when supplied
and prove one reusable peripheral integration before expanding that route.


**2026-11-16 repository freeze gate:** Prepared acquisition workspaces now save
a `PP qualification freeze` task. `scripts/freeze_firmware_acquisition.py`
captures immutable source/workspace/ELF and simulator identities before publishing
its pointer. The native harness requires it before opening Code; PP binds it
into approval and checks after build and immediately before programming. An
unfrozen run was refused without starting a host. Both frozen board/Renode cases
and zero-program fresh-host resume pass; normal hello is restored. NVM snapshot
generation/RAM checks pass software-only. Current record:
`models/evidence/jh01-qualification-freeze-2026-11-16.json`.
Refreshing retains old artifacts and invalidates old approvals. Changed frozen
inputs, including qualification metadata, require refresh. The implementation
is in this source checkout, not the earlier Windows checkpoint or GitHub.
Next refresh the clean-clone checkpoint and review the reserved-row comparison;
both NVM timing failures remain open.

**2026-11-16 NVM after release:** Four same-image saved acquisition pairs
(attached, released, released, attached) retain long target erases in all
192/192 samples per mode, supported by the independent clock. Preparation
erases retain 191/192 attached and 192/192 released long intervals. There are
no counter/reference disagreements. Ending PP's owned backend alone does not
resolve the difference under these conditions; probe absence/core-debug state
and a cause are not established. Both historical timing failures remain open.
Normal hello is restored. Current record:
`models/evidence/jh01-nvm-released-acquisition-2026-11-16.json`.
The factory now accepts `--app nvmrelease --repeats 2`; the ungated control's
loadable segments remain identical to the old frozen image. An earlier run
with a late snapshot is retained as development evidence and excluded from
the accepted matrix. Next check in a portable freeze/prelaunch gate, then
compare a separately reviewed reserved row with the repeatedly used last row.

**2026-11-16 saved acquisition:** The production firmware recipe/suite runner
now supports a fresh 32-hex-byte UART challenge with attached or released
debugger acquisition. A generated pair passes on the same frozen ELF in Renode
and on the exact C0 board. Fresh-host resumption rebuilds both cases, verifies
their recorded challenge/release evidence, and reuses them without programming.
See `models/evidence/jh01-saved-acquisition-2026-11-16.json` and
`scripts/prepare_firmware_acquisition_fixture.py`. No NVM commands occur in this
acceptance image; NVM timing after release remains the next experiment. Existing
recipes retain their original sequence. The Windows checkpoint remains local,
unchanged and unpushed; these later changes are not in that checkpoint.

**2026-11-16 verified debugger release:** PP's shared debugger now accepts
`workspace_debug_control` with `action: "detach"` for an owned hardware session
whose adapter advertises `supportTerminateDebuggee`. It requests disconnect
with target termination false, closes only that session's owned worker, and
requires an ended session plus verified idle/empty job. The return value keeps
target execution unverified until an independent observation establishes it.
A frozen C0 UART probe passes Renode, an attached physical control and a fresh
nonce/progress check after the public detach action. Normal hello is restored.
See `models/evidence/jh01-debug-release-2026-11-16.json` and the reusable
`prepare_firmware_release_fixture.py` / `run_release_reference.py` /
`run_hardware_recovery_test.py --suite board-release` workflow. This is separate
from the ordinary fixed-UART matrix. NVM acquisition after release still needs
to be connected to the saved-recipe runner; neither timing failure is closed.

**2026-11-16 NVM history control:** The reusable `nvmhist` characterization
recipe compares six verified row states, two quiet intervals and RAM IRQ/poll
completion, with measurements buffered until collection finishes. Two runs on
one frozen image retain 189 long target erases and 187 long preparation erases
in 384 erase observations, all supported by the separate clock. The unchanged
`nvmref` control retains 64 long erases and one write outlier. No counter or
reference disagreements were found. These are diagnostic completions; both
historical NVM timing failures remain open, with model timings unchanged.
Normal hello firmware is restored and the owned jobs/probe are idle.
The current record is `models/evidence/jh01-nvm-history-2026-11-16.json`.
The ledger retains all 832 mode scopes and 60 pending tasks; no mode was promoted.
The Windows checkpoint below predates this new characterization recipe and
remains local. Do not claim these later changes are on GitHub.

**2026-11-16 Windows qualification handoff:** Start with
[the Renode source setup](../SETUP.md#windows-qualify-another-board-from-a-source-checkpoint).
The code checkpoint `de41fb2f556d921caee1a6e4942f6aa67a209c55` on
`checkpoint/windows-renode-qualification-20261116` was checked from an actual
local Git clone with fresh Python and npm installs. All 61 setup/factory tests
passed; the saved tasks built `tcrst` and `corealign` with only the basic Windows
PATH inherited, then both passed on Renode (64 timer-reset and 216 alignment
cases). Missing web-runtime dependencies, Windows HTTPS certificate handling,
embedded supervisor setup and saved-task MSYS2 utility paths were addressed.
The source export also passed nine Windows job-lifecycle checks. A fresh
upstream Renode download and a rebuild of the pinned ARM native contract were
used; an existing staged PP application was not copied into the clone.

This is a local source checkpoint, not a published GitHub branch or extension
release. Install the documented external tools, fetch the selected vendor packs
and configure local paths/probe/provider settings on the work computer. The
Windows check performed no physical programming and does not qualify another
board. Historical receipts with workstation paths remain archived evidence;
exporting that entire history is separate from generating a new board's goal
and recipes. Current C0 silicon status is recorded in
`models/evidence/jh01-tc-software-reset-2026-11-16.json`: 41 of 43 dated cases pass,
with two retained NVM timing divergences. Older entries below are historical.

**2026-11-14 broader JH01 peripheral coverage:** Added a reviewed eleven-case
manifest at `acceptance/selftests/ev29g58a.json` and reusable per-case recipes via
`scripts/prepare_firmware_peripheral_fixture.py`. The native harness
`--suite peripherals` runs the production plan/verify workflow and supports
`--cases` for focused rechecks. One build/ELF per Renode/silicon pair, exact probe
identity, persistent results, and idle-probe cleanup are checked throughout.

Paired passes: TC, RTC, DMAC, ADC, DAC, EIC, EVSYS, AC. Two Renode naming bugs
were fixed: ADC SCALEDAVDD and DMA PRICTRL0 arbitration. Four regression cases
build and execute the ADC/DMA self-tests for both JH01 and MC00; all pass.
Eight adapted MC00 self-tests also compile. SDK compatibility maps equivalent
ADC/DAC/RTC/DMA names; stimulus uses the exact TC IRQ, DMA trigger, LED pin and
flash geometry. Existing checks/tolerances are retained. TCC sync waits are now
bounded, reporting the failing source line and SYNCBUSY before PP:EXIT failure.

Open findings: the full CCL test passes Renode but physical JH01 reports 16
failures (register protection and truth/pad/sequencer/timing paths). NVMCTRL
passes Renode but physical timing differs and it reaches an unexpected HardFault.
TCC does not finish in Renode; silicon fails synchronization at the LUPD/UPDATE
buffer step. Do not change these tests to claim parity. TSENS is absent on the
exact chip; the full FREQM test needs an unpopulated external crystal; the MC00
I2C/SPI fixture conflicts with JH01 VCOM and expects Pro-board peripherals.

Coverage is recorded for the exact JH01 Nano in `models/registry.json` and
`models/evidence/jh01-peripherals-2026-11-14.json`, with scoped board comparisons
and explicit limits. No sibling board inherits this evidence. Local native
reports: `jh01-peripheral-matrix1.json` and `jh01-peripheral-recheck1.json`; the
matrix remains failing because unresolved cases are retained. No release made.
Final checks: 118 Python tests passed (one skipped, three unrelated release/source
checks excluded), four firmware/hardware Node suites passed, and whitespace checks
passed. A fresh saved-recipe hello run passed on Renode and silicon after the
matrix, returning the probe to idle and leaving the board on known passing firmware.

**2026-11-14 Renode/JH01 paired acceptance:** Renode's unified runner now
returns verified Debug-level log spans and observed unimplemented, unmapped and
other warning/error summaries. Missing begin/end markers stay a coverage gap.
Generic PP_RegBlock accesses report storage-only behavior or missing registers,
deduplicated per register/direction, without changing firmware-visible values.
Fixed Windows short paths for new log files under a profile containing spaces;
the old helper could silently lose the file. Paired runtime identity also hashes
Renode model and runner sources. PyYAML is now staged for the platform generator.

The exact JH01 Nano passed physical/Renode comparison: an injected two-blink
implementation failed the existing three-blink expectation on both, the fix
passed on both, and a repeat passed. Each pair built once and used the same ELF.
Official ARM programming initially failed in the vendor CRC smart-programming
applet; ARM launches now default to ordinary programming, with explicit manual
launch properties taking precedence. AVR defaults are unchanged. All hardware
operations use the isolated official MPLAB backend and return the probe to idle.
Native evidence is in the local `jh01-paired-native3.json` report; earlier failed
reports are retained. See `scripts/prepare_firmware_board_fixture.py`,
`vscode/test/firmware-board-paired-suite.js`, `tests/renode/test_diagnostics.py`.

**2026-11-14 engine direction:** Renode is the user's primary engine going
forward. The bench already prefers Renode; saved paired-test planning now also
defaults to Renode and setup previews persist the engine explicitly. Chat guidance
uses Renode for new work and treats QEMU as a reference/compatibility choice.
Explicit existing recipes are preserved; isolated verification never silently
changes engines. Keep Renode diagnostics gaps visible. The connected board is
the PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A), PIC32CM5164JH01048,
probe MC020093005RYN000804, COM12. Its exact-board Renode hello test passed on
2026-11-14; this initial check was simulation only. The local bundled JH01 board,
device-family and Renode source packs have since been refreshed for paired use.

**2026-11-14 paired firmware verification:** Saved recipes and setup previews
accept an optional `simulation` block (exact board, engine, timeout, required
catalog features). `firmware_verify` builds once and uses one hashed ELF snapshot
for an isolated twin run and the approved physical probe. Reports compare the
same declared UART checks; matching failures remain failures, raw analog value
differences are informational, and model/runtime gaps remain explicit. The ADC
LEFTADJ fault failed on both QEMU and the AVR64EA48 Nano; its fix and a repeat
passed on both. Adding the unsupported analog-cosimulation requirement returned
`coverage_gap` despite passing UART checks. Each pair observed exactly one native
MPLAB build. Cancellation killed the owned Python/QEMU descendants and preserved
existing runtimes. Old hardware-only recipes still work. See
`vscode/src/agent/firmware-simulation.ts`,
`vscode/hardware-worker/firmware_simulation.py`, `vscode/test/firmware-paired-*`,
`tests/test_firmware_simulation.py`, and the recipe documentation in
`vscode/README.md`. This is local development; no VSIX was published. Renode's
initial missing-diagnostics gap was subsequently addressed in the entry above.
Cold-start planning now activates the official MPLAB task provider and waits for
the exact task, sharing discovery's readiness behavior without enumerating probes.
Verification waits up to 30 seconds for existing project tasks, then rechecks
the approved plan and saved edits. Strict fresh-window real-model chat acceptance
passed with one request, two tool calls and zero failed calls; it preserved the
source/recipe and reported the intentional coverage gap accurately. Final checks:
28 Node unit suites, 33 Python checks, TypeScript compilation, and actual bundled
QEMU cancellation passed. Three unrelated release-pack/source checks were excluded.

**2026-11-14 hardware recovery:** PP hardware launches now use `pp-hardware`
with the official MPLAB backend in a supervised, private VS Code helper.
The main window owns the shared DAP session and manual controls. Process
identities survive helper death so cleanup also catches orphaned backends;
reconnect awaits verified release, and failed cleanup quarantines the probe.
Backend crash, helper-host crash, rapid reconnect and ordinary manual launch
passed on the dedicated AVR64EA48 Nano. The 21 Node unit suites and two recovery
runner tests pass. See `vscode/src/hardware.ts`, `vscode/hardware-worker/`,
`vscode/test/hardware-host-unit.js` and `scripts/run_hardware_recovery_test.py`.
This is a local development change; no extension release was published.

**2026-11-14 firmware workflow:** `workspace_firmware_plan` and
`workspace_firmware_verify` use a reusable `.pp/firmware-test.json` recipe.
They track build process exit, preserve/recreate the ELF for incremental builds,
flash a hashed snapshot, capture physical UART before resume, inspect requested
debug expressions and verify probe cleanup. Reports and ELF snapshots live in
`.pp/runs/`. The Nano averaging fixture reproduced 952 instead of 3000, passed
all four cases after a uint32_t accumulator fix, and passed a repeat without
reconfiguration. Strict ordinary real-model chat acceptance passed in one user
request, 12 tool calls and zero failed calls. See the recipe and runner usage in
`vscode/README.md`; `--suite firmware` runs deterministic physical acceptance and
`--suite firmware-chat` runs the ordinary live chat case. Only the dedicated
Windows Nano/probe has been physically tested for this workflow.

**2026-11-14 automatic setup:** `workspace_firmware_discover`,
`workspace_firmware_setup_preview` and `workspace_firmware_setup_apply` resolve
native MPLAB metadata, exact task IDs, ELF, kit/probe/interface and USB UART.
Preview is read-only; apply is an undoable unsaved recipe edit. Expectations come
from the user or an existing specification. The native ADC application was
copied into an isolated native MPLAB/XC8 project, its retained LEFTADJ fault was
reproduced and fixed on the Nano, and the saved recipe passed a repeat. Strict
real-model setup/diagnosis/fix/verification passed in one request, 31 tool calls
and zero failed calls. The existing rotary project's PIC32CM/AVR mismatch was
also refused. Windows-native CMake was selected only in acceptance-process PATH;
global tool settings were preserved. AVR installed-header lookups now expose
compile-time mask/enum declarations with provenance, and source replacement
handles LF/CRLF consistently. Native/header discovery uses the isolated helper;
late callbacks from older worker generations cannot tear down a new session.
See `vscode/README.md`, `vscode/src/agent/firmware-setup.ts`,
`vscode/src/agent/firmware-discovery.ts`, `--suite onboarding` and
`--suite onboarding-chat` in the acceptance runner.

**2026-10-13:** set up on the personal PC and finished QEMU part B. The twin now runs `hello.elf`
to `PP:EXIT 0` with an empty model backlog. See "Part B result" below.

**2026-10-13, later:** second target, the **PIC32CM MC00 Curiosity Pro** (EV15N46A,
PIC32CM1216MC00048, machine `pic32cm-mc00-cpro`). Its `hello.elf` reaches `PP:EXIT 0` with an
empty backlog. See "Second target: PIC32CM MC00" below.

**2026-10-14:** first non-Arm board, the **AVR64EA48 Curiosity Nano** (EV66E56A, machine
`avr64ea48-cnano`, `qemu-system-avr` built in `pp-qemu/build-avr`), on a Curiosity Nano Base for
Click boards with the 8x8 G Click. `firmware/avr-hello` prints byte for byte what the kit prints
(`golden/avr64ea48-b1/`); the MPLAB simulator differs only in SIGROW and REVID. See "AVR64EA48
Curiosity Nano" below and the playbook section "8-bit AVR and other non-Arm families".

Work started on a locked-down corporate Windows workstation and moves to a personal PC because
background work there kept raising admin prompts. The prompts were most likely Windows Firewall
dialogs: some agent scratch scripts started QEMU with `-s`, which listens on all interfaces. The
committed tools use `-gdb tcp:127.0.0.1:<port>`; keep it that way.

**2026-11-04:** packs work end to end. The engine reads everything through `tools/store.py`, an
overlay of the checkout and the installed packs; `pp packs` installs, removes and bundles them;
the page offers what is not installed and the extension fetches gdb and MCP when needed. The VSIX
is 30.2 MiB (0.6.3: 66.5) with both QEMUs and the four silicon-checked boards aboard; everything
else is packs. Nothing is published, so a release needs the packs in
`build/packs/` uploaded to the `packs` tag first (`docs/design/packs.md`). Without them a user gets
the bundled boards and no offers, and no debugger or assistant.

**2026-11-04:** kits are data. The 56 kits that were rows of pp-qemu's tables are `"kit"` blocks
in their `board.json` and run on three generic machines (`tools/pp/kits.py`,
`docs/design/packs.md` section 6), so a kit on a chip the engine has needs no new engine.

## Where everything stands

| piece | status | details |
|---|---|---|
| Research (10 cited notes) | done | `docs/research/` |
| Walkthrough | draft; the fact-check was interrupted by a usage limit and has not run | `docs/walkthrough.md`, `docs/handoff/workflows/walkthrough-factcheck.js` |
| v0 build contract | done | `docs/design/v0-vertical-slice.md` (§2 paths refer to the original workstation) |
| Generator + 15 overlays | done: 82 tests pass, 34 generated headers compile | `docs/handoff/agent-reports/generator.md` |
| Firmware `hello` | done: warning-free, 11/11 static checks, reaches `PP:EXIT 0` on a Unicorn mock; not yet run on the twin or on silicon | `docs/handoff/agent-reports/firmware.md`, `firmware/hello/mock/run_mock.py` |
| Tools (`pp` runner, MCP server) | done: the full Python suite (241 tests) passes with nothing skipped, including the PIC32CM end-to-end tests; the MCP server works with `mcp` 1.x and 2.x | `docs/handoff/agent-reports/tools.md` |
| Silicon harness | done: 72 tests pass; no board was connected, so nothing has touched hardware | `docs/handoff/agent-reports/silicon-harness.md`, `docs/silicon-harness.md` |
| QEMU part A | done: `pic32cm-jh01-cpro` boots `hello.elf` through the full Harmony clock bring-up and reaches the first UART poll with the CPU at 48 MHz; 12/12 board qtests; microbit, stm32l4x5, device-introspect, qom-test and test-hmp all still pass | `docs/handoff/agent-reports/qemu-core-a.md`, patch 0004 |
| QEMU part B (SERCOM, PORT, LED0/SW0, end to end) | done: acceptance in spec §6.6 met; see "Part B result" | `docs/handoff/agent-progress/qemu-core-b.md`, patch 0005 |
| Second target: PIC32CM MC00 Curiosity Pro | done: generic SoC, MC00 device and board, hello, qtests | "Second target: PIC32CM MC00" below, patch 0007 |
| First 8-bit target: AVR64EA48 Curiosity Nano | done: AVRxt CPU, generic AVR8X SoC, board, Nano Base Click slots, 8x8 G Click, web view; checked on silicon and in MPLAB SIM | "AVR64EA48 Curiosity Nano" below, patches 0021-0025 |
| Click batch 1 | done on the twin (no physical Click checked): Buzz (tone in the browser), OLED C (SSD1351, live picture; `pp_panel` for future display controllers), Thumbstick (MCP3204, drag the stick), Accel (ADXL345, tilt), RTC 6 (MCP79411, time and alarms), 8x8 R/Y/B, Button R/Y; AVR8X TWI host so I2C Clicks work on the Nano Base; demos and web tests on the MC00 | `playbooks/click-boards.md`, `tools/pp_web/README.md`, patches 0026-0031 |

## Setting up the new machine

`SETUP.md` at the top of the repository is the current, step-by-step setup (with a check per
step). The notes below are the history behind it.

Notes from the 2026-10-13 setup on Windows 11 (personal PC):
- MSYS2 came from `winget install MSYS2.MSYS2`. Running `pacman -Syu` the first time updates the core
  and exits the shell, so run it twice. Also install `mingw-w64-ucrt-x86_64-meson`,
  `-pkgconf` and `-gdb-multiarch`.
- The repo can live in a path with spaces (the firmware Makefile now quotes the pack paths), but the
  QEMU fork cannot, and a user directory with a space rules out `../pp-qemu`. Build it with
  `qemu/setup.sh /c/pp/pp-qemu`, then set `PP_QEMU=C:/pp/pp-qemu/build/qemu-system-arm.exe`,
  `PP_QEMU_SRC=C:/pp/pp-qemu` and `PP_MSYS2_BIN=C:/msys64/ucrt64/bin`.
- `bash -lc` from a non-MSYS2 shell does not see `USERPROFILE`, so the firmware Makefile falls back
  to `$HOME`. Pass `PACKS="C:/Users/<you>/.mchp_packs"` to make.
- `generator/out/` is gitignored, so `test_checked_in_outputs_are_current` fails on a fresh clone
  until the generator is run once (the command is in the assertion message).

1. Clone this repo to a path **without spaces** (e.g. `~/src/peripheral-pretender`); the QEMU fork
   goes next to it and QEMU's configure rejects spaces.
2. Install the build dependencies listed in `qemu/README.md` for your OS, then
   `python -m pip install --user -r requirements.txt`.
3. `python scripts/fetch_packs.py`: downloads the PIC32CM-JH DFP 1.3.221, PIC32CM-MC DFP 1.4.67,
   AVR-Ex DFP 2.8.189 and CMSIS 6.1.0 into
   `~/.mchp_packs` (verified byte-identical to the MPLAB-installed copies).
4. `qemu/setup.sh`: clones QEMU v11.1.2 to `../pp-qemu`, applies `qemu/patches/`, builds.
   It ends by printing the `pic32cm-jh01-cpro` machine line.
5. `make -C firmware/hello` and `make -C firmware/hello BOARD=pic32cm_mc00_cpro`, then optionally
   `make check` with the same `BOARD`.
6. `python -m pytest tests harness/tests`. The generator tests also need gcc and the pp-qemu
   source; set `PP_QEMU_SRC` if pp-qemu is not at `../pp-qemu`.
7. `python -m tools.pp run firmware/hello/build/pic32cm_jh01_cpro/hello.elf`: prints the transcript and exits 0.

Environment variables: `PP_PACKS` (pack root), `PP_QEMU` (QEMU binary for tools/harness),
`PP_QEMU_SRC` (pp-qemu source root for generator tests), `PP_GCC`, `PP_ARM_GCC`, and on Windows
`PP_MSYS2_BIN` (QEMU's DLL directory).

## Part B result (2026-10-13)

- SoC: `{ "PORT", TYPE_MCHP_PORT }` and `{ "SERCOM", TYPE_MCHP_SERCOM }` in `pic32cm_jh_models[]`;
  `PIC32CM_JH_SOC` selects `MCHP_PORT`/`MCHP_SERCOM`, the board selects `LED`.
- Board: LED0 is a QEMU LED (active low, yellow) on `port-out[69]` (PC05); machine property
  `sw0-pressed` drives `port-in[51]` (PB19) to 0, or releases it (-1). It can be set at run time
  with `qom-set /machine sw0-pressed true`.
- Trace events `mchp_sercom_tx`, `mchp_sercom_tx_blocked`, `mchp_sercom_rx`, `mchp_port_out`,
  `mchp_port_in`. `-trace led_set_intensity` shows the three LED0 blinks of `hello.elf`.
- Qtests: `pic32cm-jh-sercom-test` (6 cases: reset values, TX to a socket, W1C leaves DRE/RXC alone,
  INTENSET/INTENCLR alias with NVIC line 13, RX to RXC to IRQ, debug read does not pop RX, RX disable
  flushes, STATUS W1C, enable protection, SWRST) and `pic32cm-jh-port-test` (7 cases: reset values,
  SET/CLR/TGL, PINCFG/PMUX bytes and WRCONFIG, IOBUS alias, IN with pulls and external drivers, SW0,
  gpio-out levels). Both pass, as do `pic32cm-jh-test` 12/12, microbit 6/6, stm32l4x5
  exti/syscfg/rcc/gpio/usart 9/10/5/14/7, device-introspect 6/6, qom-test 79/79, test-hmp 79/79.
- Debug reads in tests: HMP `xp` reads with unspecified memory attributes, so it is not a
  debugger access and **does** pop SERCOM DATA. HMP `x` and the gdbstub use debug attributes.
- `tools/pp_mcp`: `mcp` 2.x renamed FastMCP to MCPServer and hides the message of any exception
  but `ToolError`. The server imports either, and maps runner errors to `ToolError`.

## Second target: PIC32CM MC00 (2026-10-13)

Board facts (primary sources, collected in this session): kit EV15N46A, user guide DS70005440A;
data sheet DS60001638E; errata DS80000905G; Harmony `csp_apps_pic32cm_mc00`, configuration
`pic32cm_mc00_curiosity_pro`. EDBG VCOM on SERCOM0 (PA06 TX PAD2, PA07 RX PAD3, function D, IRQ9);
LED0 PA24 and SW0 PA25, both active low, no external pull-up on SW0; 12 MHz MEMS oscillator on XIN
and 32.768 kHz on XIN32 (external clocks, XTALEN = 0); EXT1/EXT2 USART on SERCOM3 (PA22/PA23).
DSU.DID 0x11070006 (A1) / 0x11070106 (A2). VDD defaults to 3.3 V.

What changed to support a second device:
- **Generator:** several `--atdf` in one run. Per-IP constant headers are merged over all devices
  (wider registers and fields win; fields at different positions and clashing value names are
  dropped; different offsets are errors). Register tables are per device in
  `include/hw/mchp/gen/<device>/`. New `hw/arm/<device>_device.h` with the `MchpDeviceInfo`
  descriptor. Overlays gained `optional: true` (register absent on some devices) and
  `optional_fields`; five overlays list the MC00's IP versions (register-identical).
- **Profiles** (`profiles/<device>.yaml`): device-specific reset overrides (DSU.DID, NVMCTRL.PARAM,
  PAC.STATUSC on the JH01; SUPC.VREG and MCLK.AHBMASK on the MC00, where the ATDF disagrees with the
  data sheet), silicon revisions and the NVM rows image. The JH01 values moved out of the overlays
  and `nvmrows.py`; its generated tables are unchanged.
- **QEMU:** `pic32cm-soc` (abstract) with one subtype per device; each device's generated tables
  are compiled in their own file (`hw/arm/<device>.c`), because the JH01 and MC00 have different
  RTC IPs with the same constant names. `mchp-port` and `mchp-gclk` take their group/channel
  counts from the device table. New board `pic32cm-mc00-cpro` and qtest `pic32cm-mc00-test`.
- **Firmware:** `firmware/hello` builds per board (`make BOARD=...`, output `build/<board>/`);
  `boards/<board>/board.c` replays that board's Harmony sequence.
- **Tests:** generator tests check outputs for both devices; the e2e test runs hello on both
  boards. Regression qtests (qom-test, test-hmp: 80 machines) pass.

Silicon check (2026-10-13, EV15N46A on the desk, pyOCD attach mode, reads only, core never
halted): DSU.DID 0x11070006 (**rev A1**), CPUID 0x410CC601, user row 0xB15088FF / 0xFFFFF8BB and
NVMCTRL.PARAM 0x04030800 all **confirmed**. OTP1, OTP5 (calibration, CAL48M 0x210320, matching
what the running firmware had loaded) and TEMP_LOG were read and are now the profile's defaults.
Serial number of this part: F79A74AF 51524B59 39202020 FF190418 (pass it as the SoC's
`serial-number` to make the twin's transcript match the board's byte for byte).

**First silicon differential (2026-10-13, owner granted full control of this board):**
- **Golden reset dump**: reset-and-halt, all 811 register elements read and compared with the twin
  paused at reset. 73 differences before, 19 after the fixes in patch 0008; the rest are capture
  artifacts (warm-reset RCAUSE, power-on-only XOSC32K, pad levels, DBGPRES, DCC/DCFG, MTB trace
  state) or open (SUPC undocumented bits 3/5). The TCC per-instance counter width (TCC0/1 24
  bits, TCC2 16 bits) is fixed in patch 0012.
- **hello.elf on silicon** (`harness.hw_run --target pic32cm1216mc00048`): `PP:EXIT 0`, and the
  VCOM transcript is **byte-identical** to the twin's (rev A1, this part's serial number).
- Both are kept in `golden/pic32cm1216mc00048-a1/` and checked by `tests/golden/` with QEMU only.
- The factory demo is gone from the board; `hello.elf` is on it now.

**Tier 1 peripherals (2026-10-13), each checked against this board:** EIC (patch 0009), TC
(0010), RTC (0011) and EVSYS (0013, with event outputs/inputs in EIC, TC, RTC and PORT). Each has
a qtest and a `firmware/hello` test app whose silicon transcript is in `golden/` and must match
the twin byte for byte (`tests/golden/`). Behaviour the data sheet leaves open was settled with
probe apps (`tcprobe`, `evprobe`) and is written up in each model's header comment. EVSYS
differences left open on purpose: FALLING_EDGE with pulse generators loses some events on
silicon (the twin delivers all), CHBUSY after PORT OUT actions is not repeatable, and CHSTATUS
and the INTFLAG-to-NVIC path lag a few clock cycles on silicon (the twin is instant).

Open MC00 items:
- The twin defaults to rev A2; this board is A1 (`-global pic32cm1216mc00048-soc.silicon-rev=A1`).
- `tools.pp` still defaults to `pic32cm-jh01-cpro`; MC00 runs need `--machine pic32cm-mc00-cpro`.
- DS SERIES field inconsistency for DSU.DID (6 in the header and bit drawing, 7 in text, errata
  and signature); the twin uses 7.

## Endgame and the web board view

The owner's target (2026-10-14) is a web page, later also a VS Code extension, showing the
real board in 3D. Users plug in Mikroe Click boards and run their own (or AI-written) firmware
on the twin, live. See `docs/design/endgame.md` for the layers and roadmap. First slice done:
`tools/pp_web`. It shows the EV15N46A rendered from Microchip's Gerbers, with LED0 following
PA24, clickable SW0/RESET, the VCOM console and ELF upload (`py -m tools.pp_web --elf ...`).
PWM brightness is done too (patch 0016): peripheral outputs drive pads through the pin mux,
PORT accounts the duty cycle per pad, and the `breathe` demo dims LED0 with TCC1. Next in that
roadmap: SERCOM SPI/I2C, done too (patch 0017: host modes, checked on silicon against the
EDBG data gateway at 0x28 and an SPI pad loopback). The first Click board is in too (patch
0018): a Thermo 8 Click (MCP9808) on EXT1/EXT2 via `-M pic32cm-mc00-cpro,ext1=thermo8`, with a
Click picker and a live temperature slider on the page and the `thermo` demo. It is modelled
from the data sheet only; no physical Click has been checked.

**2026-10-14: the PIC32CM JH01 Curiosity Pro in the web view** (`--board ev81x90a`), rendered
from the R4 Gerbers; LED0 (PC05) and SW0 (PB19) work (`tests/web`). Microchip's 38
`csp_apps_pic32cm_jh00_jh01` examples for this kit build with XC32 v4.45 (they ask for v4.60,
PIC32CM-JH_DFP 1.5.236 and CMSIS 5.9.0, fetched into `~/.mchp_packs`). On the twin, port, EIC,
EVSYS, SysTick, TC timer, clock, DIVAS, USART echo, PM/EIC wake-up and RSTC external reset
behave as the code says. Gaps they show on the JH01: RTC (`rtc_03608`, no overlay; the MC00's
RTC is `rtc_u2250`), DMAC, DSU CRC32, MCRAMC/SMBIST, FREQM,
ADC, AC, DAC, CCL, CAN, TC capture, TCC dead time, SERCOM I2C client and LIN. Not checked on
silicon (no board on the desk).

## Next steps, in order

1. ~~Independent review~~ **done 2026-10-13** (three lenses). Fixed: clock state lost on
   migration, SERCOM loadvm, unbounded unimplemented-write logging, WDT CONFIG/EWCTRL protection,
   ICSR.RETTOBASE on ARMv6-M (patch 0006); runner: `invalid_mem` faults in the backlog, lockup
   status, timeout reports PC/IPSR, non-ELF rejection, `-D`/`-M` in `--extra-args`, MCP
   `machine_options`/`trace`/`input_after` and bounded `uart`, harness PP_QEMU and compare fixes.
   Open items are listed under "Known issues".
2. **Fact-check the walkthrough** with `docs/handoff/workflows/walkthrough-factcheck.js` (five claim
   clusters, primary sources only), and correct it before sharing.
3. **First silicon session** (needs the owner's go-ahead at each step; follow the checklist in
   `docs/silicon-harness.md`):
   - Connect the Curiosity Pro.
   - Read DSU.DID and CPUID with pyOCD in attach mode, which is read-only.
   - Decide on the first programming. It erases BOOTPROT and the factory bootloader.
   - Dump golden reset values, run `hello.elf` on both targets, and diff.
4. ~~Tier 1 models (EIC, TC, RTC, EVSYS)~~ **done 2026-10-13**, checked on silicon.
   ~~`cortex-m0plus` CPU type~~ **done 2026-10-13** (patch 0014): 8-region ARMv6-M MPU and
   unprivileged mode, checked on silicon with the `mpu` app (MPU_TYPE 0x800; no TEX field;
   RBAR.ADDR [31:8]). Also fixes a QEMU PMSAv7 bug where a disabled subregion cached a whole
   TLB page.
5. **TCC** done 2026-10-13 (patch 0015), checked on silicon with the `tcc` app (byte-identical)
   after four `tccprobe` rounds. Datasheet sections came from Microchip's MCP server
   (`claude mcp add --transport http microchip https://api.microchip.com/mcp/resources`,
   tool `search_microchip_product_documents`). Silicon facts the data sheet does not give: a
   buffer write keeps SYNCBUSY set until it is copied (so a SYNCBUSY wait lasts to the end of
   the period, forever with LUPD); STOP clears COUNT; COUNTEV/INC stop the clock from moving
   the counter; the CNT rules per CNTSEL. Open: DSCRITICAL waveform, faults, dead time,
   pattern generation, dithering, capture, pins. Next candidates: ADC, then DMAC.

## Known issues

Open findings from the 2026-10-13 review (datasheet items are from the shared SAM C21/JH IP and
still need checking against DS60001632H):
- SERCOM RX never overflows: the chardev holds input back (TCP backpressure), so STATUS.BUFOVF,
  INTFLAG.ERROR and lost bytes before RXEN never happen. Firmware RX error paths cannot be tested.
  Plan: an opt-in `rx-overrun` mode paced by the baud rate (2-deep FIFO + shift register).
- SERCOM TX is instant unless `pace-tx=on`: TXC is already set when a DATA write returns.
- SERCOM DRE is gated on CTRLB.TXEN; RXS is set once per chardev batch; DATA reads 0 when empty.
- GCLK PCHCTRL.WRTLOCK does not also lock the generator the channel uses.
- Oscillators with ONDEMAND=1 report ready without a clock request, so firmware that would hang on
  silicon boots on the twin.
- `--icount` is deterministic only for output-only runs: UART input arrives in host time.
- MPU_TYPE reads 0 on QEMU's `cortex-m0`, because QEMU only creates MPU regions for Armv7 cores.
  Firmware that enables the MPU (Zephyr with `CONFIG_ARM_MPU`) fails until a `cortex-m0plus` type exists.
- The generated calibration row (`0xFFFFFF00_1103F924`) differs from the firmware README's example
  (`0x0000010011040249`). The README marks that line as variable; align both once silicon is dumped.
- DSU CRC32 is not modeled (STATUSA.DONE never sets), so Harmony's `DSU_CRCCalculate` would hang.
- Windows only: `qom-test` and `test-hmp` need `QTEST_QEMU_ARGS="-L <pp-qemu>/pc-bios"`, because the
  bundle symlinks are skipped.
- The generator report lists 15 heuristic warnings: WSYNC registers with no SYNCBUSY mapping.
- Scripts under `docs/handoff/scripts/` are the agents' scratch tools and still contain the original
  Windows paths; adapt them before use.

## Reusing the agent workflows (Claude Code)

`docs/handoff/workflows/pp-v0-build.js` is the build workflow that produced this state. The paths at
its top (`ROOT`, `QEMU`, `SCRATCH`) refer to the original workstation and must be updated. To finish
part B, reuse its `COREB` prompt and pass in the reports from `docs/handoff/agent-reports/`.


## AVR64EA48 Curiosity Nano (2026-10-14)

- **QEMU:** `target/avr` gains an `avrxt` CPU (patch 0021); `hw/avr/avr8x_soc.c` builds the SoC
  from the generated `hw/avr/avr64ea48_device.h` like `pic32cm-soc` does (0023). Modelled: PORT/
  VPORT, USART, SPI host, TCB periodic interrupt, CLKCTRL, CPUINT, NVMCTRL FLMAP, SIGROW/SYSCFG/
  USERROW/FUSE/LOCK, TWI (host mode, patch 0029); everything else is a logging regblock (TCA, ADC, RTC, EVSYS, ...).
  Machine options `mb1=`..`mb3=` plug Clicks into the Nano Base's mikroBUS sockets; the Click
  catalog is now shared (`hw/misc/mikrobus.c`).
- **Build:** `qemu/setup.sh` builds `build/` (Arm), `build-avr/` (AVR) and `build-pic18/`
  (PIC18). Tools find the AVR binary from the ELF: `$PP_QEMU_AVR`, else `build-avr/` beside
  `$PP_QEMU`, else `../pp-qemu/build-avr`; the PIC18 one likewise (`$PP_QEMU_PIC18`,
  `build-pic18/`).
- **Firmware:** `make -C firmware/avr-hello` (MPLAB XC8 v2.50 avr-gcc; `PACKS=` for the fetched DFP):
  `hello` (golden), `blinky` (web demo, TCB0 interrupt), `matrix` (8x8 G Click on mikroBUS 1).
- **Silicon:** `py -m harness.nano_run <hex> --allow-program` programs by drag and drop onto the kit's
  CURIOSITY drive and captures the VCOM; it refuses images with fuses or lock bits.
- **Simulator:** `py -m harness.mdb_sim <elf> --device AVR64EA48 --txdata 0x0822` recovers the MPLAB
  simulator's USART output (its UART I/O is silent for AVR8X).
- **Results:** hello: twin = silicon = golden; simulator: SIGROW reads 0 (W0035 unimplemented memory),
  REVID 0. matrix: twin = silicon VCOM. Microchip's examples: `acceptance/avr64ea48_curiosity_nano.yaml`
  (3 pass, 5 gaps: TCA, ADC, RTC, NVMCTRL commands; 1 does not link with XC8 v2.50).
- **Open:** TCA, ADC, RTC, EVSYS, NVM writes, CCP enforcement,
  NMI/compact vector table, cycle timing (busy-wait delays under `-icount shift=auto` run fast);
  SIGROW serial number and TEMPSENSE from silicon into `profiles/avr64ea48.yaml` `data_rows`;
  the 8x8 G Click's physical LED order (the schematic's is used).

## Parts bench with a DC solver (2026-10-15)

The web page has a bench below the board: resistors, LEDs, RGB LED, diode, button, switch,
potentiometer, DC motor, N-MOSFET, servo and voltmeter, wired to the board's pads and rails
(`tools/pp_web/bench.py`, `static/bench.js`; usage in `tools/pp_web/README.md`). Parts sit on
the board picture and jumper wires plug into the holes of its headers (`board.json`
`pin_headers`: MC00 Arduino/EXT/power headers from the user guide's tables, PyKit J9 from the
schematic; positions measured on the board art). Dropped on a header, a part plugs in: its legs
go into the nearest holes as bent leads (R turns it); `APP=shield` is the MC00 demo for it. Every frame
it is solved as a DC circuit from the twin's pads (drive, PWM duty, pulls), and the results go
back in: input pads read their net's level through the PORT's new `pX-bench` layer (patch
0036, both PORT models), and ADC pads read their net's voltage through `ain`. Checked on the
PyKit (stock CircuitPython reads a bench button and pot; the firmware lights a bench LED) and
the MC00 (`blinky` speeds up from a bench button on SW0's pad; a bench LED on LED0's pad blinks
with it, `tests/web/test_bench.py`).

- **Open:** analog (ngspice: RC, inductive kick, motor inertia); an ADC model for the PIC32CM
  U2247 and the AVR ADC so pots work there too; a logic analyzer view; servo period from the
  timer instead of an assumed 50 Hz; `pin_headers` for the JH01 and the AVR64EA48 Nano (and its
Nano Base).

## PIC32CM ADC (2026-10-15)

The JH01 and MC00 twins have an ADC (U2247, patch 0038, overlay `overlays/adc_u2247.yaml`): the
same `ain` interface as the SAM D5x ADC, so a pot on the web bench reaches the firmware
(`tests/web/test_bench.py`: a pot plugged into the MC00's J803 A0 hole reads 2475 mV then 330 mV).
`make BOARD=pic32cm_mc00_cpro APP=adc` checks the internal inputs and then reports A0; it passes
on the twin and on MC00 silicon (patch 0039, `golden/pic32cm1216mc00048-a1/adc-silicon.txt`).
Silicon settled: INTREF = SUPC VREF (1.024 V), converts only with VREF.VREFOE (else it stalls),
INTVCC0 = VDDANA/1.6 (the data sheet's table says 1/1.48: wrong), REFCTRL ignores writes while
enabled. The desk MC00's VCC_SEL jumper is at 5 V (the twin runs at 3.3 V). On the MC00, pyOCD's
flash algorithm faulted (IPSR=3) that day; MPLAB IPE programs it (`ipecmd -P32CM1216MC00048
-TS<serial> -F<hex> -M -OL`), then `hw_run --programmer none --allow-reset --target
pic32cm1216mc00048 --pack <MC DFP .pack>` captures. **Open:** the AVR64EA48 ADC, the MC00
SDADC and DAC: **done** below; `hw_run`'s IPE path still assumes the JH01 part and `-TP` (fix it to take
the part and `-TS<serial>`).

**DAC (2026-10-15):** the JH01/MC00 DAC (U2214, patch 0040) drives VOUT (PA02), which ADC0 AIN0 reads
back on silicon and on the twin; `APP=dac` passes on both (`golden/.../dac-silicon.txt`). On the web
page the MC00's J700 (DAC OUT, GND) and J701 (VREF) are header holes, and `board.json`
`"analog_out"` makes the DAC's `vout` a voltage source for the bench: a voltmeter in J700 follows
the DAC (`tests/web/test_bench.py`).

**AVR64EA48 ADC (2026-10-15):** patch 0041; `firmware/avr-hello` `APP=adc` checks the references,
modes (8-bit, left-adjust, 16-sample burst, differential) and RESRDY, and passes on the twin
(`tests/golden/test_avr64ea48_silicon.py::test_adc_checks_pass`). Bench pots reach it through
`ain` like the ARM ADCs. Checked on the Nano's silicon (patch 0042, `golden/avr64ea48-b1/
adc-silicon.txt`): all checks pass on both; silicon showed an internal reference above VDD acts as
VDD (4.096 V at 3.3 V). The kit's SIGROW TEMPSENSE0/1 are data rows in `profiles/avr64ea48.yaml`,
so the twin's temperature reading converts as the kit's. avr-gcc (XC8 4.00) drops
`(void)ADC0.RESULT;`: read into a volatile.

**MC00 SDADC (2026-10-15):** patch 0043 (U2260), built from Harmony's `sdadc_sample` and its plib
(RESULT >> 8 as int16 against VREF/32767), then silicon. Three differential pairs (`ain`: 2n is
INNn, 2n+1 is INPn; AIN1 is INP1 PB09 = A1, INN1 PB08 = A0, which the bench drives); references
INTREF (SUPC VREF), AREFB (`arefb`), DAC, INTVCC. `APP=sdadc` needs no wiring: it checks the
corrections against an uncorrected reading of the open inputs. Silicon (`golden/.../
sdadc-silicon.txt`): RESULT = (code + OFFSETCORR) * GAINCORR >> SHIFTCORR, saturated at 0x7FFFFF
(OFFSETCORR is *added*; the data sheet's formula image was unavailable), REFCTRL and CTRLB ignore
writes while enabled, the low byte of RESULT is live. Passes on both
(`tests/golden/test_mc00_silicon.py::test_analog_checks_pass`, with `adc` and `dac`). Not checked:
a known input voltage (needs a wire from 3V3 or DAC OUT to A1), the conversion time, SKPCNT.

## VS Code extension, one-click install (2026-10-15)

`vscode/` is the extension; `py scripts/build_vsix.py` builds
`vscode/peripheral-pretender-win32-x64-<version>.vsix` (25 MB). The extension is a thin TypeScript
shell around the existing engine: it starts `tools.pp_web` on a free loopback port and shows the
page in a webview panel. The webview loads the engine's `index.html` itself, with `<base href>`
at the engine and a CSP for it (`injectPage`), not an iframe: in an iframe nested in the webview
the board dropdown did not switch boards (0.1.0, the owner's first try), and native popups,
keyboard focus and drag and drop are unreliable there. `app.js` builds its websocket URL from
`document.baseURI` for this. So the bundle carries the engine, not a port of it:

- `engine/python`: the python.org embeddable Python 3.12 with aiohttp (its `._pth` adds
  `../app`);
- `engine/app`: `tools/pp`, `tools/pp_web` (without the art tools), `devices/*.json` and each
  board's demo ELF (if built);
- `engine/qemu`: both QEMUs, stripped (101 to about 25 MB for Arm), and their 7 MSYS2 DLLs. The
  engine finds them through `PP_QEMU`, `PP_QEMU_AVR` and `PP_MSYS2_BIN`, which the extension sets.

The script smoke-tests the staged engine with no MSYS2 or system Python on PATH.
`cd vscode && npm test` runs it end to end in a downloaded VS Code with a throwaway profile:
open the MC00, the page answers, a posted ELF runs on the bundled QEMU, and Stop leaves no QEMU
(the extension kills the engine's process tree; a plain kill would orphan QEMU). Run `npm test`
with `ELECTRON_RUN_AS_NODE` unset (VS Code's terminals set it). The test passes paths through
8.3 names, because test-electron breaks on the spaces in this repo's path. To poke at the
webview's DOM, `PP_CDP_PORT=9333 PP_SUITE_HOLD=<file> npm test` holds the panel open with Chrome
DevTools on that port (the page is in the `#active-frame` iframe of the `vscode-webview://`
target) until `<file>` exists.

**Debug on the twin (0.2.0).** A `twin` debug type (`vscode/src/debug.ts`): F5 (the workspace's
newest `out/`/`dist/` ELF) or a `launch.json` entry picks a board that fits the ELF's
architecture (e_machine; the board showing, else ask), posts the ELF to
`/api/firmware?debug=<port>&name=<file>` (the engine starts QEMU with
`-gdb tcp:127.0.0.1:<port> -S`, the board view running as usual) and resolves to a `cppdbg`
configuration (`ms-vscode.cpptools`, activated first: its adapter exists only once it is active)
for the bundled gdb, which sets a temporary breakpoint at `main` and continues. gdb's kill ends
QEMU, so when the session ends the extension posts the ELF again without `debug`. The bundle's
`engine/gdb` is MSYS2's gdb-multiarch 18.1 (Arm and AVR) in its own prefix, because gdb finds
its Python (`lib/python3.14`, pruned to 21 MB) and `share/gdb` relative to `bin/`; without them
it dies at start. VSIX 45 MB. `npm test` debugs blinky on the MC00 in VS Code: stop in `main`,
step a line, the firmware runs on after; it installs cpptools once into
`vscode/.vscode-test/extensions`. AVR checked by hand with the bundled gdb (stop at `main`,
source steps, locals); `firmware/avr-hello` now builds with `-g`. QEMU's AVR gdbstub warns
"Target-supplied registers are not supported" (harmless). Not yet: peripheral register views
(cppdbg has no SVD view; the DFPs carry SVDs for the Arm parts, Cortex-Debug could show them),
the PyKit's SAM E51 under the debugger (same path as the PIC32CMs, untested), a test of F5
without `launch.json`.

Board switching (0.1.2, after the owner saw the page stick on "switching board"): not
reproduced, in a browser or in a VS Code webview, but every way it could stick is closed:
QEMU's QMP `quit`, its exit and the DGI sign-off are bounded (`session.STOP_S`, 2 s for DGI); a
switch to the board already shown answers instead of staying silent; and the `--watch` scan
(1 s on this repo, every second, on the event loop) walks only real folders (no hidden ones,
no `node_modules`) in a thread, now 30 ms. Each switch logs its steps with times
(`[pp_web] board <id>: ...`). The extension's channel is a log channel, so VS Code keeps it under
`%APPDATA%/Code/logs/*/window*/exthost/cliffordswartz.peripheral-pretender/`. The server sends
`Cache-Control: no-cache` for the page and its scripts, so a browser never keeps a stale page
after an update. The page shrinks gracefully: below 760 px the board takes the width on top and
the page scrolls; above, the side panel scrolls on its own; below 520 px the title hides.

Commands: **Twin: Open Board** (pick a board), **Switch Board** (also the status-bar item;
restarts the engine on the new board), **Run on Twin** (Explorer context on `.elf`, or
drop on the page), **Stop**, **Show Engine Log**. With `peripheralPretender.watch` (default on)
the workspace's newest `out/**/*.elf` or `dist/**/*.elf` runs, and each new build follows.
Otherwise the board's default firmware runs: `pp_web` now starts the demo (or the PyKit's
CircuitPython, downloaded once into `~/.pp_cache`) when there is nothing else to run, also on
the plain web page. `peripheralPretender.engineRoot`/`.python` run a checkout instead (development).

Open: macOS/Linux VSIXes (same layout; QEMU and python-build-standalone per platform), a CI job
that builds the VSIX, a test of the webview's own DOM (the end-to-end test checks the engine;
the injected page was checked from a foreign origin with Playwright), marketplace publishing (publisher id, `repository`, licence:
the bundle includes GPL QEMU binaries, so it must point at their source).

## Six more Clicks (2026-10-16)

Patches 0044-0049, one per Click, each with a demo in `firmware/hello/tests/`, a web session
test, art and a catalog entry (VSIX 0.3.0 carries them). Research came from five parallel
agents (schematics, data sheets, MikroElektronika's drivers, DXF/STEP), their notes in the
session scratchpad only; what matters is in each model's header comment.

- **POT** (`click-pot`): the first Click on AN. Sockets gained AN (a Click's analog output in
  mV, set on the ADC channels behind the pad: MC00 EXT1 PB08 = ADC0 AIN2/ADC1 AIN4, EXT2 PA08)
  and a UART (a UART Click is a chardev the board connects before realizing the MCU, linked as
  `/machine/<socket>-click`: MC00 SERCOM3 shared by EXT1/EXT2, Nano Base sockets 1/3 USART2).
  The Nano Base's AN (PD4/PD5/PD7 = AIN4/5/7) and socket 2's UART (USART1, the VCOM's lines,
  shared through `chardev-mikrobus-share`) came with patch 0057 (user guide Figure 7-5).
- **GNSS** (`chardev-quectel-l86`): NMEA from real L86 captures, PMTK commands, paced at the
  baud rate; sliders for position, altitude, satellites (< 4: no fix).
- **Rotary G/R/B/Y** (`click-rotary`, a 74HC595 subclass): encoder quadrature on PWM and AN
  used as a digital pin (`an_pin`), the 16-LED ring as a new `bits` display. O is missing
  (its files return 403).
- **RN4871** (`chardev-rn4871`, an RNBD451 subclass; the shared model now handles
  MikroElektronika's "$", pause, "$$$" and more commands). The Click panel gained `toggles`,
  `inputs` and `monitors`: a phone that connects, sends and shows what it got.
- **EEPROM 3** (`mchp-at24cm02`): four addresses, page writes, no ACK during the write
  cycle, an address counter kept across STOP; a memory view in the panel.
- **OLED W** (`ssd1306`): MikroElektronika's set-up shows RAM lines 1-39 mirrored. **OLED B**
  (patch 0050, `ssd1306-i2c`): I2C only (v101), SA0 from D/C at each START, the SPI core on a
  private bus inside; blue through the catalog's new `props`; art drawn from its STEP (no DXF;
  silkscreen text estimated).
- **Color 2** (patch 0051, `isl29125`): G/R/B conversions on the virtual clock, thresholds
  and the conversion-done interrupt on INT; sliders for the light and a `swatch` display.
- **Weather** (patch 0052, `bme280`, I2C only): typical calibration, raw readings found by
  bisection so the sliders read back exactly; modes, oversampling, IIR filter. The ClickID
  board's address is unsure (silkscreen 0x77, schematic and driver 0x76): 0x76 modelled.
- **Fan** (patch 0053, `emc2301` plus a fan): both control modes, spin-up, stall, the
  power-up watchdog; a turning fan on the page. The RPM loop's PID is approximated, and the
  RPM formula's range factor m disagrees with Linux's emc2305 driver: we follow the data
  sheet and MikroElektronika.
- **LR 2** (patch 0054, `chardev-rn2903`): the RN2903's sys/mac/radio commands and errors,
  joins and uplinks with LoRaWAN timing, P2P with the time on air; the page is the network
  and the other radio. The version string and the two spaces after `radio_rx` are observed
  behaviour, not documented. RN2483 would be a subclass (868 MHz defaults, its ranges).
- **DC Motor** (patch 0055, `click-dcmotor`): PWM duty timed like the Buzz Click's, the
  4053/DRV8833 table, a motor with lag; a `motor` display. MikroElektronika's example uses
  only slow decay, so its motor slows as its duty rises: true on silicon too.
- **AVR Nano Base: AN and socket 2's UART** (patch 0057): every Click now plugs into the AVR
  board. Socket 2's UART is USART1, the VCOM's lines, so a UART Click there shares them with
  the console (the VCOM hears what the MCU sends the Click), as on the board. `APP=nanobase`
  (avr-hello) reads a POT on mb1 and a GNSS on mb2. **Found on the way (open):** on the AVR
  twin, busy-wait delays (`_delay_ms`) are not to scale: QEMU's icount counts instructions
  (shift=auto paces them to the host), not AVR cycles, so cycle-counted loops run fast or slow
  against the virtual clock the peripherals use. Timer-based timing (TCB, RTC) is exact. A fix
  needs cycle counts in the AVR CPU model (each instruction charging its cycles to icount).
- **Servo** (patch 0056, `click-servo`): PCA9685 plus a minimal LTC2497 in one device; a
  `servos` display. MikroElektronika's driver writes MODE1 0xF1 from awake, which would
  select the grounded EXTCLK if the chip took it: the data sheet's sequence says it does
  not, so the model guards it. Unchecked on hardware.

The renderer follows DXF arcs and turns parts (`rotate_deg`); new part kinds potentiometer,
encoder, module. `header_center_mm` places Clicks whose DXF header is off the usual origin
(OLED W, Rotary). No physical Click has checked any of these.

## EDBG data gateway (DGI) and a Data Visualizer panel (2026-10-15)

The MC00 twin's debugger has a data gateway (patch 0037): the DGI command protocol on a chardev,
I2C target 0x28, SPI target on SERCOM1 (SS PA17), GPIO0-3 with 2 MHz timestamps. The command
layer (sign on, version, interface list, configuration, status) was checked against the AVR64EA48
Nano's nEDBG with `py -m harness.dgi_probe` (read-only; it must always stop interfaces and sign
off: an nEDBG left streaming dropped off USB and needed a replug). The web page has a Data
Visualizer panel (Data Stream graph, GPIO lanes, raw bytes); `APP=dgi` is the demo;
`tests/web/test_dgi.py`.

- **Open:** GPIO and timestamp record formats, and the setup GPIO needs, from Data Visualizer's
  DGI host code (the owner is getting it from the DV team). Do not probe DGI GPIO on hardware
  meanwhile: on the nEDBG, enabling GPIO answered 0x99, a poll of the interface that was then off
  got no reply, and the debugger dropped off USB (twice; replug needed). `APP=dgigpio` is ready
  for that comparison. DGI on the
  AVR64EA48 Nano (GPIO on PB2, needs an AVR PORT watch), the JH01 and the PyKit; USART and power
  interfaces; MPLAB Data Visualizer connecting to the twin's socket (on the DV side).

## Curiosity PyKit Explorer (CircuitPython, 2026-10-14)

The first CircuitPython kit and the first Cortex-M4F: the Curiosity CircuitPython board
(EV78P89A, ATSAME51J20A) on the PyKit Ruler (EV82H04A), machine `curiosity-circuitpython`
(patches 0032-0035). Research and the kit's facts: `docs/research/pykit-explorer.md`.

- **Chip:** SAME51_DFP 3.9.267 (`scripts/fetch_packs.py`), profile `profiles/atsame51j20a.yaml`,
  new overlays for the SAM D5x clocks, NVMCTRL, QSPI, TRNG, USB, DMAC, ADC, DAC and EVSYS. The
  generator learned instances with several NVIC lines, register-less instances (PUKCC), the M4
  core defines, several RAM segments, per-device `reset_from` and per-family GCLK sources.
- **Firmware:** `make -C firmware/hello BOARD=curiosity_circuitpython` (`hello`, `blinky`; console
  on the debug UART, so the e2e test runs `-M curiosity-circuitpython,console=debug`).
- **CircuitPython:** the stock build runs unmodified. `py -m tools.pp.circuitpython fetch` caches
  Adafruit's UF2 and its ELF (`tools/pp/uf2.py`); `... run <folder with code.py>` boots it with a
  CIRCUITPY image (`tools/pp/fatfs.py`) and talks to the REPL.
- **Console design:** CircuitPython has its REPL only on USB, so the USB device model carries a
  built-in host that enumerates the device and opens the first CDC ACM port (DTR); its data is
  QEMU's serial0. Prints made before the port opens are dropped, as with a real PC.
- **File system design:** no mass-storage host. The SST26VF032B flash image (`-drive if=mtd`)
  is built and read on the host side with `tools/pp/fatfs.py`, formatted the way CircuitPython
  formats it; the web page edits `code.py` in the image and restarts the twin.
- **Web:** `py -m tools.pp_web --board pykit` (see `tools/pp_web/README.md`): live TFT, the five
  NeoPixels, a tilt stick for the IMU (and the optional BNO085), USER/RESET, the speaker in the
  browser (DAC samples paced by a TC through DMA and EVSYS, as CircuitPython's `audioio` and
  `synthio` do), the CIRCUITPY editor.
- **Kit checks** (read-only REPL, `py -m harness.cp_repl`): identity, UID, 120 MHz, USB IDs, I2C
  scan, file system geometry, board names and the RNBD451's replies match the twin; the kit's
  own robot-arm `code.py` runs on the twin. The die temperature does not (25 C default vs 36 C).
- **Open:** BLE as a "phone" panel on the page (the RNBD451 model has `central-*` properties for
  it); BME680/APDS-9999 plug-ins; SD card (`ssi-sd`); CAN; capacitive touch; the TEMP_LOG
  calibration row from silicon; USB mass storage (a drive the host OS could mount); the BNO085
  is not on the schematics (the owner is asking).

## Every peripheral, one at a time (2026-10-20)

Goal from the owner: model every peripheral that is still a generic register block, on all four
chips, checking each on the boards that are plugged in first (today the MC00 Curiosity Pro).

What is still register-only:

- **MC00:** CCL, PDEC, MTB, HMATRIXB.
- **JH01:** DMAC, the RTC (03608), CAN, CCL, PDEC, FREQM, PTC, ICM, MTB, MCRAMC, SMBIST.
- **SAM E51:** CAN, AC (U2501), CCL, PDEC, FREQM, AES, ICM, I2S, SDHC, PCC, CMCC, RAMECC, PM,
  SUPC, DSU and the trace blocks.
- **AVR64EA48:** TCA, RTC, WDT, EVSYS, PORTMUX, AC, DAC, CCL, SLPCTRL, RSTCTRL, BOD, VREF, CRCSCAN.

Research notes for the MC00 blocks, each with a register map, the behaviour, a silicon test plan
and open questions, are in `docs/research/peripherals/`. The notes record what is known about
each block. For the DMAC that includes the ATDF trigger-number trap and that U2223 can reuse the
U2503 engine's design behind a CHID-banked front end in its own file. For PDEC and CCL it includes
the need for a pad-input path, and for FREQM a second GCLK input. PAC write protection is not
modelled anywhere.

**The process** (2026-10-21): `playbooks/model-peripheral.md`, with `py -m tools.periph` doing
the mechanical steps (scaffold, probe on silicon and twin with a field diff, checked app and
golden, qtest, gate, patch export). In short: probe silicon, model to match, diff until only
part-to-part differences remain, a checked app that passes on both (its silicon transcript is
the golden, which `tests/golden` runs on the twin), a qtest, then hand-back.

**AC (U2245): done** (patch 0059), before the process existed (`acprobe`, `acprobe2`,
`APP=ac`).

The silicon answers are in section 7 of `docs/research/peripherals/ac-u2245.md`. Changes the AC
pulled in along the way:

- The DAC notifies listeners when its output changes.
- The ADC reads PORT-driven pads. The new `ain-pads` property is filled by the SoC from the
  device's signals, for any model with a `<group>-pads` property.
- The SoC has a `vddana` property, pushed to every analog model's `vdd`.
- The MC00 board takes `vcc=<mV>` (VCC_SEL). The desk board at 5 V is `vcc=4890`.
- The generator learned `extra_fields`, for bits silicon has and the ATDF lacks.

**TSENS (U2261): done** (patch 0060), the same way (`tsensprobe`, `tsensprobe2`, `APP=tsens`, qtest
`pic32cm-tsens-test`). The answers are in section 9 of `docs/research/peripherals/tsens-u2261.md`.
The twin reads 25.00 C unless `qom-set /machine/soc/tsens temperature <mC>`; the desk chip reads
about 30 C. A first reading of the probe was wrong twice (START while busy, START while disabled):
running the checked app on silicon caught it, so keep that step.

**FREQM (U2257): done** (patch 0061; the same model serves the JH01 and SAM E51). Answers in
section 8 of `docs/research/peripherals/freqm-u2257.md`. It found a twin clock-tree bug (GCLK
generators divided integer Hz; now they multiply the source's period) and a board question:
**the desk MC00's XOSC32K gives no clock**, although the user guide lists a mounted 32.768 kHz
oscillator (zero-ohm jumpers next to it), while the 12 MHz XOSC the guide calls a footprint runs.
The owner sees no jumper (they are zero-ohm resistors). The twin keeps the product's oscillator;
`-M pic32cm-mc00-cpro,xosc32k=off` (patch 0062) matches the desk board. Off, XOSC32K never reads
ready; silicon instead stalls a GCLK generator fed from it, which the twin does not.

**DMAC (U2223): done** (patch 0063; it also serves the JH01). Answers in section 8 of
`docs/research/peripherals/dmac-u2223.md`. Two lessons: memory a DMA writes must be read through
`volatile` in test firmware (the compiler hoisted a load of the write-back copy above a DMAC
register read and made a fetch look late), and a RESUME *event* only acted on silicon while the
channel had a request pending from its peripheral trigger (five cases; a hypothesis, documented).
TC and SERCOM triggers are wired; ADC, DAC, TCC, SDADC and TSENS DMA triggers are next.

**WDT (U2251): done** (patch 0064), the first block through the process. A wrong CLEAR key
resets even while the WDT is disabled; syncs take about 3 ms; the count starts one WDT clock
before the enable completes. Probes that reset the part keep state in `keep_area()` (`check.h`).
Answers in `docs/research/peripherals/wdt-u2251.md`.

**NVMCTRL (03929): done** (patch 0065; also the JH01). Flash and data flash programming, with the
arrays as ROM devices and `hw/core/loader.c` writing images into them once. Silicon differs from
the data sheet: ADDR is array-relative and 16 bits, 16-bit page buffer writes work, 8-bit writes
fault but still load. A sticky NVMCTRL error once broke programming the board; `hw_run` now resets
and halts first. Answers in `docs/research/peripherals/nvmctrl-03929.md`. VS Code extension 0.4.4
carries both.

**TC and TCC on pins** (patches 0066, 0067): the TC's waveform outputs and capture (`tcio`), and
the TCC's waveform extension (output matrix, dead time, swap, pattern, inversion), DSCRITICAL,
RAMP2/2A/2C, dithering, per-instance units and the outputs after STOP (`tccwave`), all checked on
the desk board without wiring: `firmware/hello/src/scope.h` records pin edges through PORT.IN.
Undriven pins keep their charge, so "kept" and "released" outputs look alike until a probe drives
a known state; STOP releases the outputs unless DRVCTRL.NREx is set. A dithering qtest found that
the TC and TCC lost a tick every few hundred events (the timer's +1 ns went into the base time);
both now keep exact tick instants. Notes: `tc-u2249.md`, `tcc-u2213.md`.

**TCC faults** (patch 0068): recoverable faults A/B (filter, blanking, qualification, keep,
restart, hardware and software halt, capture) and non-recoverable faults, from `tccprobe8`/`9`
and checked by `tccfault`. The stimulus is an EIC pin's pull resistor through an asynchronous
EVSYS channel, recorded with the outputs (`scope_record_stim`). Silicon: a fault needs
EVCTRL.MCEIx, STATUS shows faults several cycles late, BLANK = START skips the first cycle.

**TCC capture and circular buffers** (patch 0069): event capture through the CCx/CCBUFx FIFO with
ERR, PPW/PWP, the dual-slope MSB, circular PER/CC buffers, from `tccprobe10`..`12`, checked by
`tcccapt`. Buffers written before the enable now wait for the first update (the model used to
copy them at the enable). That completes step 2 (TC/TCC on pins and the motor-control features).

**ADC timing, sequences, events, DMA and the client ADC** (patch 0070): conversions now take
silicon's time (N x (sampling + bits) + 1 CLK_ADC plus a start, none within 10 us of the enable),
with free running, sequences and SEQSTATUS, the START/SYNC events, RESRDY/WINMON event outputs,
the RESRDY DMA trigger (36, as the ATDF says; dmac.h's 0x2A is wrong) and ADC1 as ADC0's client,
from `adcprobe`..`adcprobe5`, checked by `adcseq`. Note `adc-u2247.md`.

**DMA triggers** (patch 0071): TCC OVF and MCx (compare match or capture), SDADC and TSENS
RESRDY, from `dmaprobe`, checked by `dmatrig` and the DMAC qtest. A level request already set when
a channel is enabled now moves at once, as on silicon. Peripherals that set a level trigger call
`mchp_dmac_kick_machine()`. Note `dmac-u2223.md` section 8.

**DAC data buffer** (patch 0072): DATABUF moved by the START event, EMPTY (set at every enable)
and UNDERRUN, SYNCBUSY.DATA/DATABUF held until a START (writes meanwhile dropped), the EMPTY event
and DMA trigger (the last DMA trigger: all are wired now), dithering's 16-START rhythm, from
`dacprobe`..`dacprobe3`, checked by `dacbuf`. Note `dac-u2214.md`, playbook `peripherals/dac.md`.

**Sleep and standby** (patch 0073): WFI with PM.SLEEPCFG = STANDBY stops every GCLK channel that
no enabled RUNSTDBY peripheral asks for and the CPU clock (SysTick), as `sleepprobe` and
`sleepprobe2` showed on silicon (a channel is gated, not a peripheral; sources and generators run
on demand); a TC/TCC resumes where it stopped; only what still runs wakes the core. Checked by
`sleep` and qtest `pic32cm-pm-test`. A pp-qemu hook in target/arm (`ARMCPU.sleep_hook`) tells the
SoC about WFI. Note `pm-u2240.md`, playbook `peripherals/pm.md`.

**Pad input path and CCL** (patch 0074): PORT "func-in" gives any model a pad's level while
the pin is muxed to its function (`pic32cm_connect_pad_inputs()`, inputs named
"pad-<group>-in"); the CCL model (four LUTs, two sequencers, filters, edge detectors, events, the
TC/TCC/AC taps) follows `cclprobe` and `cclprobe2` on silicon, checked by `ccl` and qtest
`pic32cm-ccl-test`. Silicon's LUTCTRL protection is stricter than the data sheet says. Note
`ccl-u2225.md` sections 8-9, playbook `peripherals/ccl.md`.

**PDEC** (patch 0075): QDEC X4 and X2 with silicon's direction, VLC and QERR rules, the
angular/revolution counters, MC0/MC1 on a count arriving at CCx, the commands, COUNTER mode, HALL
codes and the CC buffer, from `pdecprobe` and `pdecprobe2`, checked by `pdec` and qtest
`pic32cm-pdec-test`. The index (and X4S) behaved unlike the data sheet and is not modelled yet.
Note `pdec-u2263.md` sections 8-9, playbook `peripherals/pdec.md`.

Next on the MC00, in order (the owner's list of 2026-10-21):

1. The long tail: MTB, PAC protection, DSU CRC32, SERCOM client modes, clock failure detection,
   BOD, RTC tamper, PORT sampling, MCLK gating.

The JH01, SAM E51 and AVR blocks wait for their boards to be plugged in, so they can be checked
the same way.

## Analog co-simulation with ngspice (2026-10-21)

Circuits on the board now run in ngspice in lockstep with the twin's virtual time
(`docs/design/analog.md`, phases 1 and 2).

- **pp-qemu** (patch 0076):
  - the PORT reports every pad's electrical state through `mchp_port_observe()`: driven h/l,
    pulled u/d, floating;
  - a `pp-cosim` device (machine property `cosim=<chardev>` on the MC00 and the JH01) speaks a
    length-prefixed request/reply protocol over a socket;
  - the U2247 ADC asks it for the voltage at the end of its sampling phase.
- **Analog host** (`tools/pp_analog`): ngspice's shared library through ctypes, holding the
  transient at the twin's frontier from its sync callback; pads are Norton sources. Run with
  `py -m tools.pp run ... --circuit board.cir`, which defaults to `-icount 5` (lockstep needs
  instruction-counted time).
- **Check:** `firmware/hello` `APP=rcstep` with `circuits/rcstep.cir` (10 kΩ, 1 µF on EXT1
  pins 4-3-2). The twin's 80 samples match the analytic RC within 2 mV
  (`tests/e2e/test_analog_twin.py`), and the host alone within 50 µV
  (`tests/test_pp_analog.py`).
- **Engine:** the bench gained a capacitor and an inductor. A bench with either runs in ngspice
  with no setup: the twin restarts with the circuit, knobs and buttons reach it live, and the bar
  shows "ngspice · lockstep" (`tests/web/test_bench.py`).
- **Lessons:**
  - ngspice's 1 ms steps leave about 0.6 mV of error on a 10 ms RC; the default `tmax` is
    100 µs;
  - an edge that arrives after ngspice chose its step must shorten that step, not only set a
    breakpoint;
  - `set no_mem_check`, since `.save none` keeps one point;
  - an M0+ software division between a timestamp and an ADC start skews it by microseconds.
- **Open:**
  - the silicon check needs the RC wired on the MC00;
  - the PWM-into-RC demo;
  - ngspice in the VSIX (licence: the MSYS2 build links GPL FFTW);
  - AC/SDADC/DAC/AVR hooks, the scope and logic-analyzer view (phase 3), and part models
    (phase 4).

## The workspace: palette, several boards, wired Clicks (2026-10-22)

The board view became a workspace (`docs/design/workspace.md`).

- **Start-up.** Showing the Twin view in VS Code opens the bench as it was left. The engine keeps
  `workspace.json` with the boards, their Clicks and firmware (uploads are copied beside it), and
  the bench. With no board it shows templates (`tools/pp_web/templates.json`).
- **Palette.** Templates, boards, Click boards, parts and pin tags, searchable (`/`). Click to
  add or drag onto the bench; Clicks drop onto mikroBUS headers, parts onto header holes. The
  dropdowns are gone.
- **Several boards.** `App` is the workspace; each board is a `Twin` with its own QEMU, firmware
  and console. Messages carry `"twin"`, and bench ends name their board (`pin:b2/PA05`). Boards
  wired together are coupled through the DC bench at about 30 Hz
  (`tests/web/test_workspace.py`: an AVR Nano's LED pin read by the MC00's SW0 input).
- **Wired Clicks.** A Click part on the bench, wired pin by pin, becomes pp-qemu's
  `wired=name=click:role.PAD:...`. A socket is built from the pads, with SPI and I2C reaching
  every SERCOM that fits through bus taps that pass traffic only while the pads are muxed to
  them. Checked with an OLED C over SPI and a Thermo 8 over I2C, neither on a header. The PORT
  gained `mchp_port_pad_listen()` and `mchp_port_pad_function()`, and mikroBUS sockets a
  `pad_listen` hook (pp-qemu patch 0076).
- **Open:** board-to-board links in lockstep, wired UART Clicks, bare chips on a breadboard,
  `pp run --workspace`, undo.

## Timeline, faults, exact replay, MCP bench (2026-10-22)

`docs/design/timeline.md`. pp-qemu patches 0076 (Arm: recorder, faults), 0077 (`target/avr`:
interrupts pending across SEI) and 0078 (AVR: recorder, faults).

- **pp-qemu:**
  - `pp-trace`, an event recorder (machine `trace=<chardev>` on all four boards: MC00, JH01,
    PyKit, AVR64EA48 Nano). It records pads, serial traffic, interrupt pend/entry/exit and
    resets, in virtual time, as 16-byte records. It also schedules inputs at exact virtual times
    (first in, first out within one instant) and paces deterministic runs. It knows no device:
    the PORT models call `pp_trace_pad()`, and the SoC glue (`pic32cm_soc_trace()`,
    `avr8x_soc_trace()`) wires the sources before attaching it.
  - PORT (Arm and AVR): `pX-short` and pad tracing.
  - SERCOM: `fault-nack`, `fault-miso` and `rx-inject`. AVR: USART `rx-inject`, TWI
    `fault-nack`, SPI `fault-miso`.
  - NVIC: an observer hook (`armv7m_nvic.c`, a QEMU core file).
  - `target/avr` (QEMU core files):
    - an interrupt observer (`avr_cpu_observe_irqs()`);
    - SEI and SREG writes re-arm the interrupt check (`helper_sei`), and SEI ends the TB after
      the next instruction. Without this an interrupt pending across `cli`/`sei` waited for the
      CPU loop's next exit, and AVR replays differed.
- **Engine:**
  - `tools/pp/trace.py`: store and decoders;
  - `tools/pp_web/timeline.py`: rows;
  - faults per board;
  - deterministic sessions, record and replay with digests;
  - HTTP for scripts and assistants;
  - `~/.pp_web/engines/` discovery.
- **Page:** a timeline drawer (header button), a Faults section, Record and Replay in the
  timeline bar.
- **MCP:** 11 `bench_*` tools plus `bench_record`, `bench_replay` and `bench_recordings`. The
  extension registers the server with VS Code and adopts an engine the MCP server started.
- **Checked:**
  - two runs at `shift=auto` differ by tens of ns, while at `shift=4,sleep=off` they are
    identical;
  - a paced recording with four inputs and a reset replays all events;
  - a moved input is caught;
  - the AVR Nano (8x8 G demo, blinky) and the PyKit record, show their rows and faults, and the
    AVR replays exactly (`test_avr_recorder_faults_and_replay`, `test_pykit_recorder`);
  - the wired OLED C test now waits for a drawn frame. QEMU starts after the recorder connects,
    so the first poll can catch the cleared panel.
- **Open:**
  - bus timing in the serial models;
  - DGI, analog and board-to-board in deterministic runs;
  - CI scenarios on the scheduler.

## Seven more Clicks (2026-10-23)

pp-qemu patches 0079-0085, each with a qtest on the MC00's EXT1 and the AVR64EA48 Nano Base, a
demo in `firmware/hello/tests/` and a web session test.

| Click | Device | Demo |
|---|---|---|
| ADC | MCP3204 (existing model), `in0`..`in3` | `adcclick` |
| LED Ring R | four 74HC595 (existing model) | `ledringr` |
| DAC | MCP4921 (`mchp-mcp4921`, new) | `dacclick` |
| Expand 2 | MCP23017 (`mchp-mcp23017`, new shared MCP23x17 core) | `expand2` |
| LCD mini | MCP23S17 + MCP4161 + ST7066U 16x2 LCD (`click-lcdmini`, new) | `lcdmini` |
| Ambient 2 | OPT3001 (`opt3001`, new) | `ambient2` |
| Thermo K | MCP9600 (`mchp-mcp9600`, new) | `thermok` |

- **Caught against the schematics and data sheets** while making the art and demos:
  - Thermo K: ALERT1 is on INT and ALERT2 on PWM (the first catalog entry had them swapped).
  - LCD mini: INT comes from INTB, not INTA.
  - MCP23017 (data sheet revision D, 3.5.1): GPA7 and GPB7 are outputs only. The model logs a
    guest error when IODIR sets IO7, and the Expand 2 demo uses PB0-PB6.
- **Art:**
  - `render_click.py` takes a concave `-` outline (Thermo K's socket tab), `extend_mm` (art past
    the board) and new kinds `tc_socket` and `lcd_module`.
  - The LCD mini's module (53 x 20 mm) hangs on a ribbon. It is drawn lying over the Click,
    turned so its text reads upright on both boards (they hold Clicks turned 90 degrees), and
    within the 60.6 mm a slot allows.
  - Expand 2's header sits 2.26 mm off the usual place (`header_origin_mm`).
- **Page:**
  - `panel` displays take `rotate_deg`;
  - text readouts (DAC, RTC 6) stay upright on a turned Click;
  - Expand 2 has a lit pad and a hold-to-ground button on each header pin.
- **Open:** none of these was checked against a physical Click. The LCD module's bezel and glass
  were measured from MikroElektronika's product photo.

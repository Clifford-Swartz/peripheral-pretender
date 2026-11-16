# JH01 C0 core inventory and checked probes

Scope: EV29G58A, PIC32CM5164JH01048 revision2/DID0x11060202. This is
source review plus bounded characterization, not full mode or board qualification.

The exact catalog now contains53 reviewed descriptor instances and832
prospective mode entries. SystemControl11, SysTick10, NVIC10, MPU12,
MTB12, PTC12, ICM15, PDEC17, SMBIST8 and FUSES8 add115 entries while
preserving all717 prior IDs/scopes. Review supplies no passing mode status.

Sources are DS60001632H, DS80001000H and PIC32CM-JH_DFP1.3.221, plus
Arm DUI0662B (Cortex-M0+ Devices Generic User Guide) and DDI0486B
(MTB-M0+ TRM). Their hashes and chapter references are in mode-plan.json.
The Microchip core chapter declares ARMv6-M M0+ r0p1,32 IRQs, two priority
bits, VTOR and eight MPU regions. Do not apply these assumptions to another
part or revision. Unknown/B0 revisions retain their previous inventory.

## Generated core probe

`prepare_firmware_peripheral_fixture.py` now generates
`pp_core_plan.h` and `.pp/core-mpu-plan.json` from the reviewed descriptor.
The generator rejects incompatible architecture, region count, CPUID, priority
width, memory alignment or shared/duplicate IRQ vectors. It maps the entire
512KiB flash and64KiB executable SRAM, including the full stack. The previous
standalone MPU probe used legacy MC00 memory sizes; Nano builds now require
the complete generated map and exact DID guard.

The bounded `core` case checks all32 enable/pending aliases
and four implemented priorities, software-pended ICM31/PTC30 interrupt order,
masking and nesting, SVC/PendSV/SysTick identities, SRAM VTOR relocation,
24-bit SysTick reload/clear/wrap/pending controls and controlled MPU
read-only, subregion, execute-never, default-map and unprivileged faults.
The named peripheral modules stay unconfigured; their software-pended lines
do not test PTC conversion or ICM hashing. The probe saves/restores core
configuration and checks cleanup. SysTick phase is restarted, not preserved.
Fault recovery validates the exact known instruction/resume labels and a
stack frame inside the complete SRAM map, rather than blindly skipping a
halfword. Unexpected fault sites stop the probe.

An initial probe used byte accesses to NVIC priorities. DUI0662B4.2.6
requires word access on this core. Silicon exposed32 errors in that invalid
test; its failed report is retained. The corrected probe uses CMSIS priority
operations and word reads, and only legal24-bit SysTick values. It passes
on silicon, including six controlled MPU faults and clean restoration.

The installed Renode1.17.0 September build initially failed three assertions:
a stopped SysTick clear read LOAD instead of zero; an unmatched peripheral
load was allowed with MPU.ENABLE=1/PRIVDEFENA=0; the derived fault count was
five rather than six. The same unchanged ELF is used for model comparisons.

`PP_Jh01C0Nvic` is selected only for this exact C0 device. It preserves a
stopped-CVR-clear zero until enable, starts from the current LOAD even when
LOAD changes after clear, and returns the measured CALIB0x40000000. It
does not read CSR internally, which would consume COUNTFLAG. Interrupt and
MPU handling remain in Renode. This fixes the scoped SysTick checks; MPU
default-map access and its derived fault count still fail, with no logged
unimplemented accesses. CALIB does not establish a usable reference clock,
exact timing, sleep or full SysTick behavior.

An isolated official nightly,1.17.0+20261114git89ea9e587, was evaluated.
Upstream issue990 identifies the missing PRIVDEFENA forwarding/default-map
check, fixed after the installed release. The nightly still failed the
stopped-CVR check and then failed to complete the MPU fault sequence; a
diagnostic found HardFault active and PC0xEFFFFFFE. Its cause is not yet
proven. Issue1004 concerns enable/reload ordering, not the stopped-CVR read
defect. The nightly was not adopted, and existing demo runtime files were
not replaced. At that checkpoint the core case stayed outside standard
passing acceptance until the MPU behavior and fault recovery worked on the
default runtime. The stable contract below supersedes that failing subset.

## Other reviewed boundaries and next work

MTB requires owned/aligned trace SRAM, bounded capture, wrap/flow and
start/stop/event/debug checks. A register inventory is not trace execution.
ICM needs64-byte descriptor and128-byte digest alignment, software-padded
SHA1/224/256 vectors, lists, custom IV, compare/writeback, errors and its
own host-master behavior. It has no descriptor EVSYS/DMAC trigger route.

PDEC has three event users and six generators, but no DMA trigger. C0 errata
make counter retrigger/count event actions nonfunctional and constrain
quadrature index, direction/status latency and Hall/window handling. Keep
negative expectations and workarounds explicit; do not force ideal behavior.
PTC exposes no public register views in this DFP. Use the exact vendor Touch
API/library and reviewed board wiring, rather than inventing registers.
PA08/09 loads and guide/schematic conflicts remain fixture constraints.

SMBIST tests overwrite the entire SRAM. Full tests require a flash-only,
no-stack boot fixture with no SRAM state, reset recovery and an explicit
result path. Its access policy is protected at reset; the model's descriptor
EN_ONLINE parameter and destructive prose need reconciliation. Ordinary
live application invocation is not a safe substitute.

FUSES/UserRow/OTP/lock/security work is read-only or offline. No UserRow,
security bit, persistent lock, WDT ALWAYSON, GCLK WRTLOCK or PAC SETLCK is
authorized. No TEMP_LOG entry creates an absent TSENS peripheral. Four
board documentation conflicts remain unresolved; source review does not
resolve physical assembly or electrical behavior.

Primary sources: [Arm guide](https://documentation-service.arm.com/static/5f04abc8dbdee951c1cdc9f7),
[Arm MTB TRM](https://documentation-service.arm.com/static/5e9065e1c8052b160876034f),
[Renode MPU issue990](https://github.com/renode/renode/issues/990),
[enable/reload issue1004](https://github.com/renode/renode/issues/1004).

## Stable native contract and context holdouts

Further unchanged-ELF traces localized the nightly stall: after the expected
PORT fault, writing MPU_CTRL at0xE000ED94 faulted at the disable instruction
PC0xCE. The stored fault count advanced again and the recovery handler could
not disable protection. DUI0662B4.4.3 permits privileged SCS accesses
independently of MPU regions/PRIVDEFENA. A pinned native rebuild reproduced
the failure. An isolated SCS correction then completed the original core ELF
with six controlled faults and exit0. The first feature-flag guard did not
apply because this tlib deliberately gives M0+ a V7 compatibility flag; the
correction checks the M0+ model identity instead. Failed experiments remain
separate evidence, and the nightly remains unadopted.

The first stable native checkpoint used the stable1.17.0 pins and a separately named
`translate-pp-armv6m-le.so`, loaded by `CPU.PP_ArmV6M` only on the exact
reviewed C0 device/revision. `PP_Jh01C0Nvic` forwards all three MPU_CTRL bits
to a versioned native interface. Its region fallback honors PRIVDEFENA, SCS
retains privileged/XN rules, and HardFault/NMI use the default map when
HFNMIENA=0. Those handler translations are one-shot so their temporary
permissions cannot remain cached after returning to thread code. The stock
arm-m library is retained byte-for-byte; other board/revision platforms keep
the stock CPU. The native source gives M0+ its own identity while retaining
the existing permissive instruction-decoder flags. Full instruction-feature
conformance is not established by this change.

Both `core` and the new `corectx` probe pass individually in the default
stable runtime and on the exact silicon. The original core ELF is unchanged
from its earlier failed pair. `corectx` verifies privileged SCS access despite
a denying region, unprivileged SCS faults with MPU off/on, an allowed
HardFault write with HFNMIENA=0, and a denied thread write after return.
It also checks HFNMIENA=1 control readback during a recovered fault and
restoration. It expects five controlled faults. The initial RNR is unknown:
silicon restores its observed7 and Renode its observed0; this is checked
restoration, not a byte-exact transcript claim. NMI, vector-fetch exemption,
SCS execution, forbidden handler accesses with HFNMIENA=1 and nested lockup
are still separate work.

At that checkpoint, `scripts/build_armv6m_core.py` replayed the complete reviewed patch on pinned
sources, saves immutable command/build receipts, and reuses an unchanged
checkout. Fresh and repeated builds produced the same artifact in this
environment. Deliberate source drift was rejected before rebuilding, and the
exact source/timestamps were restored. Planning hashes the selected native
library alongside the model/runner identity. Missing libraries yield an
unavailable runtime; changing the library invalidates an approved plan.

Source-only loading now compiles the source set together before registering
its types. Alphabetic per-file bootstrap could stop at a missing base class
and leave a shared host without the CPU type. Quoted handshake markers and
explicit bootstrap-error rejection prevent an error echo from masquerading
as successful initialization. Both core probes also pass this source-only
path. The saved-suite catalog limit was increased from32 to128 consistently
across loading, selection, resume validation and tool schemas; a33-case
catalog exposed the old bound before hardware programming. Planning tests
cover33/128/129 cases without programming. The fresh28-case peripheral/core
matrix now passes all selected cases, retaining four declared
inventory/fixture gaps and overall `coverage_gap`. A separate fresh boardboot
pair verifies reset behavior. Both bounded core cases are now standard:
28 standard cases,33 with characterization or30 with workflows. The29 fresh
case rows span two matrices; they are not one uniform29-case suite. Full
mode and whole-board/electrical qualification remain unfinished.

Direct protected-process queries avoid a stalled CIM preflight. Owner/parent
queries validate CIM metadata against the live process, then use the same
full process-start-time representation. Without this conversion, a live
owned child could falsely appear gone because CIM truncates the timestamp.
Real owned-child tests reproduce that failure, verify matching live
identities after the correction, reject stale owner metadata, run under a
Thai locale and confirm owned cleanup. The current ordinary matrix used
matching direct before/after identities; it did not exercise the mixed-method
cancellation path. Broader cancellation/debug/UI acceptance remains separate.

## Native contract v2: alignment (2026-11-16)

The independent `corealign` fixture checks216 simple byte/halfword/word loads
and stores in startup SRAM, SRAM after controller access, a1KiB boundary and
PORT OUT/OUTTGL. It requires90 unaligned faults at exact instruction labels,
unchanged full SRAM canaries and unchanged register latches on fault. Four
reviewed unloaded pads stay inputs throughout; their output latches are
restored. The frozen physical image passes all216 cases. Native v1 completes
all90 unaligned operations without fault (40 startup SRAM,40 controller-routed
SRAM,10 PORT), and CCR.UNALIGN_TRP reads zero. The separate6016-vector NVM
probe's2432 mismatches are the slow-path manifestation of the same missing
pre-access alignment check.

The product now selects `translate-pp-armv6m-v2-le.so` and requires contract2
only on the exact reviewed C0 device/revision. The pinned v2 patch inserts
alignment checks in generated ordinary halfword/word load/store paths, before
direct memory access or slow IO byte decomposition. Faults restore the original
instruction context. The C0 NVIC presents CCR.UNALIGN_TRP as read-as-one and
ignores writes to that bit. Other CCR handling is retained. Neither the NVM
peripheral model nor the stock/v1 native binaries was changed.

Unchanged-image candidate replays match the physical216- and6016-vector
captures byte-for-byte after line-ending normalization. Fresh physical pairs
also agree completely. Core/context and SRAM-ECC control replays preserve their
v1 simulator traces; corectx deliberately restores the observed initial RNR,
which is7 on this hardware session and0 in the simulator. No initial-RNR
equality is inferred. Fresh debugger instruction/write-watch stops and native
breakpoint-list preservation pass under v2.

`build_armv6m_core.py --contract 1` retains reproduction of the old source/API
contract; default/`--contract 2` builds the new library under a different name.
Source drift and replacing a different installed artifact are still refused.
Two clean v2 builds have identical executable code. Their raw hashes differ
only through diagnostic source paths, COFF/export timestamps and PE checksum;
normalizing just those fields makes the entire files identical. Installed
bytes are never normalized, and approval hashes bind the selected artifact.
This is a repeatable source/build procedure, not a bit-reproducible build claim.

The initial probe's incorrect zero-reset decoder precondition and the first
candidate's shared-header compilation failure remain separate retained
receipts. No acceptance threshold was changed to make alignment pass. Full
instruction gating, signed/multiple/stack access variants, exception priorities,
NMI/vector exemptions, nested lockup, reset/debug/sleep combinations and other
M0+ device selections remain on the source-reviewed queue. No whole-core mode
or electrical qualification is promoted by these bounded probes.

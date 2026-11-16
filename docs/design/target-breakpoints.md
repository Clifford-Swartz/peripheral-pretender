# Instruction and data breakpoints

PP exposes session-scoped instruction and data breakpoint tools and the **PP Target Breakpoints** view in Run and Debug. Source and function breakpoints continue to use the ordinary VS Code Breakpoints UI. The stable extension API used by this project does not expose constructors for instruction/data breakpoint objects.

The target-breakpoint coordinator observes native `setInstructionBreakpoints` and `setDataBreakpoints` requests, retains their entries, and appends enabled PP entries. Identical entries share a binding. An existing entry at the same location with different conditions, mode or access type wins; the conflicting PP entry remains unverified with a diagnostic. Native response arrays retain the count and order their UI requested. PP entries have a separate view and explicit `pp-target` origin; `native-dap` rows mean observed protocol requests, not proof of a user click.

All PP updates require the stopped session's current tokens. An instruction address must come from disassembly at that stop. A data ID must come from `dataBreakpointInfo` for an inspected variable or an expression evaluated in that frame. A null ID or an adapter error is eligibility evidence only. Inspection invalidation discards unused eligibility IDs and instruction references. Installed data breakpoints remain scoped to that session, and are discarded on termination.

Requests are serialized for PP changes and versioned against interleaved native updates. An older response cannot verify a newer list. Continue refuses pending/unverified PP entries and failed list updates, including failed removals. **Synchronize Target Breakpoints** resends the desired combined lists. Manual enable, disable and removal use the same coordinator and preserve native entries.

The integration uses `DebugAdapterTracker` at the current VS Code message-forwarding boundary. The native acceptance checks request merging, response filtering and actual instruction/watchpoint stops, as well as the PP view's toggle/remove command handlers. Keep these checks when changing VS Code/debug adapter versions; a successful API call or verified breakpoint alone does not establish a hit. Tracker delivery of the same message through multiple PP tool instances is processed once.

## Conditional function limitation

The installed cppdbg adapter accepts a function condition but stops unconditionally on the first visit. A deterministic six-visit firmware fixture reproduced this twice. The audited MIEngine handler constructs a new function breakpoint from its name without forwarding condition or hit count. PP refuses these function settings for cppdbg and explains the source-breakpoint alternative. It preserves the raw adapter capabilities separately from this effective limitation. Pre-existing function entries with these settings cannot become PP-verified merely through a later breakpoint event. Ordinary function breakpoints remain available.

## Repeatable acceptance

Generate an isolated workspace with `scripts/prepare_firmware_peripheral_fixture.py --board <id> --serial <probe> --revision <observed> --include-workflows`. A board's reviewed manifest must include `debugprobe` before selecting it. The fixture has six noinline visits, a volatile iteration counter and RAM writes; its paired recipe first checks the same ELF in Renode and on silicon without debugger pauses. It does not write NVM or fuses.

Run `scripts/run_hardware_recovery_test.py --suite board-breakpoints` with that workspace, executable, exact device/probe and a fresh report. `--breakpoint-phase conditions`, `target`, `access`, `capacity`, or `all` selects acceptance scope. `--debug-target` selects simulator, physical or both; `capacity` requires the exact reviewed C0 physical target. A resume report reuses only an unchanged historical pair after rebuilding and hashing; debugger stops execute fresh. Explicitly report unsupported adapter branches, actual rejection diagnostics and untested modes. An accepted write watchpoint does not qualify read/read-write watches, all comparator slots, or every access width.

The access phase separates a store from a later load of the same 32-bit volatile RAM variable. A read watch must ignore the store; a read/write watch must stop at each access, with the visit counter distinguishing them. It also tests a write watch at the SRAM base. Stops are checked against the original ELF with `addr2line`; physical stops must report the matching raw function, and the read-side stops in `main` must also report the matching source file and line. This does not qualify all line mappings: the SRAM-base write halt retains a nearby return-line discrepancy. The physical adapter currently labels these halts `entry` or `pause` without hit IDs. These raw reasons remain in the evidence. Access/value evidence establishes the tested behavior, while reliable data-stop provenance remains open.

The capacity phase installs four instruction and two independent data breakpoints together, checks unique DAP IDs, rejects each kind's overflow, removes the excess entry and requires real stops. It then removes one watch and checks the adjacent store against the remaining watch. Immediate continue reproduced a missing stopped event after an instrumented run passed. After a diagnostic manual pause, the visit counter was 1 and the adapter still reported the earlier PC. This does not distinguish a hardware halt from lost event delivery or stale adapter state. Preserve the failed report and investigate target state before manual pause; adding inspection RPCs must not become a passing workaround. DWT register reads rejected by the adapter are diagnostics, not comparator-register evidence.

`--software-breakpoints` and `--symbol-load-strategy On-demand|Preprocess` apply only to physical launches in this suite. The production `workspace_debug_start_hardware` tool exposes the corresponding optional `software_breakpoints` and `symbol_load_strategy` fields. The former sets `debugoptions.useswbreakpoints`; the latter follows the official resolver's translation to `properties.useOnDemandDebugStrategy`. Omission preserves vendor defaults. Software breakpoints may patch program memory. Neither option silently changes test expectations or firmware.

The installed vendor `emu.jar` profile (`content/emu/AtmelIceScriptingBase.emu`) assigns this exact device to `armv6`, with four code comparators, two separate data comparators, software breakpoints supported and `maxpasscount=0`. Conditions are not advertised for this physical adapter. The reviewed MPLAB hit-condition parser maps `>=N` and `==N` to `max(0,N-1)` skipped hits; bare `N` maps to N skipped hits. MIEngine rejects `==N` and advertises `>=N`, so the deterministic conditions phase uses their common `>=1` and `>=3` syntax, alongside a conditional fourth visit. The earlier rejected syntax probe remains in the evidence. A software-breakpoint switch does not establish pass-count support; retain binding rejections and explicit mode probes.

Sources: [VS Code forwarding implementation](https://github.com/microsoft/vscode/blob/main/src/vs/workbench/api/common/extHostDebugService.ts), [MIEngine function-breakpoint handler](https://github.com/microsoft/MIEngine/blob/main/src/OpenDebugAD7/AD7DebugSession.cs), [DAP specification](https://microsoft.github.io/debug-adapter-protocol/specification).

## Reviewed MPLAB instruction removal correction

MPLAB backend 0.4.1065 allocates a fresh instruction breakpoint on each list update. Its removal handler calls `Debugger.clearBP(Breakpoint)`, whose implementation matches source filename/line. Instruction breakpoint objects have no source information; the resulting exception is caught and the bookkeeping cache is discarded without releasing the comparator. An empty list and explicit zero offsets both reproduced the leak. Four slots were consumed and the next request was rejected.

PP's isolated hardware worker uses a small Java agent for the currently qualified `PIC32CM5164JH01048` device only. As the exact reviewed Debugger class loads, the agent adds an instruction-only branch to that overload: an instruction reference and non-null ID select the existing `clearBP(int)` implementation. Source and data objects use the original method. The original class SHA-256 must match `ae4a977a95d0eeb105b1e6bdd4a508d39311ec43dfc86f9fa20bab3d63e2a883`. The packaged agent also has a checked manifest/hash, and its source is included. No installed vendor JAR is changed. Other devices and existing user processes receive no agent settings.

`scripts/build_mplab_debug_agent.py` builds the agent with a Java 21 compiler; it also accepts a local Eclipse ECJ compiler and the backend's Java runtime. The compiler is not shipped in PP. Java 21's bundled ASM is made available only through the owned worker's JVM options. Existing JVM options are retained. A profile-local receipt reports applied or rejected class identity through the worker heartbeat. A rejected class stops that owned hardware session, requiring review before using a new backend version.

Qualification must include repeated list replacement/removal, a real instruction stop and native breakpoint preservation. An `applied` transformation receipt alone does not qualify the behavior. The initial correction attempt used an incorrect field descriptor, stalled a request, and is retained as a failed supervised run; the corrected implementation uses the reviewed protocol's `Long` ID. Direct native probes now have a ten-second bound in addition to the external watchdog.

## Reviewed mixed-ID and DWARF corrections

Agent `mplab-debugger-fixes-2` additionally corrects four exact backend classes. Their original hashes, the agent source hash and JAR hash are recorded in `vscode/hardware-worker/instruction-breakpoint-fix.json`. The data handler otherwise starts its DAP IDs at 1, colliding with live instruction IDs 0..3 and corrupting binding attribution. It now starts at 1,000,000,000; the vendor's control-point slots retain their original numbering. Native acceptance must prove that mixed bindings remain unique and that both kinds actually halt.

With GCC 16/DWARF 5 and linker garbage collection, discarded functions can retain debug entries at address zero with nonzero lengths. This C0 board boots through a vector table at zero. The installed parser incorrectly selected a discarded `report_steps` entry over the live `main` function, and later associated the right PC with the wrong source line. On-demand loading reproduced the error. The unchanged ELF's symbol table and independent `addr2line` established the real function and line.

The scoped correction rejects direct zero-address subprogram entries without ranges, excludes nonpositive address-range starts from compilation-unit lookup, and suppresses a zero-start line sequence until the decoder's existing sequence reset. Real range-list functions and nonzero sequences retain the existing parser. These three transformations run only for the reviewed device and exact original class hashes. This rule is not suitable for arbitrary targets with executable code at address zero.

The heartbeat receipt reports each loaded class separately. An unreviewed class or changed transformation-site count rejects the owned session. `scripts/test_mplab_debug_agent.py` uses deliberately different tiny classes to verify the reviewed hash guards and the unrelated-class path without vendor binaries or hardware. Positive transformation behavior still requires native acceptance, followed by ordinary debugging and backend-loss recovery. Failed partial corrections are retained in the evidence history.

## Reviewed run-loop lifecycle correction

Immediate continue reproduced missing stopped events at both the first data
halt and the adjacent remaining-watch halt. Pre-pause RAM reads showed the
expected access had executed; a forced PC register read returned `0xD4` while
the adapter's stack still used an earlier PC. Direct DHCSR reads are rejected
by the installed adapter, and sticky DFSR flags alone cannot prove a fresh
cause. These failed runs remain evidence rather than passing watchpoint tests.

The reviewed `RunLoopHandler` reuses an event and lock across runs. Its run
cleanup requests that the interrupt helper stop but does not join it before
`PreRun` replaces the thread references. Agent `mplab-debugger-fixes-3` adds
cleanup before this reuse for the exact reviewed class hash
`6322b5ba163e946447813189cec8e58b50c4ed1b81f1a984ec442e66b770d740`.
It requests stop, interrupts and joins an existing helper, repeating only while
that thread remains alive. A one-second monotonic bound and self-join guard
reject failed cleanup. It adds no target commands or delay after continue.
The method is emitted into the vendor class, avoiding an extra runtime helper
class or changes to its original run commands. Other device workers retain
their original classes.

`scripts/test_mplab_run_loop.py` loads the installed original class, calls only
its reviewed constructor/`PreRun`, and substitutes synthetic helper threads.
The original class reproduces the unjoined-helper assertion; the corrected
class must pass normal stop/join, late startup, stubborn-helper timeout and
self-join rejection checks. No vendor class is copied into PP. The seven
agent scope/hash guard cases remain separate from this positive transformation
test. Physical acceptance requires immediate removal/continue and all six
firmware visits, a fresh run with tracing disabled, then ordinary debugging
and backend-loss recovery.

This lifecycle correction has **not** resolved the missing-stop defect. A traced
six-visit run passes, while a run without tracing still misses a stopped event.
A separate traced run reached visit 3 but returned the previous `debug_value`
while the visit and iteration expressions were 3. The acceptance retains that
failure and now records raw RAM, repeated evaluation and core registers when
values disagree. Do not replace the expression expectation with a different
inspection method merely to count it as passing.

All PP-owned MPLAB workers now use private vendor user/cache directories under
their private VS Code profile. `--trace-backend` on physical `board-debug` or
`board-breakpoints` runs enables INFO diagnostics and the relevant native
debugger event loggers. The returned hardware-host `diagnostics.profile`
identifies those files, including `mplab-userdir/var/log/messages.log`.
The option does not change the user's settings or another MPLAB process.
Native DAP acceptance retains timestamps for continue, pause and stopped events;
pre-pause diagnostic requests run only after an expected halt has already
failed and cannot turn that failed case into a pass.

Tracing also enables an on-demand JVM snapshot through a fixed nonce request
in that owned profile. It captures relevant vendor thread stacks without
pausing the target, invoking a controller operation or changing breakpoints.
The reply carries the request nonce and JVM PID; the transformation receipt
also attests that PID. Invalid/repeated requests and fresh-response identity
are tested with the real reviewed class and a synthetic waiting thread.
An early snapshot with a narrower thread-name filter found no matching run
thread; that alone does not prove the lower controller is idle. The missing
notification still needs native halt-processing evidence, and stale expression
values need comparison with the newly added raw-memory diagnostic.

## Native read-state interleavings

The installed `MCDebugger` class temporarily enters `READING` during memory
refreshes, then unconditionally restores the state saved at entry. An ordered
run or halt event during that read can therefore be overwritten by the final
restore. Its two native HALT branches also exclude `READING`, allowing a real
halt notification to be dropped while a read is active. The state field is
already volatile; visibility alone does not prevent these lost transitions.

Agent `mplab-debugger-fixes-4` corrects the exact original class hash
`6be655c7e1e6cac51ba26d705f83d0a7b959bd6aabecf4c628a1e1564d8bcf72`.
The read restorations check under the existing state-change monitor that the
state is still `READING` before restoring it. The existing state setter and
notifications are retained. The two HALT eligibility checks accept `READING`;
the original native halt processing then runs. No synthetic stopped event,
manual pause, changed firmware expectation or added controller command is used.
Seven transformation sites are checked, including normal/exception read exits.

`scripts/test_mplab_debug_state.py` runs the original and corrected installed
class in separate JVMs. It calls the real memory-read methods with empty ranges
and no-I/O proxies, injects ordered newer states, and stops HALT handling at a
proxy PC read before controller I/O. Thirteen checks cover both lost-state
directions, an exceptional read exit, the explicit-read path, both event forms,
ignored states and preservation of the existing volatile field. The original
defects reproduce, and the corrected checks pass. This proves the scoped class
behavior; it does not prove every historical physical failure had that cause.

The physical capacity phase now repeats all six visits after three restarts in
the same session, with fresh watch eligibility after each reset. A quiet run
with diagnostic mode completely off must pass as well as the traced checks.
Use `--trace-backend --backend-log-level WARNING` to retain on-demand snapshots
while leaving normal log verbosity unchanged; INFO/FINE are explicit options.
Requests/responses include inspection commands so reads crossing a continue
remain observable. Diagnostic instance registration occurs once at constructor
return, avoiding a diagnostic memory barrier on each continue. Snapshots attest
the JVM PID and include selected adapter/core/script/run-loop fields; they are
best-effort observations rather than target halt-cause proof.

For the remaining provenance audit, the [Armv6-M architecture manual,
DDI0419E](https://documentation-service.arm.com/static/5f8ff05ef86e16515cdbf826?lang=en)
sections C1.6 and C1.7 define DFSR and DWT debug status, including DAP access.
Processor access is implementation defined. DFSR retains flags across a local
reset and uses write-one-to-clear; comparator match status is cleared by a read.
A cached or previously consumed value therefore cannot establish a fresh halt
cause. The installed adapter rejects the current DHCSR memory request. Its
debug-region access and cache behavior still need qualification before any
status-based stop classification is implemented.

The explicit qualification flag `--debug-status-probe` requires a traced
physical PIC32CM5164JH01048 `access`/`all` run. It uses a separate nonce/PID
request channel in the owned profile, rather than ordinary thread snapshots.
While adapter/core state is HALTED/READY, it holds the existing read/state
monitors and calls the controller's Emulation-memory interface for nine fixed,
aligned debug registers. `clear-dfsr` writes only `0x1F` to DFSR, then reads the
status back before resuming. No arbitrary address or write value is accepted.
These are explicit controller operations; FUNCTION reads can consume match
status. They are exploratory qualification evidence and do not assign a DAP
stop reason or a watchpoint identity. The adapter memory view remains a separate
path whose caching and address coverage must not be assumed equivalent.

Exact-C0 physical acceptance now proves the controller path: DFSR clears to
zero, the four controlled watch stops set DWTTRAP with FUNCTION modes 5/7/6,
the second FUNCTION read consumes MATCHED, and a pause after watch removal
sets HALTED without DWTTRAP. The active `ArmV7DebuggerModule` inherits the
interface's null halt-cause result. `DebugHandler.PostBreak` removes hardware
breakpoints before resolving the cause; COMP addresses read after the stop are
already `0xFFFFFFFF`, while FUNCTION match status remains readable. DAP still
emits generic entry/pause. A production correction must preserve correspondence
between the actual programmed comparator and control point before removal,
capture fresh cause once at the native boundary, and carry that identity through
the data-breakpoint event. Post-hoc sampling or the presence of a watch is
insufficient, and a second consumer cannot recover an already consumed match.

## Native watchpoint causes

Agent `mplab-debugger-fixes-5` adds exact-class guards for `DebugHandler` and
`DebugAdapterDebugger`. Before `RunTarget`, after native breakpoint programming
and step-over, it records the actual DWT comparator address/function and its
unique enabled data control-point UUID. It requires the reviewed two-comparator
configuration, zero address mask and a halted core, consumes old match flags,
clears only transient DFSR flags and verifies the clear. A missing or ambiguous
correspondence refuses arming. Runs without data watches add no controller I/O.
The reviewed controller retires an unused zero-mask slot with COMP set to
`0xFFFFFFFF`, sometimes retaining the old FUNCTION. That slot is excluded from
the live mapping. An unexpected fresh match from it is still rejected rather
than assigned to another watch. The two-to-one watch replacement regression
covers this convention.

At the native `PostBreak` entry, before hardware-breakpoint cleanup, the helper
captures DFSR and comparator matches once. Only fresh DWTTRAP plus a matched,
unchanged comparator function supplies a native control-point cause. Invalid
capture does not invent a data cause. The registered observer's UUID-to-DAP-ID
mapping supplies actual hit IDs; detach removes the mapping. Multiple proven
matches can retain multiple IDs. These are protocol integers: an initial
hardware experiment captured the correct cause but failed to serialize Java
Long elements. The installed-event test now includes real JSON serialization.
An observed control-point stop also consumes pending ENTRY state and clears the
old entry reason. A following generic manual pause must report pause without
old hit IDs; both the actual native methods and physical negative controls cover
that transition.

Three dependency-free PP helper classes are extracted from the integrity-checked
agent to a fixed JAR in the owned profile and made visible to that JVM's module
loaders. Vendor binaries are not redistributed or edited. The other agent and
ASM classes stay out of bootstrap. Hash/site guards still reject an unreviewed
native class. Diagnostic capture history is opt-in and PID-attested; it is not
required for cause resolution.

PP's `debug_status` and `debug_wait` expose adapter-provided
`hit_breakpoint_ids` on the current stop. Match these IDs to the verified target
breakpoint bindings. They are copied, validated, and cleared when execution
continues, ends, or reports a new stop without IDs. A binding alone still does
not establish a hit.

The [DAP stopped-event schema](https://github.com/microsoft/debug-adapter-protocol/blob/main/debugAdapterProtocol.json)
defines hit IDs as signed 32-bit integers. PP preserves valid signed IDs from
other adapters too. With v5, the explicit diagnostic probe checks the attested
native capture and expects subsequent FUNCTION reads to show an already consumed
match; the same hardware flag cannot be the input to two independent consumers.

## Separate backend and frontend access coverage

`scripts/probe_renode_watchpoints.py` runs the reviewed `debugprobe` ELF through
direct GDB in three fresh, owned Renode sessions. It checks the exact descriptor
DID/revision, actual registered GDB watch type and ID, firmware access order,
distinct write/read instructions for an access watch, removal, and a second-visit
checkpoint with no watch installed. It records source/model/runtime fingerprints,
unchanged inputs and terminal owned processes. It never programs hardware.

```powershell
python scripts/probe_renode_watchpoints.py --board ev29g58a --revision 2 --elf <immutable-debugprobe.elf> --gdb <gdb-multiarch.exe> --report <fresh-backend-report.json>
```

The [exact C0 backend audit](../../models/evidence/jh01-debug-renode-watch-backend-2026-11-15.json)
passes word write, read and read/write watches on installed Renode 1.17.0, plus
all three removal controls. This is backend evidence. At that audit PP used cppdbg, which
advertises only write access, as observed in native DAP acceptance. The
unchanged cppdbg fallback retains that limitation. The installed
MIEngine assemblies report commit `d8bfd1135fad5ad36d4f2a472b46b57613cc5f54`.
That commit's [DAP handler](https://github.com/microsoft/MIEngine/blob/d8bfd1135fad5ad36d4f2a472b46b57613cc5f54/src/OpenDebugAD7/AD7DebugSession.cs)
advertises only write and does not propagate a requested access type into its
data-breakpoint request; its [GDB command factory](https://github.com/microsoft/MIEngine/blob/d8bfd1135fad5ad36d4f2a472b46b57613cc5f54/src/MICore/CommandFactories/gdb.cs)
creates plain `-break-watch` commands. Binary hashes and fetched source hashes
are retained separately; source correspondence is based on assembly metadata,
not a reproducible rebuild of Microsoft binaries.

Read/read-write support was pending at that audit. Extending the
advertised list alone would not implement it. The frontend must select the
correct GDB operation, preserve actual breakpoint identities, handle replacement
and removal alongside manual breakpoints, and pass the shared PP tool/UI path.
The backend audit does not qualify byte/halfword ranges, adjacent addresses,
all debugging modes or the full board workflow.

A fresh post-MPU simulator regression passes the three source condition/hit
checks and retains the three unsupported function-setting outcomes. Further
read-only inspection of the installed-commit source confirms that access
changes are ignored when DataId and condition remain the same. Creation only
accepts `wpt`; stop dispatch only recognizes `watchpoint-trigger`/`wpt`.
The original numeric address is also parsed into the bound location, while
comma-separated display metadata is stripped before the MI factory. A mode
marker in the address or display text cannot safely implement access watches.
Those requirements motivated the isolated adapter described below. No installed
Microsoft assembly was modified during the inspection or the private build.


## Private adapter acceptance (2026-11-16)

The [private MI adapter](../../debug/mi-engine/README.md) now supplies the
reviewed word read/write/read-write path through native shared PP tools.
Actual registered stop IDs, mode replacement, manual breakpoint preservation,
removal and negative pause controls pass. Rejected manual settings leave the
adapter registration intact; PP blocks resume until a valid list restores
synchronization. Core inspection, controlled mutations, step/restart/reconnect
and four owned Renode/HTTP process-loss cases pass as well.

The [evidence record](../../models/evidence/jh01-debug-private-mi-2026-11-16.json)
retains exact artifact selections and failed attempts. Three source setting
checks pass; three function setting checks remain unsupported. Data conditions
and hit counts are explicitly unsupported. This is a Windows x64 local-build
checkpoint; release packaging, wider accesses and full board/UI/chat coverage
remain engineering work.

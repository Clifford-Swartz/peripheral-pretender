# Shared Renode debugger

F5 and `workspace_debug_start` use the workspace's selected engine. Supported
Cortex-M Renode sessions expose a local GDB endpoint; an explicit QEMU choice
is preserved. The optional `revision` must be declared for the exact device
and requires Renode. Exact C0 acceptance supplies revision 2 and reads its DID.

The extension checks `debug_protocol: 1` before uploading. The debug response
binds the board, engine, revision, ELF digest, loopback endpoint and a new run
token. Debug uploads have separate immutable server paths. A resolved cppdbg
configuration passes through subsequent resolver registrations unchanged;
otherwise VS Code's initial/dynamic providers could start two different runs.

`tools/pp_renode/gdb.py` adapts Renode 1.17's socket provider, whose public
`Start(port)` binds every interface. The adapter checks the private socket,
listener-thread and method shapes before opening a managed loopback socket,
then uses Renode's public GDB-provider overload. Incompatibility and occupied
ports fail closed. This isolated compatibility layer should be replaced when
Renode provides a supported bind-address option. Its first connection attaches
the GDB provider once and starts emulation with the CPU halted; firmware waits
for GDB continue. Debug sessions keep their nominal instruction rate rather
than slowing pacing in response to deliberate debugger halts.

The shared tools report adapter breakpoint bindings per session, including
pending/verified state, resolved lines and messages. Continue refuses enabled
assistant-created source breakpoints without a verified binding in that
session. Verification means the adapter accepted a binding; an observed stop
at the intended code proves a hit. Optimized source lines can share an address.
Manual VS Code controls and breakpoints continue to use the same session.

Renode restart pauses emulation, resets the machine, restores single-step halt
mode and starts emulation with instructions held. It flushes GDB's register
and frame cache, inserts a temporary main breakpoint and continues. This avoids
running past main while the adapter processes the reset commands. The tool
retains PC observations and requires a new observed stop for acceptance.
Hardware restart uses the adapter's advertised restart request. These checks
do not qualify every microcontroller reset domain.

Debug completion sends the original token to `/api/debug/finish`. The server
checks the still-current token under the twin lock before restarting or
stopping that run. Replaced/stopped runs reject old callbacks. ELF changes are
also refused, and the selected revision survives the undebugged restart.
A launch with a valid receipt has bounded cleanup if its adapter never starts.
The engine additionally advertises `debug_launch_protocol: 1`. The client
creates a random ticket before upload and reserves it with board, revision,
endpoint and ELF digest through `/api/debug/prepare`. The upload must match
that reservation. Cancellation uses the known ticket even if no receipt
arrives; a cancellation tombstone also rejects a delayed prepare. The server
expires unclaimed launches after 90 seconds, and adapter start claims a ready
ticket through `/api/debug/claim`. Claimed sessions retain their ordinary
lifetime. A client request timeout or chat Stop aborts pending simulator
launches and requests ticket-owned cleanup. Stale cleanup cannot stop a newer
run. Old engines are rejected before uploading.

Live debugger session and stop-generation tokens protect every inspection
from stale references. Physical launch cancellation and backend/worker failure
recovery have their own [native procedure](hardware-debug-recovery.md).

The isolated `board-debug` acceptance suite builds through the saved boardboot
recipe, then exercises main/source breakpoints, registers, memory, disassembly,
watches/snapshots, source and instruction stepping, shared manual steps,
pause/resume, restart and reconnect on simulator/physical targets. Its optional
`--resume-report` uses production rebuild-and-evidence checks; retained boot
pairs are explicitly `reused`. Fresh debugger execution still occurs.
Protected process identities, owned simulator cleanup and idle probe state are
checked. The external harness waits for the native cleanup checkpoint.
Before attaching, the simulator path also cancels a real owned Renode process
while its upload is pending and drops a successful upload response in the
production resolver. Both must clean up and allow a subsequent debugger launch.

[Exact C0 core acceptance](../../models/evidence/jh01-debug-core-2026-11-15.json)
records fresh debugger execution on Renode and silicon, loopback ownership,
verified breakpoint hits, reset/reconnect checks and final idle-probe cleanup.
Its paired boot prerequisite is explicitly reused after a matching rebuild.
This evidence closes the core checks only; the saved debug workflow stays open.

Compatibility/busy-port refusal, cancellation before client attach and stale
callback races have separate evidence. Exact-board physical launch cancellation
and backend/worker recovery have now passed a separate native audit with actual
pending DAP reads. Owned Renode/HTTP startup and active-debug process-loss
recovery also pass the [simulator recovery procedure](simulator-debug-recovery.md).
Shared function breakpoints and reversible state edits use their own
[native procedure](shared-debugger-edits.md). Conditional/hit-count and
instruction/data breakpoint acceptance remain before closing the debug workflow. All
board/peripheral coverage remains scoped and partial.

For the reviewed exact C0 fixture, prepare and run with fresh destinations:

```powershell
python scripts/prepare_firmware_peripheral_fixture.py E:\pp-debug-acceptance\p --board ev29g58a --serial MC020093005RYN000804 --revision 2 --mips 48 --max-block-size 1 --include-workflows
python scripts/run_hardware_recovery_test.py --code <Code.exe> --workspace E:\pp-debug-acceptance\p --serial MC020093005RYN000804 --device PIC32CM5164JH01048 --suite board-debug --debug-target both --report <fresh-report.json> --timeout 600
```

For another iteration, `--resume-report <workspace-suite-report>` replans and
rebuilds through the production evidence checks. Changed firmware/plans run a
fresh pair; unchanged clean evidence is retained explicitly. The debug targets
still execute. This harness programs the dedicated board and requires its exact
prepared fixture, device and probe identity.

References: [Renode GDB guide](https://renode.readthedocs.io/en/latest/debugging/gdb.html),
[Renode socket provider](https://github.com/renode/renode-infrastructure/blob/master/src/Emulator/Main/Utilities/SocketServerProvider.cs),
[GDB cache commands](https://sourceware.org/gdb/current/onlinedocs/gdb.html/Maintenance-Commands.html).

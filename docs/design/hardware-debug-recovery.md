# Physical debugger cancellation and recovery

PP supervises an isolated VS Code helper for the official MPLAB adapter and
native backend. Vendor work stays outside PP's main extension host. Each
launch owns a generation, private helper profile and authenticated IPC
connection. Windows process cleanup matches that profile and retained process
creation identities; unrelated windows, backends and probes are preserved.

`workspace_debug_start_hardware` holds an abort controller through file
validation, helper preparation and DAP launch. Chat Stop aborts only its pending
launches. The ordinary hardware resolver also observes VS Code's cancellation
token during preparation. Startup checks cancellation after asynchronous setup
steps, and cancellation interrupts the worker greeting and pending prepare RPC.
It cannot continue into spawning or returning a ready configuration afterward.

After preparation, cleanup supplies the launch's generation. An old cancelled
launch or delayed disconnect cannot stop a newer worker. Adapter descriptors
also require the same ready generation. Release rejects pending worker RPCs,
closes IPC and checks owned process termination. Failed cleanup keeps the probe
reserved with an explicit blocked state. A fresh launch waits for release;
session/stop tokens reject stale debugger requests.

The exact-board `board-debug` suite accepts `--debug-recovery launch|backend|worker|all`
with physical or both targets. Its prepared fixture, device and probe must match.
It performs core debugger checks first, then the requested recovery cases:

* Cancel after the worker greeting while configuration is still being prepared.
* Cancel when VS Code sends the physical DAP launch request.
* Crash the owned MPLAB backend or the owned helper during read-only RAM reads.

Crash injection rechecks the helper creation identity and requires exactly one
backend under that helper in the installed MPLAB backend directory. The fault
timestamp must overlap an observed DAP request interval. Read ranges come from
the exact device descriptor's RAM; no fuse/security commands are involved.
Acceptance requires pending requests to settle, a responsive parent, released
owned processes, rejected old session references and a new worker/generation
that reads the expected DID. Every case preserves protected runtime identities.

For the reviewed dedicated C0 fixture, use fresh report destinations:

```powershell
python scripts/run_hardware_recovery_test.py --code <Code.exe> --workspace E:\pp-debug-acceptance\p --serial MC020093005RYN000804 --device PIC32CM5164JH01048 --suite board-debug --debug-target both --debug-recovery all --report <fresh-report.json> --timeout 600
```

Prepare the fixture as described in [the Renode debugger procedure](renode-debugger.md).
An optional `--resume-report` rebuilds and may retain a matching prior boot pair;
debugger and recovery cases execute fresh. The native cleanup checkpoint and
external watchdog remain required. Backend-loss acceptance does not qualify
every adapter feature, peripheral mode, board signal or electrical condition.

The [exact C0 recovery record](../../models/evidence/jh01-debug-physical-recovery-2026-11-15.json)
retains native request/fault timing, process identities, fresh DID reads,
implementation hashes and final board cleanup. The saved debugger workflow
still requires broader adapter feature acceptance. Owned Renode/HTTP loss has
since passed its separate [simulator recovery audit](simulator-debug-recovery.md).

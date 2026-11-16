# Simulator process-loss recovery

The Windows CLI HTTP engine installs an unnamed, non-inheritable job before
starting emulators. Its only handle lives in that engine until OS teardown.
`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` releases its descendants after normal exit
or abrupt termination. Only this process joins the job; imported modules and
embedded test servers do not install it. Startup fails if the Windows ownership
contract cannot be established. `/api/state.process_guard` reports its kind,
active state and owner PID. The Windows debugger requires this contract before
uploading. This qualification does not establish equivalent process-loss
guarantees on other operating systems.

The extension clears an exited engine's polling timer, ignores late state
responses, and bounds readiness/adoption/state requests. Guarded stop uses its
owned process handle without blocking the main extension host. An explicitly
configured older checkout retains asynchronous tree cleanup; adopted engines
remain under their original owner's control.

A stopped Renode process immediately invalidates that session's debug ticket
and schedules cleanup under the twin lock. Output or cleanup from a replaced
session cannot alter its successor. A late detach callback gets a conflict and
cannot restart failed firmware. Renode cleanup awaits its background tasks and
closes console/monitor streams. The VS Code debugger watches its own ticket;
an invalid ticket ends only that session. Observation timeouts preserve a live
owner. Repeated failed observations end the session when the extension has also
observed its HTTP owner exit or be replaced. Late old polls cannot stop a newer
debugger session.

The exact-board native suite accepts `--simulator-recovery renode|http|all` for
simulator or both targets. `all` runs four cases: kill the owned Renode or HTTP
process during an upload, then kill each during real pending DAP memory reads.
Fault injection verifies PID and process creation identity; HTTP ownership must
belong to the current test host and report an active Windows job. RAM ranges
come from the exact descriptor. Request/fault timestamps must prove overlap.
Acceptance requires failed requests to settle, a responsive parent, closed
owned processes, rejected stale references and a fresh session reading the
expected device ID. Existing protected runtime identities must survive.

```powershell
python scripts/run_hardware_recovery_test.py --code <Code.exe> --workspace E:\pp-debug-acceptance\p --serial MC020093005RYN000804 --device PIC32CM5164JH01048 --suite board-debug --debug-target both --simulator-recovery all --report <fresh-report.json> --timeout 600
```

Use the prepared exact C0 fixture in the [shared debugger procedure](renode-debugger.md).
The boot prerequisite may be explicitly reused after a matching rebuild through
`--resume-report`; debugger and fault cases execute fresh. This audit does not
qualify every adapter capability or board/peripheral mode.

The [exact C0 recovery record](../../models/evidence/jh01-debug-simulator-recovery-2026-11-15.json)
retains fault/request timing, owned process identities, fresh DID reads,
implementation hashes and final board state. Broader adapter feature acceptance
remains on the saved board checklist.

References: Microsoft's [job-object lifetime contract](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects),
[extended limits](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_extended_limit_information)
and [process assignment](https://learn.microsoft.com/en-us/windows/win32/api/jobapi2/nf-jobapi2-assignprocesstojobobject).

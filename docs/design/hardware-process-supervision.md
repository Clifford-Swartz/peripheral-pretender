# Hardware worker ownership on Windows

PP runs the official MPLAB adapter in a private VS Code profile. The profile
still separates vendor configuration and diagnostic files. Process ownership
comes from an unnamed Windows job, implemented by
`vscode/hardware-worker/windows_job.py` and
`vscode/src/windows-hardware-job.ts`. Hardware startup and release no longer
scan `Win32_Process` through CIM.

The Python controller holds a non-inheritable job handle with
`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`. A bootstrap receives a separate inherited
handle, joins the job, closes that handle, then starts Code. Code cannot start
before bootstrap membership succeeds. The controller remains outside the job
so it can request termination and verify an empty job afterward. Ordinary
descendants inherit membership; nested jobs are covered by Windows' process
list and termination operations. See Microsoft's
[job ownership rules](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects),
[process list](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_basic_process_id_list),
and [job termination](https://learn.microsoft.com/en-us/windows/win32/api/jobapi2/nf-jobapi2-terminatejobobject).

Control uses bounded JSON frames on private stdio pipes. The existing worker
socket authentication remains in place. The worker's reported PID must be a
live Code process in this job. Snapshots check membership and read process
birth times from kernel handles without rounding through CIM timestamps.
The controller never accepts a PID-based termination command. Bootstrap handle
transfer uses Python's restricted
[`handle_list`](https://docs.python.org/3.12/library/subprocess.html#subprocess.STARTUPINFO).

Normal release terminates the job and waits for its process list to become
empty. After an unexpected controller exit, Windows closes its handle; PP then
performs bounded, read-only checks of recorded identities. A matching process
still alive, or an inspection error, stays unconfirmed until the wait expires.
Neither an access error nor an elapsed timeout counts as proof of death.
Unconfirmed cleanup leaves the hardware host blocked and the probe lease
reserved. A reused PID with another birth is never adopted or terminated.

`hardware_host.process_guard` reports the supervisor identity, observed process
count, stopped state and confirmation method. Trace mode also records member
identities. Unexpected-exit diagnostics include verification polls and the
first pending observations. A later hardware generation waits for release;
failed release cannot silently create another worker.

The runtime mechanism contains no board or device IDs. Its native board
acceptance is scoped to EV29G58A/PIC32CM5164JH01048 C0 and the reviewed MPLAB
installation. The process integration test uses benign Python trees and checks
foreign/stale identities, parent exit, controller crashes, EOF, cancellation
and quarantine on an unconfirmed live identity:

```powershell
node vscode/test/windows-hardware-job-unit.js
node vscode/test/hardware-host-unit.js
```

For the prepared exact-C0 fixture, native acceptance additionally uses
`run_hardware_recovery_test.py --suite board-debug --debug-target physical
--debug-recovery all --trace-backend --backend-log-level WARNING`. Every run
needs a fresh report path and exact probe selection. The supervisor fault case
checks real pending DAP reads, kernel identity guards, fresh DID recovery and
stale-session refusal. Physical AVR re-verification remains parked.

The outer acceptance runner and some independent diagnostic helpers still use
CIM. This change does not establish that every Windows observation path is
free of timeouts. Wider fault schedules, sustained soak tests, other vendor
versions and other physical targets remain separate qualification work.

## Process exit during identity inspection (2026-11-16)

A successful initial process-handle wait can race termination before a later
metadata query. The native churn probe reproduced `QueryFullProcessImageNameW`
errors 5 and 31 in this interval: the unchanged snapshot aborted 142 of 1692
observations. An independent exact-handle control confirmed exit for all 75
sampled metadata failures, including two that needed a subsequent wait.

After a metadata failure, identity inspection now waits at most 25ms on the
same already-open handle. Only `WAIT_OBJECT_0` permits an exited result.
Denied opens, live denied queries, timeouts and failed waits remain errors;
the original API/code is preserved with PID and wait-state context. The code
does not reopen the PID to establish exit. Microsoft's
[process termination contract](https://learn.microsoft.com/en-us/windows/win32/procthread/terminating-a-process)
and [wait API](https://learn.microsoft.com/en-us/windows/win32/api/synchapi/nf-synchapi-waitforsingleobject)
describe the signaled process object used for this confirmation.

The final-source holdout completed 1577 snapshots with no aborted observation.
It still encountered 149 real metadata-query failures; every one was followed
by a signaled state on that same handle. These deliberately stressed processes
do not measure the real workload's startup failure rate. Eleven handle tests
include forced exit/query races and live-denial/failed-wait controls. The wider
60-test Python gate, nine native job scenarios, six bridge test scripts and
18 bounded early-crash schedules pass. The native job test includes bounded
child churn and a missing-worker launch that must retain the command phase
and bootstrap traceback. API labels and bounded stderr now survive startup
errors without changing ownership or termination policy.

Four fresh unchanged-ELF EV29G58A hardware/Renode pairs pass. This proves the
reproduced metadata race is repaired on the reviewed environment. The earlier
generic physical-startup Access-denied error lacked API context, so its exact
cause remains unattributed. Wider startup reliability, other Windows/vendor
versions and full board qualification remain open. Evidence:
`models/evidence/jh01-process-identity-exit-race-2026-11-16.json`.

Run the focused handle controls with:

```powershell
python -m pytest tests/test_windows_job_identity.py
node vscode/test/windows-hardware-job-unit.js
```

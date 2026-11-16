# One engine for VS Code, CI and the AI assistant

Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).

The design (§1) requires the engine to work headless, with nothing essential living only in the
IDE. All three delivery channels therefore call the same code, `tools.pp.run()`, through one of
two stable interfaces. Neither of them talks to QEMU directly.

```
VS Code extension ──┐  py -m tools.pp run <elf> --json        (child process, JSON on stdout)
CI job ─────────────┤  py -m tools.pp run <elf> [--json]      (exit status = verdict)
AI assistant ───────┘  MCP twin_run / twin_machines           (py -m tools.pp_mcp, stdio)
                           │
                     tools.pp.run(RunOptions) ─► qemu-system-arm -M pic32cm-jh01-cpro ...
                           ▲  UART over loopback TCP, -d unimp,guest_errors log → model backlog
```

The contract is the JSON result, which is the same for the CLI and MCP: `exit_code`, `status`,
`firmware_exit`, `uart`, `unimplemented_summary`, `qemu_stderr_tail`, `duration_s`, plus the CLI
extras described in [README.md](README.md). Exit codes: `n` from `PP:EXIT n`, 124 timeout, 125 QEMU
ended first. Register metadata for presentation (offsets, reset values, access, docs links) comes
from the generated `devices/pic32cm5164jh01100.json`, keyed by the same lower-case instance names
and upper-case register names that the backlog uses.

## VS Code extension

The extension exists: `vscode/` (see its README and `docs/handoff.md`). It bundles the engine and
pp-qemu in a platform VSIX and shows the `tools.pp_web` board view in a panel. The **Run on Twin**
and **Debug on twin** designs below with `tools.pp run --json` are still the plan for test and
debug integration.

- **Run on twin** command or test-controller item: spawn `py -m tools.pp run <elf> --json` with
  `cwd` = workspace root and parse stdout. Show `uart` in an output channel and map `exit_code` to
  pass/fail (124 = timeout, 125 = error with `qemu_stderr_tail`). Render
  `unimplemented_summary.groups` as a tree or as Problems entries ("sercom4.CTRLB written 3x, not
  modelled"), linked to the register in the device JSON. For a live console, spawn without `--json`:
  stdout is then the raw transcript and the verdict arrives on stderr.
- **Debug on twin**: a background task starts the run paused with the gdbstub, then any GDB front end
  attaches with `gdb-multiarch`. The session keeps running after `PP:EXIT` until the debugger stops
  it. Register views read through the gdbstub, whose accesses carry `attrs.debug`, so reading SERCOM
  DATA does not pop the RX FIFO (design §5.7).

`.vscode/tasks.json`:

```jsonc
{
  "version": "2.0.0",
  "tasks": [{
    "label": "twin: start paused",
    "type": "process",
    "command": "py",
    "args": ["-m", "tools.pp", "run", "${workspaceFolder}/firmware/hello/build/pic32cm_jh01_cpro/hello.elf",
             "--gdb", "1234"],
    "options": { "cwd": "${workspaceFolder}" },
    "isBackground": true,
    "problemMatcher": {
      "owner": "pp",
      "pattern": { "regexp": "^\\[pp\\] never matches$" },
      "background": { "activeBegins": true,
                      "beginsPattern": "^\\[pp\\] QEMU is paused",
                      "endsPattern": "^\\[pp\\] QEMU is paused" }
    }
  }]
}
```

`.vscode/launch.json` (C/C++ extension, `cppdbg`):

```jsonc
{
  "version": "0.2.0",
  "configurations": [{
    "name": "hello on the twin",
    "type": "cppdbg",
    "request": "launch",
    "program": "${workspaceFolder}/firmware/hello/build/pic32cm_jh01_cpro/hello.elf",
    "cwd": "${workspaceFolder}",
    "MIMode": "gdb",
    "miDebuggerPath": "C:/msys64/ucrt64/bin/gdb-multiarch.exe",
    "miDebuggerServerAddress": "127.0.0.1:1234",
    "targetArchitecture": "arm",
    "stopAtConnect": true,
    "preLaunchTask": "twin: start paused"
  }]
}
```

`[pp] QEMU is paused` is printed just before QEMU starts. gdb's TCP auto-retry (on by default, 15 s)
covers the gap until the gdbstub listens. With Cortex-Debug, use `"type": "cortex-debug"`,
`"request": "attach"`, `"servertype": "external"`, `"gdbTarget": "127.0.0.1:1234"`,
`"gdbPath": "C:/msys64/ucrt64/bin/gdb-multiarch.exe"` and `"executable"` set to the ELF. Check both
snippets against the installed extension versions; they have not been run in VS Code yet.

## CI

The same command is the test step. Its exit status is the verdict, and the JSON is the artifact
that dashboards and the silicon harness diff against (`harness/hw_run.py` uses the same exit codes
and `uart` field):

```sh
py -m tools.pp run firmware/hello/build/pic32cm_jh01_cpro/hello.elf --icount 4 --timeout 60 --json > twin-hello.json
```

`--icount` makes guest time deterministic (instruction-count based, idle time skipped), so timing
does not depend on the CI machine's load. The container needs Python 3.10+, the pp-qemu build
(`PP_QEMU`) and, to build images, `arm-none-eabi-gcc`. A model-backlog gate, such as failing when
`unimplemented_summary.counts.guest_error` grows, is a few lines of `jq` over the JSON.

## AI assistant (MCP)

Register the stdio server once per workspace, e.g. `.vscode/mcp.json`:

```jsonc
{
  "servers": {
    "peripheral-pretender": {
      "type": "stdio",
      "command": "py",
      "args": ["-m", "tools.pp_mcp"],
      "env": { "PYTHONPATH": "${workspaceFolder}" }
    }
  }
}
```

The assistant calls `twin_machines` to see whether the board is in the QEMU build, then
`twin_run(elf_path, timeout_s, input_text, icount_shift)` after each build. It reads `exit_code` and
`uart` to judge the firmware, and `unimplemented_summary` to tell a firmware bug from a gap in the
twin. If the backlog names a register the firmware depends on, the result shows the gap, not the
firmware's behaviour. The server's instructions say this. Microchip's assistant, Claude Code (`claude
mcp add peripheral-pretender -- py -m tools.pp_mcp`) and any other MCP client get the same tools.

## Built-in assistant: shared interactive debugger

`vscode/src/agent/debugger.ts` adds `workspace_debug_*` tools to the existing
AgentChat workspace tools. These use the same VS Code debug session, C/C++
adapter and GDB connection as manual F5 controls. They do not run a second
debugger or replace the user's breakpoints.

The initial supported target is an Arm/AVR `twin` launch. The resolved
`cppdbg` session is marked `ppTwin.target = simulator`; unrelated MPLAB
hardware sessions are not controllable unless explicitly launched through
`workspace_debug_start_hardware`. The engine
supports additional CPU families, but this F5 launch path is not yet
qualified for them. Installed MPLAB features are inventoried separately
in `docs/research/mplab-vscode-inventory.json`.

Tools cover status/adapter inventory, launch, shared source breakpoints,
threads, bounded stack/scopes/variables, expression evaluation, variable
changes, memory reads, disassembly, pause/continue/step and debug termination.
Memory/disassembly/variable writes require advertised adapter capabilities.
Launch reports acceptance separately from an observed breakpoint stop.
The launch uses the existing ELF and suppresses implicit source saves;
build and save remain explicit actions. Ending debug normally resumes
the firmware outside GDB through the existing provider behavior.

Frame-dependent calls require both `session_id` and `stop_id` from status.
Both human and AI execution controls update the same stopped generation.
Old frame/variable references are rejected after either steps, and results
are discarded if execution changes while a request is in flight. Variable
and stack outputs are bounded even when an adapter ignores paging.
Memory reads retain unreadable-byte information and never pad with zeros.
Expression evaluation is treated as a change because target-side effects
are possible; debugger console commands are refused. Read-only workspace
tool permissions match both tool names and qualified names.

Validation: `npm run compile`, `node test/debugger-unit.js`, and the real
VS Code harness `test/debugger-suite.js`. The latter runs in a fresh test
profile with the C/C++ extension installed and an explicitly configured
Python, GDB and QEMU. It accepts `PP_DEBUG_TEST_PROGRAM` (fresh ELF),
`PP_DEBUG_TEST_PYTHON`, `PP_DEBUG_TEST_GDB`, and `PP_DEBUG_TEST_RESULT`.
Development checkout tests must set `PP_QEMU` or `PP_PACKS` so the engine
can locate the existing simulator binary.

Build the test ELF from this checkout, for example from `firmware/hello`:

```
make BOARD=pic32cm_mc00_cpro APP=blinky BUILD=build/debugger-verification-o0 "CFLAGS=-mcpu=cortex-m0plus -mthumb -std=gnu11 -O0 -g3 -ffunction-sections -fdata-sections -Wall -Wextra -MMD -MP" build/debugger-verification-o0/blinky.elf
```

Use the separate `-O0` debug ELF for variable-write verification: optimized
locals can be readable but unwritable even when the adapter supports writes.
Set `PP_DEBUG_TEST_PROGRAM` to that ELF. Then launch VS Code with this extension's development path and
`--extensionTestsPath=.../vscode/test/debugger-suite.js`. A stale ELF can
point at another checkout in its DWARF source paths; the workspace path
guard intentionally refuses those source edits/breakpoint operations.

The live test stops at main, reads locals and nested CPU registers,
evaluates an expression, checks shared breakpoint add/remove, steps through
both the chat tools and a manual DAP request, and rejects the old tokens.
Adapter-supported variable write/readback, memory and disassembly are also
tested. All actions target the isolated simulator, never the connected kit.

MPLAB reuse findings: the installed official extensions already supply the
hardware debugger, MCC, Data Visualizer, toolchains and project import.
The installed preview MPLAB MCP Tools extension documents project/build,
hardware discovery/programming, MCC components/symbols and code generation,
with Harmony/Cortex-32/peripheral-only scope and no TrustZone support.
The built-in chat now activates that installed extension and connects to its
local Streamable HTTP endpoint alongside the stdio bench tools. Application
settings `peripheralPretender.agent.mplab.enabled` (default true) and
`peripheralPretender.agent.mplab.url` (default `http://127.0.0.1:7777/mcp`)
control this connection. If the vendor server is stopped, use its Start MCP
Server command. If its port changed, update the PP URL. Vendor connection
failure reports a notice without disabling bench tools.

The HTTP client supports JSON/SSE responses, protocol/session headers,
timeouts, cancellation and bounded response sizes. It only accepts local
HTTP URLs without embedded credentials, refuses redirects, does not retry
mutations, and does not advertise roots or persistent subscriptions.
Project/configuration inspection is read-only. Builds and MCC changes use
existing chat change approvals. Physical programming requires its own
approval even with Allow changes enabled; the chat is instructed to require
an explicit programming request. PP's explicit hardware debug launch also
requires its own approval even when Allow changes is enabled.

Validation: `node test/mcp-http-unit.js` and `node test/mplab-chat-unit.js`
cover transport, combined discovery, optional vendor failure and approvals.
The live `test/mplab-suite.js` activated the official extension, discovered
all nine tools, and called project info in an isolated VS Code profile.
The empty fixture correctly reported no MPLAB project. This verifies actual
vendor discovery/error propagation, not successful builds, MCC generation,
hardware programming, or full MPLAB parity. No hardware writes occurred.
Set `PP_MPLAB_TEST_RESULT` for a JSON report. Use a separate fixture workspace
and profile because vendor activation can create assistant configuration files.

For the stronger live build test, set `PP_MPLAB_TEST_BUILD=1` and open an
isolated copy of the rotary/OLED Harmony project, imported with the installed
official importer. The original project requests XC32 4.60; the tested copy
uses the installed XC32 4.45. Include Ninja on the test process PATH, use a
short fixture path (the generated XC32 object paths can exceed Windows path
limits), and disable unrelated automatic CMake configuration in the test
profile. The harness waits for compiler registration and background tasks to
settle before invoking the vendor build tool.

The build mode tests the real agent loop with a local deterministic model
fixture (no external LLM), official MCP project inspection and build, and
checks the resulting Arm ELF. Set `PP_MPLAB_TEST_NEGATIVE=1` to also test
compiler failure and recovery. This requires a `PP-TEST-FIXTURE` file in the
parent of the project workspace containing `isolated MPLAB bridge test`.
Only that fixture's `../src/main.c` receives a temporary `#error`, and its
original bytes are restored in a finally block before rebuilding. Both the
successful and failing builds are checked through the chat loop, including
the failure indicator shown to the chat UI.

Observed vendor limitations: its build tool subscribes to the next task
completion rather than identifying the requested build, so a background
configuration task can supply the result. An unavailable compiler can leave
the request pending. Compiler diagnostics can lag the build result: the
first immediate query reported zero errors, while a subsequent query returned
the exact injected compiler error with its source file. Do not treat an
immediate empty diagnostics response as proof that compilation had no errors.
The expanded live run verified successful and failed chat builds, the exact
compiler diagnostic, restored-source rebuild, and a valid 160404-byte Arm ELF.
It does not qualify MCC generation or physical programming.

### PP-owned build completion and firmware recovery

The built-in chat now intercepts `mcp__mplab__mplab_build_project` and uses
the installed official `MPLAB-CMake` task provider through `MplabBuild`.
It selects one debug build by project/configuration, executes that exact
task, and accepts completion only from the returned `TaskExecution`.
Unrelated task events cannot supply its exit code. Ambiguous selection,
unsaved project buffers and missing completion are reported as errors.
Cancellation/timeout terminates only the task launched by the chat; even
a task whose launch resolves after cancellation is terminated.

The returned JSON contains status, exit code and a bounded workspace
diagnostics snapshot after a short settling period. Diagnostic buttons in
the chat open the native source editor at the reported line through the
existing trusted-workspace/realpath checks. Diagnostics can include existing
workspace errors and are not themselves evidence of artifact freshness.
The agent retry guard now permits an identical build after a successful save
of an actual editor change, while no-op saves do not unlock repeated failures.

Regression tests: `node test/mplab-build-unit.js`,
`node test/build-retry-unit.js`, and `node test/mplab-chat-unit.js`.
For the real extension-host harness, set `PP_MPLAB_TEST_OWNED=1` and
`PP_MPLAB_TEST_LOOP=1` in addition to the build/negative test settings.
`PP_MPLAB_TEST_PROJECT_DIR` and `PP_MPLAB_TEST_SOURCE` select the isolated
fixture's project/source paths. Put source inside the single open workspace;
the installed vendor MCP rejects multiple workspace folders. Configure
`PP_DEBUG_TEST_PYTHON`, `PP_DEBUG_TEST_GDB`, `PP_QEMU` and `PP_TWIN_ENGINE=qemu`
for simulator verification. The harness uses a local deterministic model
fixture, actual editor tools, the actual MPLAB task provider and GDB/QEMU.
It injected a compile error, saved, observed the diagnostic, fixed/saved,
rebuilt successfully and observed main in the simulator debugger. Original
source bytes were restored. It does not test an external model's decisions.

`scripts/verify_mplab_oled.py ELF REPORT.json` then runs that rebuilt ELF on
an isolated QEMU MC00 board with Rotary G/OLED B attached. It checks nonblank
display output, three detents producing angle 36, and push-to-reset restoring
the initial framebuffer exactly; UART records 0, 12, 24, 36, 0. It saves
frame hashes, the ELF hash, and enlarged PNGs of initial/rotated/reset frames.
This verifies modeled board behavior, not physical hardware or MCC generation.

### MCC symbol configuration and generation

`agent/mcc.ts` wraps MCC symbol writes with actual readback. A write is
verified only when all requested values match; missing or contradictory
readback remains an error. Symbol `get` calls are read-only; writes retain
the existing chat change permissions. The generation wrapper reports
`REQUESTED` with `completed:false` because the official tool returns
`Generation invoked` before generated files are written. The chat must
inspect the affected source and build configuration before claiming completion.

`node test/mcc-unit.js` checks readback mismatch/failure and asynchronous
generation semantics. `test/mcc-suite.js` exercises the actual installed
official MCC service through MCP and these wrappers. Use a single, isolated
copied Harmony workspace and `PP_MCC_TEST_RESULT`; set
`PP_MCC_TEST_MUTATE=1` only for that disposable fixture. The test inspects the
device pin map, configures PA00 as GPIO/Out with a named alias, verifies the
readback, requests generation, waits for the named GPIO in generated source,
and invokes the official compiler through PP's exact-task build tracker.
`PP_MCC_TEST_PIN_NAME` can provide a fresh alias to distinguish a new generation
from existing output. `PP_MCC_TEST_BUILD_CONFIGURATION` selects the generated
target; the tested target is `mcc_default` with a separate generated-only
source set and the generated configuration/device-pack include directories.
Mutation mode requires a parent `PP-TEST-FIXTURE` file containing
`isolated MCC bridge test` before starting the test.

The installed MCC created a new configuration rather than migrating the
legacy MPLAB X configuration. Its default integration appended sources to
the old file set without the necessary include paths. The isolated fixture
therefore uses its own generated-only configuration; migration/merging of
existing handwritten firmware is not automated or qualified by this test.
The original project is untouched. MCC exposed five loaded components and
seven virtual configuration views; the views are not extra loaded modules.

`scripts/verify_mcc_gpio.py ELF REPORT.json` boots the generated ELF in the
isolated MC00 QEMU model and reads `GROUP[0].PORT_DIR` at `0x41000000`
(from the PIC32CM1216MC00048 device header). The runtime check verified bit 0
set, confirming PA00 is an output after generated initialization. Reports
record the actual ELF hash. This qualifies this GPIO configuration/generation/
build/simulation path, not physical pins or every MCC peripheral.

### Integrating generated code with an existing application

The chat exposes `workspace_mcc_preview` and `workspace_mcc_apply`. Supply
the `.vscode/*.mplab.json` path, the generated `src/config/<configuration>`
directory, explicit handwritten application source files, an existing source
configuration and a different target name. Preview reports application
hashes, generated file counts, the output ELF path, native build task path,
document version and a source/task snapshot `plan_id`.

Apply requires that exact version/plan. It creates or updates only its
separate target, toolchain group, source set and native MPLAB task. It leaves
all other configurations/groups/source sets/tasks intact. The generated
example `main.c` is excluded; selected handwritten files are referenced
without rewriting them. Generated configuration and device-pack headers,
sources and the single linker script form the new source set and include
paths. A mismatched device pack, target-name collision, shared integration
names, symbolic links, custom linker-script settings or stale snapshots
refuse integration. The current implementation accepts JSON project/tasks
files; unsupported syntax fails during preview without editing files.

The project and task edits are undoable; save both the project and returned
`tasks_path` explicitly before building. Existing targets can be integrated
again after later MCC generations without accumulating duplicate entries.
The installed MPLAB provider caches new configurations. PP now uses the
official exported CorePlugin `getService('Project Service')` API and the
selected project's `refresh()` method after saving its JSON and before builds.
This rereads the saved model and fires the provider's update events without
reloading the window. Dirty project buffers are never refreshed from disk.
Only one matching project inside the workspace is refreshed. Unsupported
extension versions retain an explicit fallback diagnostic.
Native configured tasks have VS Code source `Workspace`; PP now matches
them by their MPLAB project path rather than mistaking that source label
for a different project.
Refreshing can expose identical configured/provider task entries. PP collapses
only identical definitions in the same scope/source, preferring a resolved
execution; conflicting task definitions remain ambiguous.

`node test/mcc-project-unit.js` checks preservation, source snapshots,
idempotency, native tasks, collisions and device compatibility. The real
`test/mcc-integration-suite.js` uses the fixture marker and
`PP_MCC_TEST_TARGET_CONFIGURATION`/`PP_MCC_TEST_RESULT`, and exercises the
actual preview/apply/save/build path. The rotary application's original
bytes and source configuration were unchanged. PA15's existing LED alias
was supplied through MCC so the original application's `LED_Set/Clear`
calls remained compatible. Its new `mcc_rotary_ready` target compiled with
XC32; QEMU verification showed OLED angles 0, 12, 24, 36 and reset to the
identical initial frame, while the added PA00 output bit was also verified.

This qualifies generated-code build integration with the tested existing
application, not automatic migration of every old MCC pin/clock setting.
Those settings still require inspection, readback and behavioral checks.

`node test/mplab-refresh-unit.js` verifies saved-project selection, dirty
buffer refusal and missing API behavior. The live integration harness created
the previously nonexistent `mcc_rotary_hot` configuration, applied and saved
its project/task edits, refreshed through the exported service and built it
successfully in the same extension-host session without a window reload.
The resulting ELF also passed the rotary/OLED 0-to-36-to-reset simulation.
`test/mplab-refresh-suite.js` records exported service capabilities for diagnosis.

### Acceptance pass

`test/acceptance-suite.js` exercises the actual `AgentChat` host and its native
webview with stdio bench MCP, official HTTP MPLAB MCP, source editing, the
compiler and GDB/QEMU. A local scripted provider covers repeated MCC generation,
idempotent integration, same-session build, an injected compiler error and
diagnostic, saved-source repair/rebuild, observed main, chat history serialization
and panel reopen, approval denial, pending-approval cancellation and streaming
cancellation. Test persistence uses a file-backed Memento-compatible fixture;
this does not qualify every VS Code storage/restart behavior.

Set `PP_ACCEPTANCE_RESULT`, `PP_DEBUG_TEST_PYTHON`, `PP_DEBUG_TEST_GDB`, `PP_QEMU`
and `PP_TWIN_ENGINE=qemu` in an isolated marked MCC workspace/profile. The
harness refuses a workspace without the existing MCC test marker. Its scripts
restore application bytes on failure and never program hardware. The native
webview's ready event is observed; screenshot/pixel-level appearance is not
validated by this harness.

The live-model run reused the explicitly authorized JAC OpenRouter connection
through `test/openrouter-acceptance-proxy.js`. The proxy reads the existing
connection in memory, binds only loopback, forwards to the fixed OpenRouter
endpoint, limits requests/output and never writes or logs the key. It was
stopped after the run. `PP_LIVE_ENDPOINT`/`PP_LIVE_MODEL` enable this mode.
The actual last-used model, `deepseek/deepseek-v4.1-flash-1017`, completed
31 tool calls: inspection, verified GPIO change, actual generated-source
inspection, fresh target integration/save/build, observed main and debug stop.
Live test permissions exclude device programming and arbitrary task execution.
The generated application remained unchanged and the live-model ELF passed
rotary/OLED and GPIO runtime checks. This is evidence from one live-model
scenario, not a guarantee of every model or prompt.

`test/host-cancel-suite.js` starts two controlled native Python process tasks
and cancels only the chat-owned task. It preserves the manual task and checks
actual task-end status. Seed its two process task definitions before launching
the disposable host and set `PP_CANCEL_TASKS_BACKUP`/`PP_CANCEL_RESULT`; the
original task file is restored. The measured cancellation completed under
300 ms. `test/workspace-task-unit.js` also covers fast completion, late launch
and event-order races. Task identity now remains tracked until observed end;
stopping during discovery/launch cannot leave an unowned running task.

The pass found and fixed an overbroad dirty-buffer build guard: unsaved native
C/C++/assembly inputs, project/task files, makefiles, linker scripts and CMake
configuration still block builds. Unrelated editor settings/prose are left
unsaved and reported in `unsaved_other_files` instead of blocking compilation.
Custom generator scripts and other build systems are outside this classification.

Acceptance results for this pass: the scripted native-host scenario and the
31-call live-model scenario passed. Both resulting ELFs passed the rotary/OLED
runtime check; the live-model ELF also passed the PA00 direction-register check.
The targeted MCP/native PCB/probe/routed-simulation Python set passed 32 tests
with the existing QEMU pack configured. Focused Renode OLED and Renode/QEMU
OLED-agreement cases also passed. The legacy QEMU bench test now pins its
intended engine and waits for actual HTTP readiness rather than only the
engine discovery file, preserving the application's Renode default.
These results do not qualify physical programming, all devices/peripherals,
manufacturing, or the visual layout at every window size.

### Shared physical debugging

`workspace_debug_start_hardware` launches the installed official
`microchip.mplab-core-da` adapter with an existing workspace Arm/AVR ELF,
literal device name, tool name, exact probe serial and interface. This
programs/resets real hardware and requires a separate chat approval even
with Allow changes enabled. It does not replace an active debug session,
save source implicitly, or take over unrelated manual hardware sessions.
PP marks its launch `ppHardware.target = physical`; status labels physical
and simulator sessions separately. The same bounded stack/scopes/registers,
memory, disassembly and execution tools then apply to either target.

The human and chat share the native VS Code session and breakpoints.
Either stepping invalidates old stop/frame/variable tokens. Source stepping
on hardware can require an available breakpoint slot; errors propagate
without claiming progress. `debug_control` accepts `granularity: instruction`
for a supported stepping adapter. Disconnect/run/reset behavior belongs to
the vendor adapter rather than being assumed from the simulator.

`vscode/test/hardware-debug-suite.js` is an opt-in physical acceptance test.
Launch it as the extension test suite in a fresh VS Code test profile with
the official MPLAB adapter installed, this checkout open, and:

```
PP_HARDWARE_ALLOW_PROGRAM=AVR64EA48
PP_HARDWARE_SERIAL=<exact connected PKOB nano serial>
PP_HARDWARE_PROGRAM=<absolute firmware/avr-hello/build/hello.elf>
PP_HARDWARE_RESULT=<absolute result JSON>
```

Build the ELF using `make -C firmware/avr-hello APP=hello`. The test programs
the board, observes entry halt, reads CPU registers, source-steps, hits the
shared `hello.c:75` source breakpoint, checks manual-step invalidation,
reads memory/disassembly, instruction-steps, resumes and disconnects.
Physical AVR64EA48/PKOB nano acceptance passed with XC8 4.00 firmware and
MPLAB Debug Adapter 2.2.0. A first run exposed source-step breakpoint-slot
exhaustion; instruction stepping succeeded. Disassembly retains vendor
`invalid` entries rather than filling them with invented instructions.
Other targets and a live-model hardware conversation are not qualified by
this deterministic tool-bridge test. Unit tests cover hardware selection,
unrelated-session isolation, capability checks and launch approval.

### Live AI hardware failure/recovery acceptance

`vscode/test/hardware-chat-suite.js` runs the production AgentChat loop and
native webview against an explicitly configured real model. It uses the
official MPLAB DAP adapter and the physical AVR64EA48 Nano. Its empty MCP
catalog only avoids starting an unrelated simulated bench; all build,
editing, hardware debug and file-reading actions use production workspace
tools. A fixture guard restricts edits to `main.c`, execution to the two
named fixture tasks, and programming to the exact authorized device/probe/ELF.
The original demos and firmware projects are untouched.

Prepare a fresh isolated workspace with Python 3.12 and pyserial installed:

```powershell
python scripts/prepare_hardware_chat_fixture.py E:/pp-hardware-test/p --serial <exact-probe-serial>
```

Preparation does not access hardware. `--reset` explicitly restores the bug
and named tasks in an existing marked fixture. It refuses other nonempty
directories. Optional `--compiler` and `--pack` select installed AVR tools.
Templates are under `vscode/test/fixtures/hardware-chat`. The firmware
intentionally adds sample count and gain instead of multiplying them.
The build task records compiler status/source and ELF hashes; the serial
task selects the exact USB probe serial, opens its COM port at 115200,
publishes readiness, and records actual UART bytes and firmware exit code.
The unoptimized debug fixture emits a delay-header warning; timing is not
part of this acceptance.

Launch the suite in a disposable VS Code test profile with the isolated
fixture open, the official MPLAB adapter installed, and:

```
PP_HARDWARE_ALLOW_PROGRAM=AVR64EA48
PP_HARDWARE_SERIAL=<exact probe serial>
PP_HARDWARE_RESULT=<absolute report JSON>
PP_LIVE_ENDPOINT=<authorized model endpoint>
PP_LIVE_MODEL=<configured model>
```

The suite permits the already-authorized fixture/board actions and records
the actual permission events. It requires wrong-value inspection before
allowing a source edit, two hardware debug launches, a diagnostic breakpoint,
corrected-value inspection, changed source, expected-value inspection before
and after the fix, and the model reading
the physical UART PASS/exit-zero evidence. It checks debugger disconnection.
It does not substitute scripted tool calls for model decisions.

Live OpenRouter/DeepSeek acceptance passed: the model observed 10 versus
expected 21, changed `value + factor` to `value * factor`, rebuilt/reflashed,
observed 21 on silicon, and read `observed=0x15 expected=0x15 PASS` plus
`PP:EXIT 0` from COM8. The run needed a conversation resume after its
50-request proxy cap, following real retries; it was not one uninterrupted
turn. `PP_HARDWARE_RESUME_FROM=<prior report>` loads the same fixture's saved
chat history and evidence to finish verification after an interrupted run.
Historical errors remain recorded separately from current-turn success.
The optional credential-isolating proxy now accepts a bounded
`PP_PROXY_MAX_REQUESTS` (1..200, default 50); use 100 for this longer test.
It reads the existing authorized JAC connection in memory and never stores
the key in fixture settings, history or reports.

The pass exposed breakpoint-slot exhaustion when a user source breakpoint
preceded MPLAB's temporary entry breakpoint. Launch to entry first, then
install the diagnostic breakpoint; remove it before reflash. PP's failed
launch/control retry guard now resets after a successful breakpoint change,
but not a failed one (`test/debug-retry-unit.js`). Missing `stop_id` errors
now explicitly identify the required token; continue omits step granularity.
The model needed retries around these controls. This demonstrates one live
AVR failure/recovery case, not broad unattended hardware-debug reliability.

### Hardware workflow reliability

Prefer `workspace_debug_resume` for continuing a stopped target. Its schema
requires both `session_id` and `stop_id`, avoiding the conditional token
requirement in the lower-level `debug_control` tool. Optional
`wait_for_stop_ms` (0..30000) waits for a newer observed stop; zero leaves
firmware running for serial capture. `workspace_debug_wait` waits without
changing execution and can exclude an earlier generation with
`after_stop_id`. Check `observed_stop` and `timed_out`: a timeout never
counts as a breakpoint hit and returns no `current_stop` token. A targeted
wait returns the requested session's stop even if the human changes the
active UI session while waiting.

Status and execution results include `current_stop` when applicable and
order the active session before ended sessions. Manual steps still invalidate
old tokens. Hardware launch supports explicit `stop_on_entry=false` for
running to existing breakpoints; the default remains entry halt, which can
need a spare hardware breakpoint slot. The chat system describes the entry
breakpoint sequence and recommends the explicit resume/wait tools.

Set `PP_HARDWARE_STRICT=1` for a fresh acceptance run. Strict mode disallows
conversation resume, requires exactly one user request and rejects any
failed tool call, in addition to actual wrong/fixed values, two hardware
launches, UART proof and final disconnection. Use a fresh fixture path and
VS Code test profile for each trial. The checker compares source hashes and
runtime results, allowing equivalent fixes such as an explicit `uint8_t`
cast. The previous syntax-specific assertion incorrectly rejected such a
valid fix; that failed report and its runtime revalidation are retained.

Unit checks cover fresh-token resume, old-token rejection, wait timeouts,
session targeting during UI focus changes, entry-halt configuration, and
retry invalidation for both resume and lower-level control.

Two consecutive strict live-model trials passed from separate fresh
workspaces and VS Code profiles using the corrected checker: 33 and 36
tool calls, zero failed tool calls, one user request each, and no resume.
Both observed 10 before editing and 21 after rebuilding/reflashing, read
physical COM8 PASS/exit-zero output, and disconnected the debugger.
This qualifies repeatability for this AVR arithmetic fixture with the
configured DeepSeek model, not arbitrary firmware or all supported devices.

### Additional hardware scenarios

The same fixture preparer and live-chat suite accept `--scenario adc-average`
(default: `arithmetic`). Scenario specifications and expected debug/UART
evidence live in `vscode/test/hardware-scenarios.json`; the fixture records
its selected scenario. The debugger-value reader handles Microchip's
character-prefixed byte values and wider hexadecimal/decimal values.
`node vscode/test/hardware-values-unit.js` checks those actual formats.

The averaging scenario processes synthetic 12-bit ADC sample values on the
real MCU. A narrow accumulator makes 32 samples of 3000 average to 952.
The live model must observe this at the diagnostic breakpoint before
editing. After its fix, the primary diagnostic must read 3000, and actual
UART must pass all four batches: 1000 x 16, 3000 x 32, 4095 x 32 and 0 x 32.
The harness checks every expected UART line as well as exit zero, two
hardware launches, changed source, and before/after expected-value reads.
This exercises sample-processing arithmetic; it does not measure analog
ADC accuracy, noise, sampling timing or interrupt behavior.

Strict live-model averaging acceptance passed in one request: 38 tool calls,
zero failed tools and no resume. The model observed 952 versus expected
3000, widened the accumulator from `uint16_t` to `uint32_t`, rebuilt and
reflashed, observed 3000, read all four physical UART PASS cases and exit
zero, then disconnected. Its additional narrowing cast on the return value
was accepted; the vectors, expected values and reporting logic were preserved.

### Broader stress pass

The broad Python baseline covered MCP, web/circuit/PCB, board simulation and
bench drivers. Latest results are assembled per case from that baseline and
targeted reruns, rather than presented as one fresh full-suite run. The pass
also runs every `vscode/test/*unit.js` suite and native physical recovery
checks. Artifacts and unresolved failures are recorded separately.

`debug_snapshot` now provides a consistent stack, scopes, bounded variables
and optional expressions in one stop generation. Any manual execution change
invalidates the entire result. An unsupported expression returns an explicit
error for that expression while retaining valid locals. AVR's vendor adapter
can resolve simple symbols while rejecting arithmetic expressions; those
errors are not converted into values. Pause discovers the sole live thread
if a free-running launch has never halted; multiple threads still require an
explicit choice. Unit and physical checks cover this previously failing case.

The agent's tool-round budget is configurable with
`peripheralPretender.agent.maxToolRounds` (default 80, settings range 10..200).
Exhaustion emits `tool_budget_exhausted` and an incomplete-work notice. The
ordinary-language hardware test hit the former 50-round limit during its
verification sequence. `PP_HARDWARE_PROMPT_MODE=ordinary` uses a short user
request and project connection/task information instead of prescribing the
debugging sequence. The averaging checker accepts actual accumulator/length
locals as evidence as well as the dedicated global `observed`. It retains
separate strict-clean and functional-completion results; a recovered workflow
is not relabeled as a zero-error run.

The development bundle held an ARM QEMU built before patch 0143 even though
the checked-in source already contained the shared-SPI fix. Two Clicks on one
SERCOM stopped that binary with a duplicate chip-select error. The local
bundle was refreshed from the matching committed 143-patch build, with the
old binary/manifest retained in the test artifacts. The product-board runtime
then passed. No published VSIX or release archive was replaced. The release
smoke now checks an identity-tagged bare MC00 with both SPI Clicks through
QMP; it reproduces the old failure and passes on the refreshed portable build.

Renode monitor exchanges now have a deadline and reject reuse after timeout
or cancellation, preventing a late reply from becoming another command's
result. Timeout reports a connection error with a restart instruction. The
13 Click-panel tests pass, and dedicated stalled/cancelled-stream tests check
the failure boundary. QEMU recorder/co-simulation tests explicitly select
QEMU rather than depending on the product's Renode default. Schematic and
component-provenance assertions now reflect current pin visibility and the
reviewed prototype selections. Unarchived web-reviewed datasheets retain an
explicit provenance record, not an invented PDF checksum.

`vscode/test/hardware-recovery-suite.js` tests invalid images, active-session
protection, stale tokens after manual execution, honest wait timeouts, pause,
unsupported-expression recovery and RAM values against debugger expressions.
`scripts/run_hardware_recovery_test.py` supplies an external timeout because
a vendor backend crash can block its extension host, including in-host timers.
It generates a private profile, disables extension auto-updates there and
cleans up only that profile's processes. `--skip-backend-crash` runs the basic
matrix without rapid reconnect or backend termination. The watchdog's timeout
and ownership boundaries are unit-tested; the basic native path is tested.

Open findings: immediate probe reconnect failed in one native trial; automatic
recovery after killing the owned vendor backend was not demonstrated and the
test host required external cleanup. The ordinary chat completed a fix and
physical UART proof in one request with recoveries, but failed the strict
zero-error criterion. Physical USB unplug, sampling/interrupt timing and
analog hardware qualification are not covered by this stress pass.

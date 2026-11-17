# Peripheral Pretender

The extension now opens **Circuit**, **PCB**, and **Simulation** as independent
native VS Code editors. Use **Twin: Open Circuit**, **Twin: Open PCB**, or
**Twin: Open Simulation** from the Command Palette. Each window's view selector
focuses another workspace; **Open beside…** opens it in a neighboring editor
group. Drag editor tabs and dividers to arrange the workspace. Reopening a view
reuses it. Closing a design editor leaves the shared engine and firmware running;
**Twin: Stop** explicitly stops the engine. VS Code restores serialized editors.

**Twin: Open Code** opens a source/header picker and uses the native text editor.
The editor-title split action **Twin: Open Workspace Beside…** is also available
from normal source editors. **Twin: Open AI Assistant** opens a separate dockable
chat editor, also available from the workspace selectors.

## AI Assistant

Open **Twin: Open AI Assistant**. If no OpenRouter key is saved, the welcome screen
shows **Connect OpenRouter**: click it, paste your key in the secure field, then
choose a model. The model button opens a searchable dropdown directly underneath
it, without moving selection to VS Code's Command Palette. **Frontier picks**
lead with a top tool-capable model from each major lab, ranked using live catalog
benchmarks and release dates. Switching keeps your saved key; the full catalog remains
available. Settings keeps advanced provider options; local compatible endpoints
also load their `/models` catalog.
API keys stay in VS Code SecretStorage, scoped to that endpoint.
The selected provider receives your prompts and the project/tool content the
agent reads. No JAC desktop configuration or credentials are imported.

AI Assistant streams replies and uses the extension's real local MCP tools against the
active bench: inspect components and model coverage, edit circuits, place and
route PCBs, run checks, export manufacturing ZIPs, and control simulated firmware.
It can also read/create/edit project source and headers, open native editors,
save files, inspect diagnostics, and launch existing VS Code build tasks.
File tools are restricted to open project folders. Edits respect document
versions and use VS Code undo; replacements remain unsaved until explicitly saved.
New-file creation uses VS Code's file-edit operation; inspect the returned dirty state.

Reads run directly; changes present **Allow / Deny** cards. **Allow project
changes this reply** skips those cards for that reply; build tasks still require
approval. **Stop** cancels streaming, pending approvals, the MCP connection,
and any build task started by this chat. Already completed changes remain.
Closing Chat preserves the bench. The workspace keeps its conversation across
reloads; **New chat** clears it. Configure a provider before using live AI;
the integration suite uses a deterministic local provider with real MCP calls.

This first harness adapts JAC Workbench's MIT-licensed agent loop and stdio MCP
client. It does not yet import desktop voice, session management, or additional
MCP servers. Physical programming/debugging is available through the installed
official MPLAB Debug Adapter, with a separate approval for the exact device,
probe serial and ELF. Existing model-coverage and manufacturing-validation limits
still apply.

PP starts MPLAB in a private VS Code helper profile for each hardware session.
Firmware, source breakpoints, stepping and inspection remain in the main window;
PP connects directly to the official backend's DAP server. A blocked or crashed
vendor helper is supervised independently, and stopped-generation tokens prevent
inspection of an earlier session. Reconnect waits for verified process cleanup;
failed cleanup keeps the probe reserved. A crash does not automatically reflash
the board: the next authorized launch creates a fresh helper. The helper uses
the installed MPLAB extensions and device packs; it can open a separate VS Code
window. Windows recovery is physically tested on the AVR64EA48 Curiosity Nano.

`workspace_debug_control` also accepts `action: "detach"` for a live owned
hardware session whose adapter advertises `supportTerminateDebuggee`. It sends
`disconnect` with `terminateDebuggee: false`, then requires an ended frontend
session and a verified idle, empty owned worker job. The result leaves target
execution unverified until independently observed. The separate
`prepare_firmware_release_fixture.py` → `run_release_reference.py` →
`run_hardware_recovery_test.py --suite board-release` acceptance workflow proves
fresh UART challenge/progress after release on one exact PIC32CM JH01 C0 board
on Windows. It does not attest physical probe removal, cleared core-debug state,
or the NVM timing behavior after release. See
[`docs/design/board-qualification.md`](../docs/design/board-qualification.md).

Saved firmware recipes can opt into `acquisition` with `debugger: "attached"`
or `"released"`, a challenge `echo_prefix`, host `delay_ms` and Renode
`simulation_delay_ms`. PP uses one fresh 32-hex-byte nonce plus newline per
paired run, retains transmission receipts and checks the exact echo. Released
acquisition arms transmission only after verified owned-job release; it cannot
request later debugger expressions. Default recipes keep the existing capture
sequence. `prepare_firmware_acquisition_fixture.py` generates the reviewed C0
attached/released pair for the ordinary saved-suite tools, including evidence
validation during fresh-host resumption. See the qualification guide for the
schema, local Windows commands and remaining qualification limits.

New acquisition fixtures save a **PP qualification freeze** task and require
`.pp/qualification-freeze.json`. The repository command
`scripts/freeze_firmware_acquisition.py WORKSPACE` creates immutable source/ELF
artifacts and publishes their pointer; `--check` validates it without probe I/O.
The native harness checks before opening Code. PP binds its hash into approval
and checks after build and immediately before programming. Refresh changed
frozen inputs; old evidence is retained. This requires the matching source
checkout. See the qualification guide for process guards and scope limits.

For repeatable hardware acceptance, prepare an isolated fixture with
`scripts/prepare_hardware_chat_fixture.py`, then run
`scripts/run_hardware_recovery_test.py --help`. Its default fault kills only
the fixture helper's vendor backend; `--fault worker` kills the helper host
itself and checks recovery of its orphaned backend. The runner requires the
fixture marker, an exact probe serial and a fresh report path. Unit checks run
with `node test/hardware-host-unit.js` and `node test/debugger-unit.js` here.

PP's chat can now create the verification setup from an open project. It
discovers saved `*.mplab.json` configurations (or declared hardware launch
configurations), the official build tasks, ELF paths, connected MPLAB probes,
kit target devices/interfaces and matching USB serial ports. Legacy MPLAB X
`.X` projects should first be imported using the official MPLAB importer.

Use `workspace_firmware_discover`, then `workspace_firmware_setup_preview` with
the expected lines and completion marker from the user or an existing test
specification. Only unique compatible choices are selected automatically;
configuration/task/probe IDs resolve other cases. The preview shows the exact
project, task, device, probe, UART and recipe. `workspace_firmware_setup_apply`
creates an undoable unsaved editor change; save its `config_path` explicitly.
Setup does not program the board. Changed metadata/tasks, manual recipe edits,
incompatible known kit targets and disappeared/ambiguous UARTs are refused.

The saved `build_task_id` distinguishes native tasks that share a display label.
The same ID appears in `workspace_list_tasks` and can also be passed to
`workspace_run_task`. Rediscover the setup when moving a project or changing its
target/output/task. Correctness expectations are explicit; observed output is
not automatically turned into a passing specification.
Saved-recipe planning activates the official MPLAB task provider and waits for
the exact task after reopening VS Code; probe discovery is not required again.
Verification waits up to 30 seconds for another project task to finish, then
rechecks the saved edits and approved plan before building.

For the same test on the twin and silicon, add this optional field once to the
saved recipe, or pass it to `workspace_firmware_setup_preview`:

```json
"simulation": {
  "board": "ev66e56a",
  "engine": "renode",
  "timeout_ms": 20000,
  "required_features": ["firmware"]
}
```

Renode is the primary engine and the default when `simulation.engine` is omitted.
Setup previews save that choice explicitly. Use `"engine": "qemu"` for a reference
or compatibility test; existing explicit choices are preserved. Isolated paired
tests report a missing runtime or capability without substituting another engine.
The board ID must resolve to the exact physical target device. Planning records
the board definition and runtime executable hashes. Verification builds once,
runs the snapshot in an isolated simulator, and programs those same ELF bytes
to the approved probe. The visible bench stays available. The run report adds
`simulation`, `hardware_status`, and `comparison`: declared completion/expected/
forbidden/exit checks appear side by side. Raw UART byte equality is informative;
different VDD or temperature readings do not fail otherwise matching checks.

`passed` verifies only the declared test on both targets. Matching failures stay
`failed`; differing check outcomes produce `diverged` without assigning a cause.
Missing runtimes, observed unimplemented accesses, guest-error accesses, and
unsupported or unreviewed required catalog features appear as explicit coverage
gaps. A passing physical test with these gaps returns `coverage_gap`, never a
verified pair. Catalog limitations remain visible even when the checks pass.
Timeouts, crashes, changed snapshots and unconfirmed cleanup stay `incomplete`.
Simulator failures do not suppress the separately authorized physical test;
cancellation or an altered ELF stops it. Old recipes without `simulation` retain
hardware-only verification. This runner expects bounded UART self-tests; it does
not reproduce externally driven buttons, fixtures or analog waveforms.
The current simulator runner also needs a terminal `PP:EXIT <decimal>` line;
seeing another completion marker followed by a simulator timeout is incomplete.

Renode reports model warnings, unimplemented accesses and unmapped accesses from
its file logger. Debug-level begin/end markers prove logging was active for the
run; absent markers remain a diagnostics coverage gap. Generic register tables
report exercised storage-only behavior and unmapped registers without changing
firmware-visible values. Counts describe emitted messages, with generic accesses
deduplicated per register/direction. These logs cover observed accesses and do
not establish model completeness. The Windows path helper resolves existing
ancestors so new log files also work under profile paths containing spaces.
Renode model and runner source hashes join the executable hash in the plan.

Physical paired acceptance covers the AVR64EA48 Nano with QEMU (`--suite paired`)
and the JH01 Nano with Renode (`--suite board-paired`). The board fixture is made
from the existing hello source and an exact catalog target using
`scripts/prepare_firmware_board_fixture.py`. It checks an injected blink-count
fault, its fix and a repeat with one ELF/build per pair. `--reuse-recipe` repeats
the saved passing setup in a fresh host without rediscovery or source edits.
ARM hardware sessions default to ordinary programming, avoiding vendor CRC
applets that can time out before execution; an explicit manual launch `properties`
setting still wins. The bundled Python includes PyYAML for Renode's platform generator.
All native suites require a dedicated fixture marker, exact probe/device
identity, and a fresh report destination. `paired-chat` exercises the earlier
AVR saved-recipe case through the actual chat and configured model.

For broader board coverage, `scripts/prepare_firmware_peripheral_fixture.py`
creates one recipe/build task per case from `acceptance/selftests/<board>.json`.
Run the native acceptance harness with `--suite peripherals`; `--cases adc,dmac`
rechecks selected cases without recreating the setup. The full matrix checks all
declared targets before flashing, saves each result, and continues across test
failures while requiring the probe to return to idle. Its overall result remains
failing when any case fails or is incomplete. Unavailable peripherals and fixtures
stay explicit gaps in the manifest.

The JH01 matrix currently has paired passes for TC, RTC, DMAC, ADC, DAC, EIC,
EVSYS and AC. CCL and NVMCTRL disagree with hardware; TCC remains incomplete.
These limits and dated captures live in the exact-device coverage catalog and
`models/evidence/jh01-peripherals-2026-11-14.json`. They do not qualify sibling
boards or every mode of the passing peripherals. Shared self-tests adapt DFP
spellings, IRQ/trigger/pin selections and flash geometry from target facts;
their behavioral checks and tolerances are preserved. TCC synchronization waits
now terminate with a failed check instead of hanging indefinitely.

For manual setup, define a project recipe once at
`.pp/firmware-test.json` (or pass another project path to `firmware_plan`):

```json
{
  "version": 1,
  "build_task": "Build firmware",
  "program": "build/firmware.elf",
  "target": {
    "device": "AVR64EA48",
    "tool": "PKOB nano",
    "serial": "YOUR_PROBE_SERIAL",
    "interface": "UPDI"
  },
  "serial": {
    "baud": 115200,
    "timeout_ms": 15000,
    "expected_lines": ["self-test PASS"],
    "completion_line": "PP:EXIT 0"
  }
}
```

Use an existing unique VS Code build-task label and the board's actual USB
serial. `serial.usb_serial` can select a separate USB-UART adapter; it defaults
to the probe serial. PP requires exactly one matching physical port. Optional
`debug_expressions` requests up to eight real debugger values after the run.
Optional `serial.start_line` frames repeating output at an exact complete line;
startup bytes remain in the report, and any nonzero `PP:EXIT` remains a failure.
Expected and forbidden lines match whole lines. Serial timeouts, truncated
output, unknown build completion and failed cleanup produce `incomplete`.

The chat uses `workspace_firmware_plan` then `workspace_firmware_verify`.
Approval shows the task, program, probe, serial settings and expectations; a
changed recipe/task invalidates the plan. Save source edits before verification.
PP preserves the previous ELF in the run directory and makes the build task
produce its output again, allowing incremental builders to relink existing
objects. It flashes a separate ELF snapshot and records its SHA-256. A failed
build restores the previous ELF when no replacement exists and never flashes it.

Each run writes `.pp/runs/<run-id>/report.json`, including build status, physical
UART bytes/text, debugger evidence, phase timestamps and cleanup state. The chat
gets a bounded summary. Add `.pp/runs/` to the project's ignore file when run
artifacts should stay local. A firmware assertion failure returns `failed` with
evidence; a full pass requires the declared serial checks and confirmed cleanup.
The ordinary live-chat acceptance diagnosed and fixed the averaging fixture on
the Nano in one user request and 12 tool calls, with zero failed tool calls.
The standard Windows bundle includes pyserial; a configured development Python
must have pyserial installed. Run acceptance with
`scripts/run_hardware_recovery_test.py --suite firmware` or `--suite firmware-chat`
(the latter also needs a configured acceptance model endpoint).

AVR header constants can be inspected with `workspace_firmware_definitions`.
It returns bounded macro/enum declarations from the installed device header,
including source paths and line numbers, without evaluating target expressions.
This covers constants such as `ADC_LEFTADJ_bm` that the runtime adapter cannot
resolve. The current lookup supports AVR device-pack header layouts. Workspace
source replacement also accepts normalized line endings while preserving the
document's LF/CRLF format, version checks and unique-match protection.

Native onboarding acceptance uses the existing ADC application in a native
MPLAB project with the official CMake task provider and XC8. A retained LEFTADJ
flag caused a real differential-conversion self-check failure; the same saved
recipe verified its fix and a repeat run. Strict real-model chat setup/diagnosis/
fix/verification passed in one user request, 31 tool calls and zero failed calls.
The existing rotary project's PIC32CM target was also discovered and refused
with the connected AVR Nano. Physical coverage remains Windows/AVR64EA48.
Windows MPLAB builds require a Windows-native CMake; the acceptance profile used
the installed UCRT64 CMake in its process PATH instead of MSYS `/usr/bin/cmake`.
No global tool settings were changed. Run `--suite onboarding` for the native
test or `--suite onboarding-chat` for the ordinary chat test, using the same
acceptance runner and fixture guards described above.

In the standalone browser, the workspace retains its original view tabs. Select a
component once and keep that selection across views. Circuit uses schematic
symbols: click two pin terminals to connect them, or choose pins from the
inspector's searchable list. Use the VDD/GND controls for supply connections;
select a wire to remove it, with Undo wire / Redo wire for connection edits.
Symbol positions are saved separately from the simulation bench. Use Simulation
to interact with parts and run firmware. PCB supports footprint assignment, grid snapping, rotation, board outlines and live airwires. Existing saved benches migrate with a backup.

Run your firmware on a digital twin of a Microchip board, inside VS Code. The board appears in a
panel: LEDs light as your pins drive them, buttons click, the virtual COM port shows up as a
console, and you can plug Click boards and everyday parts (resistors, LEDs, pots, a voltmeter…)
into its headers.

The extension stays small, and you download what you use. QEMU with the Microchip models, the
engine that runs it and the boards below come with it, ready offline. Every other board, the
debugger and the assistant bridge are in the palette or under **Twin: Install a Board or Add-on**,
and go in `~/.pp/packs`.

## Dockable tools

Inspector holds expandable pin connections, simulation settings, model details and fault controls. Serial / Data and Timeline live in the bottom Twin Instruments panel. Use the toolbar or Twin commands to open them. Drag view headers to move tools between VS Code sidebars and panels; VS Code remembers placement. Inspector, Serial / Data and Timeline each have a bottom panel tab beside Terminal and Output. Use × Close inside a tool or the panel close button to hide it; Ctrl+J toggles the panel.

The compact firmware toolbar follows the selected board. Closing tools leaves firmware running. The standalone browser uses collapsible Inspector and bottom instrument panes.

## Boards

These four are checked against real hardware and come with the extension:

- PIC32CM MC00 Curiosity Pro (EV15N46A)
- PIC32CM JH01 Curiosity Pro (EV81X90A)
- AVR64EA48 Curiosity Nano (EV66E56A) on a Curiosity Nano Base
- Curiosity PyKit Explorer (ATSAME51J20A, stock CircuitPython, downloaded on first use)

56 more are a click away, built from their data sheets; each says so in the palette.

## Use

- **Bare MCUs:** open the palette's **Chips and packages** section, choose a
  TQFP/VQFN package, and wire its physical pins to bench parts. Upload firmware
  for that exact chip. **Chip setup** supplies explicit external clock settings;
  package supply/reset wiring is not yet power/reset simulation. See
  [`docs/chip-packages.md`](../docs/chip-packages.md).

- Click the **chip icon** in the activity bar to open the workbench directly, without a board sidebar.
  You can also run **Twin: Open the Bench** from the Command Palette or click **Twin** in the status bar. The bench opens
  as you left it: its boards, Click boards, parts, wires and firmware. The first time it is empty
  and offers templates, such as a rotary angle on an OLED or text scrolling on an 8x8 matrix.
- The **palette** on the left of the bench holds everything you can add: templates, boards,
  Click boards, parts and pin tags. Press **/** to search it. Click an entry to add it, or drag it
  onto the bench:
  - **A Click board:** drop it on a mikroBUS header to plug it in. Drop it anywhere else to
    wire it pin by pin (click a pin, then a header hole); the bench checks that the SPI or I2C
    pins are ones a SERCOM can drive.
  - **A part:** dropped on a header, its legs go into the holes.
  - **Another board:** it joins the bench, each board with its own firmware. Wire one board's
    pins to another's.
- Pan the bench by dragging its background; zoom with the wheel, **Fit** (or **F**) shows
  everything. Drag a board by its title bar, click it to select it; × takes it off.
- The side panel follows the selected board: drop its firmware there (or on the board itself),
  its Click boards' controls, its console.
- Build your project: with MPLAB for VS Code (`out/**/*.elf`) or MPLAB X (`dist/**/*.elf`), each
  new build in the workspace runs on the selected board by itself (`peripheralPretender.watch`),
  and the board keeps it. Reopening the bench brings back what each board ran last, unless you
  built while it was closed.
- Right-click any `.elf` in the Explorer: **Run on Twin** (on an empty bench it asks which
  board).
- Choose boards from the workbench palette; there is no dedicated board sidebar.
  **Twin: Stop** ends the twin; **Twin: Show Engine Log** shows what the engine did.

## Timeline, faults and replay

- **Timeline** (the waveform button, top right): the selected board's pins, its buses decoded
  (UART text, SPI bytes, I2C transactions such as `0x18 W 05 | 0x18 R 01 90`) and its
  interrupts, in the twin's own time. Every board has it: the Curiosity Pros, the PyKit and
  the AVR64EA48 Nano.
  - Live, it follows the board.
  - The wheel zooms onto what is under the cursor, dragging goes back in time, and double-click
    goes live again.
  - Hover for the detail; **+ Row** adds a pad or a bus.
- **Faults** (side panel): test your error handling.
  - Short a pad to GND or VDD.
  - Make an I2C Click stop answering.
  - Make an SPI device's MISO stick.

  The board's title bar shows a ⚡ while any is set. Faults are not saved.
- **Record** (timeline bar) restarts the firmware and records a run that replays exactly: every
  button, slider and console line, kept with the instant it took effect. **Replay** runs it
  again and says whether everything happened the same, or where it first differed.

## Assistants (MCP)

Install the **AI assistant bridge** add-on, and the extension registers an MCP server,
**Peripheral Pretender**, with VS Code (1.101 or later).
Assistants in VS Code can then use your bench:
- read the boards, LEDs and console;
- run firmware;
- press buttons and move Click controls;
- read the timeline;
- inject faults;
- record and replay.

They drive the same bench you see. Outside VS Code (Claude Code, for one), run
`py -m tools.pp_mcp` from a source checkout: it finds a running bench, or starts its own.

## Debug on the twin

Breakpoints, stepping, variables, the call stack and memory, on the twin instead of a board,
with the board view live beside the debugger. Arm (PIC32CM, SAM E51) and AVR firmware. The first
time, the extension offers to fetch the debugger, about 20 MB.

- Press **F5** in a workspace with a build and pick **Peripheral Pretender Twin**: the newest
  `out/**/*.elf` or `dist/**/*.elf` runs on the twin and stops at `main`.
- Or add it to `launch.json` (**Add Configuration… → Peripheral Pretender: Debug on the twin**):

  ```jsonc
  {
    "type": "twin",
    "request": "launch",
    "name": "Debug on the twin",
    "program": "${workspaceFolder}/out/${workspaceFolderBasename}/default.elf",
    "board": "ev15n46a",          // optional: else the board showing, or ask
    "stopAtEntry": true           // optional: stop at main (default)
  }
  ```

When the session ends the firmware runs on, undebugged. Debugging uses the C/C++ extension's
debugger (`ms-vscode.cpptools`, part of the MPLAB extension pack) with the gdb that comes with
this extension. Build with debug information (`-g`, MPLAB's debug configuration) for source
lines.

## Settings

| Setting | |
|---|---|
| `peripheralPretender.board` | board id to open without asking (`ev15n46a`, `ev81x90a`, `ev66e56a`, `pykit`) |
| `peripheralPretender.watch` | run new builds of the workspace (default on) |
| `peripheralPretender.gdbPath` | the gdb to debug with (default: the debugger add-on's) |
| `peripheralPretender.engineRoot`, `.python` | development: run a source checkout instead of the bundled engine |

## Building the extension

```
py scripts/build_vsix.py            # every pack in build/packs, then the slim VSIX, smoke-tested
cd vscode && npm test               # end to end in a downloaded VS Code
code --install-extension vscode/peripheral-pretender-win32-x64-0.7.0.vsix
```

`--full` carries every pack, for a machine with no network.

Windows x64 only so far. The bundle holds QEMU (GPL-2.0-or-later) built from the pp-qemu fork,
whose patches are in `qemu/patches/` of the source repository.


## PCB editor

Select PCB, choose a component, choose its footprint and click Assign footprint.
Bare TQFP MCUs have matching 48-, 64- and 100-pin KiCad land patterns. Generic
resistors, capacitors and LEDs offer an explicit 0805 choice; select parts of
that physical size. LED pad 1 maps to cathode and pad 2 to anode. QFN packages,
development boards and other parts remain unassigned.

Apply board dimensions in millimetres. Drag footprints to place, use R or Rotate
for 90 degrees, drag background to pan and use the wheel to zoom. Airwires follow
the shared circuit nets and move live. Pad tooltips show pad numbers and nets.
Layer controls toggle top copper pads, silkscreen, board edges and airwires.
Placement and assignments survive closing and reopening.

Manual copper routing and conservative copper checks are available. Manufacturing
export is available; copper zones, courtyard checks and complete fabrication DRC remain pending. Imported pad positions
and sizes are preserved; roundrect corner rendering is approximate. The bundled
KiCad footprint collection includes its CC-BY-SA license with the KiCad design
exception, attribution and pinned upstream revision.

Ideal circuit supply rails do not create physical PCB power connectors. The PCB summary counts those power nets separately. Connector footprint support is still pending.

### Manual copper routing

Use Route tracks, click a pad, click waypoints, then finish at another pad on the
same circuit net. F.Cu is red and B.Cu is blue. While routing, move the pointer
and press V (or Via) to place a 0.6 mm via with a 0.3 mm drill and switch layers.
The bundled SMD pads are top-side, so return to F.Cu before finishing. Track
width defaults to 0.25 mm and can be set from 0.15 to 3 mm. Backspace undoes a
waypoint; Escape cancels. Exit routing mode to select a track, then Delete route
or Delete removes the whole pad-to-pad route. Routes persist with the workspace.

Completed routes reduce endpoint-based airwires. Route endpoints follow moved
footprints; intermediate waypoints remain fixed, and checks run after saving.
Changed circuit nets or missing footprint pads mark existing routes stale. New
routes between different circuit nets are rejected without changing connectivity.

Copper checks cover different-net pad overlap, track/pad and track/track
clearance, via copper on both layers, and copper/board-edge spacing. The rules
are 0.2 mm copper clearance, 0.25 mm edge clearance and 0.15 mm minimum new track
width. New routes violating these checks are rejected; placement changes can
create issues which appear under Copper checks with clickable markers. Pad
checks use conservative rectangular bounds, including for roundrect pads.

This is a basic pad-to-pad router, without track branching, shove routing,
copper pours, differential pairs, length matching, annular-ring/drill rules,
silkscreen/courtyard checks. Touching arbitrary track
segments does not reduce the endpoint-based airwire count. A zero-issue report
only covers the checks listed above and is not complete fabrication validation.

### Manufacturing export

Export fabrication ZIP generates top and bottom copper Gerber X2, top and bottom
solder mask, top paste, top silkscreen, board outline, plated via drills, footprint
origin CSV and an export report with file checksums. The bundled gerber_writer
0.4.3.3 library is Apache-2.0 licensed; attribution and license ship with it.
The exporter emits native X2 file/aperture attributes and metric decimal XNC
via drills. All files share a common frame, with editor Y inverted about board
height. Bottom layers are not additionally mirrored. Real footprint roundrect
radii are preserved. Silkscreen references use a simple stroke font, are clipped
inside the board, and are cleared around pad mask openings.

Fabrication export requires a valid outline, every component assigned, no missing
net pads, no endpoint-based unrouted connections and no implemented copper-check
issues. If the board is unfinished, Export review ZIP generates a REVIEW-prefixed
archive whose README explicitly says not to order from it. Both modes include a
report listing blockers and assumptions. Neither changes the workspace.

Solder mask expansion is 0.05 mm. Vias receive no dedicated mask openings. Paste
is nominal 1:1 for the bundled top-side SMD pads; there is no via paste. NPTH,
slots, cutouts, inner layers, full electrical validation, fabricator-specific
mask web/drill/annular-ring checks and IPC netlist test files are not supported.
Choose stackup, material, thickness, copper weight and finish with the fabricator;
the exporter does not invent them. The placement CSV is not a complete
vendor-specific assembly file. Review generated CAM layers before ordering.

Independent CAM validation can be enabled with requirements-cam-test.txt;
Gerbonara is a test-only dependency and is not needed by the extension.

## AI control of Circuit and PCB

The existing local MCP server now exposes 36 tools: the original 16 simulator
and bench tools plus 20 design tools. VS Code registers the same server with
the updated extension version; refresh/restart an existing MCP connection if its
tool list is cached. No second server or UI automation is needed.

- Inspect: project_status, project_component, project_net, circuit_catalog.
- Circuit edits: circuit_add_part, circuit_update_part, circuit_remove_part,
  circuit_connect, circuit_disconnect, circuit_move, circuit_history.
- Footprints and board: pcb_footprints, pcb_assign_footprint, pcb_outline, pcb_place.
- Copper: pcb_route, pcb_routes, pcb_remove_route, pcb_checks.
- Files: pcb_export.

Start with project_status and verify the project ID and engine URL. Read tools
are paginated (offset/limit, at most 100 items). Components accept UUIDs, unique
refs such as R1/b2 or source names such as part:R1. Pins accept UUIDs or unique
ref.pin labels (R1.a, b2.7); ambiguous names are rejected. Power ports accept
rail:GND, rail:3V3 and rail:5V. Circuit coordinates are canvas coordinates; PCB
placement/routing coordinates are millimetres. Catalogs describe only supported
parts/footprints; no synthetic universal packages are generated.

For example: add R1/R2, connect R1.a to R2.a, set the PCB outline, explicitly
assign R_0805_2012Metric, place each footprint, inspect pad centres, then route.
pcb_route waypoints exclude the endpoint pad centres, which the tool resolves.
Its layers list has one entry per segment: F.Cu/B.Cu/F.Cu across two waypoints
creates a via at each waypoint. Bundled top-side SMD pads must start/end on F.Cu.
The same backend rejects invalid nets and copper geometry as in the editor.

Part add/update/remove operations are scoped server-side under the shared lock,
not client replacements of the whole bench. They preserve other parts and wires;
removal deletes only the part's attached logical wires and leaves affected copper
stale for inspection. Part/property changes clear the shared wire undo history.
circuit_history only undoes/redoes wires; it does not undo every design edit.

pcb_checks returns the implemented copper issues, missing footprints/pads,
unrouted connections and manufacturing preflight. pcb_export writes an absolute
local ZIP path (parent must exist), defaults to review mode, and refuses to
overwrite unless overwrite=true. Writes are atomic and return file SHA256 plus
a compact report, never ZIP bytes in the assistant transcript. Fabrication mode
retains all existing preflight interlocks. This does not upload or order boards.

With VS Code's PP_WEB_BENCH_DIR, MCP discovery matches that workspace rather
than choosing another engine's newer announcement. For other MCP clients,
PP_BENCH_URL explicitly pins the target engine. Without either setting, the
standalone server retains its existing newest-live-engine discovery behavior.
All tools operate on the same project observed by the user, and read-only tools
are annotated accordingly. A ready report is not complete electrical or
fabricator-specific validation.


### Simulation wire bundles

In Simulation, choose **Tie wires** and drag a line across two or more jumper
wires. **Ctrl + drag** does the same without selecting the tool first; hold
**Shift** at the start to create a collapsed cable. The wires run in parallel
through a movable tie. Select the tie and use **Collapse cable / Show wires**,
**Rotate tie** (or **R**), and **Untie** (or **Delete**). Drag the cable end handles
to change its length. **Undo tie / Redo tie** (Ctrl+Z / Ctrl+Shift+Z) undo cosmetic
bundle edits; undo history lasts for the current editor session.

Ties and cable positions save with the workspace. They reference wire endpoint
pairs, so wire reordering does not move membership to another connection.
Removing wires prunes the bundle; fewer than two surviving wires removes its
tie. Bundles do not join electrical nets, alter simulated signals, or change PCB
routing and manufacturing output. Directly plugged component legs stay physical
leads and are excluded from bundling. Bundle paths are manually guided and do
not automatically avoid component bodies.

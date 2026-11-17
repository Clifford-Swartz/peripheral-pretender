# The web workspace on Renode

Renode is the default engine for a fresh workspace and the bench's automatic
engine choice. pp-qemu stays as the reference and compatibility fallback.
Renode is the primary engine for new development and saved paired firmware
tests. A paired recipe defaults to Renode; setup previews save the choice
explicitly. Existing explicit engine choices remain valid. Paired verification
reports unavailable capabilities without automatically switching engines, and
QEMU evidence never stands in for Renode acceptance. The bench's compatibility
fallbacks below still report their actual engine and reason.
Existing saved engine choices and explicit overrides still apply. The web
workspace (`tools/pp_web`: what the VS Code extension shows) previously
ran every twin on a pp-qemu session. This is what it needs from a session,
what Renode's has, how the engine is chosen, and what is left.

## The choice

Saved paired firmware tests run Renode in a separate process from the live bench.
The runner captures a file-log span bracketed by Debug-level markers; both must
be observed before reporting diagnostic availability. Model warnings, unsupported
accesses, unmapped accesses and unclassified errors remain explicit evidence or
coverage gaps. Generic register tables report exercised storage-only behavior,
with duplicate messages bounded per register/direction. A clean log means no
diagnostics were observed in that run, not complete silicon/model equivalence.
Renode model and runner source hashes are bound to the approved paired-test plan.

A board's twin runs on the engine wanted, when that engine can run the board
as the workspace has it:

1. the workspace's choice for that board (`{"type": "engine", "twin": "b1",
   "engine": "qemu" | "renode" | "auto"}`; saved as the board's `"engine"` in
   the workspace file),
2. else the workspace's choice for all its boards (the same message without
   `"twin"`; saved as the workspace file's `"engine"`),
3. else `$PP_TWIN_ENGINE`,
4. else the board's own: `"engine"` in its `board.json` (a kit only Renode
   has says so in its `"kit"` block, and is never offered pp-qemu),
5. else Renode.

The bench layer picks the same way (`tools/bench/drivers/twin_engines.py`).

`Twin.pick_engine()` decides at every start. A twin wanted on Renode runs on
pp-qemu while Renode cannot run it, and says why: the `"status"` message has
`"engine"` and `"engine_reason"`, an `"engine"` message has the engine
wanted, the one running, the reason and what the running one said it cannot
do, and the page shows all of it under the engine choice. The reasons
(`Twin.renode_gaps()`):

| What is there | Why it goes to pp-qemu |
|---|---|
| a Click with no Renode model (`CLICK_MODELS`) | the model is not ported yet (none now: all 38 Clicks of the catalog have one) |
| a Click or the parts bench on a chip whose pads are not `PP_Port`'s (AVR, PIC, classic SAM) | their port models have no bench layer |
| a bench with a capacitor or inductor a pad can see | ngspice runs in lockstep with pp-qemu. Renode has the link now (`PP_Cosim`, `py -m tools.pp run --engine renode --circuit`, `docs/design/analog.md` section 7); the workspace's session does not use it yet |
| a recording, a replay | they need pp-qemu's event recorder |
| a debugger | it attaches to pp-qemu's gdb stub |
| an injected fault | shorts, NACKs and stuck MISO are pp-qemu's |
| DGI streams switched on | the data gateway is pp-qemu's |
| a CIRCUITPY drive, a board's own parts (the PyKit's TFT, NeoPixels, speaker, IMU) | no Renode models |
| a chip setup other than the package's defaults | the platform takes no supply or crystal settings |

When what is there changes under a twin running on Renode (a fault, a part
on a pad of a chip without the bench layer), the firmware starts again on
pp-qemu (`Twin.recheck_engine()`). It goes back to Renode at the next start.
A board only Renode has shows the reason as an error instead.

Renode never fakes: something a running session cannot do (a property a
model lacks) is left out and reported (`{"type": "unsupported"}` from the
session, shown as "not on Renode: ..."), and `features()` in
`tools/pp_renode/session.py` says before a start what a board's platform has.

## What the views need, and what Renode has

| The page gets or sends | pp-qemu `Session` | `RenodeSession` before | now |
|---|---|---|---|
| `status` (running, stopped with the engine's last words) | QEMU's process | yes | yes, with `engine` |
| `uart`, typed characters | VCOM socket | yes (control sequences kept) | yes, control sequences dropped as on pp-qemu |
| `levels` (every pad, whoever drives it) | `pX-levels` | `PP_Port.State()` | the same |
| `pins` (each pad's time driven high and low: a dimmed LED) | `pX-stats` | the level at the frame (PIC16: its recorder's statistics) | `PP_Port.Stats()`: the same totals in virtual time |
| board buttons, reset | machine properties, `system_reset` | pads driven by pin, `machine Reset` | the same |
| Clicks in sockets | `-M ...,ext1=<click>` | models for some Clicks, controls set after the start | controls in place before the first instruction (`hold`, `release()`) |
| `clickstate` (`ext1.frame`, `ext2.outputs`, a toggle's state, a monitor's text: panels, LED rings, sound) | `watch`, QOM properties, a picture only when its generation moves | none | `watch`: the models' C# properties, through a file (`PP_Port.Save`): the monitor's terminal takes 150 ms for a 24 KiB picture and drops a text's CR LF |
| Click controls, buttons, toggles, text inputs, sticks | `set_click` | controls only | all of them, for the properties the model has (text quoted and escaped on the monitor's one line); the others reported |
| the bench solver's input: pads' drive, pulls, analog outputs | `pX-stats`, `pX-pull`, `analog_out` properties | none | `Stats()`, `Pull()`, the DAC's `Vout` |
| the bench solver's output: levels on pads, voltages on ADC inputs | `pX-bench`, the ADC's `ain` | none | `PP_Port.Bench()` (over the other external drivers, under the MCU's, as pp-qemu orders them), `PP_Adc.Ain` (by channel; a Click's analog pin puts millivolts on its pad instead, `PP_Port.DriveMv()`, which the ADC reads before `Ain`) |
| Clicks wired to pads (a bench part, a product design's circuit) | `wired=` | `click_entries()` took one SERCOM | on every SERCOM whose pads fit, as pp-qemu taps each |
| the timeline's pad rows | the event recorder's stream | none | `PP_Port.ProbeAll()`, `Edges()` into the same trace store: every pad's edges at their virtual times |
| the timeline's bus rows and exceptions | the recorder | none | **none**: said in the reply (`"unsupported"`), rows come back empty |
| record and replay, faults, the debugger, DGI, the co-simulation, the CIRCUITPY drive, board parts, chip setup | yes | none | **none**: pp-qemu runs the twin, the reason shown |

## How it is tested

`tests/web/test_engines.py` sets each workspace up twice, once per engine,
drives it the way the page does and compares what the views got:

- a dev board: the console's text (the same), LED0's pad toggling every
  250 ms and every 62 ms with SW0 held (the timeline's edges, in each
  twin's time), SW0's pad level, a PWM-dimmed LED at its brightness, the
  console typed into;
- `mc00-rotary-oled`: the OLED C's picture frame for frame, the Rotary R's
  LED ring, its knob and push;
- loose parts: a bench button and LED on SW0's and LED0's pads, a
  potentiometer into the ADC (the firmware prints the same millivolts);
- `mc00-rotary-oled-board`: the same pictures from the Clicks' circuits on
  the bare chip's pads, with the 80-part bench solved;
- the timeline: the same pad rows, and Renode saying what it lacks.

## What is left

- The co-simulation in the workspace, the next step: the link is there
  (`tools/pp_renode/cosim.py`), and `RenodeSession` has to put
  `cosim.commands()` (the `PP_Cosim` on the PORT, connected to the analog
  host the server starts) among its commands before the start, once its
  platform is generated; the parts bench's DC levels and the circuit's use
  the same layer of the PORT (`PP_Port.Bench()`), one at a time; a circuit
  run sets the CPU's rate (`cosim.MIPS`). Then the fallback above goes for
  the kits the link has, with a both-engines case of `mc00-rc` in
  `tests/web/test_engines.py`. No Click is a reason any more: every Click
  of the catalog has a Renode model (`playbooks/renode-clicks.md`), in a
  socket or wired to pads, a Click on no bus (a button, a buzzer) too.
- The bench solver's voltages as millivolts on pads (`PP_Port.DriveMv()`,
  `IPP_AnalogPads`) instead of the ADC's `Ain` by channel: the comparators
  would read them too. PP_Adc5x and the SDADC take `Ain` only so far.
- The bench layer on the other port models (AVR, PIC, classic SAM PIO):
  `Bench`, `Pull`, `Stats`, `ProbeAll`/`Edges` as `PP_Port` has them.
- Bus traffic and exceptions on the timeline: the SERCOM models and the
  NVIC would have to record as pp-qemu's do.
- Faults, record and replay, the debugger (Renode has a GDB server; it
  must listen on loopback only), DGI, board parts, chip setup.
- One Renode per twin, started in about 3 s (pp-qemu: under 1 s). A shared,
  already running Renode (`tools/pp_renode/host.py`) would take most of it.

## Saved silicon revision (2026-11-16)

The Inspector exposes **Silicon revision** for Renode devices whose exact
descriptor declares revisions. Selection applies to one board instance and
restarts only that instance. Default retains the descriptor's existing first
revision: the JH01 descriptor defaults to B0; the observed C0 board must select
C0 explicitly. This setting changes simulation only and does not detect or
program a physical device's revision.

An explicit selection is saved in workspace version 4, for example:

```json
{"version":4,"boards":[{"key":"b1","type":"ev29g58a","engine":"renode","revision":2}]}
```

Older workspaces keep their existing behavior. With no explicit selection the
writer still emits version 3; older readers refuse version 4 rather than silently
ignoring its silicon choice. Unknown/type-invalid revisions are refused. An
explicit debugger revision overrides the saved choice for that run. Pending or
active debugger launches and recording/replay prevent a revision change. Explicit
QEMU choices remain intact; revision selection applies only to Renode, and a
revision-constrained Renode run cannot silently fall back to QEMU.

Firmware uploads now accumulate a bounded HTTP body through EOF, up to 4 MiB.
One `StreamReader.read(n)` can return only the first network chunk; a real browser
upload exposed a 36,404-byte ELF saved as 16,384 bytes. The full upload and its
recovery are tested. Renode constructor failures now clear the running engine/
revision instead of leaving a false running label.

The isolated C0 preview verifies DID `0x11060202`, saved selection across process
restarts, shared PA27 selection in Circuit/PCB/Simulation, complete upload and a
GUI SW0 press acknowledged by firmware. The board PCB view explicitly has no
footprint; it does not establish manufacturing or physical pin qualification.
MC00 LED/button/console checks pass in Renode and QEMU on a repeat; one initial
Renode timing sample was outside the existing window and is retained without a
cause or reliability-fix claim. Full signal/terminal UI acceptance and exact
QFN48 chip/pad UI acceptance remain work.

## Shared net signals (2026-11-16)

Selecting a net in Circuit, PCB or Simulation now shows **Simulated signal**
in the shared Inspector. It reuses the physical-pad probe's read-only telemetry
model. Membership follows the net UUID and its exact endpoint aliases; renaming
a net to a GPIO name cannot create a signal mapping. Sampled GPIO levels,
available solver voltages and registered peripheral-output telemetry are shown
only when their sources supply them. The graph derives `solver_terminals` from
the existing bench definitions, so resistor/capacitor nodes can retain solver
voltages without declaring a packaged IC output modeled.

Stopped/disconnected sources, conflicting GPIO samples and unsupported terminals
are explicit. Missing or malformed port values cannot become LOW; bit indices
outside a 32-bit port cannot wrap. A workspace snapshot of an already-running
engine initializes its lifecycle correctly while discarding previous samples.
Disabled non-NC terminals are labeled Unavailable rather than NC.

The chart retains at most 256 observations over ten seconds using host arrival
times. It is sampled digital history, not reconstructed bus edges, simulated
time, physical measurements or timing qualification. Analog values do not imply
a digital threshold. Reset/reconnect gaps do not count as observed transitions.

The probe suite, 58 graph/view/probe Python cases and a read-only exact-C0
Renode stream check pass. A browser DOM observation showed PA19 LOW and 40
observed changes over ten seconds. Screenshot capture then timed out and browser
control disconnected. Layout/screenshot review, GUI Stop/Run, shared-view history
and unsupported-terminal interaction remain unaccepted, as does the exact QFN48
component/pad path. That initial receipt remains partial; the recovered browser
acceptance below supplements `models/evidence/jh01-net-probe-2026-11-16.json`.

## Exact JH01 QFN48 view and recovered browser checks (2026-11-16)

The reviewed chip catalog now includes `chip-pic32cm5164jh01048-qfn48`.
`scripts/build_chip_packages.py` generates its view from the exact CMJH48 ATDF
pinout and the U5B drawing in DS60001632H section 48.2.5. Its 48 numbered signal/
system terminals expose 38 GPIOs. The separate exposed terminal is numbered 49
and named EP: it is not internally connected to ground. EV29G58A grounds it
externally; the bare view keeps all power/system terminals independent. Existing
packages retain their pin numbers, EP identities and engine choices. The new
part uses the existing Renode-only kit metadata convention; its QEMU family
field classifies the Arm target and does not enable QEMU support.

The catalog's optional `exposed_terminal` gives a unique string number and EP
identity. The generator refuses a signal-number alias or a hidden GND identity.
For the next board, review its exact variant/pinout and package drawing, update
the catalog, regenerate, and run the package checks; do not copy a development
board's internal loads into a bare part.

Browser acceptance now covers the shared net Inspector's Stop/Run, live values,
history across Circuit/PCB/Simulation, unavailable ID versus NC terminals, and
an actual WebSocket disconnection. Adding the exact package from the palette,
selecting C0, uploading the unchanged blinky ELF and inspecting physical pin 28
as PA19 also pass. A 1 kohm resistor-to-ground fixture was configured through the
public bench API; the live stream contains HIGH/LOW and actual solver samples.
These are sampled simulation observations, not edge timing or physical evidence.

The fixture exposed two visual defects. Package pin-label margins are no longer
treated as solid board bodies by the wire router; physical bodies and normal
clearance remain obstacles. Development boards retain their full view boundary.
Bare-chip title bars keep a readable screen size when zooming, and a changed
Inspector selection returns to the top. Both fixture jumpers now have clear
routes. Regressions retain the old blocked geometry and legacy board boundary.

The initial QFN view reported that no U5B PCB footprint was bundled. Its generic
KiCad candidate differed from Microchip's land dimensions. The generated land
pattern and copper/paste separation below close that particular gap. A complete
support circuit, electrical checks and manufacturing review remain independent.
No whole UI, board, mode or physical qualification is promoted.

Evidence: `models/evidence/jh01-qfn48-ui-2026-11-16.json`. The original sessions
remain open. The separate C0 chip preview at http://127.0.0.1:55367/ is also left
running; preserve PID 62076, creation `2026-11-17T03:54:01.9322406Z`.

## Generated U5B PCB land pattern (2026-11-16)

`py scripts/build_chip_packages.py` now also generates optional `qfn_quad` land
patterns declared in the reviewed chip catalog. It leaves byte-equivalent
existing views untouched, including CRLF checkouts. The exact U5B profile cites
DS60001632H/C04-23493A and its source hash: 6.90 mm contact spacing, 0.85 by
0.30 mm lands and the optional 5.25 mm center land. Capsule contact ends and a
4 by 4 array of 1.1 mm paste windows are recorded engineering choices. Review
stencil thickness and paste/process choices with the assembler; no thermal vias
or internal EP-to-ground tie are inferred.

The generated KiCad footprint has 49 copper pads. Its 16 paste-only windows are
separate objects, yielding 64 paste apertures rather than one full EP aperture.
The Python preview/routing library excludes paste-only objects from electrical
pad counts. Rust CAM already respects layer definitions; Python fallback CAM now
does too. Declared footprint choices require matching physical pin numbers.
Provenance points to the manufacturer, rather than the KiCad library revision.

All 38 GPIO pad identities were clicked and checked in the browser. Pad 28
reports live PA19; EP reports an unsupported package reference until explicitly
wired to a modeled net. Grounding EP produces solver 0 V, and removing the wire
restores the unsupported state. The same saved fixture retains its graph,
placement, track and bindings across server restart. Stop/Run clears and recovers
the selected pad value. A browser startup wait expired once; the same live
process subsequently recovered, without a restart or reliability-fix claim.

81 Python cases pass, including independent Gerber readback of Rust and Python
CAM. Four QEMU cases were deliberately excluded. The browser's **review** ZIP
also passes independent CAM checks. The fixture is not a complete powered circuit
or a manufacturing-qualified design. GPIO samples, solver frame averages and
host-arrival histories are separate observations, not phase-aligned analog or
edge-timing measurements. Native edited KiCad/Rust board import/re-export for
this footprint still needs acceptance.

Record: `models/evidence/jh01-qfn48-pcb-2026-11-16.json`. Preserve the earlier
sessions and the separate PCB preview at http://127.0.0.1:56645/, PID 67720,
creation `2026-11-17T04:38:53.6467700Z`.

# Electronics workspace: shared model and shell

First implementation milestone: linked Circuit, PCB and Simulation views.
The running bench, firmware loading, instruments, faults and timeline remain
in Simulation. Circuit is an editable arrangement of the **real connection
overview**, not yet a schematic editor: symbols can be selected and moved,
but connections are edited on the simulation bench. PCB has an empty layout
state; no footprints, routes, board outlines or manufacturing files are invented.

## Shared project graph

`tools/pp_web/project.py` reconciles the existing runtime into a schema-versioned
document. Components have stable UUIDs, runtime adapter sources (`twin:b1`,
`part:r1`), model references, properties, package metadata and pin UUIDs.
Each package pin includes its physical number and logical signal name. Bench
hole and raw-GPIO aliases resolve to the same pin. Non-GPIO power/reset pins
remain distinct, just as in the bare-chip runtime. Development boards are
assembly components exposing connector pins; their existing internal simulation
and plugged Click modules remain encapsulated. Their internal PCB is not inferred.

Nets contain pin UUIDs and rail names, independent of drawing coordinates.
Moving either view does not modify connections. Net identity survives movement,
wire ordering, and reopening. A merge retains the most-overlapping net; a split
retains that identity on its largest surviving group. Deleted components lose
their identities; reusing a runtime key creates a new component. Changing the
runtime model also creates a new identity; compatible package swapping needs
a deliberate mapping operation in a later milestone.

`views.circuit.placements` and `views.simulation.placements` are separate.
`views.pcb` reserves placements, outline, layers and routes; all geometry starts
empty. `footprint: null` means unassigned, including for a known MCU package.
MCUs also have stable firmware target UUIDs and explicit runtime bindings.

The bench remains the **only connectivity write adapter** in this milestone.
Every snapshot derives the graph from its normalized connections. No UI is
allowed to write a second private netlist. A later Circuit editor must write
through an adapter that resolves logical pin UUIDs to runtime endpoints. The
Circuit SVG is a read model and must never be parsed back into connectivity.

## Persistence and migration

Workspace envelope version 3 retains `boards`, `bench`, `selected` and `watched`
for compatibility, adding `project` with schema version 1. The runtime adapter
data drives connectivity; saved graph data preserves identities and view state.
On loading, reconcile rather than trusting two independently editable netlists.

The first save of a version-2 workspace keeps its original bytes in a sibling
`.v2.bak` file (never overwritten). Saves write a sibling temporary file and
replace the destination. Future workspace/project versions fail explicitly
rather than being opened and overwritten. No QEMU migration or silicon changes.

## Interfaces

- `GET /api/project`: current shared document, independent of IDE rendering.
- Workspace and bench WebSocket snapshots include `project`.
- `project-view {view, selected?, at?}`: set a view/shared component selection;
  `at: [x, y]` updates only a Circuit placement. Unknown IDs, views and invalid
  coordinates are rejected before state changes. Updates broadcast to clients.
- Selection is a component UUID, distinct from the selected firmware/runtime
  board. Selecting an MCU synchronizes its firmware context; selecting a passive
  component preserves that context.

## Verification

`tests/web/test_project.py` covers pin aliases and net membership, stable graph
identity, moves isolated from simulation, save/reopen, legacy backups, future
version protection, invalid updates, deletion/reuse, merges and the HTTP API.
Existing web, runner and MCP checks cover the retained runtime interfaces.

Browser verification uses a separate workspace with an AVR64EA48, resistor,
external LED and button, running the existing blinky ELF. Tab/selection changes
must leave the firmware running. Circuit dragging must survive a reload without
moving the chip on the simulation bench. PCB must show its incomplete state.

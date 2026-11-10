# Electronics workspace: shared model and shell

Implemented milestones: linked Circuit, PCB and Simulation views, and the first
Circuit connection editor.
The running bench, firmware loading, instruments, faults and timeline remain
in Simulation. Circuit uses component symbols with clickable pin terminals,
searchable pin lists and power ports, feeding the **same real connections**
into the bench. PCB has an empty layout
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

The bench remains the **only connectivity write adapter**.
Every snapshot derives the graph from its normalized connections. No UI is
allowed to write a second private netlist. Circuit writes through an adapter
that resolves logical pin UUIDs to runtime endpoints. The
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
- `circuit-edit {action, a?, b?, connection?}`: connect two logical pin/power-port
  UUIDs, disconnect a connection UUID, or undo/redo a Circuit wire edit. Raw
  endpoint strings and stale IDs are rejected. Existing aliases are respected;
  connecting pins already on one net is a no-op. Normal bench validation,
  simulation synchronization and solving apply to both editors.
- Selection is a component UUID, distinct from the selected firmware/runtime
  board. Selecting an MCU synchronizes its firmware context; selecting a passive
  component preserves that context.

## Circuit editing

`schematic.js` provides IEC-style resistor/capacitor and common discrete symbols,
with generic pin blocks for MCUs, assemblies and unsupported specialized symbols.
Known electrical properties remain from the original part library; there are no
new device models. MCU pin lists expose all physical package pins. Symbols can
collapse unused pins; the native inspector buttons offer keyboard access to every
terminal and can expand the full symbol. NC assembly terminals cannot be wired.

Power ports have UUIDs derived from the project UUID and existing bench rail
names. `3V3` follows the bench's supply setting, as before. They are diagram
resources, not physical components or PCB footprints. `connections` enumerates
actual normalized bench wire edges with stable UUIDs; diagrams never fabricate
a wire from a net's implicit connectivity. A crossing alone is not a junction.

The wire renderer chooses orthogonal paths around symbol bodies where possible.
It does not implement user-authored bend points or PCB routing. Pins and wires
are selected through the diagram; wires can be removed with the toolbar/Delete.
Escape cancels a pending connection. Ctrl/Cmd-Z and Shift-Z undo/redo wire edits.

Undo/redo is session-local, capped at 100 wire edits and preserves net identities
and view positions. Simulation-bench topology changes and board changes clear
that history to avoid restoring stale endpoints. Reopening keeps the saved
connections but starts a new history. Recording/replay blocks Circuit edits.
Power/reset/debug modeling limits remain unchanged.

## Verification

`tests/web/test_project.py` covers pin aliases and net membership, stable graph
identity, moves isolated from simulation, save/reopen, legacy backups, future
version protection, invalid updates, deletion/reuse, merges and the HTTP API.
Existing web, runner and MCP checks cover the retained runtime interfaces.

Browser verification uses a separate workspace with an AVR64EA48, resistor,
external LED and button, running the existing blinky ELF. Tab/selection changes
must leave the firmware running. Circuit dragging must survive a reload without
moving the chip on the simulation bench. PCB must show its incomplete state.

`test_circuit_editor.py` verifies that logical-pin edits change the existing
solver's LED current, saves/reopens connections, checks removal and undo/redo,
rejects invalid requests, and verifies HTTP/WebSocket synchronization. A live
browser check drew supply → resistor → LED → PB3 while blinky ran; WebSocket
samples measured the external LED alternating between off and about 3.7 mA.

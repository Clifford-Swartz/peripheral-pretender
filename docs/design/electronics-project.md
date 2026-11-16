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
assembly components exposing connector pins; their internal simulation remains
encapsulated and their internal PCB is not inferred.

**Everything Simulation draws is a component.** A Click on a board's socket is
one too (`slot:b1/ext1`, kind `assembly`, `host`: its board, socket and
adapter), with the sixteen mikroBUS pins, each netted to the header pin or pad
it sits on. Where a socket's pins go is data: an adapter's pin map
(`adapters.json` `pins`: mikroBUS pin to the pin of the board's header, for the
mikroBUS Xplained Pro from DS50002671A Table 4-2) or the socket's own
`socket_pins` in `board.json` (the Curiosity Nano Base). `mikrobus` in
`board.json` stays the four pads the machine is told; the graph's wiring must
agree with it (`tests/web/test_views_agree.py`). `connections` is what Circuit
draws: the bench's wires (`kind: "wire"`, editable) and a socket's contacts
(`kind: "plug"`: the Click comes off in Simulation, the contact is not a wire
to delete). A wire drawn from a Click's pin lands on the board pin it sits on.
A new net is named after its one pad (`PA19`).

**Circuit draws every pin of every symbol by default**: someone starting from a
schematic needs the whole pinout to wire to. Pins carry a `group` (a board's
header, a chip's port, "Power and system", "Not on a header") and a symbol
draws its groups under their names, in pin order, shared between its two
sides; an unused pin is wired like any other. A Click on a socket docks beside
its header's group, each pin on the row of the board pin it sits on. Hiding a
symbol's unused pins is asked for per symbol ("Hide unused pins" in the
inspector), off by default and kept in the view state:
`views.circuit.hide_unused` (component ids), set with
`project-view {hide_unused: {component, hidden}}`.

`pcb_states` says, per component, what PCB can do with it: `placed`,
`unassigned`, `no-footprint` (the library lacks it) or `prototype` (a dev board
or a Click: no footprint at all; a PCB starts from the chip,
[product-board.md](product-board.md)). `design` is set for a product design.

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
- Selection (`ui.selected`) is a component UUID or a net UUID, the same in all
  three views, distinct from the selected firmware/runtime board. Selecting an
  MCU, a board or a Click on its socket synchronizes the firmware context;
  selecting a passive component or a net preserves it. A net is selected from a
  wire or a pin's net name in Circuit, an airwire or a track in PCB, a wire in
  Simulation; it has no placement to edit.
- `select-item {source}`: select what Simulation calls `twin:b1`,
  `slot:b1/ext1` or `part:r1`.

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

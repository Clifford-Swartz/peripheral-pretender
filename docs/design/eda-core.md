# The EDA core

Design note, 2026-11-11. Stage 1 of the plan in the research note
"EDA core plan: from 'I want to make X' to a JLCPCB order" (2026-11-11),
with one change the owner made to it: the core is Rust from the first line,
not Python first. The code is `eda/` (a Cargo workspace), `tools/pp_eda`
(the Python side) and `scripts/build_eda.py`.

**The goal it serves.** A person says what they want, the twin proves the
firmware and the circuit, and they send files to JLCPCB or PCBWay. A PCB
starts from the chip, not from the dev board (`docs/design/product-board.md`).
The core is the part that turns a proven circuit into a board a fabricator
accepts, and can say why it will be accepted.

**What stage 1 proves.** One board goes the whole way with no hand in it
after its description: a PIC32CM1216MC00048 minimum system (section 8).
Every step is checked by something other than the code that did it: the
board by KiCad 10.0.8's own DRC, our Gerbers by KiCad's own plots and by an
independent parser, the KiCad file by reading it back.

## 1. Shape

```
eda/crates/core      model, units, geometry                     (no I/O; builds for wasm32)
eda/crates/formats   .kicad_pcb .kicad_mod .kicad_pro, project graph, board descriptions
eda/crates/checks    DRC, ERC, rule profiles
eda/crates/fab       Gerber X2, Excellon, BOM, placement, zip; read-back
eda/crates/router    Router trait, grid router, Specctra DSN/SES
eda/crates/cli       the pipeline as a function; pp-eda
eda/crates/py        pp_eda_native  (PyO3, abi3)   -> tools/pp_eda
eda/crates/wasm      pp_eda_wasm    (wasm-bindgen) -> tools/pp_eda/_wasm
eda/profiles         fabricator rules, as data
eda/library          footprints, as data under their own licence
```

It is a library. Nothing in it draws, and nothing in it is reachable only
from a GUI. Licences, and the table of every linked crate: `eda/README.md`.

## 2. The model (`core`)

Schematic and board are one design (`model.rs`):

| Item | Holds |
|---|---|
| `Design` | name, id, components, nets, board |
| `Component` | reference, value, kind, description, manufacturer, MPN, fab part numbers by fabricator, source (the document a value comes from), DNP, pins, its footprint, its placement |
| `Pin` | number, name, electrical type (KiCad's twelve), a no-connect flag |
| `Net` | name, net class, nodes (reference, pin number) |
| `Footprint` | library name, attributes, properties (text with position and style), pads, drawings |
| `Pad` | SMD, through-hole, non-plated hole, connect; circle, rectangle, oval, rounded rectangle (trapezoid and custom are read and kept, and checked as their anchor rectangle, with a warning); size, rotation, drill (round or slot, with offset), layers, mask margin |
| `Board` | outline (one closed polygon) and cut-outs, thickness, stack-up (two copper layers), net classes, tracks, vias, zones, drawings |
| `Zone` | data only: net, layers, outline, clearance, and the item as it was read, written back untouched |

Rules that hold everywhere:

* **Units.** Lengths are integer nanometres (`i64`), angles integer
  millidegrees, as KiCad's board database does. Text goes to and from
  integers as exact decimals (`units.rs`); no length passes through a float
  on its way to or from a file. A test walks 200,000 values through text
  and back.
* **One place for connectivity.** `Design::nets`. A pad's net is looked up
  by (reference, pad number); it is never stored on the pad.
* **Rotation is KiCad's**: positive is counter-clockwise as drawn, Y points
  down. The web view's rotation is clockwise; the sign turns once, in the
  project-graph reader.
* **Deterministic.** `Design::normalize` orders components (C2 before C10),
  nets, nodes and pins, and gives every item an identifier derived from
  what it is. The same design is the same bytes of JSON, of `.kicad_pcb`
  and of every fabrication file. Tracks and vias keep the order they were
  made in: a router's order is part of its result.
* **Nothing is dropped.** What a reader does not understand is kept as text
  on the item it was found in (`unknown`) and written back.

**Geometry** (`geom.rs`). Every copper shape is one primitive: a convex
polygon grown by a radius. A via is a point with a radius, a track or an
oval pad two points with a radius, a rectangle four points, a rounded
rectangle the inner rectangle with the corner radius. One function, `gap`,
then measures pad to pad, track to via, anything to the board edge. The
router and the DRC call the same function, so they cannot disagree. A
property test compares `gap` with a brute-force measurement on 400 random
pairs. Distances use `sqrt(x*x + y*y)`, never `hypot`: each step is fixed
by IEEE 754, so a route is the same on every platform.

`board_geom.rs` derives what the other crates need, on demand: copper
items, holes with their annular ring, mask and paste openings, legend
strokes (with a small stroke font for references), courtyards, connectivity.

## 3. Formats (`formats`)

### KiCad, one pinned dialect

**We write format version 20260206**, which is what KiCad 10.0.8 writes
(checked: `kicad-cli pcb upgrade` on a KiCad 9 demo board produces it). In
it a net is referenced by name and there is no net table. **We read that
and 20241229** (KiCad 9: a net table, numeric references). Newer or older
files are read as far as their tokens are understood, with a warning; for
older ones `kicad-cli pcb upgrade` first is the faithful route. The
generator token is `pp_eda`, as KiCad's documentation asks of third-party
writers.

The format was learned from KiCad's file-format documentation and from
files KiCad wrote; never from KiCad's source.

What a board file carries and where it lands:

| In the file | In the model |
|---|---|
| footprint, its `at`, `layer`, `uuid` | component: footprint, placement, id |
| properties `Reference`, `Value`, `Description` | component fields |
| properties `MPN`, `Manufacturer`, `LCSC`, `FabPart:<fab>`, `PP_Kind`, `PP_Source` (hidden) | MPN, manufacturer, fab part numbers, kind, source |
| pad `net`, `pinfunction`, `pintype` (with `+no_connect`) | nets; pin name, type, flag |
| `segment`, `via`, `zone` | tracks, vias, zones |
| `gr_line`/`gr_rect`/`gr_poly` on `Edge.Cuts`, chained | outline and cut-outs |
| title block: title, a comment `pp-design-id: ...` | design name and id |
| `general`, `paper`, `layers`, `setup` | kept as text (`board.header`); thickness is read out |
| net classes | not in a board file: KiCad keeps them in the `.kicad_pro`, and so do we (`kicad_pro.rs`) |

A pad's and a text's angle is absolute in a board file and relative to the
footprint in a library file; the model holds it relative.

**Kept, not modelled** (each is reported by the read): track arcs; blind
and micro vias; a board edge with arcs or circles (the edge is then kept
as drawings and the board has no outline to check or export); polygons
with arcs; text boxes; dimensions, groups, images; pad and footprint
settings beyond those above (clearance overrides, paste margins, thermal
settings, 3D models), which are written back but which no check applies.

**Evidence.** All 15,472 footprints (387,398 pads) of the KiCad 10.0.8
library read, write and read back as the same model, none failing
(`cargo run --release --example fp_scan -- <kicad>/share/kicad/footprints`).
Two KiCad demo boards (`ecc83`, `pic_programmer`) read, written by us and
loaded by `kicad-cli` give exactly the DRC findings of the originals. The
golden board's file re-reads as an identical design and re-writes as
identical bytes.

### Why not kiutils-rs

Evaluated as asked (`kiutils-rs` 0.2.0, `kiutils_kicad` 0.3.0,
`kiutils_sexpr` 0.1.1; MIT; a spike on 2026-11-11 against the files above):

* On 20260206 files its typed model loses every net: 0 of 59 segments, 0
  of 33 pads, 0 of 370 segments on the two demo boards carry a net name.
  Its highest known version is 20260101.
* A board cannot be built from nothing: no constructor, and writing after
  `ast_mut()` fails with "ast_mut changes are not serializable; use
  document setter APIs", whose setters cover header and properties only.
* Polygons have no points and arcs no midpoint in the typed layer;
  footprints inside a board expose their drawings as a count.
* Reading is from a path, so the typed layer is unreachable in WebAssembly.
* Its canonical printer drops backslashes from escapes.

What it does well, a byte-identical write of an unmodified file, we do not
need: we generate boards. Our own S-expression layer is 300 lines
(`sexpr.rs`): every token's text and quoting kept, KiCad's layout on
output.

### The project graph

`project.rs` reads the JSON `tools/pp_web/project.py` produces (schema 1):
components and pins, nets by pin id, and `views.pcb` (placements,
assignments, rotations, outline, routes). It returns the design and a map
back to the graph's ids (reference to component, `REF.pad` to pin, net
name to net, track and via index to route), so a finding can be shown on
the view that asked. Which pad a pin lands on comes from the document's
`pcb_pin_maps` when the server put it there, else from the rule in
`pcb.py`. Millimetre floats become nanometres here and nowhere else.

### Board descriptions

`netlist.rs`: a board as data (parts with footprint names, pin nets and
types, positions; net classes; outline), small enough to write by hand or
to generate from a support-circuit record. It is the input of the pipeline.

## 4. Checks (`checks`)

### Rule profiles are data

`eda/profiles/*.json`. Each number has, in the same file, the text it was
read from, the page and the date:

| Profile | Source, fetched 2026-11-11 |
|---|---|
| `jlcpcb-2layer-1oz` | https://jlcpcb.com/capabilities/pcb-capabilities |
| `pcbway-2layer-standard` | https://www.pcbway.com/capabilities.html (the standard-PCB table) |

A number a fabricator does not publish is absent. A check without its
number is skipped and the report lists it (`skipped`); nothing is guessed.
PCBWay's standard table gives no edge clearance, hole spacing, slot or
legend-to-pad number, so ten rules are absent there. Where a fabricator
gives a recommendation above its minimum (JLCPCB: annular ring 0.25 over
0.18), the minimum is the error and the recommendation a warning. A test
requires every number to have its quote and every quote its number.

**A caution that belongs here:** both pages were read by a model through a
web fetch. The numbers are as good as that reading. Before an order rides
on a limit the design sits exactly on, read the page.

### DRC

| Rule | Measures | Number |
|---|---|---|
| `short` | copper of two nets touching on a layer | none |
| `clearance` | gap between copper of two nets on a layer | the larger of the profile's `min_clearance` and the two nets' class clearance |
| `hole-clearance` | hole edge to other-net copper, on every layer | `min_via_hole_to_track`, `min_pth_hole_to_track` |
| `edge-clearance`, `outside-board` | copper and holes to the edge and cut-outs | `min_copper_to_edge` |
| `track-width` | track width | `min_track_width` |
| `annular-ring` | ring around a hole; via diameter | `min_via_annular_ring`, `min_pth_annular_ring`, `min_via_diameter` |
| `drill-size` | hole diameter, slot width | `min_via_drill`, `min_pth_drill`, `min_npth_drill`, `max_drill`, `min_plated_slot_width` |
| `hole-to-hole` | gap between hole edges | `min_via_hole_to_hole`, `min_pad_hole_to_hole` |
| `silk-over-pad` | legend on a mask opening | none (error) |
| `silk-pad-clearance` | legend near an opening | `min_silk_to_pad` (warning: the export trims it) |
| `silk-width`, `silk-text-height`, `silk-outside-board` | legend | `min_silk_width`, `min_silk_text_height` (warnings) |
| `courtyard-overlap` | two courtyards overlapping on a side | none |
| `unconnected`, `dangling-copper` | nets the copper does not join; copper reaching no pad | none |
| `no-outline`, `board-size` | the board edge | `min_board_size`, `max_board_size` |

Known limits, each a difference from KiCad one should know: a courtyard is
checked as its convex hull (never misses an overlap KiCad finds; can flag a
concave courtyard KiCad passes); legend against legend is not checked
(KiCad warns); solder-mask bridges are recorded in the profile and not yet
checked; zones are not filled, so a net joined only by a pour reads as
unconnected. Two pads of one part with the same number each need copper,
as KiCad's DRC requires, unless the footprint says
`duplicate_pad_numbers_are_jumpers yes` (KiCad's DRC taught us that on the
golden board's tactile switches).

### ERC

`pin-unconnected` (a supply pin: error; an input: warning; else listed),
`no-connect-connected`, `power-not-driven` (a net with supply inputs and
no `power_out` pin, directly or through a bead, inductor, fuse or jumper),
`output-conflict`, `single-pin-net`. A board fed through a connector marks
that connector's pins `power_out`, as a KiCad schematic uses a power flag.

## 5. Fabrication outputs (`fab`)

* **Gerber X2**, one file per layer (top and bottom copper, mask, paste,
  legend; the board edge), millimetres, format 4.6 so one coordinate unit
  is one nanometre. Pads and vias are flashes; a rounded or turned pad is
  an aperture macro so it stays one flash. File, aperture and object
  attributes (`.FileFunction`, `.AperFunction`, `.N`, `.P`). The mask is a
  negative image. The legend is cleared (`LPC`) 0.15 mm around every mask
  opening, so what is printed obeys the pad-to-legend rule even where a
  library footprint does not. No creation date unless one is given: the
  same design is the same bytes.
* **Excellon**, plated and non-plated in separate files, metric with an
  explicit decimal point, slots routed with `G85`.
* **One frame** for every file: origin at the lower-left of the outline, Y
  up; bottom layers not mirrored.
* **BOM and placement** in the columns of each fabricator's own sample
  (`assembly.rs` cites the files, fetched 2026-11-11): JLCPCB `Comment,
  Designator, Footprint, JLCPCB Part #（optional）` and `Designator, Mid X,
  Mid Y, Layer, Rotation`; PCBWay's nine BOM columns and its centroid
  columns, surface-mount parts only, as their page asks. JLCPCB's CPL page
  links no sample, so that header is the page's field names.
* **The packet**: `<name>-<fab>-gerbers.zip` (eleven files, Protel
  extensions) with the BOM and placement files beside it. The zip is
  deflated with fixed timestamps and reproducible.

**Read-back.** `package` returns nothing until `verify` has parsed every
Gerber and drill file it wrote and compared them with the model: the same
flashes and strokes at the same nanometre, the same holes, and the same
image, layer by layer, at a 20 µm pixel. The reader (`gerber_read.rs`)
refuses what it cannot fully read, rather than skip it. Tests move a flash
by a micrometre, change an aperture, drop a drill hit and swap two layers;
each is caught.

**Not yet:** fabricator part numbers on real parts (none were verified, so
the golden BOM's part-number cells are empty); JLCPCB's per-package
rotation offsets (`rotation_offsets` exists, empty: check their placement
preview); panels, V-cuts, IPC-2581, ODB++, IPC-D-356.

## 6. Bindings

**Python** (`eda/crates/py`, PyO3 0.23, abi3 from CPython 3.9). The module
is stateless; designs, profiles and reports cross as JSON text, files as
bytes. `py scripts/build_eda.py` builds the wheel with maturin and unpacks
its one compiled file into `tools/pp_eda/`, so a checkout uses it without
installing anything into the interpreter. `tools/pp_eda` wraps it with
dicts: `load_board`, `save_board`, `save_project`, `load_footprint`,
`from_project`, `from_netlist`, `check`, `erc`, `route`, `save_dsn`,
`apply_ses`, `gerbers`, `export`, `build_board`.

**WebAssembly** (`eda/crates/wasm`, wasm-bindgen; 1.2 MB before
compression): `check`, `erc`, `from_project`, `check_project` (graph and
footprint texts in, findings and the id map out) and the geometry queries
a board view needs: `copper_shapes`, `ratsnest`, `hit_test`, `gap`. Built
for the browser and for node; a test runs it under node on the golden
board. The front end does not load it yet: that is the views' side.

**What the bindings replaced in `tools/pp_web`:**

* `pcb_routing.inspect`: the copper checks are the core's DRC under the
  view's three rules (real pad shapes, both layers, vias, holes), mapped
  back to the view's kinds, ids and messages. Stale-route and connection
  logic stays in Python: it is about the graph.
* `pcb_export.build`: the seven Gerbers and the drill file come from the
  core, already read back. The placement CSV, report and README stay.
* Without the module (`PP_EDA_NATIVE=0`, or never built) both fall back to
  the old pure-Python code, and the export report says which engine made
  it (`cam_engine`). A test runs five fault scenarios through both engines
  and requires the same findings.

`pcb.py`'s own footprint reader and `tools/pp_web/footprints` are
unchanged; they should move onto the core and the library folder next.

## 7. The router interface (`router`)

```rust
pub trait Router {
    fn name(&self) -> &str;
    fn route(&self, design: &Design, rules: &RouteRules) -> Result<RouteOutcome, String>;
}
```

A router gets a placed design and returns it with copper added; copper
already there stays. Two implementations:

* `GridRouter`: A* on a 0.25 mm grid, two layers, vias, one connection at a
  time, shortest nets first, whole-board retries with the failed nets
  first. Every step is tested with the DRC's shapes and `gap` against the
  clearance the DRC will ask, so its output is clean by construction. It is
  as plain as that sounds: no push-and-shove, no neck-down (a power track
  must fit the pad it leaves), no clean-up pass. It routes the golden
  board in one pass; the whole pipeline for that board takes about a second.
* `ExternalRouter`: any autorouter that speaks Specctra, run as a separate
  process on a DSN we write, its session read back (`specctra.rs`).
  Freerouting (GPL) fits here and stays outside. Tested by round trip
  through our own session writer and on a session in Freerouting's style
  of units; not yet run against Freerouting itself.

## 8. The acceptance board

`eda/examples/mc00_minimum`: PIC32CM1216MC00048, TQFP-48, two layers,
44 x 34 mm, 21 parts, 13 nets.

* **The support circuit** is read from the chip's support-circuit record
  (`tools/pp_web/chips/support/pic32cm1216mc00048.json`, made for
  `docs/design/product-board.md`), which cites **DS60001638E, PIC32CM MC00
  Family Data Sheet, revision E, chapter 46 "Schematic Checklist"** part by
  part: Figure 46-1 and Table 46-1 (supply, decoupling, the VDDANA bead,
  VDDCORE), Figure 46-5 and 46.5 (reset), 46.8 with Table 46-7 and Figure
  46-12 (SWCLK pull-up, the Cortex debug header). `make_board.py` restates
  no value: each part carries the record's own source text. 15 parts.
* **The board's own parts** say they are not in the checklist: supply
  header, UART header, LED with its resistor, button, on the pins the
  PIC32CM MC00 Curiosity Pro uses (DS70005440A: LED0 PA24 active low, SW0
  PA25, SERCOM0 on PA06/PA07), so that kit's `hello` image runs here.
* **Footprints** are nine files of the KiCad 10.0.8 library, in
  `eda/library/kicad-footprints` with attribution.

The pipeline (`pp-eda board`, `pp_eda.build_board`, the `golden` test):

| Step | Result |
|---|---|
| description to design | 21 components, 13 nets, 62 pins on nets |
| ERC | 0 errors, 0 warnings (32 free pins listed) |
| placement (by hand, in the description) | 0 errors |
| route (grid) | 53 of 53 connections, 1 pass, 234 tracks, 18 vias |
| DRC, `jlcpcb-2layer-1oz` | 0 errors, no rule skipped; 23 warnings (21 library legend lines 0.12 mm wide against 0.15, 2 legend within 0.15 mm of a pad, trimmed on export) |
| DRC, `pcbway-2layer-standard` | 0 errors |
| fabrication packets, both fabricators | 11 files zipped each; read back: 0 differing pixels on every layer, 32 of 32 plated holes |
| `.kicad_pcb` (145 kB) and `.kicad_pro` | re-read identical; second write identical |

Outputs and the SHA-256 of each (the two archives included) are in
`golden/` and `golden/report.json`; the test rebuilds and compares.

**KiCad 10.0.8 as the second opinion** (when `kicad-cli` is found:
`PP_KICAD_CLI`, else the per-user install, else the PATH; the tests say so
when they skip):

* `kicad-cli pcb drc`, with the JLCPCB minimums as its constraints,
  reports nothing on the golden board, and reports `clearance` and
  `track_width` on a copy with those two faults, as ours does.
* `kicad-cli pcb export gerbers`: KiCad's plots of top and bottom copper,
  both masks, paste and the edge are the same images as ours, 0 differing
  pixels. Its drill file has the same 32 holes.
* Independently of both, `gerbonara` 1.6.3 parses our files and counts the
  same 120 flashes and 32 holes (optional, `requirements-cam-test.txt`).

What this does not show: that a fabricator accepts the upload (not
uploaded), that the board works (not built), or that the 23 legend
warnings matter to JLCPCB (they trim legend themselves).

### A second board, not finished: the rotary angle on an OLED

`eda/examples/mc00_rotary_oled` is the first board that comes from a
prototype instead of a description written for the core: the product design
`tools/pp_web/product.py` makes of the PIC32CM MC00 Curiosity Pro with an
OLED C Click and a Rotary R Click (`docs/design/product-board.md` section
9b). `make_board.py` restates no value: parts, nets, sources and part
numbers are `product.convert()`'s through `product.description()`,
footprints are named by `tools/pp_web/parts.json` and `product.FOOTPRINTS`,
placement is by rule (the chip's block as on the acceptance board, each
Click's circuit in rows). It runs the acceptance board's steps one at a
time, so a board that does not finish still reports how far it got
(`report.json`, held by `tests/eda/test_product_board.py`):

| Step | Result |
|---|---|
| description to design | 81 components (the chip, 79 of the design's 80 parts, a supply header), 65 nets |
| left off | the EC12D encoder: no footprint (KiCad's EC12E pattern is another part's) |
| ERC | 0 errors, 0 warnings |
| placement (by rule), 92 x 68 mm | 0 errors |
| route (grid) | 177 of 189 connections, 8 passes, 1194 tracks, 167 vias; under two minutes |
| DRC, `jlcpcb-2layer-1oz` | no rule skipped; the only errors are the 12 connections not made (in 10 nets); 83 warnings (80 library legend lines 0.12 mm wide, 3 legend near a pad) |
| `kicad-cli pcb drc` (KiCad 10.0.8) on the board so far | the same 12 unconnected items; no copper violation; two warnings (a footprint not in KiCad's own library table, one legend overlap) |
| fabrication files | none: they are made only for a board with every connection routed and no DRC error, and it is "orderable" only with every part on it |
| `.kicad_pcb`, `.kicad_pro` of the board so far | written; re-read as the same 81 components |

Footprints: 15 KiCad files now (SOIC-16, SOT-23-5, SOT-23-6, SOT-343, a
1210 inductor and Nexperia's SOD-123W added), and the first of our own:
`eda/library/pp-footprints/PP_Display.pretty/PSP27801_FPC34_P0.7mm_Solder`,
the OLED module's solder tail drawn from its specification's "Suggested PCB
mounting dimensions" (A01, page 20), kept apart from the KiCad originals
with its source and what the page does not say.

What this board needs from the core, in the order it would help:

1. **Pours** (stage 2a). About half of the 189 connections are supply: 71
   to GND and 25 to VDD. As tracks they take the channels the signals need
   round the TQFP, and the connections left are mostly the chip's own pins
   (PA17, PA20, PB10, VDD, VDDANA, VDDCORE, SWCLK). Spreading the chip's
   block by 1.3 and by 1.6 routed no more (176 and 177 of 189), so it is
   not room that is missing.
2. **Rip-up of single nets and a clean-up pass** (stage 5): the router
   retries the whole board with the failed nets first and never moves a
   track that is in the way.
3. **Placement by constraint** (stage 3): decoupling at its pin, the LED
   ring round its encoder, the display's tail at an edge. Here the chip's
   block is the acceptance board's by hand and the rest is rows.
4. **A footprint for the EC12D encoder**, and a courtyard for the display's
   glass above its tail.
5. **Fabricator part numbers**: the design carries manufacturer part
   numbers for five parts (the MCU, the module, TPS61041DBVR, RB480KTL,
   PMEG3010ER,115); the passives have none (`product-board.md` question 1).

## 9. Where the graph, the bench and the core must meet

The support-circuit record names parts the bench has no type for; the core
has them as real parts with footprints. For the workspace to carry one
board from simulation to fabrication without `make_board.py`, the graph
side needs:

1. **Part types** `ferrite_bead` (two terminals `a`, `b`; for the solver a
   small series resistance), `connector` (numbered terminals, no behaviour)
   and a footprint for `button`. Until then FB1, J1 and the switches exist
   only in the description.
2. **`pcb.options` and `pcb.pin_map` from data**, not from three `if`s:
   part type to footprint name and terminal to pad number, for every type
   above (the table is `FOOTPRINT` and `PADS` in `make_board.py`).
3. **Pin electrical types on components** in the graph (`power_in`,
   `power_out`, ...), for the MCU from its pad names, so the ERC can run
   on the graph. Today the reader sets `unspecified`.
4. **`pcb_pin_maps` always in the document** passed to the core (the
   server adds it for the view; `core_document` adds it for the checks).
5. **Fabrication fields on components**: value as a fabricator reads it,
   MPN, fab part numbers, and the record's `source`.
6. **Net classes and through-hole routes in `views.pcb`**: a route must be
   able to start on either layer (`pcb_routing.add` insists on `F.Cu` at
   both ends), and the outline must not be limited to a rectangle from
   the origin.
7. **The front end** can load `pp_eda_wasm` for live checks and exact pad
   shapes (`copper_shapes`) in place of its box approximation.

## 10. Stage plan, updated

Done in stage 1: model, KiCad I/O, DRC and ERC with two fabricator
profiles, fabrication outputs with read-back, bindings, a router interface
with a grid router, one board end to end, KiCad as a standing oracle.

What was learned:

* KiCad as an oracle earns its keep at once. It found the duplicate-pad
  connectivity rule and a legend clash our checks did not have, and it
  confirms our plots pixel for pixel. Keep it in CI, behind `PP_KICAD_CLI`.
* The single shape primitive carried every check, the router and the
  read-back, and no polygon-clipping crate was needed. Pours will need one.
* The pinned dialect had to be KiCad 10's: the research note's "write
  KiCad 9's" would have meant numbered nets that KiCad 10 no longer writes.
* Routing a small board was the easy part once legality was shared with
  the DRC. Placement was by hand and was where the time went.

Next, in order:

| Stage | Build | Why now |
|---|---|---|
| 2a. Pours | zones filled with clearance, thermal reliefs, island removal (`i_overlay`, MIT or Apache-2.0); connectivity through them; `G36` regions out | a real ground plane; most GND tracks on the golden board go away |
| 2b. Arcs | outline arcs and rounded corners, track arcs; mask-bridge check; legend against legend | boards with rounded edges read today as "no outline" |
| 3. Placement | constraints (decoupling at its pin, connectors at edges), courtyard legalisation, a score | the golden board's placement table becomes a rule set |
| 4. Graph on the core | section 9; `pcb.py` on the core's footprint reader; wasm in the PCB view | one path from workspace to packet |
| 5. Routing | neck-down, clean-up, rip-up of single nets; Freerouting bake-off through `ExternalRouter`; then our own where it wins | quality, measured on a corpus |
| 6. Schematic | `.kicad_sym` reading, a generated schematic drawing, `.kicad_sch` out | review by humans who read schematics |
| 7. Parts | verified fabricator part numbers and rotation offsets, from a parts source with a clear licence | assembly orders, not only bare boards |
| 8. More layers | four-layer stack-ups, blind vias in the model, impedance rules | boards the two-layer class cannot do |

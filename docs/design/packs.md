# Packs: a slim core, and the rest when you need it

Status: step 1 built (2026-10-29: manifests and fidelity labels, no change in behaviour); the
rest is a plan. Owner's asks:
- make the VS Code extension modular, so people download what they need and the emulator stays
  slim;
- a standalone program for people without VS Code, and for sales demos to audiences of every
  technical level: one download, works offline, opens straight into scenarios that cannot break;
- keep trust honest as boards multiply: say which boards and Clicks were checked against silicon.

The same packs serve the extension, the standalone app, the CLI, CI containers and the MCP
server. The engine stays headless: it owns the packs, and every front end asks it.

Not yet included: the work on the other computer (a PCB and circuit layout, more boards that are
not device-tested). Reconcile before building step 1.

## 1. What the 63 MB VSIX holds today

Measured from the 0.6.3 staging folder (`vscode/engine/`, uncompressed, about 202 MB):

| Part | Size | Who needs it |
|---|---|---|
| Python 3.12 and wheels | 86 MB | everyone; about 35 MB of it is the MCP server's dependencies (pywin32 about 20 MB, cryptography 11 MB, pydantic 10 MB) |
| gdb-multiarch | 64 MB | only people who debug on the twin |
| QEMU Arm | 27 MB (+4 MB shared DLLs) | PIC32CM, SAM E51 boards |
| QEMU AVR | 5.4 MB | AVR boards |
| Device data (`devices/*.json`) | 5.5 MB | per device: 0.6-2.7 MB each |
| Click art and catalog | 4.7 MB | 38 Clicks |
| Board art | 3.4 MB | 4 boards, 0.5-1.4 MB each |
| Engine code, page, demo firmware | about 1.5 MB | everyone |

**The runtime is the weight, not the content.** Splitting boards into packs alone would save
little; making gdb, MCP and each QEMU optional is what makes the core slim. Content packs still
matter for growth: at hundreds of boards and Clicks, the content grows past the runtime.

## 2. The packs

| Kind | Holds | Example |
|---|---|---|
| **core** | the engine (`tools/pp`, `tools/pp_web`), the page, the pack manager, a Python without the MCP dependencies | `core` |
| **engine** | one QEMU build and its DLLs | `qemu-arm`, `qemu-avr` |
| **family** | device data for a device family, as MPLAB's DFPs are per family | `pic32cm-mc`, `pic32cm-jh`, `avr-ea`, `same5x` |
| **board** | a board: `board.json`, its art, demo firmware, templates that use it; needs a family and an engine | `ev15n46a`, `ev66e56a` |
| **clicks** | Click art and catalog entries, in groups | `clicks-sensors`, `clicks-displays` |
| **tool** | optional features | `debug` (gdb), `assistant` (MCP and its dependencies), `analog` (ngspice: a licence decision, FFTW is GPL) |

The page shows what is installed; picking something not installed offers to fetch it and what
it needs (a board brings its family and engine).

A Click's model lives in QEMU (`mikrobus_clicks[]`), so a Click pack is art and catalog only. It
declares the model it needs, and the pack manager checks that the installed engine has it.

## 3. A pack

A zip with a `pack.json` at its root:

```json
{"id": "ev15n46a", "kind": "board", "version": "1.2.0",
 "requires": {"core": ">=0.7", "pic32cm-mc": ">=1.0", "qemu-arm": ">=0.7"},
 "provides": {"boards": ["ev15n46a"], "templates": ["mc00-rotary-oled", "mc00-thermo"]},
 "fidelity": {"ev15n46a": "silicon"},
 "licence": "MIT", "sha256": "..."}
```

- **fidelity** per board and Click: `silicon` (checked on a real board), `datasheet` (built from
  the documents, not yet run on hardware), `estimated` (art or behaviour partly guessed, notes
  say what). The palette shows it as a badge. Untested boards ship as `datasheet`. It lives in
  `board.json` and in each `clicks.json` entry as `{"level": ..., "checked": "what was checked,
  on what"}`; the pack copies it. Today: MC00 Curiosity Pro, AVR64EA48 Nano and PyKit are
  `silicon` (the PyKit only through its REPL, as `checked` says), the JH01 Curiosity Pro and all
  38 Clicks `datasheet`.
- **category** per Click (`display`, `sensor`, `input`, `actuator`, `wireless`, `interface`)
  groups Clicks into packs.
- **engine packs** carry `licence: GPL-2.0-or-later` and the QEMU version and patch range they
  were built from, which is how the source offer travels with the binary.
- Packs are built from the repo by a script that also writes the index; nothing is hand-edited.

## 4. Where packs come from and go

- **Index:** a `packs.json` listing every pack, its versions, sizes, hashes and download URLs.
  First host: GitHub release assets (public repo for public packs). Later: wherever Microchip
  hosts tools.
- **Install:** `~/.pp/packs/<id>/<version>/`. The engine reads content from installed packs; in
  a development checkout it reads the repo as today (no packs needed to work on the code).
- **CLI:** `pp packs list | install <id> | remove <id> | bundle <file> | import <file>`.
  `bundle` writes one offline file with chosen packs, for a sales laptop, a workshop, or a CI
  container; `import` installs it without a network.
- **VS Code:** the VSIX carries core only (plus, while packs settle, a "full" VSIX as today).
  On first use the extension asks the engine to fetch what the chosen board or template needs.
- **Standalone app:** the same core with a launcher that starts the engine and opens the bench
  in a window. A demo build ships with a bundle pre-imported and opens on a scenario list.

## 5. Order

1. **Manifests.** Done: `tools/pp/packs.py` lists the packs a checkout makes (20 today) and
   writes their `pack.json` (`py -m tools.pp packs [--json] [--write DIR]`). Engine packs ask
   their QEMU build for its machines and Click models. `tests/test_packs.py`: every file the
   VSIX ships is in exactly one pack, needs resolve, every board and Click has a fidelity and
   every Click a category, each engine has the machines and Clicks its content needs.
2. **Engine pack loader.** Read boards, Clicks, devices, templates and firmware from installed
   packs, falling back to the repo. Tests run both ways.
3. **Fidelity badges** in the palette and side panel.
4. **Build and index packs** in CI; publish as release assets.
5. **Pack manager:** `pp packs` commands, on-demand install from the page, offline bundles.
6. **Slim VSIX:** core only, with first-use fetching; drop gdb, MCP and QEMU from the core.
7. **Standalone launcher and demo build.**
8. **Opt-in feedback data** (separate design): which packs, boards and features people use,
   anonymous and off unless chosen.

## 6. Open questions

- Hosting: public release assets for public packs; how private packs (new boards before they are
  public) reach the people working on them.
- Signing packs, beyond the index's hashes.
- Whether the MCP server's dependencies can be trimmed (pywin32 and cryptography come with the
  `mcp` package on Windows), which would let `assistant` fold back into core.
- How the PCB and circuit layout work from the other computer fits: a part of the board pack,
  or its own kind.

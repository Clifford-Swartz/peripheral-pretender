# pp-eda: the EDA core

A headless electronics-design core in Rust: one design database for
schematic and board, KiCad file I/O in one pinned dialect, design-rule and
electrical-rule checks against fabricator profiles, fabrication outputs
that are read back against the model, a router interface, and bindings for
Python and the browser. Design, sources of every rule and the stage plan:
`docs/design/eda-core.md`.

```
cargo test                               # in eda/: every crate (the Python module is built by maturin)
py scripts/build_eda.py --wasm           # the Python module and the WebAssembly packages -> tools/pp_eda/
py -m pytest tests/eda -q                # the binding, the web tools on it, the wasm build under node
cargo run --release -p pp-eda -- board examples/mc00_minimum/board.json     --library library/kicad-footprints --profile profiles/jlcpcb-2layer-1oz.json --out <dir>
py eda/licences.py --check               # every linked crate is permissively licensed; the table below is current
```

| Folder | What |
|---|---|
| `crates/core` | the model (integer nanometres), geometry, canonical serialisation |
| `crates/formats` | `.kicad_pcb`, `.kicad_mod`, `.kicad_pro`; the workspace project graph; board descriptions |
| `crates/checks` | DRC, ERC, rule profiles |
| `crates/fab` | Gerber X2, Excellon, BOM, placement files, zip; the read-back check |
| `crates/router` | the router interface, a grid router, Specctra DSN and SES |
| `crates/cli` | the pipeline from description to fabrication files; `pp-eda` |
| `crates/py`, `crates/wasm` | bindings: `pp_eda_native` (abi3) and `pp_eda_wasm` |
| `profiles/` | fabricator rule profiles: data, each number with its source |
| `library/kicad-footprints/` | footprints: data under its own licence, never compiled in |
| `library/pp-footprints/` | footprints drawn here from a maker's land pattern, where KiCad has none (MIT; each says its document and page) |
| `examples/mc00_minimum/` | the first board and its golden outputs |
| `examples/mc00_rotary_oled/` | a prototype's product design as a board (`tools/pp_web/product.py`), as far as the core takes it: `report.json` |

## Licences

**This workspace.** MIT, like the rest of the repository (see `LICENSE`):
the owner's decision of 2026-11-11. The repository is private and the
crates are marked `publish = false`, so nothing here is released by that.

**What may be linked.** Only permissively licensed crates: MIT, Apache-2.0,
BSD, Zlib, ISC, Unicode, Unlicense, BSL-1.0, 0BSD, and MPL-2.0 at most. No GPL,
LGPL or AGPL code and no CC-BY-SA code is compiled in. `licences.py --check`
enforces the list against `Cargo.lock` and fails when the table below is
stale; `tests/eda` runs it.

**What is only run, never linked.** KiCad (`kicad-cli`, GPL-3.0-or-later)
is run as a separate program by the tests, as a second opinion on our
boards, when it is installed; nothing of it is in this repository. An
external autorouter (Freerouting is GPL-3.0) is likewise a separate
process that exchanges Specctra files with `ExternalRouter`. The format
knowledge in `crates/formats` comes from KiCad's file-format documentation
and from files KiCad wrote, not from KiCad's source.

**Footprints are data.** `library/kicad-footprints` holds unmodified files
of the KiCad footprint library (CC-BY-SA 4.0 with the KiCad libraries
design exception; attribution and licence text in that folder). They are
read at run time from a folder; no crate embeds one. The tests' own
footprints are written by hand in the test sources. `library/pp-footprints`
is this project's own (MIT): land patterns drawn from a part maker's
document where the KiCad library has none, each with the document, revision
and page in its description and in that folder's `README.txt`. The two
folders are kept apart so that the KiCad one stays unmodified originals.

**Every crate in `Cargo.lock`.** "linked" includes procedural-macro crates,
which run at build time and leave no code in the product; "build or test
only" never reaches a built artefact. A crate under several licences is
taken under a permitted one.

<!-- licences:begin -->
| Crate | Version | Licence | Use | In |
|---|---|---|---|---|
| adler2 | 2.0.1 | 0BSD OR MIT OR Apache-2.0 | linked | cli, fab, py |
| autocfg | 1.5.1 | Apache-2.0 OR MIT | build or test only | py |
| block-buffer | 0.10.4 | MIT OR Apache-2.0 | linked | checks, cli, core, fab, formats, py, router, wasm |
| bumpalo | 3.20.3 | MIT OR Apache-2.0 | linked | wasm |
| cfg-if | 1.0.5 | MIT OR Apache-2.0 | linked | checks, cli, core, fab, formats, py, router, wasm |
| cpufeatures | 0.2.17 | MIT OR Apache-2.0 | linked | checks, cli, core, fab, formats, py, router, wasm |
| crypto-common | 0.1.7 | MIT OR Apache-2.0 | linked | checks, cli, core, fab, formats, py, router, wasm |
| digest | 0.10.7 | MIT OR Apache-2.0 | linked | checks, cli, core, fab, formats, py, router, wasm |
| generic-array | 0.14.7 | MIT | linked | checks, cli, core, fab, formats, py, router, wasm |
| heck | 0.5.0 | MIT OR Apache-2.0 | linked | py |
| indoc | 2.0.8 | MIT OR Apache-2.0 | linked | py |
| itoa | 1.0.19 | MIT OR Apache-2.0 | linked | checks, cli, core, fab, formats, py, router, wasm |
| libc | 0.2.191 | MIT OR Apache-2.0 | linked | checks, cli, core, fab, formats, py, router, wasm |
| memchr | 2.8.3 | Unlicense OR MIT | linked | checks, cli, core, fab, formats, py, router, wasm |
| memoffset | 0.9.1 | MIT | linked | py |
| miniz_oxide | 0.8.9 | MIT OR Zlib OR Apache-2.0 | linked | cli, fab, py |
| once_cell | 1.21.4 | MIT OR Apache-2.0 | linked | py |
| portable-atomic | 1.15.0 | Apache-2.0 OR MIT | linked | py |
| proc-macro2 | 1.0.107 | MIT OR Apache-2.0 | linked | checks, cli, core, fab, formats, py, router, wasm |
| pyo3 | 0.23.5 | MIT OR Apache-2.0 | linked | py |
| pyo3-build-config | 0.23.5 | MIT OR Apache-2.0 | linked | py |
| pyo3-ffi | 0.23.5 | MIT OR Apache-2.0 | linked | py |
| pyo3-macros | 0.23.5 | MIT OR Apache-2.0 | linked | py |
| pyo3-macros-backend | 0.23.5 | MIT OR Apache-2.0 | linked | py |
| quote | 1.0.47 | MIT OR Apache-2.0 | linked | checks, cli, core, fab, formats, py, router, wasm |
| rustversion | 1.0.23 | MIT OR Apache-2.0 | build or test only | py, wasm |
| serde | 1.0.229 | MIT OR Apache-2.0 | linked | checks, cli, core, fab, formats, py, router, wasm |
| serde_core | 1.0.229 | MIT OR Apache-2.0 | linked | checks, cli, core, fab, formats, py, router, wasm |
| serde_derive | 1.0.229 | MIT OR Apache-2.0 | linked | checks, cli, core, fab, formats, py, router, wasm |
| serde_json | 1.0.154 | MIT OR Apache-2.0 | linked | checks, cli, core, fab, formats, py, router, wasm |
| sha2 | 0.10.9 | MIT OR Apache-2.0 | linked | checks, cli, core, fab, formats, py, router, wasm |
| syn | 3.0.10 | MIT OR Apache-2.0 | linked | checks, cli, core, fab, formats, py, router, wasm |
| target-lexicon | 0.12.16 | Apache-2.0 WITH LLVM-exception | linked | py |
| typenum | 1.20.1 | MIT OR Apache-2.0 | linked | checks, cli, core, fab, formats, py, router, wasm |
| unicode-ident | 1.0.27 | (MIT OR Apache-2.0) AND Unicode-3.0 | linked | checks, cli, core, fab, formats, py, router, wasm |
| unindent | 0.2.4 | MIT OR Apache-2.0 | linked | py |
| version_check | 0.9.5 | MIT/Apache-2.0 | build or test only | checks, cli, core, fab, formats, py, router, wasm |
| wasm-bindgen | 0.2.130 | MIT OR Apache-2.0 | linked | wasm |
| wasm-bindgen-macro | 0.2.130 | MIT OR Apache-2.0 | linked | wasm |
| wasm-bindgen-macro-support | 0.2.130 | MIT OR Apache-2.0 | linked | wasm |
| wasm-bindgen-shared | 0.2.130 | MIT OR Apache-2.0 | linked | wasm |
| zmij | 1.0.23 | MIT | linked | checks, cli, core, fab, formats, py, router, wasm |
<!-- licences:end -->

`pyo3` is pinned to 0.23 (its abi3 build serves CPython 3.9 and later).
`sha2` is 0.10 and `miniz_oxide` 0.8 because those are the lines the rest
of the tree resolves to. Evaluated and not linked: `kiutils-rs` 0.2.0
(MIT; see the design note for why), `gerber-types` and `gerber_parser`
(MIT or Apache-2.0; our writer and reader are about 700 lines and are
checked against KiCad's plots and an independent parser), `i_overlay`
(MIT or Apache-2.0; wanted for copper pours, the next stage).

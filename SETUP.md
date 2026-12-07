# Setting up Peripheral Pretender on a new machine

Written for an AI coding agent (or a person) setting this up from scratch. Every step ends with
a check; do not go on until it passes. Windows 11 x64 is the tested host. Linux and macOS
should work for the QEMU and Python parts (see `qemu/README.md`), but no one has tried them yet.

Pick a path:

- **A. Just run it.** Install the VS Code extension from Releases. It carries the runtime, Python
  and gdb, so you need no compilers or builds. About 5 minutes.
- **A2. Run the 840-board Web Bench from source (Renode 1.17).** Unpack portable Renode 1.17.0,
  optionally build the 6 custom `tlib` CPU cores (`renode/setup.sh`), and launch `py -m tools.pp_web`.
  Missing Microchip `.atpack` device packs download and compile automatically on first boot. About 5–10 minutes.
- **B. Develop it.** Build the QEMU fork, Renode cores, firmware and tools, and run the test suites. About
  an hour, most of it installing tools; the QEMU and Renode core builds take minutes.
- **Qualify a board with Renode.** Follow [the Windows source workflow](#windows-qualify-another-board-from-a-source-checkpoint).
  This path uses Renode and does not require building QEMU.

Before touching hardware, read the rules in `CLAUDE.md`. A physical board is read-only unless
its owner approves programming, erasing, resetting or halting it.

## A. Just run it (VS Code extension)

1. Install [VS Code](https://code.visualstudio.com/). To debug on the twin you also need the
   C/C++ extension (`ms-vscode.cpptools`); the MPLAB extension pack includes it.
2. Download the extension from this repository's Releases and install it:

   ```
   curl -LO https://github.com/Clifford-Swartz/peripheral-pretender/releases/latest/download/peripheral-pretender-win32-x64-0.21.5.vsix
   code --install-extension peripheral-pretender-win32-x64-0.21.5.vsix
   ```

   (Or download it from the Releases page in a browser.)

3. **Check:** reload VS Code. A chip icon appears in the activity bar on the left. Click it and
   then a board, for example "PIC32CM MC00 Curiosity Pro". The board opens beside the editor
   running its demo firmware, and its LED blinks.

How to use it (boards, Clicks, F5 debugging, MPLAB builds) is in `vscode/README.md`.

## B. Develop it (Windows 11)

### 1. Tools

| Tool | How | Needed for |
|---|---|---|
| Git, GitHub CLI | `winget install Git.Git GitHub.cli` | everything |
| Python 3.12 | `winget install Python.Python.3.12` (the `py` launcher) | tools, tests, generator |
| MSYS2 | `winget install MSYS2.MSYS2` (installs to `C:\msys64`) | QEMU build, Arm firmware |
| MPLAB XC8 v4.00 | microchip.com, default install path | AVR firmware (`firmware/avr-hello`) |
| MPLAB X v6.20 + XC32 | microchip.com | only `examples/mplab/` |
| Node.js 22 | `winget install OpenJS.NodeJS.LTS` | only rebuilding the VS Code extension |

In the **MSYS2 UCRT64** shell (Start menu: "MSYS2 UCRT64"):

```
pacman -Syu          # updates the core and closes the shell: open it again and repeat
pacman -Syu
pacman -S --needed base-devel git \
  mingw-w64-ucrt-x86_64-toolchain mingw-w64-ucrt-x86_64-cmake mingw-w64-ucrt-x86_64-meson mingw-w64-ucrt-x86_64-ninja \
  mingw-w64-ucrt-x86_64-pkgconf mingw-w64-ucrt-x86_64-glib2 mingw-w64-ucrt-x86_64-pixman \
  mingw-w64-ucrt-x86_64-dtc mingw-w64-ucrt-x86_64-python mingw-w64-ucrt-x86_64-gdb-multiarch \
  mingw-w64-ucrt-x86_64-arm-none-eabi-gcc mingw-w64-ucrt-x86_64-arm-none-eabi-newlib
```

Optional: circuits simulated alongside the twin (`pp run --circuit`, a bench with a
capacitor) need ngspice's shared library:

```
pacman -S --needed mingw-w64-ucrt-x86_64-ngspice
```

**Check:** in UCRT64, `arm-none-eabi-gcc --version` and `ninja --version` both answer.

### 2. Clone and Python packages

The repository can live anywhere, even in a path with spaces. The QEMU fork cannot, because
QEMU's configure rejects spaces, so it goes in `C:\pp\pp-qemu` below. The MPLAB example has
paths up to 171 characters inside the repository: clone into a short folder (such as
`C:\src`), or enable long paths first, or the checkout fails with "Filename too long".

```
git config --global core.longpaths true
git clone https://github.com/Clifford-Swartz/peripheral-pretender.git
cd peripheral-pretender
py -m pip install --user -r requirements.txt
py scripts/fetch_packs.py
```

`fetch_packs.py` downloads the pinned device packs and CMSIS into `%USERPROFILE%\.mchp_packs`.
Pass `--device <part>` to pre-fetch one chip's DFP or `--all` for all 136 Microchip DFPs
(when running Renode platforms via `tools.pp_renode` or `tools.pp_web`, any missing `.atpack`
is also fetched automatically on first boot unless `PP_NO_AUTO_FETCH=1` is set).

To run all 6 custom non-Arm CPU cores (`avr`, `pic16`, `pic18`, `pic24`, `mips`, `dspic33a`) in
portable Renode 1.17.0 (`C:\pp\renode\renode_1.17.0-portable`), build and install them once from
the MSYS2 UCRT64 shell:

```
renode/setup.sh --install /c/pp/renode/renode_1.17.0-portable /c/pp/pp-renode
```

**Check:** `py -m pytest tests/generator -q` passes; skips are fine at this point.

### 3. Build the QEMU fork

The fork is upstream QEMU v11.1.2 plus the patches in `qemu/patches/`. Never send any of it
upstream: QEMU declines AI-generated contributions. In the UCRT64 shell (`/c/...` paths):

```
cd "/c/<path to>/peripheral-pretender"
qemu/setup.sh /c/pp/pp-qemu
```

This clones QEMU, applies the patches with `git am` and builds `qemu-system-arm` (in
`build/`) and `qemu-system-avr` (in `build-avr/`). Measured on a 32-thread PC: 47 s to
configure and 5 min to compile the Arm build from scratch, the AVR build less; expect 10-30
minutes depending on cores, plus the clone. Changing a model later rebuilds only what it touches
(`ninja` in `build/`), usually seconds.

**Check:** `/c/pp/pp-qemu/build/qemu-system-arm.exe -M help | grep pic32cm` lists
`pic32cm-jh01-cpro` and `pic32cm-mc00-cpro`, and `/c/pp/pp-qemu/build-avr/qemu-system-avr.exe
-M help | grep cnano` lists `avr64ea48-cnano`.

### 4. Environment variables

The tools find QEMU through these. Set them once from PowerShell or cmd:

```
setx PP_QEMU      C:/pp/pp-qemu/build/qemu-system-arm.exe
setx PP_QEMU_AVR  C:/pp/pp-qemu/build-avr/qemu-system-avr.exe
setx PP_QEMU_SRC  C:/pp/pp-qemu
setx PP_MSYS2_BIN C:/msys64/ucrt64/bin
```

Open a new shell afterwards. `PP_MSYS2_BIN` is where QEMU's DLLs live. To run QEMU by hand
outside MSYS2, put that folder on `PATH` first.

### 5. Firmware

The test firmware runs unchanged on the twin and on the real boards. Build it in UCRT64. The
Makefiles need the pack folder spelled out, because `bash -lc` does not see `USERPROFILE`:

```
P="C:/Users/<you>/.mchp_packs"
make -C firmware/hello PACKS="$P"                              # JH01 Curiosity Pro
make -C firmware/hello BOARD=pic32cm_mc00_cpro PACKS="$P"      # MC00 Curiosity Pro
for f in firmware/hello/tests/*.c; do                          # the demos and checks
  make -C firmware/hello BOARD=pic32cm_mc00_cpro APP=$(basename "$f" .c) PACKS="$P" \
    >/dev/null 2>&1 || echo "skipped $(basename "$f" .c) (another board's)"
done
make -C firmware/avr-hello PACKS="$P"                          # AVR64EA48 (needs XC8)
```

**Check:** `py -m tools.pp run firmware/hello/build/pic32cm_mc00_cpro/hello.elf --machine
pic32cm-mc00-cpro` prints the firmware's transcript and exits 0.

### 6. Generated tables and the test gate

The generator turns the device packs' ATDF files into QEMU register tables and
`devices/*.json`. Its report files are not committed, so on a fresh clone run it once. The
exact command is in the assertion message of `tests/generator/test_outputs.py`; it starts
`py generator/atdf2qemu.py --atdf ...`.

```
py -m pytest tests harness/tests -q
```

**Check:** the run exits 0. On the original machine that is about 390 passed. A test whose
firmware was not built skips and names the `make` command it needs. Gate on the exit status,
not on the word "passed".

### 7. The web board view and the extension

```
py -m tools.pp_web --port 8478 --board ev15n46a
```

Open http://127.0.0.1:8478, drop an ELF on the page, plug Clicks into the headers.
`--watch <project folder>` runs each new build of an MPLAB project as it lands.

To rebuild the VS Code extension: `py scripts/build_vsix.py` (needs Node 22; in `vscode/`, run
`npm ci` once first). It stages QEMU, Python and gdb into `vscode/engine/`, smoke-tests them and
writes `vscode/peripheral-pretender-win32-x64-<version>.vsix`.

### 8. The EDA core (optional)

The PCB checks and fabrication export of the web view run on a Rust library, `eda/`
(`docs/design/eda-core.md`). Without it they fall back to pure Python, so this step is only
needed to work on boards or on the core itself. It needs Rust (rustup, the stable toolchain)
and `py -m pip install --user maturin`.

```
py scripts/build_eda.py          # builds the Python module into tools/pp_eda/
py -m pytest tests/eda -q
```

For the browser build add `--wasm` (once: `rustup target add wasm32-unknown-unknown` and
`cargo install wasm-bindgen-cli --version <the wasm-bindgen version in eda/Cargo.lock>`). In `eda/`,
`cargo test` runs the core's own tests; with KiCad 10 installed (or `PP_KICAD_CLI` set to its
`kicad-cli`) they also ask KiCad for a second opinion on the golden board.

## Known gotchas

- **Spaces in paths.** QEMU's configure rejects them; that is why the fork lives in
  `C:\pp\pp-qemu`.
- **Line endings.** `.gitattributes` keeps the patches, the shell scripts and the generated
  data byte-exact. Most patches are LF, but 22 carry the CRs of a few CRLF fork files, and
  `setup.sh` applies them with `git am --keep-cr`; it stops before cloning if your checkout
  changed the patches' line endings (`git checkout -- qemu/patches` puts them back).
  `qemu/setup.sh` itself must be LF.
- **QEMU DLLs.** `qemu-system-*.exe` needs `C:\msys64\ucrt64\bin` on `PATH`, or `PP_MSYS2_BIN`
  for the tools.
- **Debug port.** Debug QEMU with `-gdb tcp:127.0.0.1:<port>`, never `-s`: on Windows it binds
  every interface and Windows Firewall asks for admin.
- **AVR busy-wait delays.** `_delay_ms()` is not to scale on the AVR twin, because icount counts
  instructions, not cycles. Timer-based timing is exact. This is an open item in
  `docs/handoff.md`.

## What to read next

1. `CLAUDE.md`: the project's decisions and rules, written for coding agents.
2. `docs/handoff.md`: where everything stands, and the open items.
3. `playbooks/README.md`: adding a board or a Click board, step by step.
4. `docs/design/v0-vertical-slice.md` and `docs/walkthrough.md`: how the twin is built.

## Windows: qualify another board from a source checkpoint

Use the reviewed checkpoint branch/commit that contains the qualification
scripts. The default GitHub branch must not be assumed to contain local work.
Publishing a checkpoint and checking it from a clean clone are separate from
passing tests in an existing development checkout.

Start with the Windows prerequisites in Part B, including native VS Code with
the Microchip MPLAB and Microsoft C/C++ extensions. Check out the reviewed
checkpoint commit and create an isolated Python 3.12 x64 virtual environment.
From the repository root:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -c requirements-windows-qualification.txt
.\.venv\Scripts\python.exe scripts/bootstrap_qualification_windows.py
npm --prefix vscode ci
npm --prefix vscode run compile
```

`requirements-windows-qualification.txt` pins the resolved Python packages used
by the Windows qualification checks. The extension dependencies are pinned by
`vscode/package-lock.json`. Downloads still need network access; this is a
source workflow rather than an offline installer.

The saved native build tasks include both MSYS2's `ucrt64/bin` compiler tools
and `usr/bin` shell utilities. They use `C:\msys64` by default; set `MSYS2_ROOT`
before generating a fixture if MSYS2 lives elsewhere. Keep that toolchain path
free of spaces, as the firmware Makefile executes its compiler prefix through
the shell. Renode's native-core build also needs CMake, GCC and make on PATH
(or explicit tool paths as described in the pinned build procedure).

Download the vendor headers needed by the selected board. For EV29G58A:

```powershell
.\.venv\Scripts\python.exe scripts/fetch_packs.py --packs-dir 'C:\PP\device-packs' --pack PIC32CM-JH_DFP --pack CMSIS
```

`--pack` can be repeated to select pinned pack names; omit it to fetch all
registered packs. Keep vendor headers separate from PP's installed runtime
packs. Pass this same `--packs-dir` to the setup checker and fixture factory.

Install Renode 1.17.0 and set `PP_RENODE` to its executable in the environment
used to launch the PP development window. Build the source models against that
runtime:

```powershell
$env:PP_RENODE = 'C:\Tools\Renode\renode.exe'
.\.venv\Scripts\python.exe -m tools.pp_renode.assembly
```

Exact EV29G58A C0 additionally needs the separately named ARMv6-M native
contract v2. Follow [the pinned native build procedure](renode/README.md#exact-c0-cortex-m0-native-contract),
using a fresh build directory and the local Renode installation. Other
parts/revisions keep their selected stock or existing core. The DLL cache is
specific to the model sources and installed Renode assemblies; it is rebuilt
locally when needed.

Check the software prerequisites, replacing `Code.exe` with the actual native
VS Code executable on that computer:

```powershell
.\.venv\Scripts\python.exe scripts/check_qualification_setup.py --board ev29g58a --revision 2 --packs-dir 'C:\PP\device-packs' --code 'C:\Path\To\Code.exe' --output setup-check.json
```

The checker reports missing source files, board facts/mode plans, Python
packages, firmware headers/toolchain, compiled extension entry points, Renode
models/native contract and VS Code debug extensions. It reports paths discovered
on the local machine and the `peripheralPretender.engineRoot` and
`peripheralPretender.python` settings to use for a source development profile.
Apply those settings to the PP development window, which loads this checkout's
`vscode` extension. Installed extension packs use their own runtime setup.
The checker performs no probe operations and reads no provider credentials;
software availability alone does not qualify a board or verify its connection.
The bootstrap installs the checksum-pinned Python.org embedded runtime used by
the Windows process supervisor, using the VSIX builder's core-wheel recipe.
It creates a new runtime or verifies its receipt; it refuses to overwrite a
different existing runtime. It performs no probe operations. The source Python
environment also installs `aiohttp`, which the web/simulator runtime imports.

Choose the actual local probe, exact board/device and observed silicon revision.
Generate new, isolated artifacts using the reusable factory:

```powershell
.\.venv\Scripts\python.exe scripts/prepare_board_goal.py --board ev29g58a --serial 'REPLACE_WITH_LOCAL_PROBE' --revision 2 --output new-board.goal.json
.\.venv\Scripts\python.exe scripts/prepare_firmware_peripheral_fixture.py 'C:\PP-Qualification\fresh' --board ev29g58a --serial 'REPLACE_WITH_LOCAL_PROBE' --revision 2 --packs-dir 'C:\PP\device-packs' --include-characterization
```

For a reviewed selection, the native harness uses those saved recipes, builds
once and compares the identical ELF on Renode and the selected physical board:

```powershell
.\.venv\Scripts\python.exe scripts/run_hardware_recovery_test.py --code 'C:\Path\To\Code.exe' --workspace 'C:\PP-Qualification\fresh' --serial 'REPLACE_WITH_LOCAL_PROBE' --device PIC32CM5164JH01048 --suite peripherals --cases tcrst,tc --report fresh-comparison.json --timeout 600
```

These example cases are reviewed for the exact C0 board; select the manifest's
supported cases for a different board. Supply actual local `--preserve-pid`
values for any existing demo sessions that should be checked across the run.
The harness owns its isolated VS Code profile/job and retains terminal reports
and cleanup evidence. PP chat can invoke the same saved recipe/matrix workflow;
configure its model provider locally when using chat. Direct CLI execution does
not require a model API key.

A board absent from the catalog, reviewed facts/mode plan or self-test manifest
needs that source review first. Follow [the qualification procedure](docs/design/board-qualification.md)
and retain explicit unsupported/fixture gaps. A new probe receives a new goal
and physical evidence; another probe's dated results do not qualify it.
Historical experiment receipts may reference absolute workstation paths. They
remain archived evidence rather than dependencies for starting a new board;
a full portable historical-evidence export is separate work.

For the reviewed EV29G58A challenge/released-acquisition workflow, prepare and
freeze an isolated fixture before planning or native execution:

```powershell
.\.venv\Scripts\python.exe scripts/prepare_firmware_acquisition_fixture.py 'C:\PP-Qualification\acquisition' --board ev29g58a --serial 'REPLACE_WITH_LOCAL_PROBE' --revision 2 --packs-dir 'C:\PP\device-packs'
.\.venv\Scripts\python.exe scripts/freeze_firmware_acquisition.py 'C:\PP-Qualification\acquisition'
.\.venv\Scripts\python.exe scripts/freeze_firmware_acquisition.py 'C:\PP-Qualification\acquisition' --check
```

Then use the native harness with `--suite peripherals` on this workspace and a
fresh report path. Add `--app nvmrelease --repeats 2` during preparation for the
reviewed buffered NVM history comparison. The generated **PP qualification
freeze** task is available through PP's existing task tools. For explicit
unrelated-process guards, pass identical local `--preserve-pid` arguments to
freeze creation and native testing. Refresh after any frozen input changes;
older snapshots/reports remain immutable evidence. This requires the matching
source development checkout and does not qualify a different board or probe.

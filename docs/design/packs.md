# Packs: a slim core, and the rest when you need it

Status: steps 1, 2, 5 and 6 built (2026-11-04: the loader, the pack manager, the page's and the
extension's installs, the slim VSIX); nothing is published yet, so a slim VSIX can only fetch from
an index you point it at. Steps 3, 4, 7 and 8 are still a plan. Owner's asks:
- make the VS Code extension modular, so people download what they need and the emulator stays
  slim;
- a standalone program for people without VS Code, and for sales demos to audiences of every
  technical level: one download, works offline, opens straight into scenarios that cannot break;
- keep trust honest as boards multiply: say which boards and Clicks were checked against silicon;
- engines are packs too, so a second emulator (Renode, which many teams already run in CI) is an
  install for those who want it, not weight for everyone (section 5).

The same packs serve the extension, the standalone app, the CLI, CI containers and the MCP
server. The engine stays headless: it owns the packs, and every front end asks it.

Integrated on the workspace branch: circuit and PCB editing, routing and manufacturing export,
docked VS Code editors, the AI Assistant, seven bare-package views, and model coverage.
The fleet contains 60 development-board definitions; that inventory is not a claim that
every board or peripheral has been compared with physical hardware.

## 1. What the weight is

Measured from the 0.6.3 staging folder (`vscode/engine/`, uncompressed, about 202 MB, a 63 MB
VSIX), with 4 boards:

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

At 4 boards the runtime was the weight. At 60 it is not: board art hardly compresses, while the
device files, 89 MB on disk, zip to 5. Measured from the packs of 2026-11-04 (98 packs, 213 MiB
zipped):

| Packs | Zipped | Note |
|---|---|---|
| 60 boards | 57 MiB | median 0.5 MiB, largest 6.4 MiB |
| 27 families | 5.3 MiB | |
| 6 Click groups | 4.2 MiB | |
| `debug` (gdb) | 20 MiB | 60 MiB on disk |
| `assistant` (MCP) | 15 MiB | 39 MiB on disk |
| `qemu-arm`, `qemu-avr` | 7, 3.7 MiB | |
| `renode` | 102 MiB | 293 MiB on disk; never was in the VSIX |

The slim VSIX is 30.2 MiB: Python and aiohttp, the core, both QEMUs, the four boards checked
against silicon and the families and Click groups they need (`packs.BUNDLED`, 13 packs). Without
packs the next VSIX would have been about 125 MiB, and growing by a megabyte a board.

## 2. The packs

| Kind | Holds | Example |
|---|---|---|
| **core** | the engine (`tools/pp`, `tools/pp_web`), the page, the pack manager, a Python without the MCP dependencies | `core` |
| **engine** | an emulator: one QEMU build and its DLLs, or Renode | `qemu-arm`, `qemu-avr`, later `renode` |
| **family** | device data for a device family, as MPLAB's DFPs are per family | `pic32cm-mc`, `pic32cm-jh`, `avr-ea`, `same5x` |
| **board** | a board: `board.json`, its art, demo firmware, templates that use it; needs a family and one of the engines it runs on | `ev15n46a`, `ev66e56a` |
| **clicks** | Click art and catalog entries, in groups | `clicks-sensors`, `clicks-displays` |
| **tool** | optional features | `debug` (gdb), `assistant` (MCP and its dependencies), `analog` (ngspice: a licence decision, FFTW is GPL) |

The page shows what is installed; picking something not installed offers to fetch it and what
it needs (a board brings its family and an engine it runs on, QEMU unless you pick another).

A Click's model lives in QEMU (`mikrobus_clicks[]`), so a Click pack is art and catalog only. It
declares the model it needs, and the pack manager checks that the installed engine has it.

## 3. A pack

A zip with a `pack.json` at its root:

```json
{"id": "ev15n46a", "kind": "board", "version": "1.2.0",
 "requires": {"core": ">=0.7", "pic32cm-mc": ">=1.0"},
 "runs_on": {"qemu-arm": "silicon", "renode": "registers"},
 "provides": {"boards": ["ev15n46a"], "templates": ["mc00-rotary-oled", "mc00-thermo"]},
 "fidelity": {"ev15n46a": "silicon"},
 "licence": "MIT AND Apache-2.0 AND LicenseRef-Microchip-Board-Art AND ...",
 "licences": ["Apache-2.0", "LicenseRef-Microchip-Board-Art", "MIT", "..."],
 "components": ["peripheral-pretender", "microchip-board-art", "..."],
 "notices": ["LICENSES/LICENSE", "...", "THIRD-PARTY-NOTICES.txt"], "sha256": "..."}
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
- **licences** come from `licences/inventory.yaml` (`tools/pp/licences.py`), not from the pack
  list: each component there says which files of which packs it is, its SPDX licence (or, for
  `devices/*.json` and wheels, where in the file to read it) and the notice files it needs.
  `licence` is the SPDX expression of a pack's contents, `licences` the list of what it names.
  Every pack zip, and the VSIX, carries `THIRD-PARTY-NOTICES.txt` (the subset that applies to it)
  and the texts under `LICENSES/`; a file no component covers stops the build
  (`tests/test_licences.py` checks every repository file of every pack).
- **source packs** (`qemu-src`, `debug-src`, kind `source`) carry the corresponding source of the
  GPL and LGPL binaries, in the same index and release as the binaries (GPLv2 section 3's
  "equivalent access to copy the source code from the same place", LGPLv2.1 6(d), GPLv3 6(d)):
  QEMU v11.1.2's release tarball, the exact patch series (`qemu/patches/`), `qemu/setup.sh` and a
  `BUILD.txt`, and the MSYS2 source packages of the libraries beside the binaries. Binary packs
  with GPL or LGPL parts also carry `SOURCE-OFFER.txt`: where that source is, and a three-year
  written offer (which also covers the VSIX, which is not always downloaded from the same place
  as the packs). Source packs are never installed unless asked for (`pp packs install qemu-src`).
- **engine packs** record what they were built from in `source`: the QEMU binary's git describe
  and commit, the patch series as a hash of each commit's `git patch-id`, the configure line and
  the MSYS2 package of each DLL. `qemu-src` records the same series hash, from the patch files.
  `packs.build` refuses a binary pack whose source pack does not match, a DLL whose version is
  not the inventory's, and a binary built from a dirty tree.
- **runs_on** names the engines a board runs on, each with how far the board is modelled on it:
  the same board can be silicon-checked on QEMU and registers-only on Renode. Not built: a board
  `requires` its one `qemu-*` engine, and the bench works out at run time whether Renode can take
  it (`renode_available`). This matters once a board can run on Renode alone.
- **Catalog entries travel in the manifest.** A board pack's `pack.json` holds its templates, a
  Click group's its catalog entries, so a new board needs no new core. A board `requires` the
  Click groups its templates use: without them a template sets up with its sockets empty.
- **Built packs** carry `platform` (`win32-x64`); content packs are `any`. Zips are deterministic:
  the same tree makes the same bytes.
- Packs are built from the repo by a script that also writes the index; nothing is hand-edited.

## 4. Where packs come from and go

- **Index:** a `packs.json` listing every pack, its versions, sizes, hashes and download URLs.
  First host: GitHub release assets (public repo for public packs). Later: wherever Microchip
  hosts tools.
- **Install:** `~/.pp/packs/<id>/<version>/` (`$PP_PACKS` moves it); an install can carry
  read-only ones in `<root>/packs/`. The newest version of an id is the one read.
- **Reading:** `tools/store.py`. A pack keeps its files at their repository paths, so reading is an
  overlay: `store.find("devices/x.json")` looks in the checkout, then each pack. The checkout
  comes first, so a stale pack never hides the code being worked on, and a slim install, whose
  root has only the core, reads the rest from packs. `$PP_BOARDS` folders go ahead of both, on the
  page too. Python in a pack joins the `tools` package and `sys.path` in `tools/__init__.py`.
- **Trust:** an index comes over HTTPS (plain HTTP only from this machine). Every download is
  checked against the index's sha256 and size before anything unpacks, and all of them are
  fetched before the first goes in. A pack with a path leaving it, a symlink or a name of its own
  that is not plain is refused. Signing is an open question (section 8). A pack unpacks into its
  version folder in place, `pack.json` last; a folder without one is no pack. It is not unpacked
  elsewhere and renamed: on Windows any open file under a folder (a virus scanner or an editor's
  indexer looking at what just landed) stops the folder's rename with WinError 5.
- **CLI:** `pp packs list | install <id> | remove <id> | bundle <file> <id> | import <file> |
  find <path> | build <dir>`. `bundle` writes one offline file with chosen packs, for a sales
  laptop, a workshop, or a CI container; `import` installs it without a network.
- **The page:** what is not installed is in the palette with its size; clicking fetches it, and
  a board goes on the bench. Add-ons (gdb, MCP, Renode, Click groups) have their own section. The
  engine reads the index in the background at start, except in a checkout unless
  `$PP_PACK_INDEX` is set; no network means no offers, not an error.
- **VS Code:** the VSIX carries `packs.BUNDLED`; `--full` carries everything. **Twin: Install a
  Board or Add-on** lists the rest, and F5 offers the debugger the first time it is needed. The
  MCP server registers once `assistant` is here.
- **Standalone app:** the same core with a launcher that starts the engine and opens the bench
  in a window. A demo build ships with a bundle pre-imported and opens on a scenario list.

## 5. A second engine: Renode

Renode (Antmicro, MIT) is the simulator many embedded teams already script in CI (Zephyr,
Robot Framework), and readers of the project keep asking for it; Microchip already works with
Antmicro on Renode for PolarFire SoC. As an engine pack it costs nothing for people who do not
install it, and its MIT licence makes it simpler to ship than GPL QEMU.

- **What carries over unchanged:** boards, Click art and catalog, templates, firmware, the page,
  the bench, the MCP server, packs. They become engine-agnostic once the engine sits behind one
  interface.
- **The engine interface:** start a board with Clicks plugged, load firmware, the UART, pin
  levels and button presses, Click and peripheral properties, the event stream the timeline and
  replay read, and fault injection. QEMU provides it today (QMP, chardevs, `pp-trace`); a Renode
  adapter would drive Renode's monitor and scripting interface. Features an engine does not
  have yet are greyed out on the page for boards running on it, not faked.
- **Models:** the generator gains a Renode output, platform descriptions and register
  definitions from the same ATDFs and profiles, which is the cheap part. Peripheral behaviour
  (the hand-written, silicon-checked C on the QEMU side) needs C# for Renode and is ported
  peripheral by peripheral, as boards and customers need it; `runs_on` says how far each board
  got. Click models follow the same way.
- **First slice:** a registers-only Renode platform for the MC00, generated, that boots
  `hello.elf` to its UART; then the adapter runs it from the bench. That measures the real cost
  before going further.

## 6. A board is data

A board pack can only ship without a new engine if a board is not compiled into the engine.
Since 2026-11-04 a kit that is a chip, crystals, an LED, a switch and a virtual COM port is a
`"kit"` block in its `board.json`: `tools/pp/kits.py` turns `samd21-xpro` into
`mchp-kit,chip=atsamd21j18a-soc,xosc32k-hz=32768,led0-pad=PB30,sw0-pad=PA15,vcom=3`, on the three
generic machines (`mchp-kit`, `mchp-sam-kit`, `avr8x-kit`). The kit keeps its name in every tool.
Of 60 boards 56 are data; the MC00 and JH01 Curiosity Pro, the AVR64EA48 Nano and the PyKit keep
compiled machines for the parts on them.

- **The facts stay in one place.** LED0, SW0 and the crystals were already in `board.json`; the
  block holds only the rest. All 56 were checked against the table rows they replaced before
  those were removed.
- **What still needs an engine:** a new chip, and a new peripheral model. `$PP_BOARDS` adds board
  folders; the page does not read it yet (step 2's loader).
- **What keeps an old engine honest:** a board pack needs `qemu-*` >= 0.7 and names its chip in
  `provides.chips`; engine packs list theirs (`chip=help`). An unknown fact is an unknown
  property and QEMU stops; it is never dropped.

## 7. Order

1. **Manifests.** Done: `tools/pp/packs.py` lists the packs a checkout makes (20 today) and
   writes their `pack.json` (`py -m tools.pp packs [--json] [--write DIR]`). Engine packs ask
   their QEMU build for its machines and Click models. `tests/test_packs.py`: every file the
   VSIX ships is in exactly one pack, needs resolve, every board and Click has a fidelity and
   every Click a category, each engine has the machines and Clicks its content needs.
2. **Engine pack loader.** Done: `tools/store.py` reads boards, Clicks, devices, templates,
   firmware, tools and engines from installed packs. `tests/test_store.py` runs on a slim root,
   the core's files alone in a temp folder, since in a checkout the repository answers first and
   would hide anything still reading it directly. Not done: `runs_on` (section 3), one engine
   interface.
3. **Fidelity badges** in the palette and side panel. A download's line shows its level.
4. **Build and index packs** in CI; publish as release assets. Built here by
   `scripts/build_vsix.py` into `build/packs/`; not in CI, not published.
5. **Pack manager:** done, as section 4. Missing: `update` (today `install --force`), and removing
   a pack from the page or the extension (`pp packs remove`).
6. **Slim VSIX:** done, 30.2 MiB, with the emulators and the silicon-checked boards aboard. QEMU
   is a pack like the rest, so taking it out of `BUNDLED` is one line, once first-use fetching
   has been tried on real users.
7. **Standalone launcher and demo build.**
8. **Opt-in feedback data** (separate design): which packs, boards and features people use,
   anonymous and off unless chosen.

Renode runs alongside, since it does not depend on steps 3-8:

- **R1, done (2026-10-29, Renode 1.17.0 portable in `C:/pp/renode`):** `tools/pp_renode`.
  `platform.py` writes a board's platform from its device descriptor: the CPU, NVIC and
  SysTick, flash, data flash and SRAM, the NVM rows (silicon's factory words), and every
  peripheral as a generated register block (reset values, write masks, write-1-to-clear,
  set/clear/toggle aliases, byte lanes, `...RDY` status bits ready at once). The console SERCOM
  is `models/PP_SercomUsart.cs`, our C# model; Renode compiles it at run time. Renode's own
  `SAMD5_UART` moves characters but reads back no control register, and `hello` checks them.
  `run.py` runs an ELF headless and reads the console (`py -m tools.pp_renode run <elf>`).
  `hello.elf` passes on it (`PP:EXIT 0`), and its console matches QEMU's line for line except
  the CPU ID: Renode's `cortex-m0+` reports `0x410FC231` (a Cortex-M3's), QEMU the M0+'s
  `0x410CC601`. That one is Renode's, worth a report to Antmicro. `tests/test_pp_renode.py`
  runs the generated register blocks in Python, and `hello` on Renode where it is installed.
- **R2, done (2026-10-29):** the bench runs the MC00 and the JH01 on Renode (`hello` passes on
  both; the JH01's PTC, whose registers the ATDF leaves out, is left unmapped). The PORT is
  `models/PP_Port.cs`, C# with pp-qemu's pad rules (DIR, OUT and their aliases, IN through
  INEN, pulls, WRCONFIG, PMUX and PINCFG), plus `Drive(pin, level)` and `State()` for the bench.
  `session.py`'s `RenodeSession` gives the server what a QEMU `Session` does for the console
  both ways, pad levels (LEDs), the board's buttons and reset: Renode runs headless with its
  monitor on a local port and the console on a socket terminal. A board whose device has a
  Renode CPU, a console SERCOM and a PORT offers both engines; the side panel's **Engine**
  choice restarts its firmware on the other, and the workspace keeps it. Clicks, faults, the
  timeline, record and replay and the debugger stay QEMU's: the page says so, and a run that
  needs them is refused with the reason. (Since 2026-11-11 the workspace on Renode has the
  Clicks with their panels, the parts bench, wired Clicks and the timeline's pads, the engine
  comes from the board's `"engine"` or the workspace, and a run Renode cannot do goes to
  pp-qemu with the reason shown: `docs/design/renode-workspace.md`.) Pacing: Renode charges every instruction at
  `PerformanceInMips` whatever the host manages, so polling firmware ran at 0.13 of real time
  at 100 MIPS; the session now sets it each second a little under what the host keeps up with
  (9-16 MIPS on this machine, the chip's 48 at most), and blinky blinks at 1.99 Hz for 2.
  Tests: blinky on a `RenodeSession` on both boards (LED, console, SW0) and the engine switch
  through the server. The AVR64EA48 has no Renode CPU; the PyKit has no console SERCOM
  (CircuitPython's REPL is USB), so both stay QEMU-only.
- **R3, in progress:** behaviour ported peripheral by peripheral, measured against silicon.
  - **The yardstick:** `py -m tools.pp_renode check [--board ev15n46a]` runs every firmware/hello
    application whose output a real board gave (`golden/<device>-<rev>/`: byte goldens and
    self-checking applications) on the board's Renode platform, configured as the part captured
    (revision, serial number) at 31 MIPS (QEMU's `-icount shift=5`, as the golden tests run),
    and says which give silicon's output and where the others first part from it.
  - **The register file:** every peripheral without a model of its own is `PP_RegBlock.cs`,
    pp-qemu's `mchp_regfile.c` and `mchp_regblock.c` in C#, from a table per instance that
    `platform.py` writes from the descriptor: implemented, writable, write-1-to-clear,
    read-as-zero and enable-protected bits, aliases, read-only and write-only registers, SWRST,
    the register views of a mode selector (SERCOM), reset overrides, fuse-loaded fields
    (resolved from the NVM rows), TCC counter widths, and the interrupt from INTFLAG & INTENSET.
    It replaced R1's IronPython blocks (faster, and the same semantics as QEMU). Models of
    behaviour derive from it and override the same hooks pp-qemu's models do (`PreRead`,
    `PostWrite`, `ResetHold`, `ResetExit`, `IsEnabled`, `IrqPending`).
  - **Ported:** SERCOM USART (the console), PORT, EIC (`PP_Eic.cs`, from `mchp_eic.c`; PORT
    feeds its EXTINT and NMI inputs from the pads on function A, OR-ed as the SoC does), the
    clock tree (`PP_Gclk.cs`: generators and channels from OSCCTRL and OSC32KCTRL and the
    board's crystals, `crystals` in `board.json`, as exact periods in QEMU's Clock units), the
    TC (`PP_Tc.cs`, from `mchp_tc.c`: counting on virtual time with exact tick instants,
    commands, buffers, COUNT32 pairing, captures and the event input), and SCB.CPUID
    (Renode's `cortex-m0+` reports a Cortex-M3's; a read hook gives the M0+ r0p1's).
  - **Virtual time on Renode:** `PP_RegBlock.NowNs()` syncs the CPU (`TranslationCPU.SyncTime`)
    and reads the machine's virtual time; `VTimer` is QEMU's `timer_mod`/`timer_del` as a 1 GHz
    one-shot clock entry, which Renode bounds the CPU's run by, so it fires at its instant.
    Models find each other by name (`Peer<T>("gclk")`) and read fields by name from the
    tables (`Field("OSC48MDIV", "DIV")`), so one model serves every device whose ATDF names
    them the same.
  - **Pads and events, as pp-qemu's SoC wires them:** `PP_Port` holds the descriptor's signal
    table (which pads carry which peripheral signal, with its PMUX function). A model drives
    its signal by name (`DrivePad("WO", 0, level)`: a level, not driving, or floating with the
    pull off) and the PORT applies it on every pad muxed to it, by pp-qemu's pad rules; the
    PORT tells the model when one of its pads gets or loses that function (the OR of
    "pmux-active"). `PP_Evsys` (from `mchp_evsys.c`) holds the event table: models raise
    generators by name (`EventPulse("OVF", 0)`) and EVSYS calls its users back
    (`OnEventIn`), with user readiness, the channel clocks, EVD/OVR and CHBUSY as silicon
    showed them; the PORT is a user too (OUT/SET/CLR/TGL). Clock changes reach the models
    that asked for a clock (pp-qemu's clock callbacks): GCLK, OSCCTRL and OSC32KCTRL writes
    tell them.
  - **Also ported:** RTC (`PP_Rtc.cs`: MODE0/1/2 with the calendar, PER/CMP/OVF events,
    CLK_RTC_OSC from OSC32KCTRL, power-on reset only), FREQM (`PP_Freqm.cs`) and SERCOM
    (`PP_Sercom.cs`, from `mchp_sercom.c`: the USART on Renode's UART interface, the console
    included, the SPI and I2C hosts). Bus devices register on their SERCOM as Renode's I2C
    devices do on their controller (`dgi_i2c: ... @ sercom2 0x28`); the board's debugger data
    gateway answers there (`board.json` `dgi.i2c`), as on the board.
  - **Time at an access:** Renode lets the CPU run a block before due clock entries fire, and
    its virtual time moves in whole instructions' worth (1 us steps at 31 MIPS). A model with
    timers brings time up to each register access first (`TranslationCPU.SyncTime`), so a timer
    due by then has fired, as QEMU's icount does at an I/O instruction; the SERCOM's 10 us
    OWNER window after an I2C stop needed it. Parallel runs get their own `%APPDATA%` (Renode's
    monitor history).
  - **Clicks on Renode:** a Click with a Renode model (`CLICK_MODELS` in `platform.py`: the C#
    model, which socket pads it drives, its pull-ups) is placed on the board's mikroBUS bus
    (`board.json` `mikrobus_buses`, as pp-qemu's machine wires it) when it is plugged; Clicks
    without one stay QEMU's and the page says which run on Renode. The bench sets their
    controls through the monitor (the QEMU property `temperature` is the C# `Temperature`).
    First: the Thermo 8's MCP9808 (`PP_Mcp9808.cs`, from `mchp_mcp9808.c`), so the "Temperature
    from a Thermo 8" template runs on Renode: the slider reaches the firmware, ALERT pulls
    PB02 low, LED0 follows (`py -m tools.pp_renode run thermo.elf --click ext1=thermo8`).
  - **Analog:** DAC (`PP_Dac.cs`) and ADC (`PP_Adc.cs`, both ADCs and their host/client
    pairing, sequences, events, the analog start-up and conversion timing) from pp-qemu's
    U2214 and U2247 models. The ADC reads VDDANA or 0 on a pad the MCU drives (PP_Port's
    `PadDriven`), the DAC's VOUT on ADC0 AIN0, the SUPC's VREF, and the bench's voltages
    (`Ain`). The tables carry each field's named values from the ATDF (`EnumOf("INPUTCTRL",
    "MUXPOS", "INTREF")`), so one model serves devices that number them differently.
  - **Each Renode its own config:** Renode keeps its monitor history in the user's profile
    and runs side by side collided writing it; every run now gets a `--config` of its own
    (`run.own_config`). The scoreboard runs at 32 MIPS: at 31 Renode's virtual time moved in
    whole microseconds, too coarse for the ADC's flush timing.
  - **DMAC** (`PP_Dmac.cs`, from `mchp_dmac_u2223.c`): descriptors and write-back in the
    target's memory over the system bus, the arbiter, trigger actions, suspend/resume, CRC,
    events. Level triggers are read as the SoC sets them up (a peripheral's INTFLAG address
    and mask; ADC, DAC, SERCOM, TSENS, SDADC), and their peripherals kick the DMAC when they
    raise the flag; pulsed ones (a TC's overflow) come by name, and the DMAC tells their
    peripheral when a channel waits for them (the TC then serves every overflow).
  - **System controllers** (from `mchp_sysctrl.c`): SUPC, RSTC (`PP_Rstc`: RCAUSE, and the
    system reset other models ask for through `IPP_ResetController`), WDT (`PP_Wdt`: its 1.024
    kHz edges, synchronization, early warning, window, ALWAYSON across resets), PAC, DIVAS and
    PM. **Standby:** `PP_Gclk` hooks the CPU's WFI; with PM.SLEEPCFG = STANDBY it stops the
    channels no peripheral keeps (an enabled one with RUNSTDBY; the generator lists them, as
    pp-qemu's `pic32cm_standby_channels()`), and `PP_Pm` makes STANDBY the NVIC's deep sleep,
    which halts SysTick as the CPU clock stops on silicon.
  - **TCC** (`PP_Tcc.cs`, from `mchp_tcc.c`): the counter, waveform modes, buffering,
    commands, the waveform extension, RAMP2, dithering, events and pads. A board's active-low
    LEDs pull their pads high while nothing drives them (the generated setup drives each LED
    pad to 1 from outside, as pp-qemu's machines set its input).
  - **AC, PDEC, CCL** (`PP_Ac.cs`, `PP_Pdec.cs`, `PP_Ccl.cs`, from `mchp_ac_u2245.c`,
    `mchp_pdec.c`, `mchp_ccl.c`). New in the base for them: models hear of each other's output
    changes (`Listen`/`Tell`: the AC of the DAC's), watch pads (`IPP_Port.Watch`: the AC's AIN
    pads), take pad levels as inputs (`OnPadIn`, for the groups `PAD_INPUTS` lists: the PDEC's
    QDI, the CCL's IN; pp-qemu's "pad-<group>-in"), and are tapped (`Tap`: the CCL reads TC
    and TCC waveform outputs and the AC's comparators without a pad, and a tapped output counts
    as active, as pp-qemu ORs the CCL's tap into "pad-<group>-active").
  - **NVMCTRL** (`PP_Nvmctrl.cs`): pp-qemu's flash arrays are ROM devices (reads and fetches
    to memory, writes to the NVMCTRL). On Renode the arrays stay memories, the CPU's pages for
    them take data accesses over the bus (`TranslationCPU.SetPageAccessViaIo`), and a write
    hook per width (`SetHookBeforePeripheralWrite`) loads the page buffer and writes back what
    the array held. That routing slows constants read from flash (blinky 1.5x), so it starts at
    the first NVMCTRL command, not at the wait-state setup every program does. An 8-bit write
    is a bus error: the hook raises tlib's data abort, which the CPU takes after the store, and
    a hook at the abort's start puts the PC back on the store, so the HardFault stacks the
    faulting address as on silicon. Erased flash reads as ones (the generated setup fills the
    arrays before the image loads).
  - **The MPU** is Renode's core: SCB and MPU reads go through one NVIC read hook (a
    peripheral keeps only its last hook) that gives the M0+'s CPUID and its ARMv6-M RBAR and
    RASR masks.
  - **Score (MC00, 2026-10-29):** `hello`, `eic`, `tc`, `evsys`, `rtc`, `sercom` and `tcc` byte
    for byte as silicon; `tcio`, `freqm`, `adc`, `dac`, `adcseq`, `dacbuf`, `dmac`, `tsens`,
    `sdadc` (TSENS reads the part's factory calibration from the NVM rows), `wdt`, `sleep`,
    `tcccapt`, `tccfault`, `tccwave`, `dmatrig`, `ac`, `pdec`, `ccl` and `nvmctrl` pass their
    checks (26 of 27; 0 before R3). Left: `mpu` differs in Renode's core, which does not fault
    an access no region covers while MPU_CTRL.PRIVDEFENA is clear (a load from PORT; silicon
    and pp-qemu fault). Next: the JH01's own parts, more Click models.
- **R4, done (2026-11-04):** the `renode` pack holds the portable build and `tools/pp_renode`, which
  the core no longer imports until it is there. 102 MiB. Tried by hand from a slim install, with
  `C:/pp/renode` out of the path: `hello` reaches `PP:EXIT 0` on the pack's Renode. The build's
  smoke test covers `debug` and `assistant`, not this one, for its size; `tests/test_store.py`
  checks its command line on a stand-in. Its silicon scoreboard (`check`) stays a checkout's.
- **Cleanup after the seven Renode groups (2026-11-10, branch `renode/cleanup`):** one design
  where the groups had two. The oscillator controllers give their outputs by name through one
  interface (`IPP_ClockSources`: OSCCTRL, OSC32KCTRL, SYSCTRL alike, CLK_RTC_OSC as `"rtc"`), and
  every GCLK generator count is `IPP_ClockTree.GeneratorPeriod`. The PIC32C generation (PIC32CK,
  PIC32CZ, PIC32CM SG00/GC00) has one set of system controllers (`PP_Pic32c.cs`) on `PP_Gclk`
  with its family's GENCTRL.SRC numbering (`platform.GCLK_SOURCES`). The CPU clock reaches SysTick
  from the MCLK model only (`PP_RegBlock.SetCpuClock`; GCLK's `cpuClock` is gone). Ready bits:
  a model computes its own and a plain register file stores them, on every device; the stopgap
  (`ready_stopgap()`) stays only where pp-qemu has a model and Renode none. One fuse reader
  (`elf_nvm_words()`: section bytes, or segment bytes for an image without section headers), and
  `PP_RegBlock` reads the fuse fields from the rows again at the first access. One DSU (`PP_Dsu`,
  the BZ parts' too) and one power-on path (`PP_RegBlock`'s machine start runs `ResetExit`).
- **R5, speed (2026-11-10):** Renode is to become the main engine, kit by kit; speed came first.
  - **Start:** Renode compiled our C# models at every start (`include @PP_x.cs`, one Roslyn
    compilation per file): 9-16 s before the CPU ran. `tools/pp_renode/assembly.py` compiles
    every file in `models/` together into one DLL with Renode's own compiler (`AdHocCompiler`,
    driven from Renode's Python; no .NET SDK needed, and the same compiler `include` uses), in
    about 4 s, once; a session loads it through Renode's `TypeManager` (a generated
    `pp_models.py` that `include` runs). The DLL is cached as `<key>.dll`, the key a hash of
    the model sources and of the Renode that compiled it (its `Infrastructure.dll` and
    `Renode.dll`), in `~/.pp/renode-models` (built by the first process that needs it, the
    others wait), and the renode pack carries one built when it is staged
    (`renode-models/`, `scripts/build_vsix.py`). `PP_RENODE_MODELS=source` includes the
    sources as before, for working on a model; a DLL that cannot be built falls back to
    them. Session start (launch to CPU running, `RenodeSession`, hello): MC00 16.0 s to 3.8,
    E54 14.4 to 4.2, D21 13.2 to 3.5, V71 9.5 to 4.2, WBZ451 11.8 to 4.2. What is left is
    Renode's own start (.NET and its scan of its assemblies, about 2.3 s) and the platform.
  - **Polling:** profiled with every peripheral access logged (MC00, E54, D21 Harmony
    examples). The time goes to Renode's bus, not to our models: a read of a `PP_RegBlock`
    register costs about 0.45 us, Renode's floor for a peripheral access is about 0.4 us, and
    a read that syncs time (`TranslationCPU.SyncTime`: SysTick's VAL in Renode's own NVIC,
    our models with timers) about 1.3 us, against 0.01 us for an instruction. The hot loops
    were Harmony's `SYSTICK_DelayMs` (SysTick VAL, 85-98% of all accesses in `clock_config`,
    `adc_sample`, `sdadc_sample`: about 10 s of host time per virtual second at 48 MIPS) and
    `port_led_on_off_polling` (PORT IN and OUTSET/OUTCLR). Two fixes, neither visible to
    firmware: a PORT write that changes no register no longer recomputes every pad (that
    loop 43.5 s per virtual second to 14.6), and the v8m SCB.CPUID read hook (SAM L1x,
    PIC32CM Lx, PIC32CK) is given its word's range, so the NVIC's other reads (SysTick VAL)
    no longer run it (a third faster). SysTick delays stay Renode's: VAL is exact only after
    a time sync, and a cheaper VAL would change what the firmware reads. No status-bit loop
    (SYNCBUSY, RDY) showed up hot in these examples: the models' ready bits come at once or
    on a timer that ends the CPU's block.
  - **Tests share a Renode:** `tools/pp_renode/host.py` keeps one Renode with the models
    loaded; `run()` and `monitor()` use it while `host.shared()` is active
    (`tests/renode/conftest.py` does for the whole run; `PP_RENODE_SHARE=0` gives each case
    its own). Each use starts from `EmulationManager.Clear()`: a new emulation, so no machine,
    time source, terminal or monitor variable survives, and the use's log is its own file.
    Tests that drive a Renode of their own (`RenodeSession`, the fleet's rows, the kit
    Bench) still start one, with the DLL. `py -m pytest tests/renode`: 99 min before, 68 after
    (one run each, on a host other agents' Renodes were loading; the quiet-host figure was
    about 50). What is left is run time, not start: the every-kit register sweep (14 min, a
    monitor round trip per access), and the blinky and hello cases, whose firmware waits on
    SysTick's CTRL or VAL (Renode's NVIC: about 1 us a read, 5-10 s of host time per virtual
    second at 48 MIPS).
  - **Fleet on Renode,** before and after, the same verdicts: MC00 222 s to 76 (its five rows;
    `port_led_on_off_polling` no longer times out once before passing), JH-VL Nano 20 to 9,
    DM320119 19 to 10, SAM E70 Xplained Ultra 436 to 360 (19 rows, mostly waits in virtual
    time, which run at the host's pace while the CPU sleeps).

## 8. Open questions

- The default index is a release of the public repository, tag `packs`, which does not exist yet.
- Hosting: public release assets for public packs; how private packs (new boards before they are
  public) reach the people working on them.
- Signing packs, beyond the index's hashes.
- Whether the MCP server's dependencies can be trimmed (pywin32 and cryptography come with the
  `mcp` package on Windows), which would let `assistant` fold back into core.
- Circuit, PCB, manufacturing export, docked windows and model coverage now ship in core.
  Bare package views ship as board packs; the assistant bridge and its Python dependencies
  remain in the optional assistant pack. Opening AI Assistant installs that pack when needed.
  Device/register availability does not imply reviewed analog or physical-hardware coverage;
  new devices have explicit partial coverage until evidence is recorded.
- Renode: whether its maintainers take AI-assisted contributions (only matters if models go
  upstream to Renode rather than ship in our pack), and how its Windows build is bundled.

# Onboarding a board

You are adding a Microchip development board to Peripheral Pretender. Work through the phases
in order. End each phase at its gate: run the checks, report the result to the owner in a few
lines, and only then continue. If a step says "today by hand", there is no script yet; do it by
hand, and note what a script would need, in your report and in the hand-back.

Read first: `CLAUDE.md` (rules), `docs/handoff.md` (status and machine setup),
`docs/design/v0-vertical-slice.md` (architecture), [oracles.md](oracles.md) (what to believe).

Which board next, and what it costs: `docs/research/board-targets.md`
(`py -m tools.pp.board_gap`). Worked examples: the PIC32CM MC00 Curiosity Pro (EV15N46A,
`pic32cm-mc00-cpro`) and the PIC32CM JH01 Curiosity Pro (EV81X90A, `pic32cm-jh01-cpro`); the
kits that are data, such as the MC00 Curiosity Nano (EV10N93A, `pic32cm-mc00-cnano`); for 8-bit AVR, the AVR64EA48 Curiosity Nano on
a Curiosity Nano Base (EV66E56A, `avr64ea48-cnano`); for a CircuitPython kit and a Cortex-M4F, the
Curiosity PyKit Explorer (SAME51J20A, `curiosity-circuitpython`). A chip that is not a Cortex-M0+
PIC32CM: read "8-bit AVR and other non-Arm families" at the end first. A board whose firmware is
CircuitPython (or that has no debugger and no Harmony examples): read "CircuitPython boards" at
the end first. When unsure how something is done, find how
those two do it. The JH01 was onboarded by a fresh agent from this playbook; its acceptance file
`acceptance/pic32cm_jh01_curiosity_pro.yaml` is the pattern for Phase 3.

## Before you start

- **Windows checkout.** Overlays, profiles and `devices/*.json` must keep LF line endings: the
  generator hashes their bytes (`.gitattributes` enforces this). If `tests/generator` says the
  checked-in outputs are stale right after a checkout, check line endings before anything else.
- **Shared pp-qemu.** The fork lives outside the repository (`C:/pp/pp-qemu`, see
  `docs/handoff.md`) and other sessions may use it. Ask before editing or rebuilding it if
  another session is active. A rebuild needs every QEMU and `tools.pp_web` process stopped, or
  the link fails with "Permission denied" (stop only your own: check the process path).
- **Parallel sessions** work in git worktrees of both repositories
  (`git worktree add <dir> -b <branch>` in the repository and in `C:/pp/pp-qemu`), with their own
  builds in the pp-qemu worktree: copy the downloaded meson subprojects
  (`subprojects/keycodemapdb` and the other folders) from `C:/pp/pp-qemu`, then configure
  `build/` and `build-avr/` with the arguments `qemu/setup.sh` uses and run `ninja` there.
  The "cannot symlink ... keymaps" warnings on Windows are harmless. Point `PP_QEMU`,
  `PP_QEMU_SRC` and `PP_QEMU_AVR` at the worktree's builds.
- **Generator reports** (`generator/out/report-*.md`) are gitignored, but
  `tests/generator/test_outputs.py` wants them: in a fresh checkout or worktree, generate once
  with the reports into the repository and the QEMU files into a scratch folder:
  `py generator/atdf2qemu.py --atdf <JH01> --atdf <MC00> --atdf <AVR64EA48> --atdf <SAME51J20A> --qemu-out <scratch> --json-out <scratch> --report "generator/out/report-{device}.md"`
  (the ATDFs: `~/.mchp_packs/Microchip/PIC32CM-JH_DFP/1.3.221/PIC32CM-JH01/atdf/PIC32CM5164JH01100.atdf`,
  `.../PIC32CM-MC_DFP/1.4.67/PIC32CM1216MC00048/atdf/PIC32CM1216MC00048.atdf`,
  `.../AVR-Ex_DFP/2.8.189/atdf/AVR64EA48.atdf`, `.../SAME51_DFP/3.9.267/atdf/ATSAME51J20A.atdf`;
  every device in `profiles/` must be in the run, or its merged constants go missing). To check
  that the generated files are current without touching pp-qemu, generate into a scratch folder
  and compare (`cmp` each file under the scratch `include/` and `hw/` with pp-qemu's).
- **Firmware builds** run in an MSYS2 UCRT64 shell with the packs folder named:
  `MSYSTEM=UCRT64 /c/msys64/usr/bin/bash.exe -lc 'cd <repo>/firmware/hello && make BOARD=<board> APP=<app> PACKS="C:/Users/<you>/.mchp_packs"'`.
  Tests skip when their ELF is missing, so build every app before the gate: MC00
  `hello blinky breathe thermo clicks relay eic evsys mpu rtc sercom tc tcc` and the Click demos
  `buzz oledc thumbstick accel rtc6`; JH01 `hello blinky`; Curiosity CircuitPython
  (`BOARD=curiosity_circuitpython`) `hello blinky`; `firmware/avr-hello` (all apps). The
  CircuitPython web and audio tests need `py -m tools.pp.circuitpython fetch` once.
- **Hardware.** `CLAUDE.md` makes the boards read-only unless the owner approves. Approvals are
  listed in [README.md](README.md#hardware).
- **Python on Windows** is `py`.
- **One-port chips.** A 32-pin PIC32CM has PORT group A alone, and the ATDF then names it
  `GROUP`, not `GROUP[0]`; tools must not assume port B (`pin_groups()` asks the device file).
- **Firmware already in the repo?** Look for `firmware/*` folders for the board (first-light
  firmware and its golden transcript in `golden/<device>-<rev>/`) before writing new test firmware.
- **Editing files from scripts.** Git Bash heredocs mangle backslashes and some quotes in
  Python edit scripts (a `\n` in a C string becomes a real newline). Write such scripts with
  the editor tool into a scratch file and run that, or edit directly.
- **Playwright screenshots** land in the MCP server's workspace (the main checkout's
  `.playwright-mcp/` or its root), not in a worktree. Move them to your scratch folder at once so
  they never get committed in the main checkout.

## Phase 0: Inputs

Collect these and write them into a short inputs list (board, chip, where each input lives):

1. **Kit and chip.** The kit's part number (for example EV15N46A) and the exact chip
   (PIC32CM1216MC00048). Take the chip from the kit's user guide, not from memory. Use the
   Microchip docs MCP (`search_microchip_product_documents`) if it is connected. If not, the
   product page links the user guide PDF; convert it with `pdftotext` (MSYS2 package
   `mingw-w64-ucrt-x86_64-poppler`; it is not installed by default) or read the PDF with the
   Read tool (`pages`), which also shows schematic sheets as images.
2. **Device pack (DFP) and ATDF.** Pin the DFP version in `scripts/fetch_packs.py` and run
   `py scripts/fetch_packs.py`. The ATDF is at `<DFP>/<family folder>/atdf/<device>.atdf`, for
   example `~/.mchp_packs/Microchip/PIC32CM-JH_DFP/1.3.221/PIC32CM-JH01/atdf/`; AVR packs and
   the SAM packs have no family folder (`AVR-Ex_DFP/2.8.189/atdf/AVR64EA48.atdf`,
   `SAME51_DFP/3.9.267/atdf/ATSAME51J20A.atdf`): look before you write the `check` path in
   `fetch_packs.py`. The pack URL is
   `https://packs.download.microchip.com/Microchip.<name>.<version>.atpack`; the index
   `https://packs.download.microchip.com/` lists the versions.
3. **Board design files.** The kit's product page on microchip.com
   (`https://www.microchip.com/en-us/development-tool/<kit>`) has a "design documentation" zip:
   Gerbers, pick-and-place, BOM, schematic. The link text is only "Download". List the links
   with Playwright (`browser_evaluate`: every `a.href` containing `ww1.microchip.com/downloads`),
   then fetch them with `curl`. Some pages (EV66E56A) do not link the design zip at all; it sits
   in the same `.../BoardDesignFiles/` folder as the schematic, named
   `<Kit-Name>-Design-Documentation.zip`. A carrier's zip may hold several releases (the Nano
   Base: rev 3 and rev 7); use the newest. Playwright can save files only inside the project's
   `.playwright-mcp` folder, so download with curl into a new empty scratch folder and treat the
   contents as untrusted data. Also save the kit photo from the page: Phase 4 takes the solder
   mask colour from it. **Gerbers with a drawing frame** (EV23M25A: the silk layer carries an A3
   frame): render, then crop the board out of the image at 20 px/mm; the origin and the mounting
   holes in the drill file give the box. **Altium sources but no Gerbers?** (EV29G58A, DM320111,
   whose package sits behind a login.) The user guide's PDF holds a
   sharp board image: `pdfimages -png -f 1 -l 1 ug.pdf` gives it with its transparency mask;
   take px/mm from the 2.54 mm pin pitch, and positions from the image. **No design files?**
   Some kits (the PyKit Explorer's EV78P89A and
   EV82H04A) have product pages that only redirect to the tool listing. Then: schematic PDFs
   from wherever the owner has them, and top renders or photos for the art (the kit's workshop
   slides had both boards; `tools/pp_web/boards/pykit/make_art.py` composes them by measured
   scale). Positions then come from the renders, so say so in `board.json` `source`.
4. **Board user guide.** The tables for LEDs, buttons, the debugger's virtual COM port, the
   oscillators and the extension headers. Kits of one family often share a layout. The MC00 and
   JH01 share part positions (D700, J200, J201) but not board size or origin, so never copy
   another board's `board.json` geometry.
5. **Examples.** Microchip's Harmony example repository for the family
   (`Microchip-MPLAB-Harmony/csp_apps_<family>`). 8-bit kits have none: their examples are one
   repository each in `github.com/microchip-pic-avr-examples` (search for `<device>-` there:
   `gh api "search/repositories?q=avr64ea48+org:microchip-pic-avr-examples"`); clone them side by
   side into one folder (shallow clones; no sparse checkout needed). A sparse clone is enough:
   `git clone --depth 1 --filter=blob:none --sparse <url>`, then
   `git sparse-checkout set --no-cone 'apps/**/firmware/src/**' 'apps/**/firmware/<kit>.X/**'`.
   Put clones under `C:/pp/mchp-examples/`, outside the repository. Note the packs the projects
   pin (`<kit>.X/nbproject/configurations.xml`, `<packs>`), and fetch those versions into
   `~/.mchp_packs` too. MPLAB X looks there. CircuitPython kits have no Harmony examples: their
   "examples" are the kit's Python modules and `code.py`, and the CircuitPython board definition
   (`ports/atmel-samd/boards/<board id>/` in adafruit/circuitpython: `pins.c`, `mpconfigboard.h`)
   is the pin truth next to the schematic.
6. **The kit on the desk?** `py -m pyocd list` shows attached probes (EDBG, nEDBG, PKOB4) by
   serial number. A Curiosity Nano also shows up as a USB drive labelled CURIOSITY (its
   `KIT-INFO.TXT` names the kit, the device and the nEDBG serial) and a "Curiosity Virtual COM
   Port" with the same serial; `py -m harness.nano_run <hex> --check` finds both. A
   CircuitPython board shows a CIRCUITPY drive and a "USB Serial Device" (VID 239A or 04D8), no
   debugger: `py -m harness.cp_repl --list`. Its drive holds someone's work: read it, never
   write it, never reflash (see [README.md](README.md#hardware)).

**Gate 0:** every input is found, or listed as missing with what that costs.

## Phase 1: Chip

Is the chip new to the project? Check `profiles/`. If a profile exists, confirm the gate and go
to Phase 2. Generate into a scratch folder first (`--qemu-out <scratch> --json-out <scratch>`,
with a scratch `--profiles`): for a new family the generator stops with an error that names the
first missing concept. What a new Arm family needed (SAM D5x, 2026-10-14): instances with
several NVIC lines (`nirqs`), instances without registers (PUKCC: skipped), the core's CPUID and
`__CM4_REV`-style defines, several RAM segments (the main SRAM is picked by name), an NVM
parameter missing from the ATDF, overlays naming registers some versions lack (`optional`), a
reset value taken from an NVM row field (`reset_from` in the profile), a GCLK sync field named
`NAME{n}`, and GCLK source numbers that differ per family (the merged header kept only one
family's, so sources are a table per family in `mchp_clock.c`). Each is a small generator change
with a test in `tests/generator`.

1. **Which IP versions are new?** The ATDF names each peripheral's module and version (for
   example `SERCOM` `U2201`). An overlay `overlays/<ip>_<version>.yaml` means it is modelled.
   List the new ones. An IP that has no overlay becomes a generic register block: reads back what
   was written, reset values from the ATDF. Two chips can share an IP name with different
   versions (the MC00 RTC is U2250, the JH01's is 03608); a model for one is not a model for the
   other. One id does not mean one register map either, and one version string neither: diff
   each register group against the modelled version before adding a version to an overlay (PM
   U2240 2.1.1 has performance levels on the SAM L22 and none on the JH01). Registers that only
   come and go: `optional` in the same overlay. Registers that move or different fuses: a
   variant, `overlays/<ip>_<id>_<variant>.yaml` with `variant:`, its own constants, and the
   instances then carry the id `<id>_<variant>` for the model table (OSCCTRL U2119 and SUPC
   U2117 on the SAM L2x, `hw/misc/mchp_l2x.c`; see `generator/README.md`).
2. **Profile.** Write `profiles/<device>.yaml`: references, silicon revisions, reset values the
   ATDF gets wrong (datasheet or silicon, with the source in a comment). Copy the structure of
   `profiles/pic32cm1216mc00048.yaml`. Another package of a chip we have takes four lines:
   `like: <sibling>` and its `DSU.DID` from the ATDF's `DSU_DID` property, with the sibling's
   revision (`profiles/pic32cm1216mc00032.yaml`). Add the ATDF to `generator/devices.txt`, and
   the device to `FAMILIES` in `tools/pp/packs.py`.
3. **Generate.** Every device in one run (the per-IP headers are merged); see
   `generator/README.md`:
   `py generator/atdf2qemu.py --all --qemu-out C:/pp/pp-qemu --json-out devices --report "generator/out/report-{device}.md"`.
   Read the report: it lists what the generator guessed.
4. **SoC type.** Add the device to the SoC model in pp-qemu (`hw/arm/pic32cm_soc.c`, or
   `hw/avr/avr8x_soc.c` for AVR8X: the model table maps modules to device models, the type list
   at the end gets `<device>-soc`, and `hw/<arch>/<device>.c` holds the generated descriptor). A
   different CPU core may need a QEMU CPU change; see `docs/research/core-support-matrix.md` and
   [peripherals/core.md](peripherals/core.md). Rows of the model table carry an IP id when one
   module name covers different IPs (OSCCTRL U2119 on the PIC32CM, U2401 on the SAM D5x); a new
   family's clock controllers need models before any firmware gets past clock init (the generic
   regblock never sets a ready flag). Run `hello` early: where it hangs names the next model.
5. **Build:** `MSYSTEM=UCRT64 /c/msys64/usr/bin/bash.exe -lc 'cd /c/pp/pp-qemu/build && ninja qemu-system-arm.exe'`.

**Gate 1:** `py -m pytest tests/generator` green; QEMU builds; `qom-test` passes
(in the build folder: `QTEST_QEMU_ARGS="-L C:/pp/pp-qemu/pc-bios" QTEST_QEMU_BINARY=./qemu-system-arm.exe ./tests/qtest/qom-test.exe`;
`build-avr` and `qemu-system-avr.exe` for AVR; in a worktree, `-L` its own `pc-bios`, or
`mori-bmc` stops the run for want of `npcm7xx_bootrom.bin`). qom-test starts every machine without
firmware, so a machine must not exit when `-kernel` is missing. `-p <path>` does not select
single machines in this build; run the whole test.

## Phase 2: Board

1. **Board facts.** From the user guide and schematic: the oscillators (frequencies, crystal or
   external clock), the VCOM UART (SERCOM and pins), each LED (pin, colour, active level, any
   pull resistor), each button (pin, pull), each extension header (pin to signal map), and
   anything on the I2C bus by default (the EDBG data gateway at 0x28 on Curiosity Pro kits).
   Today by hand. Check every pin against the schematic net names. A wrong pin costs hours.
2. **Positions.** From the pick-and-place file: each LED, button and header position in mm (the
   pick-and-place coordinates match the Gerbers).
3. **QEMU machine.** A kit that is a chip, crystals, an LED, a switch and a virtual COM port is
   data: a `"kit"` block in its `board.json` makes it a machine, nothing is compiled for it
   (`tools/pp/kits.py`). The block names the generic machine (`"qemu"`: `mchp-kit`,
   `mchp-sam-kit` or `avr8x-kit`) and, as that machine's properties, what `board.json` does not
   say elsewhere: `vcom`, and on-board parts (`parts:` in the kit file, as the E54 Xplained Pro's
   QSPI flash and EEPROM). LED0, SW0 and the crystals come from `leds`, `buttons` and `crystals`;
   a switch with an external pull-up says `"pullup": true`. A board in a folder on `$PP_BOARDS`
   runs the same way, and a new chip is the only thing that needs a new engine. A fact the engine
   does not know stops it ("Property not found"), and a chip it lacks says so. Only a kit with
   parts of its own that need more than properties needs a machine: copy
   `hw/arm/pic32cm_mc00_cpro.c`, change the facts, add it to `hw/arm/meson.build` and
   `hw/arm/Kconfig`, and add a qtest (`tests/qtest/pic32cm-mc00-test.c` is the model). New files
   carry the provenance header (CLAUDE.md). External pull-ups are part of the board: model them (the LED's from VCC; a
   Click's resistor on an open-drain line). For mikroBUS Click slots, give the machine
   `ext1=`/`ext2=` properties and a Click table, as the MC00 has.
4. **Test firmware.** Add `firmware/hello/boards/<board>/` (`board.mk`, `board.h`, `board.c`,
   copied from the closest board). A new family also needs its startup file and linker script
   from the DFP in `firmware/hello/dfp/` (record their hashes in `firmware/hello/README.md`) and
   `ARCH`/`CMSIS_CORE` in `board.mk` for a core other than the M0+. A board whose only console
   is native USB (CircuitPython boards) prints on its debug UART instead: give the machine an
   option that puts that UART on serial0 (`console=debug`) and run the tests with it. `firmware/hello` is Arm only (arm-none-eabi, CMSIS); 8-bit AVR
   boards use `firmware/avr-hello` (XC8 avr-gcc, `APP=hello|blinky|matrix`). `board.h` names LED0 and SW0 (`LED0_GROUP`, `LED0_MASK`,
   `SW0_GROUP`, `SW0_PIN`); `blinky` uses them. Demos written for one board (`breathe`, `thermo`)
   stop with `#error` elsewhere. Build `hello` and `blinky` (see "Before you start").
5. **Run it:** `py -m tools.pp run firmware/hello/build/<board>/hello.elf --machine <machine>`.
   The runner picks `qemu-system-arm` or `qemu-system-avr` from the ELF; Click options go in the
   machine string (`-M avr64ea48-cnano,mb1=8x8g`).
6. **Power facts.** The bench layer (`tools/bench`, `docs/design/bench.md` section 5) arms a
   bench supply or source on the board only within limits the board states. Give the kit page a
   `power:` block; `py -m tools.pp.new_board --power playbooks/kits/<id>.yaml` copies it into
   `board.json` (a board without a kit page carries it in its manifest or its `board.json`):
   - `rails`: every rail reachable from outside (edge pins, header pins, test points, jacks),
     keyed by the board's own name (`VTG`, `VCC_EXT_P5V0`, `VBUS`, `[A-Za-z0-9_]+`), with `net`,
     `nominal_v`, and either `feed: false` (an output: VBUS, a regulator's output, anything no
     document says may be fed) or `feed: "<where, and what to do first>"` with `min_v`, `max_v`
     and `max_a`, `backpowers_debugger`, and `aliases` for other names `board.json` uses;
   - `pins`: `min_v`/`max_v` for any MCU I/O pin at the nominal VDD (`vdd_rail`, `above_vdd_v`),
     never above the absolute maximum VDD;
   - `mcu`: absolute maximum VDD, operating range, pin absolute maximum;
   - `documents`, a `source` (document, revision, section or table) on every number, and `gaps`.
   A rail's range is the narrowest of the user guide's external-supply range, the MCU's operating
   range and any part on it (the level shifters' 5.5 V); `max_a` is a current a document gives
   (the regulator the bench supply replaces). Never guess: leave a number out and say so in
   `gaps`; the bench then refuses that rail. `tests/bench/test_power.py` checks every board.

**Gate 2:** `hello` prints `PP:EXIT 0` with an empty model backlog; the new qtest passes. For a
CircuitPython board, also: the stock CircuitPython boots to the REPL (see the section at the end).

## Phase 3: Acceptance

Two checks: Microchip's code on the twin, and the twin against silicon.

1. **Build Microchip's examples:**
   `py -m tools.pp_accept build <examples clone> --kit <kit project name> --out <elves folder>`.
   Given a folder of per-example repositories (8-bit kits), the tool builds each project's first
   configuration with the toolchain the project names (XC8 or XC32; `PP_XC8`, `PP_XC32`); `--kit`
   is then only a label. The 8-bit examples pin older packs: fetch each version they name.
   The kit project name is the `.X` folder name without `.X` (for example
   `pic32cm_jh01_curiosity_pro`); it is also the build configuration. The tool runs MPLAB X's
   `prjMakefilesGenerator` and make with the newest XC32 (`PP_MPLABX`, `PP_XC32` override). A
   project that pins a newer XC32 builds with the installed one. A "Device pack missing" in
   `<app>.build.log` means a pack from Phase 0.5 is not in `~/.mchp_packs`.
2. **Write the acceptance file** `acceptance/<kit>.yaml` (copy the JH01's). For each example:
   - `should`: what it does. Take it from its `main.c` and plib configuration (periods, edges,
     event wiring). The `readme.md` files only link to onlinedocs.
   - `steps`: the scenario (`wait <s>; press; release; send <text>; reset`). Examples never print
     `PP:EXIT`; a scenario that ends while the example still runs is normal.
3. **Run them:** `py -m tools.pp_accept suite acceptance/<kit>.yaml --elves <folder> --json <out>`
   plays each scenario on the twin (paced to the host clock) and records LED transitions, the UART
   and the model backlog. One example by hand:
   `py -m tools.pp_accept run <elf> --machine <machine> --steps "wait 1; press; wait .5; release"`.
4. **Triage every example** and record `verdict` (pass, gap, nt) and `note`:
   - **Always read the backlog first.** An example can print "Success" because an unmodelled
     peripheral just stores its registers (the JH01 CAN examples did). Backlog entries for the
     peripheral under test mean a gap, whatever the UART says.
   - pass: add an `expect` (`led_toggles`, `uart` substrings, `backlog_max`) so the suite checks
     it from now on.
   - gap: name the missing model. Fix it with the method in [oracles.md](oracles.md) and the
     peripheral playbook, or leave it listed.
   - nt (not testable): needs a part, a second board or a host the twin does not have.
5. **Silicon** (kit on the desk, owner approval per README). Run the checked tests on silicon
   and on the twin and compare: `py -m harness.hw_run <elf> --allow-program --out silicon.txt`
   and `py -m tools.pp run <elf> --machine <machine>`. Curiosity Nano kits (8-bit parts have no
   pyOCD target): `py -m harness.nano_run <hex> --allow-program --out silicon.bin` programs by
   drag and drop. It refuses hex files with fuses or lock bits; MCC examples carry fuses, so strip
   them (`avr-objcopy -O ihex -R .eeprom -R .fuse -R .lock -R .signature -R .user_signatures`).
   `--baud` for examples that do not use 115200.
6. **Simulator** where it is mature (8-bit PIC and AVR, see [oracles.md](oracles.md)):
   `py -m harness.mdb_sim <elf> --device <device> --txdata <TXDATAL address>`. The first programming of a production
   part needs a chip erase (BOOTPROT protects the factory bootloader; see
   `docs/silicon-harness.md` §4.5).

**Gate 3:** `tools.pp_accept suite` exits 0 (every `expect` met), and every example has a verdict
and note. CircuitPython boards: the REPL comparison in "CircuitPython boards" instead.

## Phase 4: Web

1. **Render.** Render the Gerbers with tracespace 4.2.1 and rasterize with resvg-js 2.6.2. One-time
   install in a scratch folder: `npm install --ignore-scripts @tracespace/cli@4.2.1 @resvg/resvg-js@2.6.2`.
   - Layers: copper, solder mask, silkscreen, paste, outline, and the drill files. Leave out
     drawing frames and binary drill drawings: some releases name the real drill files
     `*-RoundHoles.TXT` and `*-SlotHoles.TXT` while the `.DRL` is a drawing.
   - tracespace takes any Altium mechanical layer (`.GM1`, `.GM12`…) for the outline and clips
     the whole board to it. Render each GM layer alone and look: keep one only if it is just the
     board edge. A drawing there (dimensions, a test-point map) cuts wedges out of the board;
     `recolor_board.py` stops on an outline with more than 16 contours. With no clean outline,
     leave every GM layer out and give `--edge`.
   - Then `py tools/pp_web/boards/recolor_board.py <top.svg> out.svg --mask "<colour>" --edge <x,y,w,h>`.
     The mask colour comes from the kit photo. `--edge` is the board outline in Gerber units;
     with no outline layer, use the silkscreen frame or the board size from the user guide. The
     y flip is read from the SVG.
   - Rasterize at 20 px/mm: `new Resvg(svg, {fitTo: {mode: "width", value: <mm * 20>}})`.
   - A board that always sits on a carrier (a Curiosity Nano on a Nano Base): render both, then
     `py tools/pp_web/boards/compose_carrier.py <carrier.svg> W,H <board.svg> w,h --place X,Y,ROT`
     puts the board into the carrier's socket; `--point u,v` converts board positions to carrier
     mm. See `boards/ev66e56a` in `tools/pp_web/README.md`.
   - resvg may round a size up by one pixel; the web tests want `round(mm * 20)`, so resize.
2. **Board file.** `tools/pp_web/boards/<id>/board.json` (copy EV81X90A's; EV66E56A's for a
   carrier with mikroBUS sockets, which use `socket` instead of `adapter`): machine, `vcom`
   label, image origin and size, LEDs, buttons, headers, and `demo_elf` (a firmware build the page
   starts when someone picks this board in its board picker; the blinky demo is a good choice). A header gets `slot` (and `adapter`)
   only if the QEMU machine has a Click slot for it; otherwise give `int_pin` and leave `slot`
   out, and the page hides the Click section. The server polls every PORT group that the LEDs
   and INT pins use.
3. **Check it:** `py -m tools.pp_web --board <id> --elf firmware/hello/build/<board>/blinky.elf --port <free port>`.
   The default port 8080 may be taken; stop your server when done. The LED blinks at 2 Hz, and
   holding SW0 gives 8 Hz and "SW0 pressed".
4. **Web tests.** Add the board to `tests/web/test_pp_web.py` like EV81X90A: a board description
   test and a blinky session test (a CircuitPython board: a session that runs its demo
   `code.py`, like `test_session_pykit_circuitpython`).
5. **The board's own parts** (a display, NeoPixels, an IMU, a speaker) go in `board.json`
   `"parts"`, each with the QOM path of its device: see "Board parts" in
   `tools/pp_web/README.md`. The page polls their properties with the Click ones.
6. **Header holes** (`"pin_headers"`), so parts on the page plug into the board's own pins: every
   header a user can wire to (Arduino, EXT, power, a Curiosity Nano's edge pins). Per header:
   `first_mm` (pin 1's centre, board coordinates), `step_mm` (to the next pin), `pins` in
   pin-number order as `[net, label]` (a pad, `GND`, `3V3`, `5V`, or `null` for ID/RESET/NC),
   `cols: 2` with `col_mm` for a 2-row header numbered across (EXT: odd pins left), `also_mm`
   for a second hole per pin. Sources, in this order: the pick-and-place file and Gerbers for
   positions; else measure the pads on `top.png` (find the pad colour's squares or rings with
   scipy `ndimage.label`, then fit first hole and pitch: see `boards/ev15n46a`, `boards/pykit`).
   Pinouts from the user guide's connector tables or the schematic, and check the silkscreen
   order on the image (which end is pin 1). `test_header_holes_*` in `tests/web/test_bench.py`
   checks a header's holes are centred on its `at_mm`; add the board there.

**Gate 4:** web tests green; a screenshot of the board on the page in the report, with a part
wired into a header hole.

## Phase 5: Hand-back

1. Update docs: `docs/handoff.md` (status), `qemu/README.md` (patch table), the machine's rst
   doc in pp-qemu, `tools/pp_web/README.md`.
2. pp-qemu: commit, export the patch: `git format-patch -1 --start-number <N> -o qemu/patches`
   (N: one more than the highest number in `qemu/patches`), and add its row to the table in
   `qemu/README.md`.
3. Run everything: `PP_QEMU=C:/pp/pp-qemu/build/qemu-system-arm.exe PP_QEMU_SRC=C:/pp/pp-qemu PP_MSYS2_BIN=C:/msys64/ucrt64/bin py -m pytest tests harness/tests`
   (add `PP_QEMU_AVR=<checkout>/build-avr/qemu-system-avr.exe` when that build is not beside
   `PP_QEMU`'s; the AVR tests skip when no AVR build has the machine).
   Commit only if pytest exits 0 (gate on the exit status, not on grepping its output).
4. Report: what works, the acceptance results, known gaps, and **what in this playbook was
   missing or wrong**. Fix the playbook in the same commit.

**Gate 5:** the commit is pushed and the playbook is updated.

## Classic SAM: V71, E70, S70, CA70, G55

The chips with a PMC, PIO and UART/USART/TWI instead of GCLK, PORT and SERCOM: a device is classic
when its ATDF has a PMC (`Device.is_sam_classic`). The SoC is `hw/arm/mchp_sam_soc.c`, its kits run on
`mchp-sam-kit`, and `tools/pp/new_board.py` takes a kit file with `sam: true`
(`playbooks/kits/atsamv71-xult.yaml`; `vcom` names `usart`, `uart` or `flexcom`). What surprised us:

- **The ATDF's PIO sense is backward for the pull registers:** PUDR/PPDDR need the overlay of
  DS60001527J 32.5.1. PIO_DRIVER sits at another offset between versions of the same PIO IP (`MOVED_REGS`).
- **CKGR_MOR's reset:** the data sheet's reset column gives MOSCRCF 4 MHz, its text and Harmony's
  clock code 12 MHz, and only 12 MHz makes SysTick land. The overlay says so; silicon has not said.
- **The DFP's linker script puts RAM at the ITCM (address 0):** the firmware's Makefile moves it
  with `BOARD_LDFLAGS`.
- **Harmony waits for a status bit to fall,** not only to rise: `TWIHS0_InitiateTransfer` spins
  while TXRDY or TXCOMP is set after writing THR. A model that does a transfer at once hangs it;
  TXRDY must drop for a byte time. Look for this first when firmware spins on a status register.
- **On the G55, USART, SPI and TWI live inside a FLEXCOM,** which owns the peripheral ID and the
  interrupt. Three devices on one PMC gate and one NVIC input need a split and an OR gate:
  `qdev_connect_gpio_out` keeps one sink, so the last device wins and the first goes silent.
- **The G55 has a PDC, the others an XDMAC.** The PDC's registers are in the peripheral's own table
  at 0x100; a peripheral embeds `MchpSamPdc` (`hw/misc/mchp_sam_pdc.c`). V7x/E7x have none.
- **Microchip's prebuilt getting-started images need an I/O1 Xplained Pro.** They read its
  temperature sensor at 0x4F and print nothing without one:
  `-device tmp105,bus=TWIHS0,address=0x4f`, then `qom-set` the temperature in millidegrees.
- **"Device pack missing" from `tools.pp_accept build`:** the project pins a DFP version that is
  not in `~/.mchp_packs`. Fetch it, or point the clone's `configurations.xml` at the one you have
  and say so. Every example's objects stay in its `.X` folder, a few MB each: clean as you go.
- **`qom-test` instantiates every type without realizing it:** a property must not touch the
  register file before realize.

## PIC32-style Arm chips: WBZ, PIC32CX BZ

Learned on the WBZ451, WBZ450, WBZ451H, WBZ351 and PIC32-BZ6 (2026-11-04). SAM SERCOM, TC,
TCC, EIC, EVSYS, DMAC and RTC behind PIC32 clocks, resets and pins: no GCLK,
MCLK, OSCCTRL, RSTC, PM or PORT. Everything above applies; this is what differs.

- **Compare register maps, not ids.** WBZ351's ATDF numbers SERCOM 04707 where the
  WBZ451 has U2201; the registers are the same. A profile says so with `ip_as`,
  and the overlays and models then apply. Compare by name as well as by offset,
  or a moved block reads as a different IP: the PIC32CX-BZ6's CRU and PPS looked
  unrelated offset by offset (12 of 66 and 0 of 93 registers), yet its PPS keeps 99
  of WBZ351's 105 names and its GPIO all 56. They are one design with moved offsets
  and more of everything. Give such a block its own id in `ip_as`, so that the
  merged per-IP headers keep the two layouts apart, and find registers by name.
- **Pads stay a mchp-port.** It is mapped nowhere, at `/machine/soc/port`, and the
  GPIO instances translate TRIS, LAT and the rest into it, so the web page, the
  bench, faults and the tools work unchanged.
- **Every SFR has CLR, SET and INV shadows.** The generator treats X, XCLR, XSET
  and XINV as one register, so a generic block handles them.
- **Instances smaller than the merged IP header.** A model that loops to a header's
  COUNT runs off a chip's register file and asserts at reset or on the first write
  (CCL LUTs, DMAC channels, EVSYS users here). Size them from `rf.size`.
- **The ATDF's GCLK_ID is the CFGPCLKGENn nibble on BZ2 and BZ3**, 8 a register, not
  the channel of the data sheet's clock table. SERCOM matches by luck, which hides
  a wrong map: check with TC, whose clock is far from its table number. On BZ6 the
  same attribute is the table's channel, so that chip needs an explicit map from
  the data sheet's table.
- **The ATDF's GPIO reset values are wrong:** every pin is an input after reset and
  ANSEL is 0xFFFF (data sheet 6.2). With its zeros every pin is an output driving
  low, and a switch reads pressed from boot, which looks like bad timing.
- **Families differ in places the registers do not show.** SPLL1POSTDIV1 = 1 is 1.5
  on BZ2 and 1 on BZ3, whose RFPLL is 64 MHz, not 96; BZ6's is 128 MHz. Measure:
  Harmony's FREQM example and a pad's period over QMP settle it. The baud constant
  of a USART example gives the clock a SERCOM expects (63648 at 115200: 64 MHz).
  The SCOMn_HSEN bits of CFGCON1 are at 17+n on BZ2 and BZ3 and at 11+n on BZ6. RF
  power control on BZ6 has a go bit (RFPWRMGMT bit 20) that the hardware clears, and
  every Harmony example waits for it, although no radio is in use.
- **Fuses matter.** The `(L)` CFGCON registers load from the image's DEVCFGn; the
  RTC's 1 kHz clock is chosen there, and without them time runs 32 times too fast.
  They also choose a SERCOM's pads: 11 of BZ6's 25 Harmony projects set
  `SCOM0_HSEN = DIRECT`, which reaches the MCP2200 on PA5 and PA6 whatever the
  project's PPS writes say (the data sheet: "SERCOM uses dedicated pins"). Before
  calling a UART example unreachable, read its `#pragma config` lines.
- **Check that the fuses arrive; a passing test does not show it.** BZ3's and BZ6's
  ATDFs put FUSES in the `base` address space, so it was mapped as a register block
  of ATDF defaults over the image's bytes. BZ3 got away with it: its ELF has a
  4-byte LOAD per fuse, inside that block, and QEMU keeps such blobs. BZ6's single
  LOAD starts below it in ROM, and the image's fuses were simply lost: all 25
  examples ran, and none printed a byte. Compare `CFGCONn` over the monitor with
  the ELF's `.config_*` sections. The default of a fuse often equals the image's.
- **`ANSELx` bits come from analog inputs only.** AC's CMPn and CMPTEN and ADCHS's
  ADCSV* are digital functions through the PPS, on most pins. Counting them
  made PE3 read 0 for ever, pressed. Harmony's project leaves ANSEL alone for pins
  without the bit, so polling `PORT` shows it. Check all five ports against each
  register's reset in the data sheet.
- **The boot ROM can be part of the API.** On BZ3 all 25 Harmony examples call a ROM
  service through a pointer at 0xF2D0. Look for `(*(uint32_t*)0x...)` in the
  examples before deciding that a ROM can stay out.
- **Harmony's LED may not be the kit's LED0.** Here it is PB3, the RGB LED's green,
  and `pp_accept` sees nothing on it: give the suite `extra_leds`. Pick SW0 from
  Harmony's `SWITCH` macro and the schematic, not the guide's table alone (WBZ351:
  the guide's SW2 shares PB9 with SWDIO, Harmony's switch is SW3 on PA4).
- **A fifth port.** BZ6 has GPIO A to E where SAM PORT stops at D. The tables are
  sized per chip, so nothing else moved: `mchp-port` takes five groups, and a BZ6
  gets a five-group copy of the SAM register table at run time.
- **MPLAB X 6.20 cuts `PIC32WM_BZ6204` to `32WM_BZ6204`** in `MP_PROCESSOR_OPTION`.
  xc32-gcc takes that for a PIC32M and stops with "Could not open resource file":
  25 of 25 projects failed the same way, which points at the tool, not the pack.
  `pp_accept` passes the full name to make. The pack's own folder is misspelt
  (`PIC32WM_BZ6024` in 1.3.38), and the projects know that; do not rename it.
- **Harmony's configuration need not be named after the kit.** BZ6's projects are
  `apps/<group>/<app>/<kit>.X`, configuration `default`; `pp_accept` follows.
- **An ATDF `atomic-op` can be a typo.** BZ6 ETH's `IERQU[8]` says `set:IMRQ`, the
  7-element IMRQ, for IMRQU. The generator now keeps a shadow of another element
  count as a plain register, with a warning, rather than asserting at start-up.
- **Measure the board from the Gerbers' copper, not from a search box.** BZ6's sheet
  frame is far larger than the board. A window guessed from the frame gave 130 x 90
  and cut the board off; the mechanical layer and the top copper say 133 x 100.
  Look at the rendered picture before going on. A negative `--crop` needs `--crop=`.
- **A UART that takes no time hides bugs.** Harmony's ring buffer example waits for
  a TX buffer to empty after turning notifications on. This family uses `pace-tx`.
- **Kit:** `template: board_bz.c` (BZ2) or `board_bz3.c`, `vcom` with the PPS values
  Harmony uses (`rp_out`, `pin_in`). A chip whose pack links the image in the wrong
  place: `ldflags`. Gerbers with a drawing frame on every layer:
  `gerber_art.py --crop x,y,w,h`; the route layer's tool offset gives the board box.
- **Modelling more:** NVM, PIC32 WDT and DMT, ADCHS, and CCL outputs through the PPS
  are what Harmony's examples want next.

## 8-bit AVR and other non-Arm families

Learned on the AVR64EA48 Curiosity Nano (2026-10-14). Everything above applies; this is what
differs.

- **CPU.** QEMU's AVR target models the classic cores (avr5/51/6) only. AVR Dx/Ex, tinyAVR 0/1/2
  and megaAVR 0 are AVRxt: use the `avrxt` CPU type (I/O at data address 0, no register file in
  the data space, CPUINT levels). Parts with more than 64 KB of flash (AVR128Dx) also need
  RAMPZ/ELPM on that type; XMEGA (AVRxm) shares the data-space layout (`AVR_FEATURE_IO_DATA`)
  but not CPUINT. avr-gcc names its architectures by memory size (`avrxmega2`), not by core;
  `hw/avr/boot.c` maps them. PIC16F1, PIC18, PIC24/dsPIC33C/E and PIC32 MIPS have their own
  targets now: see "PIC16F1 (enhanced mid-range)", "PIC18", "PIC24 and dsPIC" and "PIC32 MIPS"
  below. Other families (PIC10/12, older PIC16, dsPIC33A) have no usable QEMU target yet: stop
  and ask the owner (`docs/research/core-support-matrix.md`).
- **One QEMU binary per family.** Build `pp-qemu/build-avr` (`--target-list=avr-softmmu`) beside
  `build/`; `qemu/setup.sh` does both. Every tool takes the binary from the ELF
  (`tools/pp/qemu.py`: `find_qemu(target=...)`, `$PP_QEMU_AVR`). A new board's machine name goes
  into `AVR_MACHINES` there.
- **Generator.** ATDF architecture `AVR8X` selects `generator/mchpgen/avrgen.py`: no NVIC, NVM rows
  or APB slots; several vectors per instance. Module ids such as `avrea` stand where Arm parts
  have IP versions, and modules carry no version (overlays use `versions: [""]`). Profiles have
  no `nvm_rows`; `silicon_revisions` are SYSCFG.REVID values; `data_rows` carry silicon bytes
  (SIGROW serial number, TEMPSENSE) when known.
- **Models.** AVR peripherals are different IPs from the SAM ones with the same names (PORT, RTC,
  NVMCTRL). The generic register block logs everything not modelled, so the backlog lists what
  an example needs. `avr8x-*` models exist for PORT/VPORT, USART, SPI, TCA, TCB, RTC/PIT, ADC
  (AVR Ex; `avr8x-adc1` for tinyAVR 0/1, megaAVR 0, AVR Dx), WDT, RSTCTRL, CLKCTRL, CPUINT,
  NVMCTRL (FLMAP), TWI (host) and the NVM-backed rows. BOD, SLPCTRL, VREF, GPR and PORTMUX are
  stored. The examples want EVSYS, CCL, TCD and NVM writes next. Waveform outputs reach the pads
  through `MchpAvrRoute`, generated from each signal's PORTMUX field.
- **Timing.** TCG has no cycle counts: `_delay_ms` busy loops run at host speed under
  `-icount shift=auto` (the web view). Demos for the page take time from a timer interrupt
  (TCB0), as `firmware/avr-hello/blinky.c` does.
- **A kit that is data.** Write `playbooks/kits/<id>.yaml` with `arch: avr`, `usart:` and, for a
  USART off its default pins, `route:` (the C statement that picks them), then
  `PP_QEMU_SRC=<worktree> py -m tools.pp.new_board playbooks/kits/<id>.yaml`. That writes
  `firmware/avr-hello/boards/<fw>/`, the profile, `hw/avr/<device>.c` for a new chip, and
  `board.json`. Then generate, build, and
  `make BOARD=<fw> APP="hello blinky" PACKS=<packs>` in `firmware/avr-hello`.
- **One IP, many ids.** AVR families renumber an IP without moving it: USART is I2108 and
  `uart_autobd_v4`. Compare the ATDFs' registers first; when what the model touches is the same,
  add the id to the overlay's `also_ids` and to nothing else. Where registers move but the
  behaviour stays (CLKCTRL, ADC), the model looks them up by name; the AVR LA's USART has a
  second register map in the model. A module name can still hide another IP (ADC): rows of
  `avr8x_models[]` take an id.
- **ATDFs disagree with data sheets on resets** (tinyAVR MCLKCTRLB: 0x00 against 0x11). The DA's
  MCLKSTATUS is at 0x03, the DB's at 0x05: a project's `<targetDevice>` decides, not its
  repository's name (`avr128da48-cnano-led-blink-delay-mcc` targets the AVR128DB48).
- **8 KB parts** have no JMP or CALL, one-word vectors, and avr-ld relaxes across the wrap of the
  flash (`--pmem-wrap-around`): a run that "left flash memory" on an ATtiny817 was that.
- **Packs.** The AVR Sx pack has no `gcc/dev/`: its specs are under `xc8/avr` (the Makefile copes).
  Examples pin old packs; fetch each version they name. A newer pack's header can differ from the
  version a project pinned, so run what the tool built with the pack it asked for.
- **Art.** Newer releases draw a sheet frame in every layer: `gerber_art.py --no-outline --crop W,H`
  renders the sheet and cuts the board out. The mask colour comes from the user guide's Figure
  1-1 (AVR Nanos are red, Xplained Pro boards blue). Design zips of old Xplained kits live in the
  `OTH/` folder, not `MCU08/`.
- **Duty on a pad.** The suite watches LED0. `Session` emits `pins` as `[high, low]` fractions per
  pad, which is how a TCA example's PWM is checked. A slow-looking pad may be a slow clock: MCC
  examples run from OSC32K / 64 now and then.
- **Silicon.** Curiosity Nano kits program by drag and drop (`harness.nano_run`). Never write
  fuses or lock bits from the playbook: the tool refuses such images.
- **Simulator.** MPLAB SIM runs avr-gcc ELFs directly but its UART I/O stays silent for AVR8X;
  `harness.mdb_sim` reads the USART stores instead. It does not implement SIGROW (reads 0) or REVID.

## PIC16F1 (enhanced mid-range)

Learned on the PIC16F18446 Curiosity Nano (DM164144, 2026-11-10), with no silicon. Everything
above applies; this is what differs.

- **CPU.** `target/pic16` in pp-qemu (`qemu-system-pic16`, `build-pic16/`, `$PP_QEMU_PIC16`):
  one CPU type for every PIC16F1 part; memory sizes and SFRs come from the device. The CPU
  reference is the MPLAB X simulator: `firmware/pic16-insn` (pic-as images, `gen_insn.py`),
  `py -m harness.mdb_pic16 <elf> --out <log>`, `tests/test_pic16_cpu.py`. Write the next
  image's log into common RAM if an interrupt handler logs: RETFIE restores FSR1 from its
  shadow.
- **QEMU 11 runs an instruction again when it does I/O in the middle of a block**
  (`cpu_io_recompile`): a translated instruction must change nothing before its first data
  access (MOVIW/MOVWI commit FSRn after the access). GPRs are read in the device's array
  (`helper_ld_data`) so ordinary code does not hit this; SFRs go through the bus.
- **Generator.** No ATDF: the pack's `edc/<device>.PIC` (EDC XML) is read by
  `generator/mchpgen/edc.py` (its PIC16 notes); `devices.txt` takes the `.PIC` path. The `edc:impl` attribute is
  wrong now and then (PORTC 0xC0 on every PIC16F1 part, T2CON 0x7F): implemented bits come from
  the access string, and the report lists every disagreement. Models find registers and
  interrupt flags by name (`pic16_sfr_hook`, `pic16_flag`), since the same register sits at a
  different address on each part. Generate with `--all` only: one device alone deletes every
  other device's generated headers in pp-qemu.
- **Firmware.** `firmware/pic16-hello` (XC8 v2.50 `xc8-cc`; `make BOARD=<fw> PACKS=<packs>`).
  `xc8-cc -o ../x.elf` writes `.elf`: give it an absolute path. XC8's PIC ELF says e_machine
  204 for every 8-bit PIC core and holds program addresses in words: the machine, not the
  ELF, picks the QEMU binary (`tools/pp/runner.py`). Configuration words differ by part: the
  kit file lists them (`config:`), `new_board.py` writes `board.c`. TX1IF is in a different
  PIR on each part: the console waits on TX1STA.TRMT.
- **The clock differs by family.** PIC16F184xx/153xx: 32 MHz is OSCFRQ 110, RSTOSC as DS40001985B
  (the default). PIC16F180xx, 171xx, 152xx: 32 MHz is FRQ 101, other RSTOSC tables (the 152xx's is
  two bits): the profile's `clock: {frq_mhz, rstosc}` carries them; the EDC's DCRFieldSemantic
  names each RSTOSC value. The 180xx and 152xx cannot switch clocks (no OSCCON1).
- **The VCOM EUSART is not always EUSART1**: TX1 cannot reach PORTD on the PIC16F15376, so its
  kit uses EUSART2 (`eusart: 2`, `rx_pps_reg: RX2DTPPS`). Input PPS names differ by family
  (`RX1PPS`, `RX1DTPPS`).
- **A kit that is data.** `arch: pic16` in `playbooks/kits/<id>.yaml`: `vcom: {eusart, tx, rx,
  tx_pps}` (the RxyPPS code of TXn, from the data sheet's PPS output table), pins as `RA2`.
  `new_board.py` writes `firmware/pic16-hello/boards/<fw>/`, `hw/pic16/<device>.c` for a new
  chip and `board.json` (`"kit": {"qemu": "pic16-kit", "vcom": n}`).
- **Simulator.** MPLAB X v6.20 simulates the PIC16F18446 core well. Seen: STATUS.DC is not 0
  after it programs the part (the data sheet's POR value is 0); a software-set PIR0.INTF does
  not interrupt (use a Timer0 match); DC after ADDWFC/SUBWFB leaves the carry in out, against
  the data sheet; the twin follows the data sheet there until silicon says.
- **Examples.** Microchip's PIC16F18446 examples (`microchip-pic-avr-examples`) are sensor and
  audio demos that pin PIC16F1xxxx_DFP 1.2.99 and 1.4.119 (in `scripts/fetch_packs.py`). In
  auto mode, building downloaded projects needs the owner's approval: it runs their makefiles.

## PIC18

Learned on the PIC18F57Q43, 16Q40, 16Q41 and 47K42 Curiosity Nanos and the Curiosity HPC
(PIC18F47Q10), 2026-11 (drill 2). No silicon behind any of it yet.

- **Own target.** `target/pic18` + `pic18-softmmu`, built in `pp-qemu/build-pic18`; tools take
  the binary from the ELF (machine 204, `$PP_QEMU_PIC18`). One machine, `pic18-kit`, with the
  chip and the board's pads as properties from `board.json`'s `"kit"` block. Two CPU types:
  `pic18v6` (K42/Q-series: vectored interrupts, 14-bit FSR/LFSR, MOVFFL) and `pic18` (the
  legacy "egg" core of the K40/Q10: high/low vectors at 0x08/0x18, 12-bit LFSR).
- **Data is the .PIC, not an ATDF.** The 8-bit PIC packs ship EDC files (`edc/<chip>.PIC`):
  add the path to `generator/devices.txt`; `generator/mchpgen/edc.py` reads it. NMMR pseudo-SFRs
  (WREG shadows and the like) are skipped. The InstructionSet id names the core. Legacy chips
  have no InterruptList: interrupts come from the PIR/PIE/IPR fields.
- **Two passes of new_board.** The first pass adds the .PIC to `devices.txt` and stops
  ("devices/<chip>.json missing"); run the generator (`--all`), then new_board again. It writes
  `hw/pic18/<chip>.c` (the PPS output codes and oscillator rates the .PIC does not carry) only
  when the file is absent: delete it to regenerate.
- **The CPU reference is MPLAB SIM.** `harness/pic18_isa.py` runs `firmware/pic18-hello/isa.s`
  in mdb and on the twin and compares memory. The simulator departs from the data sheet in a
  few flags (DC/OV of ADDWFC/SUBWFB/SUBFWB with carry in, TO/PD after POR); the test lists those
  bytes and the twin keeps the data sheet. Write the image with explicit PCLATH/PCLATU before
  computed gotos and keep RCALL targets in range.
- **XC8 assumes TBLPTRU/H.** Compiled code expects the upper table pointer bytes it left;
  hand-written table reads must restore them (`hello.c`).
- **Speed.** An instruction touching an SFR ends its TB (MMIO mid-TB costs a recompile); GPRs
  map as plain RAM. A slow model hook shows up as the whole twin crawling: precompute addresses,
  never look up SFRs by name per access.
- **VCOM goes through PPS.** The kit page's `vcom` names `uart:` (K42/Q-series) or `eusart:`
  (K40/Q10), the pads, and the RxyPPS output code from the data sheet's PPS table; the RX input
  is the PPS input encoding. The Curiosity HPC's VCOM is a header (J47) wired by the user: the
  kit page says which pins the twin assumes.
- **The HPC's chip.** The drill list said PIC18F47K40; the user guide (DS40001856C) ships a
  PIC18F47Q10. Read the kit contents section before believing a list.
- **Config pragmas.** XC8 rejects `DEBUG` on the Q10 (the debugger sets it) and warns about a
  config word left out: list every word's fields (`WDTCWS`, `WDTCCS` on the Q10).
- **Not done.** No register sweep for PIC18 (`sweep.py` skips devices without `instances`),
  Timer1-6, ADC, DMA, CCP/PWM, MSSP/I2C/SPI, NVM writes, watchdog. Microchip's examples that wait
  on those stop there.

## The SYSCTRL generation (SAM D2x/D1x/DA1/R21/HA1, PIC32CM GV)

Learned on the SAM D21 Xplained Pro and eight more kits (2026-11-04). Everything above applies;
this is what differs.

- **Clocks.** SYSCTRL, PM and an indirect GCLK (U2102) replace OSCCTRL, OSC32KCTRL, MCLK and RSTC:
  `hw/misc/mchp_sysctrl_u2100.c`. GCLK's channels keep the names `gen[n]` and `pch[m]`, so
  peripherals connect unchanged. The WDT's and RTC's channel numbers differ per chip (D20: 1 and 2;
  D21: 3 and 4): the SoC passes them to the model. RSTC's job is in PM: `RCAUSE` has the same bits.
- **One id, two layouts.** SERCOM U2201 1.x (D20, GV) has every register at another offset than
  2.x, and DAC U2214 1.x lacks SYNCBUSY. An overlay with `variant: v1` gets its own headers, and the
  model compiles a second time against them (`hw/char/mchp_sercom_v1.c`). `new_board.py`'s
  `sercom_v1: true` picks the matching USART wait in `board.h`. Rows of `pic32cm_models[]` may name
  a version prefix.
- **Check versions per chip, not per family.** `ATSAMD21G17D` carries DMAC 1.2.0 where the G18A has
  1.0.0. With no overlay for the version the register table has no hooks: the model runs, stores
  and does nothing, and the example hangs without a backlog line. After generating, grep the
  generator's output for `NOT applied`; a silent warning filter hid this for an hour.
- **The chip and the tables.** Check them against the guide and then the schematic. The target list
  had the wrong HA1 (EV47P31A carries the G17A). Atmel-42463's VCOM table says PA22/PA23 and its LED
  table PA23: the schematic's CDC_UART is PB10/PB11. Atmel-42243 prints SERCOM1 on PA05 where the
  ATDF has SERCOM0. A VCOM on two PMUX registers (DM320119: PA22, PB22) needs `@PMUX_LINES@`.
- **Art.** A GM1 with a drawing cut a white wedge out of the D21: use `--no-outline` and take
  `--edge` from the GM1's extents. Older zips hide the drill file as `NC Drill/*.txt`. Kits without
  Gerbers often have a flat render in the guide: page 22 of DS70005599 is 6600 px wide.
- **`hex2elf` output has no sections:** disassemble the hex
  (`arm-none-eabi-objdump -D -b ihex -m arm -M force-thumb`).
- **The monitor.** `-d guest_errors -D file` flushes at a clean quit only: send `quit` and wait
  before you read the log.
- **Sleep.** QEMU's NVIC refused SCR on ARMv6-M; it now takes it. No clock stops in STANDBY here.
## PIC32CK and PIC32CZ

Learned on the PIC32CK SG01/GC01 and PIC32CZ CA80/CA90/CA91 Curiosity Ultra kits
(2026-11-04). Everything above applies; this is what differs.

- **All the IP ids are new, most of the IPs are not.** Diff each one against the
  modelled id before writing a model (a register-level ATDF diff takes a minute):
  PORT 03720, GCLK 03726, EIC 03706, WDT 03611 and SERCOM 03715 are the old maps.
  They take a four-line overlay: `like: <sibling>`, with `drop_modes`,
  `mode_values` (a selector the ATDF has wrong) and `modes:` for one register.
  OSCCTRL, OSC32KCTRL, MCLK, SUPC and RSTC are new: `hw/misc/mchp_pic32c.c`.
- **An id can be shared across families.** The JH01 and the PIC32CK both have RTC
  03608, in different versions: a `variant` keeps the older part as it is.
- **Run Microchip's prebuilt image, not only your own firmware.** `hello` passed
  on the GC01 while the kit's own image hung: it polls OSCCTRL.STATUS bit 24,
  which the data sheet, the ATDF and the current DFP leave out (its DFP had it).
  A hang with an empty backlog: read the PC (Before you start: "Gaps show as
  hangs"), dump the flash to a binary and disassemble there, since an ELF from
  `tools/pp/hex2elf.py` has no sections for `objdump -d`.
- **Constants size arrays for the part the model was written for.** GCLK (16
  generators, 64 channels), PORT (7 groups), SERCOM (10), NVIC (222 lines) and
  `MchpRegInfo.count` (2048, it wrapped to 0: read compiler warnings on generated
  tables) all had to grow. A new `<ip>_<id>.h` does not change what a model
  includes. An assertion in `mchp_regfile_check_table` names no register: scan
  the generated tables.
- **Check SERCOM vectors per family.** PIC32CK: `_56`, `_0`..`_4`; PIC32CZ: `_6`,
  `_5`, `_0`..`_4`. Harmony points them all at one handler, so only `hello`'s
  per-line handler shows a wrong order.
- **Read value names, not guesses.** GCLK SRC differs between the PIC32CK and the
  PIC32CZ; RTCSEL 1 is ULP1K, not a crystal. The DFP's `*_Val` defines settle it.
- **No Gerbers?** These kits ship Altium only. A `.PcbDoc` is OLE, but its records
  are text: scan for `|X=..mil|Y=..mil|...SOURCEDESIGNATOR=`, and take the outline
  from `|VX..=`. Net names in a `.SchDoc` (`PD20_LED0`) settle a garbled table in
  the guide. `tools/pp_web/boards/ev44p93a/make_art.py` builds the art from the
  guide's Figure 2-1; measure the board edges per axis, a figure can be stretched.
- **Boot.** The Boot ROM at 0x04000000 is not modelled. Images keep vectors in the
  boot flash at 0x08000000 and code at 0x0C000000. Reset starts at the boot flash.
- **TrustZone.** The SG01 runs Secure; it has no SAU (SAU_TYPE 0). The GC01 has no
  Security Extension at all (`cortex-m33-notz`). A non-secure call faults:
  there is no IDAU, which the Boot ROM programs from FUCFG14/15.
- **The pack's GCC script takes the external bus for RAM.** `ram` in the kit facts
  sets the SRAM through `BOARD_LDFLAGS`.
- **Editing.** `sed -i` in Git Bash strips CRs from a CRLF file, and so makes a
  whole-file diff. Use an edit script that keeps the file's endings.
- **No user guide? Read the sibling's design files.** EV59J33A (CA91) has no
  guide of its own, but the CAxx R4 design files' Target MCU sheet says U300
  is a CA80, CA90 or CA91 part ("see device variant label"): one board, and
  DS70005522 holds for it. Grep the `.SchDoc` for the part number.
- **CA91 examples are crypto ones.** `crypto_apps_pic32cz_ca9x` has
  `apps/benchmarks/*/pic32czca91` projects (`--kit rng` etc.). They pin
  PIC32CZ-CA91_DFP 1.3.20, which the pack index does not have: repin the
  copy's `configurations.xml` to the installed DFP and say so. RNG runs on
  the twin; hash and the rest need the HSM.
- **An overlay's `also_ids` is not a model binding.** TRNG 03597 had the
  U2242 overlay but ran as a register block until `pic32cm_models` got a
  row for "03597". When an IP shows in the backlog, check the model table.
- **A part model may already exist.** `hw/block/sst26vf.c` (the PyKit's
  flash) is the board's SST26VF032BA too: extend a model, do not write a
  second one with the same type name (QEMU aborts on the duplicate).

## The Cortex-M23 generation (SAM L1x, PIC32CM LE00/LS00/LS60)

Learned on the SAM L10 Xplained Pro and five more kits (2026-11-04). Everything above applies; this
is what differs.

- **The core.** `cortex-m23` is Armv8-M without the Main Extension, `cortex-m23-tz` adds the
  Security Extension; `kit.cpu` names one. QEMU's Thumb decoder takes every 32-bit encoding from V7
  up, so Baseline has a list in `disas_thumb2_insn()`. `firmware/hello/tests/m23isa.c` is the check:
  run it on any new M23 chip. The ATDF's `__ARMv8MBL_REV` says r0p0 and the data sheets r1p0: the
  profile's `core_revision` outranks the ATDF. The MPU regions and the Security Extension come from
  the ATDF (`__MPU_REGIONS`, `__SEC_ENABLED`) and were checked against table 11-1 of the data sheets.
- **Two ids for one IP.** On the Lx the instance says `U2201` and the module `03715`; the register
  tables take the module's. A model then runs on a table with no overlay and does nothing, with an
  empty backlog: DRE never rose. Compare `devices/<device>.json` `ip` against the overlays. `also_ids`
  serves them, and an id's own overlay keeps its key, so the PIC32CK's can sit beside these.
- **Fixed counts break here.** These are the smallest chips of their IPs. EVSYS (8 channels, 1-byte
  USER), CCL (2 LUTs) and the WDT's SYNCBUSY bits assumed the bigger chips', and `mchp_regfile_peek`
  asserts past the end of a block. Take counts from `mchp_regfile_find()`.
- **Several NVIC lines on an old IP.** DMAC U2223 had one line until these chips. Harmony's
  `DMAC_0_Handler` serves channel 0 only, so a pending channel 1 on line 0 is an interrupt storm:
  IPSR stays in the handler while the main loop looks hung. Read XPSR, not only the PC.
- **The pack's linker script.** PIC32CM-LE and -LS define the region `rom` twice, and the second, at
  0x00830000, wins: the image links outside the flash and the CPU resets to 0xFFFFFFFF.
  `new_board.py` fixes the copy. Harmony's projects use their own script.
- **Secure views.** `alias_base` in the generated tables already maps `EIC_SEC_REGS` and the others,
  from the ATDF. Look before adding memory regions: a second mapping of mine re-initialized one
  MemoryRegion, and the subregion list became a cycle that hung QEMU in `render_memory_region`
  before the monitor came up. "Loaded reset SP 0xffffffff" is the early reset, on every kit: it
  says nothing about the ELF. A hang before the monitor: gdb attached to the
  process, `thread apply all bt`.
- **TrustZone.** A factory part is all Secure (AS, RS at maximum, NONSEC 0), so firmware that stays
  Secure runs as it is. Nothing is ever Non-secure without an IDAU model, and these chips have no
  SAU, so a Secure image that calls into Non-secure code stops silently: EV41C56A's getting-started
  image does, and Harmony's `trustZone/` examples are all such pairs. What the split needs:
  an `IDAUInterface` on the SoC from the BOCOR and UROW fields (AS, ANSC, DS, RS, BS, BNSC) and
  `IDAU.SCFGA`/`SCFGR`; PAC NONSEC honoured per peripheral; the `_SEC` views told apart from the
  base addresses; SAU_CTRL.ALLNS, which QEMU's lookup reads as Secure when 0 (these chips have no
  SAU to set it); and NVIC ITNS checked against it.
- **Guides disagree with themselves.** DS70005567 puts the Nano's button on PA23 in table 4-2 and
  ties it to DBG2 on PB23 in table 4-6; its UART TX and RX are named from the debugger's side. The
  kit's own firmware settles it: read `plib_port.h` in the reference app.
- **Art.** The SAM L1x's Gerbers are all negative: `--crop 60,100 --origin=-60,-100`. A crop that
  misses the board used to save a transparent image of the right size, which passed every size
  check; `gerber_art.py` now refuses. Look at each render. The Nano's art is the guide's image, with
  px/mm taken from the 2.54 mm edge pitch.
- **Working directory.** `cd x && a; b` runs `b` where you started if `cd` failed. In a shared
  checkout that matters: start a command with `cd x || exit 1`, and give the generator absolute
  output paths.

### PIC32CM SG00 and GC00: the PIC32CK's chip on a Cortex-M23

Learned on EV53V42A and EV17V75A (2026-11-09): one board, two chips.

- **Read the IP ids before the name.** "PIC32CM" here is not the Lx: OSCCTRL 03718, MCLK
  04158, PORT 03720, a boot flash at 0x08000000, code at 0x0C000000, no NVMCTRL. The SoC
  tells this generation by OSCCTRL 03718 (`pic32cm_is_pic32c`), not by CPUID, so the CPU
  comes from the M23 path and the clocks from the PIC32CK's. The SG00 starts Secure at
  VTOR_S = the boot flash; the GC00 has no Security Extension (`__SEC_ENABLED` 0).
- **The same id with other mode names.** SERCOM 03715 6c0's ATDF has one `USART` and one
  `SPI` mode (mask 6) where 6b0 has `USART_INT`, `SPIS`, `SPIM`. `mode_names` in an overlay
  maps ATDF modes to the overlay's, and a variant (`sercom_03715_cm.yaml`) keeps the PIC32CK's
  headers as they were. The pack's CMSIS names follow the ATDF: `->USART`,
  `SERCOM_USART_*`, `DSU_DID_VER`, and no FRACDIV0: `template: board_pic32cm_sg.c`.
- **An ATDF `rw="W"` can be wrong.** MCLK INTFLAG is write-only there, so CKRDY read 0 and
  Harmony's clock code would spin; the data sheet (23.4.2.3) reads it. `readable: true` in
  the overlay.
- **One version, fewer registers.** TCC 4d0 here has 2 CC channels and no WEXCTRL or PATT:
  `optional` and `optional_fields` in `tcc_03610.yaml`. PM, RSTC and SUPC are 1c0, the
  PIC32CK's maps with a few more bits.
- **A 16 KB boot flash.** The DFP's `_flash.ld` links everything there; hello is 2.7 KB.
- **The SG00 kit's Harmony examples are TrustZone pairs only;** the csp examples are the GC00
  kit's (`pic32cm_gc_curiosity_pro.X`).

## Microprocessors: SAM9X7 and SAMA7

Learned on the SAM9X75 Curiosity Pro (EV29J11A, 2026-11-10). Everything above applies; this is what
differs. Bare metal first: MPLAB Harmony's csp_apps for these chips are bare-metal images linked for
the DDR, which the boot chain (boot ROM, AT91Bootstrap, DDR training) loads. The twin skips the boot
chain and starts the ELF where it would be left.

- **The machine.** `mchp-mpu-kit` on `hw/arm/mchp_mpu_soc.c`: the core from `MchpMpuInfo` in
  `hw/arm/<device>.c` (with what the ATDF leaves out: SRAM sizes, the DDR in a SiP package), the AIC
  as the interrupt controller, OR gates for shared lines (the SAM9X7's SYSC line has six sources).
  `-kernel` takes an ELF and `arm_load_kernel` starts it at its entry in Supervisor mode, MMU off.
  The PMC's `boot-state` puts it where the boot chain leaves it (DS60001813E 25: PLLACK 800 MHz,
  MCK = CPU_CLK / 3); the sweep's known list says so.
- **The ATDF is thinner.** No `atomic-op` anywhere: the PIO's set/clear pairs are stated in its
  overlay now. The generator found IER/IDR pairs by name; check every other pair a model needs. No
  core parameters: `is_mpu` and `MPU_CORES` in the generator. The RTC's tamper registers lie past its
  window in the system controller (DS 26 Table 26.1): the slot is trimmed, the sweep's known list
  says why. One id, two numbers again: MATRIX is 44156 on the instance and 6342 in the module.
- **Reuse by register map.** PIO 11004 v304 is the V71's PIO plus SLEWR; DBGU 6059 has the UART's
  map to 0x20 (its own overlay, the UART model); RTC 6056 v222 and RTT v0 take the V71 models; TRNG
  v307 too (WAKEY is KEY). New: AIC 11051, PMC 44112 (PMC_PCR is indirect), PIT 6079, MATRIX remap.
  WDT 44154, RSTC 44161, TC 44162 (one PID for three channels), PIT64B, FLEXCOM 11268 store only.
- **Firmware.** `firmware/hello` builds for ARMv5 (`ARCH := -mcpu=arm926ej-s -marm`, `CMSIS_CORE :=`,
  `STARTUP` the pack's `.S`, `LDSCRIPT` the board's). The pack's linker script cannot be used: RAM at
  0x60000000 (the SAMA7's) and a PHDRS block with only a TLS header, so GNU ld puts `.text` in no
  PT_LOAD at all. `board.c` copies the vectors to SRAM0 and sets `MATRIX_MRCR`, as Harmony's
  cstartup.S does, and gives `BOARD_HAS_TICK` a PIT. Keep SysTick's COUNTFLAG contract
  ("at least one period since the last call"): counting every PICNT made the IRQ print's timeout run
  faster than the DBGU, whose characters the host's main loop paces.
- **The AIC window is 0x100.** DBGU follows at +0x100; a 0x200 window shadowed it and the IER writes
  went nowhere, now and then.
- **Harmony's PIT restart is timing.** `PIT_TimerRestart` clears PITEN and waits for CPIV to read 0;
  right after re-enabling it often does at once. Whether an iteration takes a period depends on bus
  cycles the twin does not count; read the LED's rate with that in mind.
- **The SAMA7 (Cortex-A7, SAMA7D65 Curiosity Pro).** The same SoC with `MchpMpuInfo.gic`:
  QEMU's `a15mpcore_priv` at PERIPHBASE (the ATDF's `GIC_DISTRIBUTOR_BASE` is +0x1000), which
  wires the generic timers. ATDF interrupt numbers are GIC ids; peripheral ids are those less 32
  (the table's `pac_id` is often missing). Every peripheral clocks from its own MCKx
  (DS60001851E Table 12.1): `pid_mck` and `mck_hz` in `hw/arm/<device>.c`; FLEXCOM6 runs on
  MCK8 at 100 MHz, which Harmony's BRGR (CD 54, FP 2) confirms.
- **PIO4 over PIO 11004.** The PIO 11264 (one block, groups of 0x40, MSKR then CFGR) is a front
  end, `hw/gpio/mchp_pio4.c`, that keeps each group's lines in a hidden PIO 11004 controller, so
  the pad bank and every tool work unchanged. Reading CFGR gives the lowest line in MSKR. A
  FLEXCOM's USART is the UART model at +0x200 on a SAM V71 USART table: the bits it uses match.
- **qtest is Non-secure.** The GIC hides Secure (group 0) interrupts from qtest's accesses; watch
  the controllers' outputs with `qtest_irq_intercept_out_named(..., "sysbus-irq")` instead.
- **The SAMA7D65 pack's startup drives an AIC** at 0xFC020000 (the SAMA5D2's): the board brings
  its own startup (VBAR, mode stacks, a GIC IRQ entry). The generator gave XDMAC 475 a variant
  (channels from 0x60) and the NIC-400 GPV is not mapped (its offsets pass 16 bits).
- **The SAMA7G54 Curiosity Pro (EV53H00A)** has no user guide: its facts are the REV1
  schematic (LEDs and button on the Button-LED sheet, the console on the GPIO sheet) and bill of
  materials (the DDR3L), the PIO functions the ATDF's signals. The SAMA7D65 board's `startup.S`
  and `ddr.ld` serve it (same pack startup problem, same 1 GB at 0x60000000). Harmony has only
  SAMA7G5-EK projects for the chip; the EK's console is the same FLEXCOM3 on PD16/PD17, so they run
  on this kit's twin with LEDs on other pins.
- **The PMC's status registers are what Harmony waits on.** `PMC_GCSR0` (GCLK 28, the system
  counter), `PMC_SR.PCKRDYx` for PCK0 to 7, `PMC_CSR2/3` and `GCSR2/3` for ids past 63 (SAMA7
  only: `optional` in the overlay). A Harmony image that hangs in `CLK_Initialize` is one of
  these. The generic timer counts at 24 MHz on the SAMA7 (`MchpMpuInfo.cntfrq_hz`), the system
  counter's MAINCK as Harmony sets it.
- **The projects pin old packs** (SAMA7G5_DFP 1.8.235, SAMA7D65_DFP 1.8.85, SAM9X7_DFP 1.13.225):
  unpack them into `~/.mchp_packs` beside the current ones or MPLAB X stops at "Device pack
  missing".
- **Microchip's prebuilt images** for these kits are `harmony.bin` in the GSG repository
  (`MicrochipTech/GSG`, `<kit>/Harmony3/Harmony3.zip`): raw binaries for the DDR;
  `tools/pp/hex2elf.py`'s `make_elf` wraps one at its link address.
- **Linux:** `docs/research/mpu-linux.md` prices it.

## PIC32 MIPS: PIC32MX (and the PIC32MM, MK, MZ to come)

Learned on the PIC32MX470 Curiosity (DM320103, 2026-11-10). Everything above applies; this is
what differs.

- **The core.** The PIC32MX's MIPS32 M4K is QEMU's `M4K` CPU model, written from the PIC32
  Family Reference Manual section 2 (DS61113E): its Config registers, one GPR shadow set and EIC
  interrupt mode. QEMU had shadow sets in name only (RDPGPR/WRPGPR read past `active_tc`, no
  switch on exceptions) and an EIC mode that took the vector from RIPL: both are done now, for
  models that ask (`shadow_sets`, `eic`). `firmware/pic32m-hello/isa.c` checks the core; run it
  on any new MIPS core. The microAptiv parts (MM, MK, MZ) need their own models, the MCU ASE and
  their interrupt controller's register layout (OFFx vector offsets on MZ/MK).
- **The pack's ATDF is thin.** One register group holds all four UARTs, port bitfields repeat
  one name, and there are no CLR/SET/INV registers. The generator reads the SFRs from the
  pack's EDC file (`edc/<device>.PIC`, `mchpgen/edc.py`): each SFR's address, access and reset
  bit by bit, its portals and its peripheral. Names take the data sheet's x form (`U1MODE` ->
  `UxMODE`, `ANSELB` -> `ANSEL`, `TMR2` -> `TMR`) so that one model serves every instance. The
  ATDF still gives memory, the IRQ -> vector map and the configuration words' address; DEVID
  comes from the EDC's DeviceIDSector. Outputs go to `include/hw/mips/` and `hw/mips/`
  (`mchpgen/mipsgen.py`); the profile names the QEMU CPU model (`cpu: M4K`).
- **Load sections, not segments.** XC32 puts the boot flash's sections in segments whose
  zero-filled gaps overlap other segments (the vectors at 0x9FC01180 inside the one from
  0xBFC00480 to the DEVCFG words); QEMU refuses overlapping ROM blobs. `pic32m_soc_load()`
  loads sections. Flash starts erased (all ones), so an image without configuration words
  gets the data sheet's unprogrammed defaults (FRCDIV, PBCLK / 8).
- **The configuration words are the clock.** OSCCON starts from DEVCFG1/2 (FNOSC, FPBDIV, the
  PLL); a kit file lists the `#pragma config` lines its firmware uses (`config:`), with
  `sysclk_hz` and `pbclk_hz`. UART pins go through the PPS: the kit file's `vcom.pps` is the
  C statement, from the data sheet's PPS tables. The PPS itself is stored, not routed.
- **No debugger COM port.** The PIC32MX470 Curiosity's PICkit On-Board has none: the console
  is UART1 on mikroBUS 1, and board.json's `vcom` says so. Check the guide before assuming
  one.
- **The simulator works for PIC32MX.** MPLAB SIM runs XC32 images with UART I/O to a file:
  `py -m harness.mdb_sim <elf> --device PIC32MX470F512H --uart 1`. It passes `isa.elf` as the
  twin does. It reads 0 for DEVID and PRId and differs from DS61113E in Config.SB and
  Config3.ITL, and OSCCON there never shows SLOCK: below the data sheet, as oracles.md says.
- **Polling GPIO is slow under icount.** A PORTx read through the hidden mchp-port costs about
  1.5 us of host time, so a loop that polls a pin runs at a few million instructions a second
  and virtual time crawls in a web session. `blinky.c` waits (WAIT) between timer ticks and
  samples SW0 once a millisecond.
- **Microchip's image.** The kit's Harmony getting-started image (BME280 Weather Click on I2C1,
  UART2 by DMA) starts and stops at the sensor: I2C and DMA are not modelled. Convert a PIC32
  hex with `py -m tools.pp.hex2elf --mips`.
- **Kit:** `arch: mips` in `playbooks/kits/<id>.yaml`; `new_board.py` writes
  `firmware/pic32m-hello/boards/<fw>/` (board.mk, board.h, board.c with the pragmas) and the
  `pic32m-kit` board.json.

## PIC24 and dsPIC (16-bit)

Learned on the PIC24FJ256GA7 Curiosity (DM240016, 2026-11-10), the first kit
on target/pic24. Everything above applies; this is what differs.

- **CPU.** `qemu-system-pic24` (`build-pic24/`, `--target-list=pic24-softmmu`,
  `$PP_QEMU_PIC24`), written from the 16-bit MCU and DSC Programmer's Reference
  Manual (DS70000157G). CPU types `pic24f`, `pic24e`, `dspic33` (the DSP engine is
  not there yet). The program space sits at twice its address, 4 bytes a word
  (XC16's ELF and hex layout). The MPLAB X simulator is the CPU reference:
  `py -m harness.mdb_pic24 <test.elf> --device <chip> --out <golden>` dumps an
  instruction test's results (firmware/pic24-hello/tests), and
  tests/test_pic24_isa.py compares the twin with them. Where the PRM's text and
  its own examples disagree (DC in word mode, ASR by Wns > 15) the examples
  and the simulator won: say so in a comment.
- **No ATDF.** 16-bit packs describe chips in EDC files (`edc/<device>.PIC`):
  a `.PIC` line in generator/devices.txt goes through mchpgen/edc.py and
  pic24gen.py (one SFR table per chip, not per IP; vectors, traps, config
  words, pins and RPn). Running the generator on one device deletes every
  other device's IP headers: always `--all`.
- **Decode with the assembler.** Assemble each form with `xc16-as` and read
  `xc16-objdump`: the PRM's field names misled once (BSET f, #bit is a byte
  operation, f its byte address).
- **ELF.** XC16 puts data space sections (.bss) and program sections in one
  segment, and .const's section address is its PSV view (0x8000 + its
  address): load program sections at their segment's p_paddr plus their place
  in it (hw/pic24/pic24_kit.c).
- **Pads** are named as on the Arm kits (`PA08` is RA8): the page, kits.py and
  the tools need no change.
- **No VCOM.** PICkit On-Board (PKOB) kits have no virtual COM port: the
  console is a UART on a mikroBUS socket (`vcom.label` says so), routed with
  PPS in `vcom.init`.
- **A kit that is data.** `arch: pic24` in playbooks/kits/<id>.yaml: `fcy`,
  `config` (the `#pragma config` lines), `vcom: {uart, tx, rx, init, label}`;
  `py -m tools.pp.new_board` writes firmware/pic24-hello/boards/<fw>/ (board.mk,
  kit.h, config.c), hw/pic24/<device>.c and the SoC type, and board.json.
- **Art.** No Gerbers for Curiosity boards: the product page's render
  (`.xl.png`, 1024 px) cut and scaled by a 0.1-inch header's pitch
  (tools/pp_web/boards/dm240016/make_art.py).
- **Nanos have no pull-up on SW0** (DS50003124A 4.2.3): leave `sw.pullup` out
  and new_board's `SW0_INIT()` sets the pin's IOCPUx bit, which the port model
  honours (weak pull-ups and pull-downs, DS70005186A Registers 2-11/2-12).
  Without it the released switch reads 0 and blinky runs at 8 Hz.
- **UART direction.** The PIC24 Nano guide's debugger table (DS50003124A
  Table 4-4) reads as if RC9 were the target's RX; the schematic's net names
  (`RC9_RP25_TX`, `RA11_RPIN29_RX`) and the pin list (RA11 is RPIN29, input
  only) say otherwise. Trust the nets.
- **dsPIC33C** (EV88G73A): CPU type `dspic33` (EDC instruction set
  `cpu_16bit_v7`). XC16 emits what the PIC24F never sees: BFEXT/BFINS (two
  words), CPBEQ/CPBNE/CPBGT/CPBLT (the assembler's CPSxx is CPBxx with
  n = 1), and reads of the DSP registers at 0x22-0x5A. Its CPU module also
  lists registers at 0xFD6 (APPS, STROUT*): core_end is the low block only.
  The UART is the newer one (UxMODEH, UxSTAH: `vcom.uart_v2`), ports have
  ANSELx and CNPUx, and a switch pin may be analog at reset (`sw.init`).
  EDC file names are capitals (`DSPIC33CK64MC105.PIC`).
- **GIE at reset.** The dsPIC33CK data sheets reset INTCON2.GIE to 1; the
  EDC's POR string and the MPLAB X simulator have 0 (interrupts never
  fire). A profile's `sfr_reset` sets the data sheet's value and the
  report lists it; the instruction test sets GIE itself.
- **Simulator vs manual.** BFINS Wns, Wd: the PRM shifts the field up from
  Wns<0>; the simulator does not for this form (it does for f and #lit8).
  The twin follows the manual; tests/test_pic24_isa.py lists the words as
  DISPUTED. Look for such cases before trusting either.
- **Clock switches wait on OSCCON.LOCK.** MCC code spins on LOCK after a
  switch to a PLL source: a model that never sets it hangs there quietly
  (the GU205's USB demo did). tests/dsp/isa_pll.s checks it.
- **Microchip's examples.** EV88G73A: the OOB zip has a prebuilt ELF (LED
  follows SW0) and the GitHub demo prints on the CDC; both confirm the
  kit's pins (ANSELD13, CNPUD13, RP58/RP59).
- **Dual-partition parts** (dsPIC33CK..MP508): the EDC describes each flash
  layout in a `ProgramSubspace` (single, dual, ...), each with its own code
  sector and configuration words; edc.py takes the single-partition one.
- **DSP engine tests.** tests/dsp/gen_dsp.py presets ACCA/ACCB through
  ACCxL/H/U, runs one DSP instruction per CORCON mode and dumps both
  accumulators and SR<15:9>. The simulator agreed on the signed modes; it
  differs with US 01/10 and some OA/OB cases, and keeps CORCON.DL at 0 in
  a DO loop (listed in DISPUTED). Its SAC saturates a 41-bit shifted value.
- **PLL modes differ by family.** GU205 has a 96 MHz USB PLL and 4x/6x/8x
  modes (DS30010221C FOSCSEL.PLLMODE); the SoC's FRCPLL is 32 MHz only.

## CircuitPython boards

Learned on the Curiosity PyKit Explorer (SAME51J20A, 2026-10-14). Everything above applies; this
is what differs. The firmware under test is Adafruit's stock CircuitPython for the board,
unmodified; the twin must run it as the kit does.

- **Firmware.** `py -m tools.pp.circuitpython fetch [--version V]` downloads the board's UF2
  from downloads.circuitpython.org and converts it to an ELF (`tools/pp/uf2.py`), cached in
  `~/.pp_cache/circuitpython`. CircuitPython lives at 0x4000 behind the UF2 bootloader; the
  machine starts such an image the way the bootloader does when nothing is loaded at 0. Add the
  board id (`BOARD_ID`) and machine there for a new board.
- **The drive.** CIRCUITPY is a FAT file system in the board's external flash (QSPI SST26 on
  the PyKit). `tools/pp/fatfs.py` builds, reads and changes the image on the host, formatted as
  CircuitPython formats it (check `os.statvfs('/')` against the kit); the machine loads it with
  `-drive if=mtd`. No USB mass-storage host is modelled.
- **The console** is USB CDC only. The USB device model has a built-in host that enumerates the
  device and opens the first CDC ACM port; its data is serial0. Check the USB IDs and interface
  list it logs ("usb: configured ...") against the kit.
- **Run:** `py -m tools.pp.circuitpython run <folder with code.py> --lines "import board" "print(dir(board))"`.
- **Acceptance** is a comparison, not `tools.pp_accept`: send the same REPL lines to the kit
  (`py -m harness.cp_repl --port <COM> ...`, read-only: Ctrl-C, the lines, then always Ctrl-D so
  the kit's `code.py` runs again; lines that write are refused) and to the twin, and tabulate:
  banner, `os.uname()`, `cpu.frequency`, `cpu.uid` (put the kit's serial in the profile's
  `serial_default`), `cpu.temperature`/`voltage`, `dir(board)`, an I2C scan, `os.statvfs('/')`,
  replies of UART modules. Then run the kit's own `code.py` (copy it from a backup of the
  drive, never by writing to the kit) on the twin. Record the table in
  `docs/research/<kit>.md`.
- **Gaps show as hangs, not backlog lines.** Any image can stop this way: read the PC twice, over
  the monitor (`-monitor tcp:127.0.0.1:<port>,server,nowait`, `info registers`). An ASF image for
  the SAM R34 stopped so in `delay_cycles()`: QEMU's SysTick had never restarted after being
  enabled with a zero reload. CircuitPython waits on flags (DMA TCMPL, SYNCBUSY,
  USB SWRST) in loops. When the REPL stops answering, read the CPU state over QMP
  (`human-monitor-command` `info registers`), disassemble around the PC from the ELF's flash
  segment (`arm-none-eabi-objdump -D -b binary -m arm -M force-thumb --adjust-vma=0x4000`), and
  match the loop to `ports/atmel-samd` in the CircuitPython source. Long runs find races:
  run a demo for several minutes with input changes (see `playbooks/peripherals/samd5x.md`).
- **Web:** `board.json` `"circuitpython"` (version, board id, `drive` folder with the demo
  `code.py`) makes the page run CircuitPython with that drive and show the CIRCUITPY editor.
- **Acceptance is judged example by example.** A plain run proves little: read each main.c and the
  project's generated code, work out the rate or level from them (never from another kit: the C21N's
  SysTick period is 349.5 ms, the JH01's 100 ms), and write `expect`. The bench lives in the
  scenario: `set` for ADC inputs and the like, `machine: <m>,jumpers=PA05-PB04` for a wire,
  `-global mchp-sercom.spi-loopback=on` for MOSI to MISO, `-global mchp-sercom.pace-tx=on` for
  examples that need USART or SPI to take time, `probe` for a DAC, `pads` for PWM. Check a project's
  pin setup before calling a silent button a gap: Harmony's SAM E54 `rstc_reset_cause` leaves SW0
  without its pull-up, and the kit has none, so the twin rightly sees no edge.

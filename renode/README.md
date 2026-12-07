# Peripheral Pretender's Renode cores

Renode runs our boards on its own CPUs (Arm Cortex-M/A, ARM926EJ-S, RISC-V) and on six cores of ours
built with **tlib**, Renode's translation library: AVR (AVR8/XMEGA/AVRxt), PIC16 (enhanced mid-range), PIC18,
PIC24/dsPIC30F/dsPIC33, dsPIC33A/PIC32AK (`33Axxx`, `renode/dspic33a/`), and PIC32 MIPS (M4K/microAptiv).
Each core is a library, `translate-<core>-le.so`, that Renode loads from its `platform-lib/<rid>/` folder; the C# CPU classes and the platforms are in
`tools/pp_renode` and need no Renode build. How a core is ported: `playbooks/renode-cores.md`.

This folder carries the cores the way `qemu/` carries pp-qemu: as patch series on pinned upstream
commits, and a script that rebuilds everything from them. These changes are AI-assisted and must
never be submitted upstream (Renode, Antmicro, QEMU).

```
renode/setup.sh [--no-build] [--install RENODE_DIR] [DEST]    # default DEST: ../pp-renode
py scripts/check_renode_replay.py --src <folder with tlib/, infra/, softfloat-3.git>
```

`setup.sh` clones renode-infrastructure (blobless, only `src/Emulator/Cores` checked out) and tlib
at the pins, creates branch `pp/main` in each, applies `patches/infrastructure/*.patch` and
`patches/tlib/*.patch` with `git am --keep-cr` (byte for byte, as `qemu/setup.sh`), records the
patched tlib as Infrastructure's tlib, then builds each core with CMake on the Cores project
(MinGW Makefiles and the UCRT64 gcc in an MSYS2 UCRT64 shell on Windows, as Renode's own
build.sh) into `DEST/build/<core>/`, and copies the five libraries to `DEST/cores/`. `--install`
copies them into a Renode's `platform-lib/<rid>/` (the portable Renode 1.17.0); point `PP_RENODE`
at that Renode's `renode.exe`. `py scripts/build_vsix.py --renode-cores DEST/cores` puts them into
the `renode` engine pack. A first build takes about ten minutes (`JOBS`, default 4).

## Pins

| repository | commit | why |
|---|---|---|
| renode | tag `v1.17.0` (ab721d88) | the release we run: the portable Windows build `renode_1.17.0-portable` (Infrastructure.dll, the platform-lib folder the cores go into) |
| renode-infrastructure | `066a7f13c` (2026-09-07) | the commit `v1.17.0` points `src/Infrastructure` at: the Cores CMake project and the glue (`Cores/renode`) the cores link with must be the ones Renode 1.17.0's C# was built with, or the native binder misses exports and callbacks |
| tlib | `167decf9` (2026-09-01) | the commit `066a7f13c` points `src/Emulator/Cores/tlib` at (setup.sh checks it); its softfloat-3 submodule at 62f740d3 as tlib pins it |

Moving to a newer Renode: take its tag's Infrastructure and tlib commits, replay the series on
them, fix what no longer applies, rebuild, run every core's test file.

## Exact C0 Cortex-M0+ native contract

The EV29G58A C0 core fixture additionally uses `CPU.PP_ArmV6M` and
`translate-pp-armv6m-v2-le.so`. This is a separately named library built from the
same stable pins above plus `armv6m/contract-v2.patch`. It does not replace
`translate-arm-m-le.so`, and other boards/revisions retain their stock CPU.

```
python scripts/build_armv6m_core.py E:/pp-armv6m-v2 --contract 2 --install C:/pp/renode/renode_1.17.0-portable
```

Run with the native CMake, GCC and make on PATH (MSYS2 UCRT64 on Windows),
or pass `--cmake`, `--compiler` and `--make` explicitly. Re-enter the same
destination to rebuild without cloning: exact source pins and the complete
reviewed patch must still match. Every invocation saves a new receipt and
command logs. Installation adds only the separately named library; a
different existing PP library is refused. Use a fresh runtime copy when
qualifying a changed contract. The output is under `DEST/cores/`, compatible
with `build_vsix.py --renode-cores`; include all required custom libraries in
that staging folder when packaging other CPU ports too.

The contract forwards all three MPU_CTRL bits, honors privileged background
denial, preserves privileged/XN System Control Space rules independently of
MPU regions, and uses one-shot translations while MPU protection is bypassed
inside HardFault/NMI with HFNMIENA=0. The source's M0+ identity is distinct
from its old M3 alias; its existing permissive instruction-decoder flags are
retained. This is not full ARMv6-M instruction or exception qualification.
The exact board selector and saved-plan native-library hash live in
`tools/pp_renode/native_contract.py`; changing the selected library requires
a new firmware plan. The C# constructor requires native contract version2.
Version2 checks legal ARMv6-M halfword/word data accesses in generated code,
before either direct RAM access or slow IO decomposition. Fault context is
restored before entering HardFault; NVM byte-store side effects remain the
peripheral model's responsibility. The C0 NVIC makes CCR.UNALIGN_TRP
read-as-one/write-ignored. The independent216-case SRAM/register probe and
6016-vector NVM page-buffer probe are the scoped qualification controls;
unsupported instruction families and full exception qualification remain work.

The original `contract-v1.patch` and `translate-pp-armv6m-le.so` remain intact.
Use a fresh destination with `--contract 1` to reproduce that older source/API
contract. Missing v2 never falls back to the retained v1 or stock library.
See [core experiment notes](../docs/research/peripherals/core-remaining-jh01-c0.md).

## The series

The source branches are `pp/main` (tlib: the merge of the cores' `pp/avr`, `pp/pic16`,
`pp/pic18`, `pp/pic24` and `pp/mips`; Infrastructure: the same, with tlib at tlib's `pp/main`)
and `pp/series`, the same commits in one line, which the patches are exported from
(`git format-patch <pin>..pp/series`). `check_renode_replay.py` replays the series and proves
each patch's tree equals its `pp/series` commit, the final tlib tree equals `pp/main`'s, and
Infrastructure equals `pp/main` but for the tlib pointer, which is the replayed tlib.

### tlib (`patches/tlib`)

| patch | content |
|---|---|
| 0001 | `arch/avr`: the AVR core ported from QEMU 11.1.2 target/avr, with pp-qemu's AVRxt additions (AVRxt CPU type, CPUINT levels, CCP, SEI recheck) in `pp_avrxt.c`; `ARCH_HAS_IO_HOOKS` in `include/softmmu_template.h` |
| 0002 | avr: `arch_tlb_fill()` installs the TLB entry (tlib's `tlb_fill()` leaves it to the architecture) |
| 0003 | avr: a trapped store restarts without counting the instruction; `TCG_COND_ALWAYS` as a branch; debugger addresses map 1:1 |
| 0004 | avr: the port script and its templates in `arch/avr/port` (out of CMake's C glob) |
| 0005 | avr: the decoder regenerated from `arch/avr/insn.decode` |
| 0006 | avr: the AVRxt additions under LGPL-2.1-or-later (the owner's decision) |
| 0007 | `arch/pic16`: the enhanced mid-range PIC16 core ported from pp-qemu target/pic16 (relicensed LGPL-2.1-or-later) |
| 0008 | `arch/pic18`: the PIC18 core ported from pp-qemu target/pic18 (relicensed LGPL-2.1-or-later) |
| 0009 | `arch/pic24`: the PIC24/dsPIC33 core ported from pp-qemu target/pic24 (relicensed LGPL-2.1-or-later) |
| 0010 | pic24: an I/O access ends a TB; the instruction after an interrupt is counted |
| 0011 | `arch/mips`: the PIC32's M4K core ported from QEMU 11.1.2 target/mips, with pp-qemu's M4K, shadow register sets and EIC; `TARGET_INSN_START_EXTRA_WORDS` 2 for mips in CMakeLists.txt |
| 0012 | mips: MFC0 of a register the M4K lacks reads as QEMU's (0, all ones, or RI for PW*) |
| 0013 | mips: microMIPS (QEMU's micromips_translate.c.inc, inlined by the port script) and the PIC32MM's microAptiv UC (Config3.ISA, INTCON.VS vector offsets, PRISS shadow sets) |

### renode-infrastructure (`patches/infrastructure`)

| patch | content |
|---|---|
| 0001 | `Cores/renode/arch/avr`: the AVR core's callbacks into C# (`EXTERNAL_AS`) |
| 0002 | `Cores/renode/arch/pic16`: the PIC16's |
| 0003 | `Cores/renode/arch/pic18`: the PIC18's |
| 0004 | `Cores/renode/arch/pic24`: the PIC24's |
| 0005 | `Cores/renode/arch/mips`: the MIPS core's |

## Changing a core

Work in a tlib (and Infrastructure) checkout made by `setup.sh` or in the core's own scratch,
then bring the commits to both branches: merge into `pp/main`, cherry-pick onto `pp/series`;
export with `git format-patch -o renode/patches/tlib <pin>..pp/series` (delete the old files
first, the numbering follows the series), add a row here, and run `check_renode_replay.py`.

Licences: tlib is LGPL-2.1; every file of ours in it carries an LGPL-2.1-or-later header and
the provenance line (the owner relicensed the PIC cores and the AVR additions for tlib); the
glue in `Cores/renode` is MIT, as Renode's. Details: `playbooks/renode-cores.md`, section 8.

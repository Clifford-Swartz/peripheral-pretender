# Porting a pp-qemu CPU core to Renode (tlib), on Windows

Renode is becoming the main engine (memory note `renode-engine`, 2026-11-10).
Renode's CPUs come from **tlib**, Antmicro's translation library: an old QEMU
(TCG) cut down to a CPU and its softmmu, one shared library per architecture.
tlib has Arm, Arm-M, Arm64, i386/x86-64, PowerPC, RISC-V, SPARC and Xtensa.
It has none of ours: AVR, PIC16, PIC18, PIC24/dsPIC, PIC32 MIPS. This recipe
ports a pp-qemu target (QEMU 11.1.2 + our patches) into tlib, wraps it in a C#
CPU class, and proves it against pp-qemu. The AVR went first (branch
`renode/avr`): everything below was done for it, and the file names are its.

Status of the AVR port: the core runs 4130 instructions of every kind in
lockstep with pp-qemu, register for register after each one, and the same
image at full speed to identical registers and SRAM; the AVR64EA48 Curiosity
Nano boots avr-hello to silicon's golden output and passes the CCP checks
(the repro's 6 s line period, ccpwin's window).

## 1. How Renode loads a core

Facts from Renode 1.17.0's sources (tag `v1.17.0`, Infrastructure
`066a7f13`, tlib `167decf9`):

- `TranslationCPU` (src/Infrastructure/src/Emulator/Peripherals/Peripherals/
  CPU/TranslationCPU.cs) loads `translate-{Architecture}-{le|be}.so` in its
  constructor (`Init()`), through `PlatformFileLoader` (Main/Utilities/
  PlatformFileLoader.cs): `platform-lib/<rid>/` next to Infrastructure.dll,
  then next to renode.exe. On Windows `<rid>` is `win-x64` and the `.so` is
  a PE DLL. `Architecture` is the C# class's property: `"avr"` loads
  `translate-avr-le.so`.
- It calls `tlib_init(cpuType)` (`TlibInit(Model)`): tlib calls the
  architecture's `cpu_init(cpu_model)`, which returns -1 for an unknown
  model ("Unknown CPU type").
- `NativeBinder` (Main/Utilities/Binding/NativeBinder.cs) binds both ways:
  - C# `[Import]` fields to exported C functions: field `TlibAvrSetIrq` ->
    `tlib_avr_set_irq_ex` (CamelCase to snake_case, `_ex` the exception
    wrapper the `EXC_*` macros of tlib/include/unwind.h make).
  - every `renode_external_attach__<Type>__<Name>` symbol in the library to
    a C# method `<Name>` marked `[Export]` with that signature: these come
    from `EXTERNAL_AS(...)` lines in `Cores/renode/arch/<arch>/
    renode_<arch>_callbacks.c`. A symbol without its method throws: every
    callback the architecture declares needs an `[Export]` in the class.
- The C# CPU class derives from `TranslationCPU`. Its abstract members:
  `Architecture`, `GDBArchitecture`, `GDBFeatures`, `AllLLVMTriples`,
  `GetLLVMTriple`, `LLVMModel`, `DisassemblyHexFormatting`,
  `DecodeInterrupt`, `SetRegister`, `GetRegister`, `GetRegisters`, `PC`.
  The base constructor runs `InitializeRegisters()` and `Init()` (the
  library) before the subclass constructor's body.

## 2. A plugin, not a Renode build

No Renode rebuild and no .NET SDK. A core is two artefacts:

- `translate-<arch>-le.so`, built from tlib (C) with MSYS2 UCRT64, dropped
  into the Renode tree's `platform-lib/win-x64/`. The `renode` engine pack
  carries it: `py scripts/build_vsix.py --renode-cores <folder>` adds every
  `translate-*.so` of the folder to the staged Renode.
- `tools/pp_renode/models/PP_<Arch>Cpu.cs`, compiled by Renode at run time
  (`include @PP_AvrCpu.cs`, Roslyn ships with Renode) like our peripheral
  models. The platform names it: `cpu: CPU.PP_AvrCpu @ sysbus`.

The tlib build needs the Cores CMake project of renode-infrastructure (it
adds Renode's glue, `Cores/renode/*.c`, to tlib), so the scratch clone is the
whole Renode tree at the release tag, not tlib alone.

## 3. Toolchain and build

Every core of ours, built from the repo at once: `renode/setup.sh`
(section 11). What follows is how a new core is developed.

One-time, in a scratch folder (`E:/pp-wt/r-<core>-scratch`):

```
git clone --filter=blob:none https://github.com/renode/renode.git renode
git -C renode checkout v1.17.0
git -C renode submodule update --init --filter=blob:none src/Infrastructure
git -C renode/src/Infrastructure submodule update --init src/Emulator/Cores/tlib
git -C renode/src/Infrastructure/src/Emulator/Cores/tlib submodule update --init softfloat-3
MSYSTEM=UCRT64 /c/msys64/usr/bin/bash.exe -lc 'pacman -S --needed --noconfirm mingw-w64-ucrt-x86_64-cmake'
```

Branches: `pp/<core>` in tlib (the core), in Infrastructure (the glue in
`Cores/renode/arch/<arch>` and the tlib pointer) and in renode (the
Infrastructure pointer). Copy the portable Renode (`C:/pp/renode/...`) into
the scratch folder and install your cores there; never into `C:/pp/renode`,
which other agents run. Point `PP_RENODE` at the copy's renode.exe.

Build one core as Renode's build.sh does on Windows (`E:/pp-wt/r-avr-scratch/
build-core.sh`):

```
cmake -G "MinGW Makefiles" -DTARGET_ARCH=avr -DTARGET_WORD_SIZE=32 \
      -DCMAKE_BUILD_TYPE=Release -DHOST_ARCH=i386 <renode>/src/Infrastructure/src/Emulator/Cores
cmake --build . -j4          # -j4 while E:/pp-wt/GATE-BUSY exists
```

Output: `tlib/translate-avr-le.so` (about 0.8 MB; 2 minutes). `Debug` adds
`-g3`: gdb (MSYS2's) attaches to renode.exe and shows tlib's frames, which
found the first hang in a minute. Check first that a stock core (`sparc`)
builds: that proves the toolchain.

CMake needs nothing for a new architecture: `TARGET_ARCH` names
`arch/<arch>/` and `renode/arch/<arch>/`, every `*.c` there is compiled
(keep templates and scripts in a subfolder: `arch/avr/port/`). Set
`TARGET_INSN_START_EXTRA_WORDS` in tlib's CMakeLists.txt if the core's
`insn_start` carries more than the PC (AVR: none).

## 4. Files of an architecture in tlib

Model them on `arch/sparc` (the smallest) and `arch/avr`:

| file | holds |
|---|---|
| `cpu.h` | `CPUState` (the QEMU `CPUArchState` fields, then `CPU_COMMON`), `TARGET_PAGE_BITS`, `TARGET_PHYS_ADDR_SPACE_BITS`, `NB_MMU_MODES` and `MMU_MODEn_SUFFIX`, `cpu_mmu_index()` (the index **code fetches** use), `cpu_get_tb_cpu_state()`, `cpu_has_work()`, `cpu_pc_from_tb()`, `DisasContext` (starting with `DisasContextBase base`), `CPU_PC(x)` when the PC is not a byte address in `pc` (AVR: `pc_w * 2`), before the includes |
| `helper.c` | `cpu_init(model)` (a table of models), `cpu_reset()`, `tlib_arch_dispose()`, `process_interrupt()` (QEMU's `cpu_exec_interrupt`), `do_interrupt()`, `cpu_exec_prologue/epilogue()`, `arch_tlb_fill()`, `arch_raise_mmu_fault_exception()`, `cpu_get_phys_page_debug()`, `cpu_get_state_for_memory_transaction()`, the `HELPER(...)`s |
| `helper.h` | `DEF_HELPER_n(name, ret, env, ...)` between two `#include "def-helper.h"` |
| `translate.c` | `translate_init()` (the TCG globals), `setup_disas_context()`, `gen_sync_pc()`, `gen_breakpoint()`, `gen_intermediate_code()` (one instruction), `gen_intermediate_code_epilogue()`, `restore_state_to_opc()`; QEMU's instruction translators |
| `cpu_registers.c/.h` | `tlib_get/set_register_value_32()` (or the `CPU_REGISTER_ACCESSOR` macro over `get_reg_pointer_32()`) and the register numbers the C# class uses |
| `arch_exports.c/.h` | functions C# calls, each wrapped by `EXC_VOID_n`/`EXC_INT_n` |
| `arch_callbacks.c/.h` | callbacks into C#, with weak defaults (`DEFAULT_VOID_HANDLERn`) |
| `Cores/renode/arch/<arch>/renode_<arch>_callbacks.c` | `EXTERNAL_AS(type, CsName, c_name, args)` per callback (MIT, Renode's glue) |

The decoder: run QEMU's `scripts/decodetree.py` (LGPL-2.1-or-later) with the
target's meson arguments (`--decode decode_insn --insnwidth 16` for AVR) and
commit the output next to the `.decode` file.

### Translating `translate.c`

Keep QEMU's instruction translators (`trans_*`) unchanged and rewrite the API
around them with a script (`arch/avr/port/port_translate.py`: rules with an
expected count each, a head and a tail template). Then a new pp-qemu change
is ported by running it again. QEMU 11 against tlib, and the fix:

| QEMU 11 | tlib | fix |
|---|---|---|
| `tcg_env` | `cpu_env` | rename; globals take `TCG_AREG0` |
| `tcg_temp_new*()`: live for the TB, freed by TCG | die at a label (a branch), must be freed; too many in a TB overflows (512) | a tracked **local** temp (`tcg_temp_local_new_i32`), freed when its instruction is done, except temps the next instruction reads (AVR's skip operands) |
| `tcg_constant_i32(v)` | none | tracked `tcg_const_local_i32(v)` |
| `TCGLabel *` | `int` | rewrite the declarations |
| a `TCGv` compared with `NULL` | an index (0 is valid) | `TCGV_UNUSED_I32` / `GET_TCGV_I32(x) == -1` |
| `brcond` folds `TCG_COND_ALWAYS`/`NEVER` | emits them raw: the backend does not branch | `tcg_gen_br()` for ALWAYS, nothing for NEVER |
| `tcg_gen_lookup_and_goto_ptr()` | none | `gen_exit_tb_no_chaining(tb)` |
| `translator_use_goto_tb()` + `tcg_gen_exit_tb(tb, n)` | same page check by hand | `tcg_gen_goto_tb(n)`, store the PC, `gen_exit_tb(tb, n)` |
| `tcg_gen_exit_tb(NULL, 0)` | | `gen_exit_tb_no_chaining(tb)` |
| `TranslatorOps` + `translator_loop()` | `setup_disas_context()`, then `gen_intermediate_code()` per instruction (return 0 to stop; the loop also stops when `is_jmp != DISAS_NEXT`), then `gen_intermediate_code_epilogue()` | map one to one; **advance `base->pc` and `tb->size` yourself**; keep `max_insns` and `num_insns` in your `DisasContext` |
| `DISAS_NORETURN`, `DISAS_TOO_MANY`, `DISAS_TARGET_n` | `DISAS_NEXT 0`, `JUMP 1`, `UPDATE 2`, `TB_JUMP 3` | define yours from 4 up |
| `translator_lduw_end()` | `lduw_code(addr)` | through `cpu_mmu_index()` |
| `tcg_gen_insn_start(pc, ...)` | `TARGET_INSN_START_WORDS` arguments; **`data[0]` is compared with `tb->pc`** (`cpu_get_data_for_pc`) | the same unit as `tb->pc` (AVR: byte address, not QEMU's word address) |
| `qemu_log_mask()` | | `tlib_printf(LOG_LEVEL_WARNING, ...)` |
| `MO_*`, `tcg_gen_qemu_ld/st_*`, `extract32` & co. | the same (bit_helper.h) | |
| `cpu_loop_exit_restore(cs, ra)`: the instruction is not counted | counts it (`include_last_instruction` true): a retried instruction spends a single step and an instruction of virtual time | `cpu_restore_state_and_restore_instructions_count(env, tb, ra, false)` then `cpu_loop_exit_without_hook()` (`avr_restart_insn()`) |
| `tlb_fill` sets the entry | `tlb_fill()` returns without `tlb_set_page()` when there is no external MMU | **`arch_tlb_fill()` calls `tlb_set_page()`**; without it the first fetch loops forever |
| `icount_decr.u16.high = -1` (leave at the next TB) | | `env->tb_restart_request = 1` |
| `cpu_interrupt()` | sets `exit_request`: back to C# | fine for an IRQ line; do not use it to re-check |

tlib's generic code needs one change for cores whose own registers live in the
bus space (AVR: SP, SREG, CPU.CCP; every PIC: WREG, STATUS, BSR, FSRs, PCL,
TBLPTR...): `ARCH_HAS_IO_HOOKS` in `include/softmmu_template.h` (on `pp/avr`)
lets `arch_io_read()`/`arch_io_write()` take an I/O access before it reaches
the bus. A write there may need the TCG globals in memory: QEMU's AVR traps
it and runs the instruction again as a TB of its own (`fullacc`), which does
the same through a helper; keep that.

### Interrupts

`OnGPIO(n, level)` in C# sets the architecture's own state for source `n`
(an export) and calls `base.OnGPIO`, which raises `CPU_INTERRUPT_HARD` while
any line is high. `process_interrupt()` arbitrates (AVRxt: CPUINT levels).
`cpu_has_work()` clears `wfi` when an interrupt can be taken. A sleep helper
sets `wfi`, `EXCP_WFI`, and the PC past the instruction: tlib resumes at the
saved PC (QEMU's SLEEP leaves it stale; tlib then sleeps again forever).

## 5. The C# CPU class

`tools/pp_renode/models/PP_AvrCpu.cs` is the template:

- constructor `(string cpuType, IMachine machine, ...)` to
  `base(cpuType, machine, Endianess.LittleEndian)`; settings after it
  (`InitSp`: SP after reset, pushed to tlib and applied at every reset);
- `[GPIO(NumberOfInputs = 64)]`: one input per interrupt source;
- `[Import]` fields for the exports, `[Export]` methods for the callbacks;
- registers: `GetRegister` returns `RegisterValue.Create(value, width)` at
  the width GDB expects, `isGeneral` on exactly the registers of GDB's `g`
  packet for the architecture (Renode's GDB server sends those): then
  avr-gdb works on Renode, and the lockstep compares the same bytes;
- `AfterPCSet` is Sparc's own, not the base's;
- compile errors show only at the monitor (`include` answers with them);
  a headless script stops without a word.

Expose what peripheral models need (AVR: `CcpStatus`, the CPUINT registers,
`VectorBase`, a `WatchdogRestart` event).

## 6. Testing

1. **Lockstep against pp-qemu** (`tools/pp_renode/lockstep.py`): one image
   on both engines from reset, one GDB step at a time, the `g` packets
   compared after each step; then `--run` to a symbol at full speed (TBs of
   many instructions, chained) and memory compared. Add a `Core` entry
   (pp-qemu target and machine, the C# class, memories, the `g` layout).
   `py -m tools.pp_renode lockstep <elf> --core avr`.
2. **An instruction image** that keeps to the CPU and memory: a seeded
   generator of every instruction class on boundary operands, flags set at
   random before each (`firmware/avr-insn/gen_insn.py`; for PIC16 start from
   `firmware/pic16-insn`). Single-stepping makes each instruction its own
   TB: run the full-speed check too, it is the one that exercises temps
   across labels and chaining.
3. **The board**: the kit's golden outputs and the fleet suite on Renode
   (`py -m tools.pp_accept fleet --engine renode --suites <kit>
   --versus <QEMU fleet.json>`), and a test module
   (`tests/renode/test_renode_avr.py`) that skips when Renode has no core.

## 7. Pitfalls (each cost time once)

- `tlb_fill` without `tlb_set_page()`: the first instruction fetch spins.
- Single step spent on a restarted instruction: see `avr_restart_insn()`.
- `brcondi(TCG_COND_ALWAYS)` does not branch in tlib.
- Renode's GDB server reads memory through the code MMU index, a fetch with
  `no_page_fault` first: fail it softly (`TRANSLATE_FAIL`) for data
  addresses, never `cpu_abort`.
- Renode sends an extra stop reply after the first `?`: a GDB client must
  skip packets it did not ask for.
- Renode's `PerformanceInMips` is whole MIPS: a 3.33 MHz AVR runs at 3.
- pp-qemu's own bugs show up as differences: the reference is not always
  right. Found here: after an ST/STS to SP or SREG, pp-qemu reads them as 0
  (QEMU's memory re-entrancy guard stays engaged on `avr-cpu-reg2` after the
  trap longjmps out; fix: `disable_reentrancy_guard` on `cpu_reg1/2`, as
  avr8x_soc.c does for CCP). Check against the data sheet before "fixing"
  the port.
- `E:/pp-wt/int/build-avr` may predate the newest patches (it had no CCP):
  use the newest pp-qemu build (`build-avr-next`) as the reference.
- Run Renode tests with `TMP`/`TEMP` in a folder without spaces (the
  scratch): the bench writes `logFile @<TMP>/...` before the file exists, so
  it has no 8.3 name yet, and the script stops at the space without a word
  (every fleet row a TimeoutError).
- Line endings: tlib's checkout is CRLF (`core.autocrlf`); write LF, git
  converts.

## 8. Licences

- tlib: LGPL-2.1 ("based on libqemu code and is LGPL licensed unless stated
  otherwise", tlib/LICENSE). Renode's C# and the glue in `Cores/renode`: MIT.
- QEMU files ported: check each header. AVR: target/avr/*.c, *.h and
  insn.decode are LGPL-2.1-or-later (Michael Rolnik); `disas.c` is
  GPL-2.0-or-later and is not ported (Renode disassembles with LLVM);
  scripts/decodetree.py is LGPL-2.1-or-later. target/mips: LGPL-2.1-or-later
  (translate.c, op_helper.c, micromips/mips16e, fpu.c, dsp_helper.c), but
  see section 10.4: not every file.
- A QEMU file **without a licence header is GPL-2.0-or-later** (QEMU's
  LICENSE, point 2): write its counterpart for tlib, do not copy it.
- Our own code: pp-qemu's new files are GPL-2.0-or-later (the provenance
  header). The owner holds the copyright of target/pic16, pic18 and pic24
  and of the AVR's pp changes, and **approved LGPL-2.1-or-later for them in
  tlib** (2026-11-10): the AVRxt additions (AVRxt models, CPUINT levels,
  CCP, SEI recheck, made inside LGPL QEMU files; in the port they sit in
  `arch/avr/pp_avrxt.c`, every call marked `pp:`) and the three PIC cores.
  Every tlib file of ours carries an LGPL-2.1-or-later header and the
  provenance line. The C# models that re-express pp-qemu's hw/ in Renode
  are under the repository's MIT licence.
- A new core: check every file it comes from, keep code whose licence does
  not allow LGPL out of tlib, and say so in its section.
- Never submit any of this upstream (QEMU, Renode, Antmicro).

## 9. The cores and the next ones

| core | status | pp-qemu source | kits on Renode / notes | time |
|---|---|---|---|---|
| AVR (AVRxt) | done: sections 1-7 | target/avr (LGPL) + pp's AVRxt additions | the AVR64EA48 Curiosity Nano; the other AVR8X kits need their devices in `avr.py` (`AVR_DEVICES`) and models | per kit |
| PIC16 (enhanced mid-range) | done: 10.1 | target/pic16, 2.2 k lines, ours (LGPL in tlib) | the five PIC16 Curiosity Nanos (any `pic16f1` device) | under a day |
| PIC18 | done: 10.2 | target/pic18, 3.1 k lines, ours (LGPL in tlib) | the five PIC18 kits (`PIC18_DEVICES`) | |
| PIC24/dsPIC | done: 10.3 | target/pic24, 3.9 k lines, ours (LGPL in tlib) | the five PIC24/dsPIC kits (`PIC24_DEVICES`) | two days |
| PIC32 MIPS: M4K, microAptiv UC | done: 10.4 | QEMU target/mips (LGPL; GPL files rewritten) + pp's M4K/shadow sets/EIC; microMIPS | the PIC32MX470 Curiosity; the PIC32MM Curiosity (DM320101), Renode only (`MIPS_DEVICES`) | one session each |
| PIC32 MIPS, microAptiv (MK, MZ) | next | as the M4K | PIC32MK and MZ: DSP r2, the MZ EF's FPU, a TLB on MZ | 1-2 weeks |
| more kits of a done core | next | | the device's facts and models (C# ports of pp-qemu's peripherals), then the core's test file and the Renode fleet for the kit | per kit |

A time is for core + lockstep image + C# class; the board's models come on
top, per kit. A core of ours in Renode is a tlib architecture
(`translate-<arch>-le.so`), a C# CPU class, a platform generator in
`tools/pp_renode/<core>.py` reached from `platform.tlib_core()` and
`generate()`, a `CORES` entry in `lockstep.py` and a test file
`tests/renode/test_renode_<core>.py`; section 11 builds them all.

## 10. The ported cores

Each core's port, in the order they were merged (`renode/cores`).
### 10.1 PIC16 (renode/pic16)

Branches: repo `renode/pic16`, tlib and Infrastructure `pp/pic16` (on
`pp/avr`). Status: the enhanced mid-range PIC16 core runs 8176 instructions
of every class (`firmware/pic16-insn` lockstep.elf, seeded) in lockstep with
pp-qemu, register for register, and the same image at full speed to the
same registers and every GPR bank; the three instruction images
(alu, core, reset) log on Renode what they log on pp-qemu, byte for byte
(and so what the MPLAB X simulator logs, but DC after ADDWFC/SUBWFB, as on
pp-qemu); pic16-hello prints pp-qemu's console on all five PIC16 Curiosity
Nanos; blinky's Timer0 interrupt paces LED0 at 2 Hz and SW0 is read
(`tests/renode/test_renode_pic16.py`). Time: under a day, once the AVR's
recipe was there.

- **Licence.** target/pic16 is ours (every file carries the pp provenance
  header and GPL-2.0-or-later; no code from GPL-only QEMU files: the
  boilerplate follows target/avr, which is LGPL; disas.c is our own table
  and is not ported). The owner relicensed it to LGPL-2.1-or-later for
  tlib; every tlib file says so. The C# device (PP_Pic16.cs) ports
  hw/pic16, also ours, under the repo's MIT licence.
- **Not every bus-space register needs `ARCH_HAS_IO_HOOKS`.** pp-qemu's
  PIC16 never puts a core register (x00h-x0Bh) on the bus: translate.c
  handles f < 0x0C itself and INDFn goes through a helper. Only a debugger
  reads them through the bus, and the device model answers from the core
  (`tlib_pic16_core_read/write`, PP_Pic16Cpu.CoreRead). The PIC16 port
  does not define the hooks.
- **Share the device's memory with the core.** GPRs and SFRs share the
  data space's pages, so in tlib every data access would be I/O, a trip to
  C#. pp-qemu gives the CPU the device's array and a map of the GPR bytes;
  here the C# device allocates both unmanaged (`Marshal.AllocHGlobal`) and
  hands the pointers to tlib (`tlib_pic16_set_memory`): GPRs never leave
  tlib, SFRs go to the bus. The device reads the same bytes with
  `Marshal.ReadByte` (no unsafe code in Renode's Roslyn).
- **Firmware Renode's LoadELF cannot read.** An XC8 ELF has program
  addresses in words (and the configuration words at 0x8007 would land in
  the data space). `Platform.loader` makes the command that loads an image
  ("sysbus.soc LoadFirmware @{elf}", a port of pp-qemu's
  pic16_load_firmware: ELF or Intel hex, flash, configuration words, user
  ID, EEPROM, then a power-on reset); `Platform.load()` gives it to
  run.py, session.py, pp_accept's renode_kits.py and lockstep.py, which used
  "sysbus LoadELF" each (PIC24 and MIPS load through it too).
- **A reset the CPU asks for.** RESET and a stack error with STVREN call
  back into C# (`tlib_pic16_reset_cause`), which records PCON0's cause and
  calls `machine.RequestReset()`: that runs at the next synchronised state,
  so until then the core must not go on. `reset_pending` makes
  `cpu_has_work()` false; `cpu_reset()` clears it.
- **Two IRQ lines into one `CPU_INTERRUPT_HARD`.** `tlib_set_irq` clears
  HARD when any line drops, and Renode drops OnGPIO before the CPU has
  started. Keep the lines in the core (`irq_level`, set by an export in
  OnGPIO) and give `base.OnGPIO` the OR of them (it also wakes a sleeping
  CPU).
- **MMU suffixes.** `_data` is tlib's own (the NB_MMU_MODES index) and
  `_code` collides with `ldub_code`: PIC16 uses `_flash` and `_ram`, as the
  AVR's `_flash` and `_sram`.
- **Temps.** tlib checks for leaked temps after every instruction; free
  them all there. Plain temps do when no translator reads one after a
  label (the PIC16's skips branch only to their two exits).
- **`cpu_exit()`** (GIE set with an interrupt pending, an SFR write through
  an FSR) is `tb_restart_request = 1`: the next TB's header leaves.
- **Peripherals that are not on the CPU's bus.** The port and the EUSARTs
  are reached through the device's SFRs, but the bench needs `sysbus.port
  State/Drive` and `connector Connect sysbus.eusart1`: they are
  peripherals at bus addresses the CPU never reaches (0x20000 up).
- **pic-as images have no symbol table.** lockstep reads the symbol table
  at the end of `<image>.lst` (words) or takes a byte address (`--until
  0x7E00`). In generated sources write `call label & 0x7FF` after a
  `movlp high(label)`, or pic-as warns of a fixup overflow beyond 2K words.
- **Pacing.** The device sets PerformanceInMips to Fosc/4 (whole MIPS, at
  least 1) on every clock change, as the AVR's CLKCTRL model does.

- **Frames on pads, the recorder, pad statistics** (the bench's twin and
  logic analyzer need them). pp-qemu's PpWire (hw/misc/pp_wire.c) draws a
  serial frame on a probed pad edge by edge, each edge at the frame's start
  plus i x num / den ns rounded down, a back-to-back frame starting where
  the last ended. On Renode a timer fires late (at the CPU's next sync), so
  never take the time from the handler: record each edge at its *scheduled*
  time (PP_Pic16Timer.At), start a chained frame at the last one's end, and
  let the port's recorder keep (t, pad, level) with the time it is handed.
  The PIC16 port records every pad edge (Record, Levels, TakeRecords), the
  EUSART each character's start (TakeSent), and accounts each pad's time
  driven high and low (Stats, pp-qemu's pX-stats). `Platform.recorder`
  says a platform has them: tools/pp_renode/probe.py runs a probed image,
  the bench's Renode twin (tools/bench/drivers/twin_engines.py) then gives
  pad waveforms exact to the ns and the console with each character's
  time, and RenodeSession's pins become driven-high/low fractions. The
  probe test (test_renode_pic16.py) decodes every kit's TX pad to the
  bytes sent, at Fosc / (4 (SPBRG + 1)) = 8625 ns a bit, exactly.
- **The descriptor's PPS codes.** devices/<device>.json "pps_out" (the
  EDC's ppsval of every peripheral output, generator/mchpgen/pic16gen.py
  device_json, PIC16 only) is what pp-qemu's header has as tx_pps; the
  device table's "pps" lines carry it to the C# device.
- **Delays run on instruction counts.** XC8's __delay_ms counts a taken
  branch as two cycles; tlib charges every instruction one (Fosc/4 at
  PerformanceInMips), so a 150 ms delay takes 100 ms, as it does on
  pp-qemu at its own rate. Timers in virtual time (Timer0, the EUSART's
  frames) are exact.

There is no fleet suite for a PIC16 kit yet, on either engine.

### 10.2 PIC18 (renode/pic18)

Done: tlib's `arch/pic18` (branch `pp/pic18` of tlib, from `pp/avr`; the
glue `Cores/renode/arch/pic18` on `pp/pic18` of Infrastructure), the C#
CPU `PP_Pic18Cpu`, the SoC `PP_Pic18Soc` (models/PP_Pic18.cs) and the
platform generator `tools/pp_renode/pic18.py` for the five PIC18 kits
(PIC18F57Q43, F16Q40, F16Q41, F47K42 Curiosity Nanos; Curiosity HPC with
the PIC18F47Q10). Proof (tests/renode/test_renode_pic18.py): three images
in lockstep with pp-qemu (isa.elf 7119, firmware/pic18-insn insn.elf 7896
and xinst.elf 2826 instructions) and at full speed with the GPRs compared;
isa.elf's results equal the MPLAB X simulator's golden but for
tests/test_pic18.py's departures; pic18-hello's console on every kit as
pp-qemu prints it; irq.elf's 16 checks; blinky's Timer0 interrupt.

Licence: target/pic18 has two commits, both Peripheral Pretender's, written
from the data sheets, no code copied from QEMU files (the QOM glue is QEMU
API use and is not ported). The owner relicensed it for tlib: every file
under `arch/pic18` is LGPL-2.1-or-later with the provenance line, the
decoder generated by QEMU's decodetree.py (LGPL). hw/pic18 is not in tlib;
PP_Pic18Soc re-expresses it in C# under the repository's MIT licence, as
PP_Avr8x.cs did avr8x_soc.c (the same copyright holder).

What the PIC18 taught (add to section 7 when a second core meets it):

- **No `ARCH_HAS_IO_HOOKS`.** pp-qemu's PIC18 never lets the core registers
  reach the bus: the translator turns WREG, BSR, PROD, PCLATH into TCG
  globals and every other core-register or run-time operand into
  `helper_ld`/`helper_st`, which read the CPU state. The port keeps that.
  The bus still needs a view of them for debuggers and tools: the SoC
  forwards 0x?D8-0x?FF (not 0x?F0-0x?F2, PCON0-2) to `CoreRead/CoreWrite`;
  a platform without the SoC (the lockstep) has `PP_Pic18CoreRegs`.
- **MMU mode suffixes are names in tlib's namespace.** `MMU_MODE0_SUFFIX
  _code` redefines `ldub_code` (softmmu_exec.h): pick others (`_prog`,
  `_dmem`, `_gpr`).
- **GPRs that share a page with SFRs.** The Q-series has SFRs and GPRs in
  one 1 KB page (0x400-0x7FF). pp-qemu's answer carries over unchanged: the
  GPRs again, page aligned, at 0xC00000 (PIC18_OFFSET_RAM) through their
  own MMU index; on Renode a MappedMemory there, and the SoC reads GPR
  addresses of data memory through it for tools.
- **Renode maps whole pages, once.** Program memory areas smaller than a
  page are mapped as whole pages; two in one page (the K42's DCI at
  0x3FFF00 and the IDs at 0x3FFFFC) must be one memory: an overlap stops
  the platform's script without a word, and `run()` waits for its timeout.
- **tlib's `gen_sync_pc()` is a hook.** tlib calls it before every
  instruction with that instruction's PC; pp-qemu's PIC18 has a static one
  that stores the next PC before a helper. The port script renames
  pp-qemu's (`pic18_sync_npc`).
- **A NULL TCGv.** QEMU 11 code that passes NULL for "no operand" (a carry
  in, a core register without a global) becomes `TCGV_UNUSED` in tlib,
  where index 0 is a valid temp: the script rewrites `return NULL`,
  `if (g)` and `, NULL)` and refuses to finish if a NULL is left.
- **tlib checks for leaked temps after every instruction**: the tracked
  local temps (as the AVR's) are freed at the end of each.
- **A helper that leaves the TB after its instruction** (a write to PCL at a
  run-time address, SLEEP, RESET, a stack reset): tlib's `cpu_loop_exit()`
  finds the instruction by the PC, which after a jump is anywhere, and the
  TB's whole count stays declared. `pic18_exit_after_insn()` counts the
  instructions run with `cpu_restore_state_and_restore_instructions_count
  (..., true)` and puts the helper's PC back.
- **The SoC's interrupt controller as callbacks.** pp-qemu's PIC18IntcOps
  (resolve, taken, retfie) are `[Export]`s that ask the SoC model; GPIO 0
  is its request line. GIE set while the line is already high raises no
  edge: `IrqRecheck` (an export) sets `tb_restart_request`, so the next
  TB's header returns to the CPU loop and `process_interrupt()` runs,
  without leaving tlib.
- **Configuration bits at power-on.** XINST, STVREN, MVECEN and RSTOSC come
  from program memory, which the image fills after the platform is built.
  The core calls `PowerOn` once from `cpu_exec_prologue()` (its first run)
  and the SoC applies the power-on reset then; later resets (`machine
  RequestReset` from the RESET instruction or a stack overflow, the CPU
  waiting meanwhile: `reset_wait`, `cpu_has_work()` false) read them again.
  Renode logs "No action for reset - macro <machine>.reset is not
  registered" for each: harmless.
- **pp-qemu's gdbstub has four registers** (PC, WREG, STATUS, BSR): the
  lockstep compares the core registers and the access RAM as memory after
  every step (`Core.step_memory`).
- **pic-as images carry no label symbols**: the lockstep stops at the
  image's first `BRA $` (0xD7FF, `--until loop`); `-misa=xinst` assembles
  the extended instruction set, and without the SoC the lockstep takes
  XINST from the image's configuration bits (`PP_Pic18Cpu xinst`).
- Polling SFRs at Fosc/4 = 16 MIPS is the slow case: every SFR access is a
  call into C#, and a TB ends after it (as pp-qemu ends it, for the
  interrupt latency). Not measured on a free host.

Not done: no PIC18 kit has an acceptance suite (no Harmony examples), so
the fleet on Renode has nothing to run for them; the every-kit gate on
Renode (tools/pp_accept/renode_kits.py) takes Cortex-M boards only. Not
modelled on Renode, as on pp-qemu: everything pp-qemu logs as not
modelled; the event recorder and probed-pad UART frames (pp-qemu's
pp_trace/pp_wire) are not ported. The bench (session.py) takes
PP_Pic18Soc as its console and its port (State, Drive, as PP_Port's).

### 10.3 PIC24 and dsPIC (renode/pic24)

Branches: repo `renode/pic24` (E:/pp-wt/r-pic24-repo); `pp/pic24` in tlib,
Infrastructure and renode (E:/pp-wt/r-pic24-scratch/renode). The core is
`arch/pic24` in tlib (`translate-pic24-le.so`, cpuType `pic24f`, `pic24e`,
`dspic33`), the C# side `PP_Pic24Cpu.cs` and `PP_Pic24Soc.cs`, the platform
`tools/pp_renode/pic24.py`, the tests `tests/renode/test_renode_pic24.py`.
All five PIC24/dsPIC kits generate (DM240004, DM240016, EV10K72A,
EV88G73A, DM330030). Two days, not 1-1.5 weeks: pp-qemu's PIC24 keeps
the CPU's registers in its helpers, and the instruction tests with the
MPLAB X simulator's goldens were already there.

What this core taught:

- **Licence.** target/pic24 is the project's own code (one commit, the pp
  provenance header, no third-party copyright); the owner relicensed it to
  LGPL-2.1-or-later for tlib. The QOM, gdbstub and vmstate files are not
  ported; every tlib file carries an LGPL-2.1-or-later header and the
  provenance line.
- **No `ARCH_HAS_IO_HOOKS`.** Every data access goes through
  `helper_ld`/`helper_st`, which serve the CPU's registers (W0-W15, SR,
  CORCON, the dsPIC's accumulators) below `core_regs_end` themselves. A
  helper without flags makes TCG write the W globals back before it and
  reload them after: no trap and restart as AVR's `fullacc`.
- **Two addresses for one PC.** pp-qemu puts program word P at bus address
  2 * P. TB pcs, `CPU_PC()`, `insn_start`, breakpoints and the C# `PC`
  property are bus addresses; `env->pc` and GDB's PC register (pp-qemu's
  'g' packet, `GetRegister`) are P. Renode runs a breakpoint's hooks by
  the `PC` property: with `PC` = P, `c` to a breakpoint never stopped. A
  breakpoint on a symbol (a program address) goes at twice it on both
  engines (`Core.bp_scale`).
- **Renode cannot load an XC16 ELF** (four file bytes per program word, at
  twice `p_paddr`): `pic24.load_commands()` lays it out as pp-qemu's
  `pic24_load_elf()` over a flash erased to FF FF FF 00, for
  `sysbus LoadBinary`. `Platform.load()` gives a platform's load commands;
  run.py, session.py, the bench and the sweep use it, not `LoadELF`.
- **QEMU 11 ends a TB after I/O, without -icount too.** An MMIO access in
  the middle of a TB makes QEMU rewind and run up to that instruction as a
  TB of its own (`cpu_io_recompile`, `-d exec` shows it). So interrupts are
  checked right after any instruction that touched an SFR; tlib runs the
  TB to its end. The port marks an SFR access (`io_end` from the platform)
  and, after an instruction that accessed data, `helper_io_check` restores
  to the next instruction and leaves the loop
  (`cpu_restore_state_to_next_instruction`, which also counts the
  instructions right). Without it isa_irq's stack frame held a return
  address two instructions late.
- **"One more instruction" must be counted.** pp-qemu takes an interrupt
  one instruction after it becomes pending (`irq_step`). In tlib an exit
  request (`cpu_interrupt()` sets one) brings the loop back to
  `process_interrupt()` before any TB runs, so the step was skipped:
  `irq_step_mark` keeps the instruction count and waits for it to move.
- **`cpu_restore_state()` counts.** tlib's version also adds the TB's
  instructions to the executed count. To read the PC mid-TB and go on
  (PCL/PCH reads), use `cpu_restore_state_from_tb()`.
- **TB length.** tlib's `TCG_MAX_INSNS` is 10000, QEMU's translator stops
  at 512: the port caps at 512.
- **Port script rules.** `TCGv_i32 v = NULL` is an int conversion in tlib
  (GCC 14: an error): `MAKE_TCGV_I32(-1)`. `tlib_abort()` is not
  noreturn: `__builtin_unreachable()` after it. A non-raw Python string
  in a rewrite turns `\b` into a backspace: write rules as raw strings and
  keep the expected counts.
- **Events, not a BQL.** pp-qemu's CPU calls the SoC (traps, RESET,
  PWRSAV, the vector taken); in tlib that is one callback,
  `tlib_pic24_event(ev, arg)`, raised in C# as `CoreEvent`. The interrupt
  controller pushes its best request with `tlib_pic24_set_irq(vector,
  level)` (`PP_Pic24Cpu.SetPendingIrq`).
- **The SoC is one peripheral.** The SFRs are one flat file with the UARTs
  mapped over it in pp-qemu; Renode registrations cannot overlap, so
  `PP_Pic24Soc` covers the SFR space and runs the UARTs inside, the
  console as its own `IUART` (console and port are both `soc`). It takes
  the CPU as a constructor argument (`cpu: cpu`), so CoreEvent is
  subscribed before the first instruction.
- **Reset reads the flash.** pp-qemu sets OSCCON from FNOSC (a
  configuration word) at reset, after its loader; Renode builds the machine
  before the image is loaded, so `PP_Pic24Soc` does that part at the first
  access after a reset (`Boot()`), and sets the CPU's MIPS to FCY there.
- **Lockstep through the kit.** With the core and memories alone the run
  parted at the first SFR read (RPINR18's reset value): `Core.board` runs
  the kit's whole generated platform. Stop before the console's polling
  loops (pp-qemu without -icount takes UART timing from the host clock).
  Do not step through interrupts: pp-qemu's gdbstub steps with them masked
  (QEMU's SSTEP_NOIRQ), Renode's takes them; isa_irq is compared at full
  speed and by its golden.
- **Generator facts.** `devices/<device>.json` had no CORE_END, FNOSC
  position or IVT base (pp-qemu's header had them): `pic24gen.device_json()`
  now writes a `pic24` block and the configuration words' fields. Note
  CORE_END is 0x56 on the PIC24FJ256GA705 (not 0x80): the first SFR.

### 10.4 PIC32 MIPS (renode/mips)

Branch `renode/mips` (repo) and `pp/mips` (tlib, Infrastructure) in
`E:/pp-wt/r-mips-*`. The M4K of the PIC32MX (MIPS32 Release 2, MIPS16e, one
GPR shadow set, EIC mode, the fixed mapping MMU) runs: `firmware/mips-insn`
(every MIPS32r2 and MIPS16e class, exceptions, CP0 reads of every register
and select) in lockstep with pp-qemu for 16818 instructions, then at full
speed with all 128 KB of RAM compared; the PIC32MX470 Curiosity's hello,
isa and blinky give pp-qemu's console; the kit's register sweep finds what
QEMU's finds, no more, no less.

What the port is:

- `arch/mips/port/port_translate.py` makes translate.c from QEMU's
  translate.c and mips16e_translate.c.inc: it resolves the preprocessor
  for a 32-bit system emulator (a small unifdef: TARGET_MIPS64 and
  CONFIG_USER_ONLY undefined), turns the translators of what the M4K lacks
  (FPU, DSP, MSA, Release 6, Loongson, TX79, MT, XPA) into Reserved
  Instruction stubs by function name, and replaces gen_mfc0()/gen_mtc0()
  with the M4K's CP0 (`translate_cp0.c.in`: QEMU's cases for the M4K's
  registers; the others read as QEMU reads them on an M4K: 0, all ones, or
  Reserved Instruction for PW*). 15 k lines of QEMU go through it; it
  compiled after five missing names.
- cpu.h and helper.h are written, not copied (section 8): QEMU's cpu.h,
  internal.h, mips-defs.h and helper.h are GPL. hflags, the ISA flags and
  the exception numbers are encodings of our own; compute_hflags() too.
- helper.c, op_helper.c: the LGPL pieces (reset from cpu.c, interrupts from
  tlb_helper.c, segments from physaddr.c, cp0.c, exception.c, the helpers),
  with pp-qemu's shadow sets and EIC.
- `TARGET_INSN_START_EXTRA_WORDS` 2 (CMakeLists.txt): MIPS's insn_start is
  the PC, the pending branch's hflags and its target.
- `ALIGNED_ONLY` (op_helper.c, before softmmu_exec.h): every MIPS32r2 load
  and store is aligned; `do_unaligned_access()` raises AdEL/AdES. QEMU
  says it per access with MO_ALIGN; LWL/LWR/SWL/SWR only make aligned ones.
- Count/Compare live in C# (PP_MipsCpu): Count from virtual time at the
  rate the oscillator model sets (SYSCLK / 2), the match a one-shot clock
  entry at 1 GHz; tlib asks through callbacks. The core timer and the
  software interrupts are the EVIC's inputs (events), the EVIC answers with
  `EicRequest(level, vector, shadow set)`.

What it taught:

- **The single step matches QEMU's** without any work: tlib ends a TB of
  one instruction after a branch with the branch state saved
  (save_cpu_state()), as QEMU does; the delay slot is the next step. An
  exception spends the step, as QEMU's (cpu_loop_exit_restore() counts it).
- tlib checks for leaked temps after every instruction
  (`tcg_check_temp_count()`): free the tracked temps in
  gen_intermediate_code(), with the delay slot's branch in the same call.
- QEMU's `gen_mfc0_unimplemented()` gives **all ones** before Release 6:
  firmware that probes CP0 sees it. The lockstep image found it on its
  first full run.
- XC32 links at kseg addresses with p_paddr = p_vaddr, and **its boot flash
  segments overlap** (the debug exception's segment spans the exception
  vectors' with zeros in the file). pp-qemu loads sections; Renode's LoadELF
  loads segments. `mips.loadable()` writes a copy with a segment per
  allocated section at its physical address: without it, the first
  exception jumps into zeros.
- GDB's 'm' on pp-qemu answers E22 to a read bigger than its packet buffer:
  read memory in 1 KB pieces (`lockstep.read_memory`). Its addresses are
  virtual: compare RAM through kseg1 (0xA0000000).
- A model that looks up the CPU (`Peer<PP_MipsCpu>("cpu")`) at reset runs
  while the platform is being built: the CPU is not there yet. Look again
  later; do not remember the miss.
- `SyncTime()` from anything but the CPU's own thread (a clock entry's
  callback, the monitor) is an [ERROR] in Renode's log, which the every-kit
  gate counts as fatal: check `TryGetCurrentCPU` first, as PP_RegBlock does.
- QEMU's MIPS16e `translator_lduw_end()` reads the extended instruction's
  second half: `lduw_code()` in tlib, through the code MMU index.
- Single CPU per tlib: SC's `tcg_gen_atomic_cmpxchg_tl()` is a load, a
  compare and a store.

Not done: MTC0 to registers the M4K lacks is ignored (QEMU stores a few:
Index, Wired, EntryHi, ...). There is no fleet suite for the PIC32 MIPS
kits (no Microchip example images): `fleet --engine renode` has no rows for
them.

#### The microAptiv UC: the PIC32MM Curiosity (DM320101), Renode only

No pp-qemu model, so no lockstep partner: the checks are the data sheet's
(DS60001324B) and the MPLAB simulator's transcripts of the same images
(`py -m harness.mdb_sim <elf> --device PIC32MM0064GPL036 --uart 2`, kept in
`golden/pic32mm0064gpl036-mdb`). The core is the same tlib port with the
microMIPS decoder (QEMU's micromips_translate.c.inc, LGPL) inlined by the
port script, Config3.ISA = 1 so the core resets into microMIPS, and the
EVIC's INTCON.VS offsets (`tlib_mips_eic_request_offset()`: EBase + 0x200
+ vector * (VS << 3)) and PRISS shadow sets.

- **A Renode MappedMemory must be a whole number of 4 KiB pages.** The
  PIC32MM's 6 KiB boot flash made LoadPlatformDescription stop with no
  message (the monitor just waits). Bisect a silent platform by dropping
  peripherals from the .repl (a scratch `bisect_repl.py`); round up.
- The EDC gives the PIC32MM's system registers as SABA blocks that overlap
  in one flat 32-bit window: the generator splits them by name (PPSIN,
  PPSOUT, PMD, INT, ANCFG, CFG), and its interrupts have no irq-index (the
  vector is the IRQ).
- A kit whose chip only Renode has: `engine: renode` on its kit page and
  in board.json's kit block. QEMU's machine list leaves it out; the kit
  tests skip the QEMU side.
- The MPLAB simulator models a generic microAptiv (Config3 with DSP, no
  MCU-only ISA bits), no DEVID, no OSCCON and no PRISS shadow sets: expect
  those lines to differ, by the data sheet, and nothing else.

#### UART frames on probed pads, and PPS (pp-qemu patches 0139-0141)

The PIC32MX470 Curiosity's Renode twin draws UART frames on the pads PPS
gives them, so the bench's Renode twin can probe and decode them:

- The generator puts the EDC's PPS tables in the device JSON (`"pps"`:
  each remappable pin's RPnR, pad and group, each output's group and code);
  `PP_Pic32mPpsout` selects each pin's output from them after each RPnR
  write and hands a pin whose output is UARTn's TX to the UART while its
  transmitter is on (the GPIO block's PINCFG.PMUXEN, function A on the
  PORT: `PP_Port.DriveFunction`).
- `PP_Port.Probe(pin)` records the pad's edges at their virtual time and
  `Edges()` hands them over; while a pad its TX reaches is probed, the
  UART puts each frame on it bit by bit with a clock entry per level
  change, stamping each edge with the entry's own instant (`PP_Port.At`),
  not `ElapsedVirtualTime` read in the callback.
- The bench (`tools/bench/drivers/twin_engines.py`) probes the captured
  pads where `platform.pad_waveforms()` says so and reads `Edges` after
  each RunFor step: edges exact to an instruction, not to a step.
- A pad handed over is driven before it is muxed and unmuxed before it is
  let go; the other order shows a glitch on the probed pad.

## 11. One Renode with every core (renode/cores)

The cores were ported on separate branches (`pp/<core>` in tlib and
Infrastructure, `renode/<core>` in the repo), each from tlib's `pp/avr`. They
come together as follows; do the same for a sixth core.

- **tlib `pp/main`** merges `pp/avr`, `pp/pic16`, `pp/pic18`, `pp/pic24` and
  `pp/mips`. The cores share almost nothing outside `arch/<core>`: the
  `ARCH_HAS_IO_HOOKS` hook in `include/softmmu_template.h` (the AVR's; the
  PICs do without it) and `TARGET_INSN_START_EXTRA_WORDS` in CMakeLists.txt
  (MIPS: 2). The five merged without a conflict. **Infrastructure `pp/main`**
  merges the five glue folders (`Cores/renode/arch/<core>`); the only
  conflict is the tlib pointer, set to tlib's `pp/main`.
- **The repo** keeps them as patch series, `renode/patches/tlib` and
  `renode/patches/infrastructure`, exported from `pp/series` (the same
  commits in one line), on the commits Renode v1.17.0 pins (renode/README.md
  says which and why). `renode/setup.sh` clones the pins, applies the series
  (`git am --keep-cr`) and builds every core;
  `py scripts/check_renode_replay.py --src <checkouts>` proves the replay
  equals `pp/main`. Never edit a patch by hand: change the branch, export.
- **Python**: one `platform.tlib_core(device)` says which core of ours runs
  a device (the AVR8X, PIC18, PIC24 and MIPS parts by list, a PIC16 by its
  core type) and `has_cpu()` is `CPU_TYPES` or that. `generate()` has one
  block per core (PIC18 first: its descriptor's `device` is a name, not an
  object) and every platform loads an image through `Platform.load()`:
  `Platform.loader` (image, folder) -> monitor commands, for the PIC16
  (`LoadFirmware`), the PIC24 (program words at twice their address) and
  MIPS (`mips.loadable()`, physical addresses); `sysbus LoadELF` otherwise.
  Pad waveforms on Renode come two ways: `has_recorder()` is the cores in
  `RECORDER_CORES` (the PIC16 so far: the event recorder, pad statistics,
  probes by pad name; `Platform.recorder`), and `pad_waveforms()` the MIPS
  platforms whose PORT probes pins and whose UARTs draw frames through PPS
  (`Platform.probes`); the bench's RenodeEngine takes either. A core opts
  in to one of them in its `generate()` (and `RECORDER_CORES`).
  `lockstep.CORES` has every core; a `Core` either names its kit (`board`: Renode runs the kit's platform) or its memories with a
  `loader`, and may add `step_memory`, `extra`, `until`, `elf_args` (PIC18)
  and `bp_scale` (PIC24). `pp_accept.renode_kits.SWEPT_TLIB_CORES` says
  which cores' kits the Renode register sweep covers (MIPS so far).
- **A Renode-only kit** (`engine: renode` on its kit page, the PIC32MM
  Curiosity): the generator writes its `devices/<device>.json` and no
  pp-qemu output (`generator/mchpgen/cli.py` `renode_only_devices()`, from
  the boards' kit blocks), so it needs no pp-qemu patch.
- **Build and install**, in an MSYS2 UCRT64 shell:

  ```
  renode/setup.sh --install <portable Renode> <scratch>/pp-renode
  export PP_RENODE=<portable Renode>/renode.exe
  py -m pytest tests/renode/test_renode_{avr,pic16,pic18,pic24,mips}.py
  py scripts/build_vsix.py --renode-cores <scratch>/pp-renode/cores
  ```

  Install into a copy of the portable Renode, never into one other agents
  run. Each test file skips when its core is missing from `PP_RENODE`.

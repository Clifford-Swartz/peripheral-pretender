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
  (translate.c, op_helper.c, micromips/mips16e, fpu.c, dsp_helper.c).
- Our own code: pp-qemu's new files are GPL-2.0-or-later (the provenance
  header). **target/pic16, pic18 and pic24 are entirely ours and GPL**: they
  cannot go into LGPL tlib until the owner relicenses them (he holds the
  copyright; the decision is his). The AVR's pp changes (AVRxt models,
  CPUINT levels, CCP, SEI recheck) were made inside LGPL QEMU files; in the
  port they sit in `arch/avr/pp_avrxt.c`, every call marked `pp:`, with the
  licence marked pending. Do the same: keep GPL code isolated and say so.
- Never submit any of this upstream (QEMU, Renode, Antmicro).

## 9. The next cores

| core | pp-qemu source | port notes | effort |
|---|---|---|---|
| PIC16 (enhanced mid-range) | target/pic16, 2.2 k lines, ours (GPL) | licence first; core registers in every bank: `ARCH_HAS_IO_HOOKS`; 14-bit words, word-addressed program memory (byte PC in tlib, as AVR); hardware stack; shadow registers on interrupt; `firmware/pic16-insn` exists | 2-3 days after the licence decision |
| PIC18 | target/pic18, 3.1 k lines, ours (GPL) | as PIC16; plus TBLPTR/TABLAT, the access bank, FSR modes, two interrupt priorities, extended instructions | 3-4 days |
| PIC24/dsPIC | target/pic24, 3.9 k lines, ours (GPL) | 24-bit instructions (an `insnwidth` of 24, fetched as two 16-bit words), W0-W15 in the SFR space (`ARCH_HAS_IO_HOOKS`), PSV/EDS windows, REPEAT/DO loops; dsPIC accumulators and DSP; target word 16 | 1-1.5 weeks |
| PIC32 MIPS | QEMU target/mips (52 k lines in tcg/, LGPL) + pp's M4K/shadow sets/EIC (3ef5518b, inside LGPL files) | tlib has no MIPS: port the subset PIC32 needs (MIPS32r2, MIPS16e or microMIPS, DSP r2 on MZ, FPU on MZ EF) from QEMU 11, not from tlib's old base; the CP0, TLB-less segments, shadow register sets, EIC vectors | 3-4 weeks |

Each estimate is for core + lockstep image + C# class; the board's models
(C# ports of pp-qemu's peripherals) come on top, per kit.

## 10. PIC18 (renode/pic18)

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

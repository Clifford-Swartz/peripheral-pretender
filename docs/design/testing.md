# Testing the fleet

Sixty kits cannot be kept honest by reading. A verdict in an acceptance file is
what was true the day its kit was onboarded; models change after that day. On
2026-11-05 the first full re-run found nine kits dying on their first `WFI`,
from a change the morning before, with their suite still saying pass, because
nothing ran it. So the suite is four layers, cheapest first, and each answers a
question the one above cannot.

| Layer | Question | Needs | Time | Runs in |
|---|---|---|---|---|
| Unit tests | does each tool and model do what it says | QEMU, Renode | 73 min; 18 with `-n 12` | the gate |
| Every kit | does each kit stay up, and do its registers match the chip's tables | QEMU, `hello.elf` | under a minute | the gate |
| The fleet | does Microchip's firmware still do what its acceptance file says | QEMU, the images | 5 min | by hand, before a merge that touches a model |
| Silicon | is any of this true | the board | | `harness/`, `tools.periph` |

## Running the gate fast

```
py -m pip install --user pytest-xdist            # optional, once
py -m pytest tests harness/tests -q -n 12        # 12 workers
```

On the 16-core, 32 GB workstation the serial gate took 73 min on a quiet
machine and 133 min beside two other agents' gates; with `-n 12` it takes
about 18 min on the same busy machine. Renode is three quarters of the time
(`tests/renode`, `tests/test_pp_renode.py`), so more workers than 12 buy
little: the eight Renode lanes below set the floor. Do not start it beside
another gate or a Renode fleet (take `E:/pp-wt/GATE-BUSY` on the workstation).
Without `-n` nothing changes.

**Memory is commit, not RAM.** Windows charges a process for what it
reserves to write, whether or not it touches it, and a process that cannot
get its charge dies at start. Measured on 2026-11-11 (32 threads, 31 GB RAM,
a commit limit of 94-127 GB of which other work held 70-100 GB):

| Per process | Commit | Working set |
|---|---|---|
| QEMU, default `-accel tcg` | 1044 MB (the 1 GiB translation buffer) | 20-30 MB |
| QEMU, `tb-size=64` (`qemu.accel_args()`, every run since) | 82 MB | 20-30 MB |
| a pytest worker (pyvisa imports numpy; OpenBLAS, 32 threads) | 750-850 MB | 30-150 MB |
| the same with `OPENBLAS_NUM_THREADS=1` (conftest, under `-n`) | 17 MB | |
| Renode with a board | 0.8-2.2 GB | about the same |

Before those two fixes the gate's processes peaked at 24 GB of commit (18
QEMUs, 9 Renodes, 13 workers) and took the machine to its limit (127.0 of
127.1 GB): QEMUs exited 1 after their UART connected (the sessions'
`ConnectionRefused`/`WinError 64`), Renodes dropped their monitor while
starting. After them: 10-14 GB at peak, 9-13 GB of it resident, Renode most
of it; green in 14-15 min in five of seven runs beside the same other work
(the other two each found a race, both fixed: a sweep's QEMU port taken
from the kernel's range, the ambient2 demo's read order). 12 workers and 8 Renode
lanes stay the defaults: the Renode lanes are the memory, and fewer lanes
only lengthen the Renode floor. A test outside `tests/renode` that starts a
Renode is named in `RENODE_TESTS`; the most at once is 11, since
`test_silicon_applications_on_renode` runs four in its lane
(`tools/pp_renode/check.py`, `WORKERS`).

What makes it safe to split (the root `conftest.py`, inert without `-n`):

- **Ports.** Every TCP port a test or tool hands to QEMU, Renode or a web view
  comes from `tools/pp/ports.py`. Under xdist each worker has its own block of
  400 ports from 30000 up, below Windows' ephemeral range, so a port picked and
  released cannot be given to another worker (or an outgoing connection) before
  the server binds it. A new test that needs a port calls `free_port()` there,
  never a fixed number.
- **Groups.** Distribution is `loadgroup`. Tests of a module that share a
  module-scoped fixture (a sweep of every kit, a QEMU kept for a module, the
  golden captures) run on one worker, so the fixture is built once as in a
  serial run. `@pytest.mark.xdist_group("name")` puts tests together by hand.
- **Renode lanes.** Renode's tests go in eight groups (`RENODE_LANES`), filled
  longest first: at most eight Renodes from the gate at once. Each is a .NET
  process of up to two gigabytes and several threads; twelve at once starved
  each other past their host-time limits.
- **Order.** The longest tests and groups go first (`tests/slow.json`: every
  test of 10 s or more in a serial `--durations=0` run), so none starts last.
  Regenerate it when the gate changes shape; a stale entry only costs time.
- **Time.** A test that waits for the twin waits for the event (a UART line, a
  property, a whole turn) with a deadline, or for the twin's virtual time
  (`Session.sleep`, from the event recorder's 20 ms TIME records), never a
  fixed host sleep: the twin keeps up with the host's clock (icount
  `shift=auto`) only while the host has time to spare, and a parallel gate is
  a loaded host. Counts of blinks come from the recorder's edges. A test whose
  firmware races a model's timers runs at a fixed `--icount` (without it QEMU's
  timers run on the host's clock in the main loop, apart from the CPU). The
  fleet's `wait` steps are in virtual time on QEMU too, as on Renode, and an
  example's deadline allows each wait 20 times its length. A web session starts
  halted until the page's Click controls are set, so the firmware never reads a
  model's reset value first. Host-time limits that remain are hang guards.

Nothing in the gate needs to run alone. A test that cannot share the machine
should be fixed as above; if it cannot be, give it an `xdist_group` of its own
and say why beside it.

## Every kit

`tests/accept/test_every_kit.py`, with no compiler and no image from anywhere
else, so a kit written yesterday is covered today:

- **Sleep** (`tools/pp_accept/tiny.py`): a vector table and `wfi; b .`, written
  out by hand. `hello` never sleeps.
- **Reset** (`sweep.py`): every register reads what the table says after
  power-on. The table is `devices/<chip>.json`, so this finds a model that
  disagrees with the generated data, not generated data that disagrees with
  the chip.
- **Mask**: a write sticks in the bits the table allows, and only those.
- **Fuzz**: seeded random writes to everything with time passing. Firmware
  cannot crash a real chip, so nothing it writes may bring the simulator down:
  no assertion, no hang. A run is decided before it starts, from the seed, so
  a death is repeatable, and `--reduce` shrinks it (ddmin) to the operations
  that matter: 20,000 writes became `WDT_MR=0`.

What a person has read and let stand is in `acceptance/known/sweep.yaml`, each
with its reason. The gate fails on a finding not listed there and on a rule that
no longer explains anything, so the list stays true. Crashes and hangs can never
be listed.

Registers of the Arm core (NVIC, SysTick, MPU) are QEMU's own and get fuzz only.
SP, SREG and the RAMPs of an AVR are left out: stock QEMU traps a store there
back into the CPU that made it, there is none under qtest, and firmware has no
other way to reach them.

## The fleet

```
py -m tools.pp_accept fleet [--suites ...] [--only ...] [--jobs 10]
```

Every example of every `acceptance/*.yaml`, in its own process, set against what
the file claims: `pass`, `FAIL`, `CRASH`, `TIMEOUT`, `FLAKY` (failed, then passed
alone; reported, not hidden), `gap`, `nt`, `unchecked`, `missing`. It prints what
moved since the last run.

On a `gap` or `nt`, `expect` is a floor, not the example's point: it runs clean,
say, with what it is for not observed. Holding one proves nothing; losing one is
a regression. A verdict changes by someone reading the run.

Images are built from Microchip's examples and stay out of the repository, in
`$PP_ELVES` (default `~/.pp/elves`) as `<suite>/<example>.elf`.

The twin runs paced to the host clock here, so counts lean on a free host. Keep
`--jobs` well under the core count, and do not run it beside anything heavy.
A `wait` step is in the twin's virtual time where the machine has the event
recorder (as on Renode), so a busy host lengthens a run rather than cutting
what the example got done. An example that races its own DMA or timers takes
`icount: <shift>`, a fixed CPU rate on QEMU (Renode's always is): under
`shift=auto` a busy host slows the CPU against the paced peripherals, and the
L21's SPI ping-pong failed 4 runs in 8 that way.

## On Renode

The same suites and checks run on the second engine (`docs/design/packs.md`
section 5), one Renode at a time:

```
py -m tools.pp_accept fleet --engine renode [--suites <stem>] --versus build/fleet/fleet.json
py -m tools.pp_accept one acceptance/<stem>.yaml <example> --elves <dir> --engine renode
py -m tools.pp_accept sweep --engine renode [--boards <id>] [--kinds reset,mask] --versus
py -m pytest -p no:xdist tests/renode          # the every-kit gate on Renode
```

Renode loads our C# models precompiled (`tools/pp_renode/assembly.py`; the first run
builds the DLL in a few seconds) and `tests/renode` shares one Renode, cleared between
cases (`tools/pp_renode/host.py`; `PP_RENODE_SHARE=0` gives each case its own).
`PP_RENODE_MODELS=source` compiles the sources at each start, as before, for working on
a model.

The steps and the verdicts are QEMU's; `tools/pp_accept/renode.py` says what maps
across. Waits are in Renode's virtual time, so a slow host changes the run's
length, not its verdict. A row Renode cannot play (a QEMU option, a property its
model lacks, a board it cannot generate) is `skip` with the reason; pads are not
observed there and are named in the row, not judged. The backlog is Renode's
log: unmapped accesses and writes to plain `PP_RegBlock` instances. `--versus`
sets each row, or each register, against QEMU's: pp-qemu is the model of record.
What the gate does not pass yet is in `acceptance/known/renode.yaml`, with why;
take a board off when it runs.

## Adding a kit

The playbook's Phase 3 still applies; `draft` does the first pass of it:

```
py -m tools.pp_accept draft <stem> --kit <kit> --machine <machine> \
    --like acceptance/<sibling>.yaml --repo <repo> --commit <commit>
```

Harmony's examples are one source across a family, so a sibling's scenarios
mostly hold. Each keeps its expectations if they hold here; what does not is
marked `gap`, `draft, unread`, for a person. Nothing is claimed that did not just
run.

## What this does not prove

### Saved simulator/silicon peripheral matrix in PP chat

A workspace can save `.pp/peripheral-suite.json` (version 1) with exact `board`,
`device`, probe `serial`, `engine` (Renode by default), `cases` and `gaps`.
Each case contains a unique `id`, `peripheral`, `scope`, and workspace-relative
`config_path` pointing to a normal firmware-test recipe. Every selected recipe
must resolve to the same exact target, tool, interface, board and engine.
For Renode, save `simulation.revision` as the observed numeric silicon revision
when known. The plan resolves and reports the revision, checks it against the
exact descriptor, binds it into approval/runtime identity, and requires it to
agree across cases. It never infers the physical revision from a family name.
Fixture preparation accepts `--revision` to write it into every case recipe.

For repeatable Renode CPU conditions, a recipe can also save
`simulation.execution: {"mips":48,"max_block_size":1}`. Both bounded integers
are required and every case must agree. The runtime and plan identities
bind them; the runner reads actual settings before and after execution and
the worker rejects a missing/mismatched attestation. Omission retains legacy
defaults. Fixture preparation accepts paired `--mips` and `--max-block-size`
options. These controls do not establish cycle accuracy or change interactive
demo pacing.

Ask PP chat to run the peripheral matrix. `workspace_firmware_suite_plan`
resolves all selected recipes/tasks/runtime hashes before the first build or
connection. `workspace_firmware_suite_verify` takes that unchanged `plan_id`
and executes the matrix as one approved action. Optional `cases` selects a
subset; use the same selection for planning and verification. Physical approval
shows the target and every selected build, ELF, serial check and simulator.

The workflow owns the build/debugger across cases, builds once per case and
tests an immutable ELF in both places. Completed failing checks remain evidence
and the matrix continues. Cancellation, incomplete execution, changed future
recipes or uncertain probe cleanup stop it. Each case keeps its usual report;
the matrix saves `suite-report.json` under `.pp/runs/<id>`, including partial
results, counts and declared gaps. All cases passing with fixture gaps produces
`coverage_gap`, not a claim of complete peripheral coverage.
Observed divergence or failing declared checks take precedence over coverage
gaps; a gap cannot turn a known simulator or hardware failure into only a gap.

To resume, pass a saved workspace `suite-report.json` as `resume_report` to
both suite tools and approve the new plan. Every selected case is rebuilt.
Unchanged ELF/target/task/recipe/runtime/scope plus verified raw transcripts
allow a prior clean pair to be retained as `reused`; all other cases run
fresh. The matrix exposes `counts.reused` and `uniform_fresh_run: false`.
Source reports/snapshots are hash-bound and preserved; a running report's
owner must be confirmed absent. Omit `resume_report` for fresh acceptance.
`firmware-resume-unit.js` covers changed inputs, evidence corruption, repeated
resumes and live-owner refusal. The isolated native fixture/harness also tests
cancellation during a real owned Renode process after one completed case,
probe/process cleanup and resumption in a separate VS Code host; see
`docs/design/board-qualification.md`.

`scripts/prepare_firmware_peripheral_fixture.py` creates this saved format from
`acceptance/selftests/ev29g58a.json`. The native acceptance suite exercises the
same production matrix tools rather than a private loop around individual tools.

### Limits of existing evidence

Nothing here is silicon except the last row. A table can be wrong and every layer
pass: on the PIC32CM Lx the data sheet and ATDF both give `NVMCTRL.ADDR` a 16-bit
offset, which cannot reach 512 KB of flash; the table now keeps 22 bits, by
argument, and that argument waits for a board. Fuzz finds what kills the
simulator, not what misleads firmware. A kit with no Harmony project has the
every-kit layer and its `hello`, no more.

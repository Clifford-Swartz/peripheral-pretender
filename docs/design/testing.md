# Testing the fleet

Sixty kits cannot be kept honest by reading. A verdict in an acceptance file is
what was true the day its kit was onboarded; models change after that day. On
2026-11-05 the first full re-run found nine kits dying on their first `WFI`,
from a change the morning before, with their suite still saying pass, because
nothing ran it. So the suite is four layers, cheapest first, and each answers a
question the one above cannot.

| Layer | Question | Needs | Time | Runs in |
|---|---|---|---|---|
| Unit tests | does each tool and model do what it says | QEMU | 17 min | the gate |
| Every kit | does each kit stay up, and do its registers match the chip's tables | QEMU, `hello.elf` | under a minute | the gate |
| The fleet | does Microchip's firmware still do what its acceptance file says | QEMU, the images | 5 min | by hand, before a merge that touches a model |
| Silicon | is any of this true | the board | | `harness/`, `tools.periph` |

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

Nothing here is silicon except the last row. A table can be wrong and every layer
pass: on the PIC32CM Lx the data sheet and ATDF both give `NVMCTRL.ADDR` a 16-bit
offset, which cannot reach 512 KB of flash; the table now keeps 22 bits, by
argument, and that argument waits for a board. Fuzz finds what kills the
simulator, not what misleads firmware. A kit with no Harmony project has the
every-kit layer and its `hello`, no more.

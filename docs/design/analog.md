# Analog co-simulation

Status (2026-10-21): phase 1 works on the twin; the silicon check waits for an RC wired on the
MC00. Phase 2 works for the parts bench; the PWM demo is still to do. See §6.
Since 2026-11-11 the same host serves a Renode twin over the same protocol (§7). Owner's ask: make
analog circuits part of the backend, so it feels seamless. Customers draw or import a circuit; the twin's pads drive it; the ADC, the
comparators and the input buffers read it. Nobody configures a simulator.

## 0. Why

The parts bench (`tools/pp_web/bench.py`) solves the board's parts as a DC circuit 30 times a
second, between QMP polls. That covers LEDs, buttons, pots and resistor dividers. It cannot do
anything that changes in time: an RC filter on an ADC pin, a PWM filtered into a voltage, an
inductive kick, a motor spinning up, a sensor's output stage. Its answers also arrive at a 30 Hz
host rate, not at the instant the firmware samples. A conversion ought to read the voltage at
its own virtual instant.

## 1. Principles

1. **Customers describe circuits, not simulations.** Parts on the bench, a Click's analog front
   end, or a KiCad netlist. The engine picks the solver, the step and the sync points.
2. **One clock.** The analog solver runs in lockstep with QEMU's virtual time. A pad edge reaches
   the circuit at its virtual timestamp. An ADC sample reads the circuit at its virtual sampling
   instant. With `-icount` and no `sleep`, runs are deterministic, so CI can assert on them.
3. **The cheapest solver that is right.** Digital stays digital. Resistive nets keep the DC bench.
   Nets with capacitors, inductors or dynamic parts go to ngspice's transient solver. PWM much
   faster than a filter's corner can be averaged (later).
4. **Models travel with parts.** The part library carries a SPICE model for every part. A Click
   carries its analog section. Vendor models (op-amps, sensors) load as subcircuits.
5. **One timeline.** Pad edges with timestamps feed the circuit, the logic analyzer and VCD export
   alike. Analog nodes become scope traces on the same time axis.
6. **Checked on silicon.** Every claim about a peripheral's analog behaviour gets a probe on a
   real board, as for the digital models.

## 2. Architecture

```
 pp-qemu (virtual time)                        analog host (Python, tools/pp_analog)
 ┌───────────────────────────┐   socket,       ┌──────────────────────────────────────┐
 │ PORT ── pad observer ──┐  │   length-       │ link: the lockstep protocol          │
 │ ADC ── sample hook ────┼─►│ pp-cosim ◄─────►│ pads: Norton sources (B + external)   │
 │ PORT pX-bench ◄─ inputs┘  │   framed text   │ ngspice shared library, bg thread,   │
 └───────────────────────────┘                 │ held at the twin's frontier by its   │
                                               │ sync callback                         │
                                               └──────────────────────────────────────┘
        ▲ started by: tools.pp run --circuit, tools.pp_web (the bench), MCP, CI
```

The analog side is a separate process from QEMU, for three reasons:
- it keeps pp-qemu free of a SPICE dependency;
- the part library and netlist generation already live in Python;
- `pp-cosim` is a general port: an out-of-process Click model, a logic analyzer recorder or a VCD
  writer can use it too.

The engine stays headless. `tools.pp run`, the VS Code extension's engine (`tools.pp_web`), MCP
and CI all start the same host.

### 2.1 The co-simulation port (pp-qemu `pp-cosim`; Renode's `PP_Cosim`: §7)

A machine property names a chardev: `-M pic32cm-mc00-cpro,cosim=analog`, with
`-chardev socket,id=analog,host=127.0.0.1,port=N` (QEMU is the client; the host listens first).
Every message, in both directions, is a 4-byte little-endian length followed by ASCII lines.
QEMU always speaks first and always waits for the reply. The host never sends unprompted, so
there are no asynchronous reads and no races.

| QEMU sends | Meaning | Host replies |
|---|---|---|
| `hello 1 <machine> <vdd_mv>` | at connection | `watch <pad>`…, `probe <id> <qom-path> <channel>`…, `tick <ns>`, `ok` |
| `init <t>` | the watched pads' states follow as `e` lines | `ok` (the host starts its solver here) |
| `e <t> <pad> <state>` | a watched pad changed, batched before the next request | — |
| `s <t> <id>` | sample probe `id` at virtual time `t` (ns) | `v <microvolts>` |
| `t <t>` | a tick: bring the analog side up to `t` | `in <group> <mask> <level>`…, `ok` |
| `f <t>` | the event batch is large: flush | `ok` |

Pad states are `h` and `l` (driven), `u` and `d` (pulled up or down, not driven), and `z`
(floating). The PORT reports them through a pad observer (`mchp_port_observe()`), called wherever
the PORT recomputes its pads, with the virtual time of the change. With icount, MMIO happens at
an exact instruction count, so edge times are exact.

- **Samples.** The ADC asks at the end of its sampling phase (conversion end minus the bit
  cycles), through `pp_cosim_sample()`. The answer takes precedence over the `ain` property.
- **Inputs.** Pads whose level comes from the circuit get it as the PORT's `pX-bench` layer, at
  each tick. Input crossings are therefore exact to the tick quantum, which the host chooses.
  There are no ticks unless some input pad is fed by a dynamic net.

### 2.2 The analog host (`tools/pp_analog`)

- **ngspice** as a shared library (`libngspice-0.dll`, `.so.0` on Linux), through ctypes.
- **Pads.** Each watched pad is a Norton source:
  `b_<pad> 0 <pad> i = v(g_<pad>) * (v(t_<pad>) - v(<pad>))`. Target and conductance are ngspice
  `external` sources, answered by the host's `GetVSRCData` callback from the pad's history:
  - `h`/`l`: VDD or 0 behind 40 Ω;
  - `u`/`d`: behind 40 kΩ;
  - `z`: open.

  A 1 GΩ leak keeps every pad node defined. A change between `h` and `l` ramps over 5 ns.
- **Lockstep.** The transient runs on ngspice's background thread. The sync callback (`GetSyncData`,
  called before every step) is where the protocol lives:
  - Until the twin has asked for something, it blocks reading the socket.
  - It never lets ngspice step past the twin's latest request. It shortens each step to land
    exactly on the next pad edge (also registered as a breakpoint with `ngSpice_SetBkpt`) or on a
    sample time.
  - At a sample time it answers from the values of that accepted point.

  ngspice and QEMU take turns, so the result does not depend on host timing. A sample earlier
  than ngspice's time (a tick overtook a conversion) is interpolated from a short history of
  accepted points.
- **Memory.** `.save none` (shared mode) keeps every vector at length 1. Values come through the
  `SendData` callback, so a session runs for hours at a flat memory footprint.
- **Failure.** If ngspice stops (a convergence failure, a bad model), the host keeps answering
  with the last voltages, so the twin never hangs. The error is reported as it is: the engine shows
  it, and `pp run` prints it and fails.

### 2.3 Circuits

- **Netlists.** Plain SPICE. A node named like a pad (`PA05`) is that pad; `VDD` and `0` are the
  board's supply and ground. The host adds the pad sources, so a customer's netlist is just the
  board-side circuit.
- **The bench.** Parts become SPICE elements: resistor, capacitor, inductor, LED and diode (with
  `.model` cards fitted to the bench's Vf at 20 mA), pot, button, switch, MOSFET. Live properties
  are external sources too: a pot's position, a pressed button. Turning a knob then never reloads
  the circuit. Adding or removing a part restarts the transient from a fresh operating point at
  the current virtual time.
- **Solver per net.** In phase 1, a bench with any capacitor or inductor goes to ngspice whole.
  Otherwise it stays on the DC bench (faster, already checked). Splitting into connected
  components comes later.

### 2.4 Cost

Every accepted ngspice step crosses into Python a few times (sync, data, sources), about
50–100 µs per step. An RC step response takes a few hundred steps per time constant. A 1 kHz PWM
into an RC with 1 kHz sampling runs at about real time. Faster PWM needs the averaging solver,
and a C shim for the callbacks is the next step if needed. When the circuit is slower than real
time, virtual time slows down with it: QEMU waits, nothing is lost.

## 3. Phases

1. **Lockstep core.** Pad observer, `pp-cosim` port and ADC sample hook in pp-qemu (MC00/JH01
   first). `tools/pp_analog` with ngspice, the protocol and the pad model.
   `tools.pp run --circuit board.cir`. Demo `APP=rcstep`: a pad steps an RC, the ADC samples it
   every 500 µs, and the twin matches the analytic curve within a few LSB.
   Silicon check: the same image on the MC00 with a 10 kΩ / 1 µF RC wired between EXT1 pins.
2. **Bench integration.** Capacitor and inductor parts on the page. The server starts the host
   when the bench needs it and shows ngspice's voltages and currents. PWM-through-RC as a DAC
   demo, checked on the MC00.
3. **Scope and logic analyzer.** Pad edges and analog nodes on one timeline in the board view;
   VCD/CSV export; MCP and CI probes with assertions (`pp run --probe PA05 --expect ...`).
4. **Part library models.** SPICE models per part, analog sections of Clicks (e.g. a pot Click's
   divider, a sensor's output stage), the AC's continuous inputs, the DAC's output stage, the
   ADC's sample-and-hold load, AVR (avr64ea48) pads and ADC.
5. **Board import.** KiCad netlists (then Altium) as boards: the customer's own board becomes the
   circuit, with the chip twin in the middle.

## 4. Silicon checks

- The `rcstep` image runs on the MC00 with a real RC, and the twin's transcript is compared with
  the board's (`tools.periph diff`). Tolerance: the parts' tolerance (1 % resistor, 10 % capacitor)
  plus ADC INL.
- The ADC's sampling instant: a fast edge against the sampling window (SAMPLEN sweep) on silicon
  pins down when the twin should sample.
- The pad model: a pad's output resistance (40 Ω typical) and pull resistance (40 kΩ) against a
  known load, read by the ADC.

## 5. Risks and decisions

- **Licences.** ngspice is Modified BSD, with named exceptions: KLU (LGPLv2), OSDI (MPL 2.0),
  `tclspice.c` (LGPLv2). The MSYS2 build links FFTW, which is GPL. The VSIX already ships QEMU
  (GPL) with its sources offered. Before bundling, decide one of two options:
  - build ngspice without FFTW (it has its own FFT);
  - ship the MSYS2 build under the same terms as QEMU.

  Vendor SPICE models carry their own licences. Each model in the part library records its source.
- **Convergence.** Switching circuits and ideal parts can stall a transient. The defaults (pad
  ramps, leaks, smooth MOSFET models) avoid the usual traps, and failures are reported as they
  are, never hidden.
- **Speed.** See §2.4. Averaging and the C shim are the planned answers. The tick quantum is a
  knob, with a sensible default.
- **Not in scope:** AC/noise analyses inside a twin run, thermal, EMI, and analog parts inside the
  MCU beyond its pads, ADC, AC and DAC.

## 6. Findings from phase 1 and 2

- **Lockstep works as designed.** ngspice's `GetSyncData` runs on its background thread before
  every step and can shorten the step. The whole protocol lives there, and `ngSpice_SetBkpt`
  works mid-run (it calls `CKTsetBreak` once the transient has started).
- **An edge has to shorten the current step.** A breakpoint registered after ngspice chose its
  step comes too late for that step. Before the fix, an edge arriving with a sample request was
  smeared about 25 µs late. The host now also clamps each step to the next known edge.
- **Accuracy is set by `tmax`, not `reltol`.** On a 10 kΩ / 1 µF step, standalone ngspice with
  1 ms steps is 0.6 mV off at t = τ, whatever `reltol` is (1e-3 or 1e-4). With 100 µs it is
  exact to the printed digits. The host defaults to `tmax` = 100 µs: within 5 µV of the
  analytic curve to 10 ms. The ~30 µV left at 80 ms is the pads' 1 GΩ leak, which is physical.
- **`.save none` needs `set no_mem_check`.** ngspice estimates its output memory as
  tstop / tstep points and refuses an open-ended run, although in shared mode `.save none`
  keeps only the latest point.
- **The twin needs `-icount`.** Without it, `QEMU_CLOCK_VIRTUAL` follows the host clock while
  QEMU waits for the circuit. SysTick then wraps unseen (tau measured 4.4 ms instead of 10).
  `pp run --circuit` defaults to shift 5, and `pp-cosim` warns without icount. The engine's
  `shift=auto,sleep=on` counts instructions too.
- **Firmware timestamps on an M0+.** A software division between a sample's timestamp and its
  `SWTRIG` costs microseconds: on the twin, 7 µs at shift 5. `rcstep` stores raw cycle counts
  and divides when it prints.
- **Cost.** `rcstep` (40 ms of RC with 80 samples and 1 ms ticks) takes about 5,000 ngspice
  steps and 0.4 s of wall time.
- **Phase 2 on the bench:**
  - live properties are external sources (`*pp control` lines), and the host takes `set NAME
    VALUE` on stdin;
  - the page gets frame averages (`state` lines; trapezoid areas over virtual time), mapped
    back through `bench.Analog.result()`;
  - a driven pad's current is g · (target − V), exact from the averages while it drives.

## 7. The same circuit beside a Renode twin

Status (2026-11-11): `rcstep` and `pwm_rc_adc` run on Renode with their netlists in ngspice, and
give what pp-qemu gives (§7.4). `py -m tools.pp run ELF --machine M --circuit C --engine renode`,
or `py -m tools.pp_renode run ELF --board B --circuit C`.

### 7.1 The decision: the same protocol, a peer inside Renode

Two ways were open.

- **Step Renode from outside.** The host would run Renode a slice of virtual time at a time through
  its monitor (`emulation RunFor`), read the pad edges of the slice (`PP_Port.Edges`) and write the
  ADC's inputs for the next one (`Ain`). The ADC would then read a voltage up to a slice old, and
  the slice bounds the error: `rcstep` rises 0.33 mV/µs, so one LSB needs slices of about 2 µs,
  20,000 monitor round trips for its 40 ms. A conversion could not read the circuit at its own
  sampling instant at all (principle 2).
- **Speak the existing protocol from inside Renode.** A small model, `PP_Cosim`, does what
  pp-qemu's `pp-cosim` device does: it asks the host from the thread that runs the machine, at the
  instant the twin needs something, and waits for the answer.

The second is what is built. `tools/pp_analog` is unchanged but for one added line of configuration
(below) and serves either engine without knowing which. The lockstep is the protocol's own, as on
pp-qemu:

- Renode's virtual time moves only as its CPU executes. While `PP_Cosim` waits in a register access
  or a timer handler, it stands still, however long ngspice takes.
- ngspice never steps past the twin's latest request (§2.2), so it is never ahead of Renode.
- Renode is ahead of ngspice by at most the tick (1 ms by default) between two requests, and by
  nothing at the instants that matter: a sample is answered for its own instant.

`PP_Cosim` counts what it sends with a time before something already sent (`Stats`: `late`); a run
that kept the lockstep has none, and the tests assert it.

Nothing steps Renode from outside to keep the two together. A run with a circuit is cut into
20 ms slices of virtual time only so that it can end at the firmware's `PP:EXIT` (a line hook on
the console drops a flag file; Renode keeps the console's own file locked while it runs).

### 7.2 What is on the Renode side

| pp-qemu | Renode |
|---|---|
| `pp-cosim` device, `-M ...,cosim=<chardev>` | `PP_Cosim` (models/PP_Cosim.cs), registered on the PORT: `cosim: Miscellaneous.PP_Cosim @ port`, then `sysbus.port.cosim Connect <tcp port> <machine> <chip> <vdd mV>` before the machine starts |
| `mchp_port_observe()`, `mchp_port_pad_state()` | `PP_Port.Observe()`, `PadChar()`: the same five states from the same masks |
| the PORT's `pX-bench` property | `PP_Port.Bench(group, mask, level)`: a layer over `Drive()`, as `bench_mask` is over `ext_mask` |
| `pp_cosim_sample(dev, channel, when)` | `IPP_CircuitPads.PadVoltage(pin, whenNs)` on the PORT, which asks the circuit registered on it (`IPP_PadCircuit.Sample`) |
| the tick: a `QEMU_CLOCK_VIRTUAL` timer | a one-shot clock entry at 1 GHz, set again after each tick |

The ADC models that have the hook on pp-qemu have it here: `PP_Adc` (U2247) asks for the end of
its sampling phase, `PP_AdcU2204` for now. The answer comes before every other input, as on
pp-qemu. The comparators, the SDADC and the DAC's output do not read or drive the circuit on
either engine yet (phase 4).

**Analog inputs are asked by pad.** pp-qemu finds an ADC by its QOM path, which the host sends on
`probe` lines. Renode's models already know the pad of each of their inputs (`ainPads`), so the host
also sends `pad <id> <pad>` for every pad of the circuit, and a `PadVoltage(pin)` is probe `<id>`.
pp-qemu skips lines it does not know; `PP_Cosim` skips `probe`. A model with an analog input on a
pad needs no entry in any table to read the circuit.

**With a Click's AN level** (`renode/clicks-spi`: a part puts millivolts on a pad with `DriveMv`,
the ADCs and comparators read `PadMv`, its interface also on the PORT). An input then reads, in
this order: the circuit on its pad (`PadVoltage`, which holds the MCU's own drive behind the pad's
40 Ω, so it comes first, as on pp-qemu); VDDANA or 0 while the MCU drives the pad; the millivolts
a part puts on it; the model's `Ain`. The circuit's interface is named `IPP_CircuitPads` to stand
beside that one; `PP_Port.PadVoltage` could later answer with `PadMv` when no circuit does, and be
the one question an input asks.

### 7.3 Two things the circuit showed about timers on Renode

Both were in `PP_RegBlock.VTimer`, which every model's timing uses, and both are fixed there.

- **A timer set from a register write could be served late.** Renode's CPU runs on to the nearest
  clock entry it knew of when it began its blocks. A TCC enabled by a write sets its first tick
  21 ns ahead; nothing made the CPU count again, so the tick was served at the end of the quantum:
  the first PWM edge after each enable was up to 62 µs late (100 µs at worst). `VTimer.Mod` now asks
  the CPU to return to its loop (`RequestReturn`), where it counts instructions to the new entry.
- **A timer's pad changes were stamped with the CPU's time,** which moves in whole instruction
  groups (125 ns at 32 MIPS: four instructions) and is past the timer's instant when the handler
  runs. A third of the PWM's edges were 125 ns off. The handler's pad changes now carry the timer's
  instant (`IPP_PadStamp.At`), as QEMU's clock reads in a timer callback. The pad probes
  (`PP_Port.Edges`) gain the same exactness.

After both, `pwm_rc_adc`'s 376 PWM periods are 10,000,000 ns each on Renode, as on pp-qemu.

### 7.4 Both engines, measured

The same ELF and netlist, pp-qemu at `-icount shift=5` (32 ns an instruction) and Renode at
32 MIPS (31.25 ns; `tools/pp_renode/cosim.py` `MIPS`, the rate `check.py` uses for the silicon
captures). Each run's waveform is every accepted ngspice point (`--wave`), compared on a 20 µs grid
with each run's own first edge as time zero (`tools/pp_analog/wave.py`).

| | `rcstep` (MC00 Pro) | `pwm_rc_adc` (MC00 Nano) |
|---|---|---|
| ADC readings | 80 of 80 equal | 63 of 120 equal, 57 one code apart |
| sampled voltage, Renode − pp-qemu | −0.13 to +0.05 mV | −0.62 to +0.57 mV |
| the filter's node | within 0.36 mV | within 1.23 mV |
| sample instants after the first edge | −1.0 to +4.2 µs | −73 to +0.8 µs |
| late requests (`Stats`) | 0 | 0 |
| tolerance the tests hold | readings equal, node 1 mV | readings 2 codes, node 2 mV |

Where the differences come from:

- **`rcstep`.** The firmware reads SysTick in a loop and starts a conversion when a sample is due.
  A loop turn is about 20 instructions, and an instruction is 0.75 ns shorter on Renode, so the
  two start their conversions up to a few microseconds apart. The node's 0.36 mV is at the end:
  the two firmwares clear the pad 1.1 µs apart, on a slope of 0.33 mV/µs.
- **`pwm_rc_adc`.** The firmware times its three stages and its samples with SysTick, and
  Renode's SysTick period is 19 ns short of pp-qemu's 1 ms (measured from the samples: 1,006,497
  against 1,006,517 ns a turn; the same with both engines at 8 ns an instruction, so it is not the
  CPU's rate). It is Renode's own NVIC, not a model of ours. That is 24 µs by the second stage
  and 47 µs by the third: the PWM restarts and the samples come that much earlier, against a
  filter that moves 33 V/s at its steepest. A sampled voltage is at most 0.62 mV apart, under the
  ADC's LSB of 0.81 mV, so a reading moves by one code or not at all.

- **`pwm_rc`** (the PWM demo: the TCC alone, no firmware in its timing) shows the link by itself.
  The pad rises 140 times in 1.4 s, 10,000,000 ns apart on both engines, and the filter's node is
  within 1.1 µV of pp-qemu's throughout. Where the pads move at the same instants, the circuit is
  the same; every difference above is the firmware reaching a register at a different time.

With both engines at 8 ns an instruction (`--icount 3`, 125 MIPS), `rcstep` differs in one reading
of 80 by one millivolt.

### 7.5 Speed

Host seconds on the same machine, the Renode already started (starting one costs about 3 s more;
the tests share one).

| | virtual | pp-qemu | Renode |
|---|---|---|---|
| `rcstep` with its circuit | 0.26 s | 0.56 | 2.0 |
| `rcstep` alone | 0.26 s | 0.28 | 0.5 |
| `pwm_rc_adc` with its circuit | 3.74 s | 6.3 | 11.4 |
| `pwm_rc_adc` alone | 3.74 s | 2.4 | 7.3 |

The circuit costs about 4 s on either engine for `pwm_rc_adc` (57,000 ngspice steps, 3,740 ticks,
242 samples): the link is not what makes Renode slower, its CPU at 32 MIPS is (the firmware polls
SysTick, so nearly every instruction is charged).

### 7.6 Left to do

- The bench (`tools/pp_web`, `renode/web`): `RenodeSession` with a circuit. The session code needs
  `cosim.commands()` before `start` and nothing else; live controls and `state` lines are the
  host's and do not change.
- Renode's SysTick period (above): 19 ppm short against pp-qemu.
- The comparators' inputs, the SDADC, the DAC's output stage: on neither engine yet. On Renode
  they ask `PadVoltage`.
- AVR, SAM E5x (`PP_Adc5x`), the PIO-based parts: pp-qemu has no co-simulation port for them
  either. `PP_Cosim` needs a `PP_Port`.
- The ADC's sample instant comes from the CPU's time in its timer's handler, up to 125 ns after
  the timer's own instant at 32 MIPS (0.04 mV on `rcstep`'s steepest slope).

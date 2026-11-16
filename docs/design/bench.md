# The bench layer: real instruments and the twin behind one interface

`tools/bench` lets a person, a CI job or an AI agent drive test equipment and the digital twin
through the same calls. The calls name **board nets** (`pin:PC0`, `rail:3V3`), never instrument
channels. So `capture_logic(["pin:PC0"], 0.01)` means the same thing on the twin and on a bench of
real instruments, and the two results can be diffed.

The main workflow is **twin vs. bench**. You run the same firmware on the twin and on silicon,
capture the same nets with the same call, and let the session report what differs. That is how
the AVR64EA48 CCP bug was found by hand (`docs/research/twin-vs-instruments.md`, finding 1); the
session does the same check unattended.

```
            calls that name nets: capture, decode, measure, set supply, program, run
                                         |
                 Bench (bench.py): nets -> instrument channels, safety, timeline
                 /          |             |             |              \
            twin        Saleae Logic 2   SCPI (VISA)   sigrok-cli    your driver
        (pp-qemu or    (gRPC automation) + model files (any libsigrok  (entry point or
         Renode, per                    (YAML)       analyzer)       ~/.pp/bench/drivers)
         kit)
```

Entry points:
- Python: `from tools.bench import Bench, Session, Plan`.
- Command line: `py -m tools.bench ...`.
- MCP: the `lab_*` tools in `tools/pp_mcp/lab.py`.

All three are thin layers over the same core.

## 1. Vocabulary

Capabilities are small interfaces in `tools/bench/capabilities.py`. A driver derives from
`Instrument` and from one interface for each capability it has. Units are SI and never implied.

| Capability | Interface | Methods (units) |
|---|---|---|
| `logic` | `LogicAnalyzer` | `start_logic(channels, duration_s, sample_rate_hz, threshold_v, trigger)`, `fetch_logic(timeout_s)` -> edges per channel |
| `scope` | `Scope` | `start_analog({channel: ChannelSetup(range_v, offset_v, coupling, probe, bandwidth_limit_hz)}, duration_s, sample_rate_hz, trigger)`, `fetch_analog()` -> samples in V at the probe tip |
| `decode` | `ProtocolDecoder` | `decode(protocol, {role: channel}, settings)` -> frames (the instrument's own analyzers) |
| `measure` | `Meter` | `measure(channel, quantity)` -> a measurement |
| `supply` | `PowerSupply` | `set_voltage(ch, V)`, `set_current_limit(ch, A)`, `set_supply_output(ch, on)`, `measure_voltage(ch)` (V), `measure_current(ch)` (A), `set_protection(ch, ovp_v, ocp)` |
| `source` | `SignalSource` | `set_waveform(ch, Waveform(shape, frequency_hz, amplitude_vpp, offset_v, duty))`, `set_source_output(ch, on)`, `load_pattern(ch, DigitalTrace)` (the bench's `set_pattern(net, trace)`) |
| `dmm` | `Dmm` | `read(quantity, range_, channel)` -> a measurement |
| `programmer` | `Programmer` | `program(image)`, `reset(halt)`, `run()`, `halt()`, `erase()` |

Captures take two calls: start, then fetch. With two calls, a session can arm every instrument,
release the target from reset, and then collect. Quantities and their units are listed in
`vocabulary.QUANTITIES`:

- `voltage_dc`, `voltage_rms`, `vmax`, `vmin`, `vpp` (V)
- `current_dc`, `current_rms` (A)
- `resistance` (ohm)
- `frequency` (Hz)
- `period`, `pulse_width_high`, `pulse_width_low`, `rise_time`, `fall_time` (s)
- `duty` (a fraction, 0..1)
- `edges` (a count)
- `baud` (bit/s)

A capability that an instrument lacks for one channel or quantity raises `Unsupported`. The bench
then falls back: it computes the measurement from a capture, or decodes with its own decoder.
`NotMeasurable` is the same fallback, used when the instrument tried and its reading was invalid
(a RIGOL returns 9.9E37). The result's `note` says that the fallback happened.

## 2. Result formats

Every backend returns the same four formats (`tools/bench/results.py`). Each converts to JSON with
`to_json()` (the dict carries a `"kind"` field) and back with `result_from_json()`.

| Format | Kind | What it holds |
|---|---|---|
| `LogicCapture` of `DigitalTrace` | `edges` | per net: initial level, `(t_s, level)` per edge, start, end, `resolution_s` (sample period or the twin's instruction quantum), gaps with no data |
| `AnalogCapture` of `AnalogTrace` | `analog` | per net: `t0_s`, `dt_s`, integer `codes`, `scale` and `offset` (value = code x scale + offset), unit, bandwidth, a note (for example "ideal logic levels") |
| `Frames` of `Frame` | `frames` | protocol, the nets by role, settings, decoder; per frame `t_s`, `t_end_s`, value, kind (`data`, `start`, `stop`), flags (`framing`, `parity`, `nack`), `miso` |
| `Measurement` | `measurement` | quantity, value, unit, net, `uncertainty` (+/-, same unit; `null` means unknown, not zero), method (`instrument`, `computed`, `model`), source |

**One timeline for each session.** Times are seconds.
- On the twin, time is virtual time from reset. It is deterministic: `-icount shift=4`, 16 ns per
  instruction, which is also each edge's resolution.
- On a bench, time is host time since the bench opened (or since `mark_origin()`). Each
  instrument's capture is placed at the moment its start was sent, and the capture's meta gives
  the length of that call as the offset's uncertainty.
- A triggered capture puts its trigger at 0.
- The session then lines the two timelines up on a signal (section 6). Host time is only a
  coarse placement.

## 3. Drivers and model files

**Drivers are plugins.** The registry (`tools/bench/registry.py`) finds them in three places, and
the first driver with a given name wins:
1. Built in: `twin`, `scpi`, `rigol-ds1000z`, `siglent-sds`, `siglent-sds1000x-e`,
   `siglent-spd3303x`, `siglent-sdg`, `saleae`, `sigrok`, `sim`, and the vendor-SDK
   drivers `digilent-waveforms`, `joulescope`, `ppk2`, `pyocd`, `pymcuprog`, `mplab`, `jlink`.
2. Installed Python packages, through the entry point group `peripheral_pretender.bench_drivers`.
3. The user's directory, `~/.pp/bench/drivers/*.py` (`$PP_BENCH_HOME` moves it).

`py -m tools.bench drivers` lists them and says where each comes from.

**Models are data.** A model file (`tools/bench/models/*.yaml`, a pack's `tools/bench/models`, or
`~/.pp/bench/models`) declares:
- how the instrument identifies itself: regular expressions on the `*IDN?` fields;
- which driver runs it;
- its capabilities and channels, with limits (`max_v`, `max_a`, `bandwidth_hz`,
  `max_sample_rate_hz`, readback uncertainty), and variants by model number;
- the manual the facts come from. This is required: a model file without a citation does not load;
- for SCPI instruments, the command table.

The generic SCPI driver (`drivers/scpi.py`) fills that table's templates. A supply, DMM or
function generator therefore needs no Python. An instrument with quirks subclasses
`ScpiInstrument`. The example is the DS1000Z, whose waveform comes back as a binary block that its
preamble scales. Boards follow the same idea: a board is a page of facts
(`tools/pp/kits.py`, `playbooks/kits/`). `playbooks/instruments/README.md` describes how to add an
instrument.

**The example pair**, written from the vendors' manuals:

| Model file | Instrument | Manual |
|---|---|---|
| `keysight-e36100b` | Keysight E36102B-E36106B supplies (one output) | *E36100B Series Operating and Service Guide*, E36100-90002, Edition 5, Nov. 2022 |
| `rigol-ds1000z` | RIGOL DS1074Z/DS1104Z (and -S, MSO) scopes | *DS1000Z Programming Guide*, PGA19110-1110, May 2019; *DS1000Z User's Guide*, UGA17102-1112, Jan. 2014 |

**The value brands** (RIGOL, Siglent, OWON), written from their programming manuals. Each model
file cites its manual and says what the manual does not cover; their simulators are
`tools/bench/sim/value-*.yaml`, their tests `tests/bench/test_value_sim.py`.

| Model file | Instruments | Driver | Manual |
|---|---|---|---|
| `rigol-mso5000` | MSO5072/5074/5102/5104/5204/5354 | `rigol-ds1000z` (10 divisions, RAW in 10 000-point batches) | *MSO5000 Programming Guide*, PGA25100-1110, Oct. 2018 |
| `rigol-dho800` | DHO802/804/812/814, DHO914(S)/924(S) | `rigol-ds1000z` (10 divisions, BYTE: 8 of 12 bits) | *DHO800/DHO900 Programming Guide*, PGA39104-1110, 2024 |
| `rigol-dp800` | DP831A, DP832, DP832A (three outputs) | `scpi` | *DP800 Programming Guide*, PGH03102-1110, Mar. 2013 |
| `rigol-dp700` | DP711, DP712 (RS232) | `scpi` | *DP700 Programming Guide*, PGH05101-1110, Jun. 2016 |
| `rigol-dm3058` | DM3058, DM3058E | `scpi` (`read:` with function, range index, auto) | *DM3058/DM3058E Programming Guide*, Nov. 2021 |
| `rigol-dg800` | DG811-DG832, DG800 Pro, DG900 Pro | `scpi` (load HighZ first, per-shape lines) | *DG800 Programming Guide*, PGB11100-1110, Jul. 2018; *DG800 Pro/DG900 Pro Programming Guide*, PGB16100-1110, 2023 |
| `siglent-sds` | SDS2000X Plus, SDS2000X HD, SDS800X HD | `siglent-sds` (binary WAVEDESC, BYTE or 12-bit WORD) | *SDS Series Programming Guide*, EN11D, Feb. 2023 |
| `siglent-sds1000x-e` | SDS1102X-E ... SDS1204X-E | `siglent-sds1000x-e` (`C1:WF? DAT2`) | *Digital Oscilloscope Series Programming Guide*, PG01-E02B, 2019 |
| `siglent-spd3303x` | SPD3303X, SPD3303X-E (CH1, CH2) | `siglent-spd3303x` (output state from status bits) | *SPD3303X/3303X-E Quick Start*, QS0503X-E01A, 2015 (ch. 3) |
| `siglent-sdm3055` | SDM3055, SDM3055A | `scpi` | *SDM3055 Remote Manual*, RC06035-E01A, 2014 |
| `siglent-sdm3045x` | SDM3045X | `scpi` | the SDM3055 Remote Manual (its own, RC06034-E01A, was not obtained) and the *SDM3045X User Manual*, UM06034-E01A |
| `siglent-sdg` | SDG1032X/1062X, SDG2042X/2082X/2122X | `siglent-sdg` (reads every waveform back) | *SDG Series Programming Guide*, 2016 |
| `owon-spe` | SPE3051/3102/3103/6053/6102/6103 | `scpi` (reads every setting back) | OWON *Single Channel DC Power Supply Programming Manual* (SP/SPE/SPS) |

Several have no error queue (the Siglent SDS, SDM and SDG, the OWON SPE): their settings are read
back (`verify:` in the table, or the driver), so a setting they did not take still raises.
Generators set their load to HighZ before every waveform, so the voltages the bench checks are
the open-circuit voltages a board input sees.

**Keysight** (and its Agilent and HP predecessors), written from their programming or user's
guides. Simulators: `tools/bench/sim/keysight-*.yaml`; tests: `tests/bench/test_keysight_*.py`.

| Model file | Instruments | Driver | Manual |
|---|---|---|---|
| `keysight-infiniivision` | InfiniiVision 2000X, 3000T, 4000X, DSO and MSO (not the 1000X) | `keysight-infiniivision` | *InfiniiVision 2000 X-Series Programmer's Guide*, v02.30, 2013; *3000T* and *4000 X-Series Programmer's Guides*, v04.05, Jan. 2015 |
| `keysight-truevolt` | 34460A, 34461A, 34465A, 34470A | `scpi` | *Truevolt Series DMM Operating and Service Guide*, 34460-90901, Dec. 2013 (34460A/61A); data sheet 5991-1983EN, 2019 |
| `keysight-trueform` | 33500B (33509B-33522B), 33521A/22A, 33600A (33611A-33622A) | `scpi` (per-shape lines, HighZ first) | *Trueform Series Operating and Service Guide*, 33500-90901, Dec. 2013 |
| `keysight-e36300` | E36311A, E36312A, E36313A | `scpi` (`(@n)` channel lists) | *E36300 Series Programming Guide*, E36311-90008, Ed. 3, Oct. 2017 |
| `keysight-e3632a` | E3632A, E3633A, E3634A | `scpi` | *E3632A User's Guide*, E3632-90001; *E3633A/E3634A User's Guide*, E3634-90001; Ed. 2, Apr. 2000 |
| `keysight-e3640a` | E3640A-E3645A | `scpi` | *E3640A-E3645A User's Guide*, E3640-90001, Ed. 3, Apr. 2000 |
| `keysight-e3631a` | E3631A (and an E36300 in E3631A persona) | `scpi-ganged-supply` | *E3631A User's Guide*, E3631-90002, Ed. 9, Nov. 2014 |
| `keysight-e3646a` | E3646A-E3649A | `scpi-ganged-supply` | *E3646A-E3649A User's Guide*, E3646-90001, Ed. 2, Apr. 2000 |

What the Keysight files guard against:
- The Trueform generators default to a 50 ohm termination, which only scales what is set and
  shown: into a board's high-impedance input a level set for 50 ohm comes out doubled. Every
  waveform line sets `OUTPut:LOAD INF` first, shrinks the old waveform (`VOLTage MIN`) before the
  offset moves, then sets the amplitude, so a live output never passes outside the old and new
  waveforms' range. `APPLy` is never sent: it turns the output on.
- The E36300 refuses to open with coupled, paired or tracking outputs (`require:`), since one
  output would then turn on or change another.
- The E3631A and E3646A-E3649A have one `OUTPut` for every output. `scpi-ganged-supply` reads each
  other output's setpoint first and refuses unless it is 0 V or was set by this session. Outputs
  that program negative volts (the E3631A's and E36311A's -25 V) are not offered.
- Supplies with two ranges (E3632A-E3634A, E3640A-E3649A) are limited to the low range, which
  `*RST` selects; the bench does not switch ranges.

**Discovery** (`py -m tools.bench discover`, `lab_instruments(discover=true)`):
- VISA resources are listed and sent `*IDN?`; each reply picks a model file, and so a driver.
- Saleae Logic 2 lists its devices.
- `sigrok-cli --scan` lists what libsigrok sees, the demo driver included.

Each kind of discovery reports its own errors, so one missing tool does not hide the others.

**Built-in drivers:**

| Driver | Capabilities | Notes |
|---|---|---|
| `twin` | logic, scope, measure, supply, programmer | Engine-neutral: pp-qemu or Renode behind it, chosen per kit (see *The twin's engines* below). Analog: ideal logic levels at the board's VDD; with a SPICE circuit (`circuit` option, QEMU), circuit nodes come from the ngspice co-simulation, averaged over about 1/30 s of host time per point: right for DC and slow signals, not for edges. The supply is virtual: it is checked and recorded, but the twin runs at its own VDD. |
| `scpi` | supply, measure, dmm, source | PyVISA plus a model file. After each write it reads the error queue, so a refused setting raises an error and is never taken as applied. |
| `rigol-ds1000z` | scope, measure | NORMal mode (1200 points on screen) or RAW mode (memory, read in batches of 250 000 points). Also runs the MSO5000 and DHO800/900, whose model files set `divisions_x` and `raw_batch`. |
| `siglent-sds` | scope, measure | SDS2000X Plus generation: `:WAVeform:PREamble?` is a binary descriptor (vdiv, offset, code_per_div, ADC bits, interval, delay, probe); BYTE or left-aligned 12-bit WORD codes, read in `:WAVeform:MAXPoint?` pieces. |
| `siglent-sds1000x-e` | scope, measure | `C<n>:WF? DAT2`, scaled by `C<n>:VDIV?`, `C<n>:OFST?`, `TDIV?`, `SARA?` (14 divisions). |
| `siglent-spd3303x` | supply | The `scpi` driver, with the output state read from `SYSTem:STATus?` bits. |
| `keysight-infiniivision` | scope, logic, measure | InfiniiVision 2000X/3000T/4000X. One `:SINGle`, armed by `:AER?` and waited for on the run bit of `:OPERegister:CONDition?`; `:CHANnel<n>:RANGe` (8 div) and `:TIMebase:RANGe`/`POSition` (10 div) from the range, duration and trigger position; BYTE or WORD blocks scaled by `:WAVeform:PREamble?`, the whole record (RAW) or 1000 points (NORMal). MSO digital channels come from `POD1`/`POD2` bytes, one bit per channel, as edges at the sample period. Duty is read in percent and made a fraction; digital channels take the time measurements only. |
| `scpi-ganged-supply` | supply | The `scpi` driver for supplies whose outputs share one on/off switch (E3631A, E3646A-E3649A): before `OUTPut ON` every other output must be at 0 V or set by this session. |
| `siglent-sdg` | source | The `scpi` driver, plus a read-back of `C<n>:BSWV?` and `C<n>:OUTP?` after every waveform (no error queue; the load must read HighZ). |
| `saleae` | logic, decode | Logic 2 automation (`Logic.exe --automation`, port 10430). Edges come from Saleae's documented binary export, read by `tools/instruments/saleae_export.py`. Asks for the sample rate wanted, and if Logic refuses it, takes the nearest pair Logic allows. `decode(using="instrument")` adds Logic's own analyzers. |
| `sigrok` | logic, decode | `sigrok-cli` captures to a VCD. `decode` runs sigrok's UART decoder. |
| `sim` | logic | Plays known waveforms (a UART text, a square wave, a VCD, an edge list), sampled the way an analyzer samples them. For tests and rehearsals. |
| `digilent-waveforms` | scope, logic, source, supply | Analog Discovery 2/3, Digital Discovery through the WaveForms SDK (dwf, from the WaveForms install), by ctypes. Ranges, rates and buffers are read from the device and checked before anything is sent. Source: W1/W2 waveforms, and on DIO pins a square wave or a pattern (`Bench.set_pattern`). |
| `joulescope` | scope, measure, supply | JS110/JS220 (`joulescope` package). Current, voltage, power traces; the pass-through switch is supply `OUT` (current range off/auto). Opened with `config="ignore"`, `mode="restore"`, so opening changes nothing. |
| `ppk2` | supply, scope, measure, logic | Nordic PPK2 over its serial port (pyserial): source mode (0.8-5 V) or ampere mode, current at 100 kS/s, D0-D7. |
| `pyocd`, `pymcuprog`, `mplab`, `jlink` | programmer | Arm probes (CMSIS-DAP, EDBG, nEDBG) via pyOCD; AVR/PIC Curiosity Nanos via pymcuprog; PICkit/ICD/Snap via IPECMD or MDB; J-Link via pylink-square. All behind `drivers/programmer.py` (section 5, *Programmers*). |

Each vendor SDK is an optional extra (`requirements-bench.txt`): a driver module never imports
its SDK when loaded, and opening an instrument whose SDK is missing raises `InstrumentError` with
the install line. `py -m tools.bench discover --sdk` also asks these drivers what is connected
(a listing only; `registry.discover_drivers`).

### The twin's engines

The twin backend does not assume QEMU. `tools/bench/drivers/twin_engines.py` has two engines
behind the one `twin` driver. Both return the same run data: pad levels and edges, and the console
UART's bytes with their times.

| | QEMU (pp-qemu) | Renode |
|---|---|---|
| Pads | probed (`-global pp-trace.probe=...`): every edge, exact to the instruction (16 ns at `-icount shift=4`) | read from the PORT model after each step of virtual time (`renode_step_s`, 1 ms by default): an edge is known to one step, a pulse inside a step is not seen |
| Serial lines on pads (UART, SPI, I2C) | drawn bit by bit at the bit time the registers give | **not drawn** (`features.pad_waveforms` is false). Capturing a serial pad raises `Unsupported`, not a flat line |
| Console | the recorder's UART_TX records of the board's VCOM UART | the console UART's socket, each byte at the end of its step |
| Circuit co-simulation | yes (`tools/pp_analog`) | no |
| Cores | Arm, AVR, PIC16/18/24, MIPS | Arm (the kits `tools/pp_renode` generates) |

The engine is chosen per kit by the `engine` option: `qemu`, `renode` or `auto` (the default).
`auto` uses `$PP_TWIN_ENGINE`, then the board.json `"engine"` field (set when a kit moves to
Renode at parity), then QEMU. A kit set to Renode falls back to QEMU when Renode cannot run it (not
installed, a core it lacks), and the choice and its reason are in `describe()`.
`twin:<board>@renode` and `twin:<board>@qemu` name an engine in the CLI and in MCP.

Sessions work with either engine. On a twin that draws no frames on pads, a UART decode on the
console pad (the first pad in the board.json `"vcom"` text) is replaced by the console's bytes,
with `decoder: "console"`. The diff compares those bytes with the bench's decoded frames. It
compares edges only for the nets both sides captured, and when no shared net exists it aligns on
the first frame. Pulses shorter than the coarser side's resolution are left out of the edge
comparison, and counted. Whatever a step cannot do on one side (a decode, a measurement) becomes a
note instead of failing the session. A test runs the MC00 Curiosity Pro's blinky on Renode against
the same firmware on QEMU: the console bytes match, and LED0's edges match within Renode's 10 ms
step (QEMU's come 7 ms later).

## 4. The bench file

```yaml
schema: pp-bench/1
name: avr-desk
board: ev66e56a                 # tools/pp_web/boards/<id>/board.json
instruments:
  la:    {driver: saleae, device: 1A2B3C4D}
  psu:   {model: keysight-e36100b, resource: "USB0::0x2A8D::0x1602::MY12345678::0::INSTR"}
  scope: {model: rigol-ds1000z, resource: "TCPIP0::192.168.1.20::INSTR"}
wiring:
  pin:PC0: la.0                 # net: instrument.channel
  rail:VBUS_VIN: psu.1          # the Nano Base's J16 input (board.json "power")
  pin:PB3: {to: scope.CH2, probe: 10}
  pin:PD1: [la.1, scope.CH1]    # one net, two instruments
  target: prog                  # the programmer, when there is one
limits:                         # tighten the board's own (4.5-5.25 V, 0.5 A; pins -0.3..3.6 V)
  rail:VBUS_VIN: {max_a: 0.1}
safety: {approval: arm, ramp_v_per_s: 5, ramp_step_v: 0.1, audit_log: audit.jsonl}
```

Net names are the board's own, as the web bench writes them (`tools/pp_web/bench.py`):
`pin:<pad>` for an MCU pad and `rail:<name>` for a rail. A pad that the board's device does not
have is an error, and so is an instrument channel wired twice. The probe attenuation is applied by
the bench, so analog values are always at the probe tip.
`playbooks/instruments/examples/sim-desk.yaml` is a complete bench that runs with nothing
attached.

`Bench.twin("<board>")` is the same object over the twin: every pad and rail is wired to it.

## 5. Safety

Real instruments can destroy boards, and on a customer's bench the agent works unattended. The
layer is `tools/bench/safety.py` and the output methods of `Bench`.

**What it guarantees while the process runs:**
- **Outputs are off unless armed.** Opening a bench turns every supply and source output off. Only
  `arm(net)` allows an output to be set or turned on, and arming leaves it off. `disarm(net)`
  turns it off. These all turn every output off: closing the bench, an exception leaving a
  `with Bench(...)` block or a session, and interpreter exit (`atexit`). The programmer counts as
  an output: program, reset, run and halt need `arm("target")`.
- **Limits.** A request outside the limits is refused before anything is sent. Limits come from:
  - the board: a `board.json` `"power"` block, `{"rails": {"VTG": {"min_v", "max_v", "max_a",
    "feed", "aliases", "source", ...}}, "pins": {...}, "mcu": {...}}`, with `source` naming the
    document, revision and table of every number. It comes from the kit page
    (`playbooks/kits/<id>.yaml`, `py -m tools.pp.new_board --power`; how to write one:
    `playbooks/onboard-board.md`, Phase 2 step 6). Every board has one: the rails a person can
    reach, the user guide's range and current for each rail that may be fed, and the MCU's
    absolute maximum pin voltage at the nominal VDD for `pin:*`. A rail with `"feed": false`
    (VBUS, a regulator's output, or one no document says may be fed) is never armed, whatever a
    bench file says. A rail whose range or current no document gives has no limit, so it cannot
    be armed until a bench file gives one. `aliases` are the web bench's names for the same net
    (`rail:3V3` on a Curiosity Nano is its VTG);
  - the bench file's `limits` (a net or a glob such as `pin:*`).

  When both give a bound, the tighter one wins. An output with no known limit cannot be armed.
- **Instrument-side protection.** Arming a supply programs its own over-voltage trip at the limit,
  and its over-current trip, when the model file has the commands (the E36100B does). These trips
  act even if this process dies.
- **Ramps.** With `ramp_v_per_s`, a supply moves in equal steps no larger than `ramp_step_v`, at no
  more than that slew rate. Turning a supply on starts it from 0 V.
- **Approval.** The `approval` policy is one of:
  - `none`: no approval (CI rigs);
  - `arm`: a person approves each arming. This is the default for bench files;
  - `every`: a person approves each change.

  The approval is a callback that receives a `Change`. The CLI asks on the terminal, and `--yes`
  means the person running it says yes in advance. The MCP tools ask through MCP elicitation. A
  client that cannot ask gets a refusal, never an approval.
- **Programmers.** A real programmer touches a board only as its bench entry says:
  ```yaml
  prog: {driver: pyocd, serial: ATML3203081800001234, target: pic32cm5164jh01100,
         allow: [program, reset, run], flash: [[0x1000, 0x80000]]}
  ```
  Without `serial` it does nothing; it checks that probe is the one connected; each action must
  be in `allow` (erase never is); and an image (ELF or Intel hex) is refused unless every byte lies
  in the part's program flash (the driver's knowledge of the part, narrowed by `flash`), so
  configuration words, fuses, lock bits, the user row and security bits are never written and a
  part cannot be locked from here. pyOCD runs with `auto_unlock` off and sector erase only, and for
  PIC32CM JH/MC parts re-checks the security bit, BOOTPROT and region locks first
  (`harness/silicon.py`); for another family it needs `protection_check: none`. pymcuprog erases
  flash pages only, never a chip erase, and always ends its session. IPECMD gets `-MP` (program
  memory) and never `-E`. These mirror `docs/silicon-harness.md` section 13.
- **Supplies that cannot limit current** (the Analog Discovery 2's V+/V-, a Joulescope, a PPK2):
  `set_current_limit` refuses unless the instrument's bench entry says `no_current_limit_ok: true`;
  the audit log records that the limit was not enforced.
- **Dry run.** `Session(bench, dry_run=True)` runs the plan on the twin, then walks the bench's
  steps through the safety layer without sending anything. Limits, wiring and arming are checked,
  and the audit log lists what would have been sent. A plan that the limits refuse fails on the
  twin first.
- **Audit log.** Every command sent to an instrument is recorded with its reply or error: SCPI
  lines, vendor API calls, command lines. So is every safety decision: armed, refused, approved,
  declined, all off. The log is JSON lines in memory, and in `safety.audit_log` when set.

**What it does not guarantee:**
- Nothing here survives a hard kill, a crash of Python itself, or a power cut on the host. Outputs
  then stay where they were; only the instrument's own trips and hardware interlocks act.
- It knows the wiring only from the bench file. A wrong file defeats it.
- It does not limit what the firmware does, or what a person does at the front panel.
- Limits are checked against the setpoints sent, not against what the board draws.

## 6. Sessions: twin vs. bench

A `Plan` lists the steps: supplies, firmware, the nets to capture and for how long, decodes,
measurements with tolerances, and how to align. `Session(bench).run(plan)` runs the plan on the
twin first, then on the bench, and compares the two results. On each backend the steps run in this
order:
1. arm and set the supplies;
2. arm the target and program it, held in reset;
3. start the captures;
4. run;
5. collect, decode, measure;
6. turn every output off, whatever happened.

A bench without a programmer captures what the board is already running, and the session notes
that. Plans are JSON or YAML (`Plan.from_json`), so the CLI and MCP can pass them.

The diff (`tools/bench/compare.py`):
- **Alignment.** `first_edge` (the default) treats the bench's first edge on a net and the twin's
  first edge in the same direction as the same instant. A line may come out of reset low on one
  side and already idle on the other. The other modes are `frame` (the first decoded frame),
  `trigger` (both captures were triggered) and `none`. Edges before the alignment point are not
  compared.
- **Edges.** Over the window both captures cover, each bench edge is paired with the twin's edge
  in the same direction nearest to it. The diff reports the timing error per edge (twin minus
  bench), and the edges that only one side has. The default tolerance is twice the sum of both
  resolutions, plus 2 % of a bit on a UART net.
- **Bits.** A UART net is also compared bit by bit with `saleae_export.compare_uart_edges`, which
  lines each side up on its own first start bit.
- **Frames.** Decoded frames are compared value by value, and flags count too. Only frames that
  lie wholly inside the overlap are compared, so a capture that started later is not a difference.
- **Measurements.** Measurements are compared within `abs_tol + rel_tol` plus both uncertainties.

`SessionResult.report()` is text for a person. `to_json()` gives the same result to an agent, with
`ok` and every number behind it. In the tests, a simulated analyzer plays the twin's own console
text:
- at the bit time the registers give, the result is MATCH: 0 of more than 500 bits differ, and
  edges agree within 40 ns;
- at a 6 % baud error, the result is DIFFER: bits and frames mismatch, edge errors exceed the
  tolerance, and the measured baud is out of tolerance.

## 7. Command line and MCP

```
py -m tools.bench drivers | models | discover [--sigrok-driver demo]
py -m tools.bench describe BENCH                     # BENCH: a bench file or twin:<board>
py -m tools.bench capture BENCH --net pin:PC0 --duration 0.05 [--firmware hello.elf] [--out c.json]
py -m tools.bench decode BENCH uart --line rx=pin:PC0 --set baud=115200 --duration 0.05
py -m tools.bench measure BENCH pin:PB3 frequency
py -m tools.bench supply BENCH rail:3V3 --volts 3.3 --amps 0.05 --on [--yes]
py -m tools.bench all-off BENCH
py -m tools.bench session BENCH plan.yaml [--dry-run]    # exit 1 when twin and bench differ
```

The MCP tools (`tools/pp_mcp/lab.py`) are `lab_instruments`, `lab_bench`, `lab_arm`, `lab_disarm`,
`lab_capture`, `lab_decode`, `lab_measure`, `lab_supply` and `lab_session`. A bench stays open
between calls, so armed outputs stay armed, until `lab_disarm(close=true)` or until the server
ends. The `bench_*` tools are a different thing: they drive the live twin workspace that the user
sees in VS Code.

## 8. Instrument families: the work list

The status column uses these words:
- **done**: a driver or model file and tests on a simulator;
- **planned**: not started;
- **model file**: should need only YAML on the generic SCPI driver.

| Family | API | What it gives | Status |
|---|---|---|---|
| Keysight E36100B supplies | SCPI (USB-TMC, LAN) | supply | **done** (model file) |
| Rigol DP800 (DP831A/DP832/DP832A), DP700 | SCPI | supply (OVP on arming) | **done** (model files; `{n}` selects the channel) |
| Siglent SPD3303X/X-E | SCPI | supply (CH1, CH2) | **done** (model file + status-bit driver) |
| OWON SPE | SCPI (USB serial) | supply (OVP on arming) | **done** (model file; settings read back) |
| R&S NGE100, NGL200/NGM200, NGP800 supplies | SCPI (`INST:NSEL n;:...`, `(@n)` lists) | supply | **done** (model files `rs-nge100`, `rs-ngl200`, `rs-ngp800`; chained templates, no code) |
| Tektronix PWS4000 supplies | SCPI (events read after `*ESR?`) | supply | **done** (model file `tek-pws4000`) |
| Keysight E36300 | SCPI | supply (three outputs, OVP and OCP on arming) | **done** (model file; coupled outputs refused) |
| Keysight E3631A, E3632A-E3634A, E3640A-E3649A | SCPI (GPIB, RS-232) | supply | **done** (model files; one-switch supplies on `scpi-ganged-supply`) |
| Keysight E36200, R&S HMC804x | SCPI | multi-channel supplies | planned: model file (`{n}` in the templates selects the channel) |
| RIGOL DS1000Z scopes | SCPI | scope, measure | **done** (Python + model file) |
| RIGOL MSO5000 / DHO800-900 | SCPI | scope, measure | **done** (model files on the DS1000Z driver); logic (MSO digital channels): planned |
| Keysight InfiniiVision 2000X/3000T/4000X | SCPI (`:WAVeform:PREamble?`, WORD/BYTE, POD bytes) | scope, logic (MSO), measure | **done** (Python + model file); decode in the scope (`:SBUS`): planned |
| Keysight InfiniiVision 1000X | SCPI | scope, measure | planned: its programmer's guide was not obtained |
| Tektronix MSO2/4/5/6, TBS2000 | SCPI (`WFMOutpre?`, `CURVe?`) | scope, logic, measure | **done** (scope; measure on the TBS; `tek-scope` driver + model files `tek-mso2`, `tek-mso456`, `tek-tbs2000`, `tek-tbs1000c`); logic (MSO digital channels) planned |
| Siglent SDS1000X-E / SDS2000X Plus / SDS800X HD | SCPI (its own waveform header) | scope, measure | **done** (Python drivers + model files) |
| R&S RTB2000 / RTM3000, MXO 4 | SCPI (`FORM REAL,32`, `CHAN:DATA:HEAD?`) | scope, logic, measure | **done** (scope; measure on RTB/RTM; `rs-scope` driver + model files `rs-rtb2000`, `rs-rtm3000`, `rs-mxo4`); logic planned |
| PicoScope 2000/3000/4000 | vendor SDK (picosdk C API, Python wrappers) | scope, logic (MSO), source | planned: Python driver |
| Digilent Analog Discovery 2/3, Digital Discovery | vendor SDK (WaveForms `dwf`) | scope, logic, waveform and pattern source, supply | **done** (Python + model files; ratings read from the device) |
| Saleae Logic 8 / Pro 8 / Pro 16 | gRPC (Logic 2 automation) | logic, decode | **done** (digital); analog channels as a scope: planned |
| sigrok analyzers (fx2lafw clones, DSLogic, ...) | sigrok-cli | logic, decode | **done** (logic, UART decode) |
| Rigol DM3058, Siglent SDM3045X / SDM3055 | SCPI | dmm | **done** (model files; ranges rounded up) |
| R&S HMC8012, Keithley DMM6500 (SCPI command set) | SCPI (`MEAS:...?`) | dmm | **done** (model files `rs-hmc8012`, `keithley-dmm6500`) |
| Keysight Truevolt 34460A/34461A/34465A/34470A | SCPI (`MEAS:VOLT:DC?`) | dmm | **done** (model file) |
| Keithley 2400/2450 SMU | SCPI or TSP | supply + measure | planned: Python for TSP |
| Rigol DG800, DG800 Pro, DG900 Pro | SCPI (`:SOUR1:APPL`) | source | **done** (model file, per-shape lines) |
| Siglent SDG1000X / SDG2000X | SCPI (`C1:BSWV ...`) | source | **done** (model file + read-back driver) |
| R&S HMF2525/HMF2550, Tektronix AFG31000 | SCPI | source | **done** (model files `rs-hmf2500`, `tek-afg31000`) |
| Keysight Trueform 33500B/33600A | SCPI | source | **done** (model file, per-shape lines) |
| Keysight B2900 SMUs | SCPI | supply + measure | planned: model file |
| Rigol DG1000Z, Rigol DG900 (not Pro) | SCPI | source | planned: model file |
| Joulescope JS110/JS220, Nordic PPK2 | `joulescope` package; PPK2 serial protocol | supply (switch / source), current capture (AnalogTrace in A), logic (PPK2) | **done** (Python + model files) |
| Rigol DL3000 electronic load | SCPI | needs a `load` capability | planned (vocabulary change) |
| MPLAB PICkit 4/5, ICD 4/5, Snap, EDBG/nEDBG | IPECMD or MDB; pyOCD (Arm CMSIS-DAP, reusing `harness/`); pymcuprog (AVR UPDI, PIC) | programmer | **done** (`mplab`, `pyocd`, `pymcuprog`) |
| SEGGER J-Link | pylink-square | programmer | **done** (`jlink`) |
| OpenOCD | OpenOCD's TCL port | programmer | planned |

## 9. What is verified, and what is not

- **Tested on simulators:**
  - pyvisa-sim devices for the SCPI pair, including refused settings and limit cases
    (`tools/bench/sim/scpi-pair.yaml`, `tests/bench/test_scpi_sim.py`);
  - pyvisa-sim devices for fifteen Rohde & Schwarz and Tektronix instruments, one per model
    file (`tools/bench/sim/rstek.yaml`, `tests/bench/test_rstek_sim.py`);
  - pyvisa-sim devices for the value brands: RIGOL MSO5104, DHO924S, DP832, DP711 (on a serial
    port), DM3058, DG832; Siglent SDS2104X Plus, SDS1104X-E, SPD3303X, SDM3055, SDG2042X; OWON
    SPE6103 (`tools/bench/sim/value-*.yaml`, `tests/bench/test_value_sim.py`). pyvisa-sim sends
    text, so the SDS2104X Plus descriptor is ASCII-safe (code_per_div 32, not 30); the Siglent
    decoding of real descriptors, negative codes and 12-bit words is tested on bytes;
  - pyvisa-sim devices for Keysight: MSO-X 3024T and DSO-X 2012A, 34465A and 34460A, 33522B and
    33511B, E36312A, E36311A and a coupled E36313A, E3631A (clean, one output left at 12 V, one
    tracking), E3646A, E3632A (`tools/bench/sim/keysight-*.yaml`,
    `tests/bench/test_keysight_*.py`). The scope sim holds one stopped acquisition and returns one
    data block for every source, so arming and waiting are not exercised;
  - Saleae's simulated Logic Pro 16 (the API path only: its data is noise);
  - sigrok's demo driver;
  - the twin on the AVR64EA48 Curiosity Nano hello, and its analog co-simulation (rcstep on the
    MC00 Curiosity Pro);
  - the twin on Renode against the twin on QEMU (MC00 blinky);
  - twin-vs-bench sessions against a simulated analyzer;
  - the `lab_*` tools over stdio, with an elicitation callback.
- **The vendor-SDK drivers** run against fakes of their SDKs (`tests/bench/fakes_sdk.py`,
  `tests/bench/test_sdk_drivers.py`): the dwf library at the ctypes level, the joulescope API, a
  serial port speaking the PPK2 protocol, and pyOCD, pymcuprog, IPECMD/MDB and pylink. Where an
  SDK is installed, a test checks the names and arguments the driver calls exist. None has met a
  real device. Digilent's manuals could not be read when the driver was written (their site
  refused the download), so its model files claim no ratings and the driver reads them from the
  device; the Digital Discovery's DIO numbering (DigitalOut 0 = DIO 24) is unverified. Unverified
  for `mplab`: IPECMD `-OL` with no other operation (run), and without it (held in reset).
- **Not verified on hardware:** no real supply, scope, analyzer or board has been through this
  layer yet. The command tables follow the cited manuals, but a real E36103B and DS1104Z have not
  answered them. The DS1000Z `PDUTy` unit is assumed to be a fraction (the guide does not say).
  The DS1054Z's bandwidth is not in the cited user's guide, so it is unknown here. The value
  brands have not met a real instrument either. Where their manuals are silent or disagree, the
  model files and drivers say so: the Siglent SDS time origin (the guide's text and example code
  differ on the delay's sign), the SDS1000X-E code rule (its guide says code - 255), the SDM3045X
  commands (taken from the SDM3055's manual), the SDS800X HD (newer than the guide read), the
  manufacturer field of the SDG and SDM `*IDN?` replies, and the DHO's WORD format (not used).
  The R&S and Tektronix files leave out what their manuals do not say, and assume a few things
  their headers name: the MXO 4's REAL,32 byte order and error query, the NGE100B and the 4
  Series MSO answering their siblings' commands, Tektronix's sample-time formula to one sample,
  and that an RTB2000/RTM3000 measurement place recomputes on a stopped acquisition.
  Keysight: no real Keysight instrument has answered these tables. Assumed, not read: the
  E36300's `OUTP:COUP:CHAN?` reply when nothing is coupled (`NONE`); the 34465A/34470A commands
  (checked against the 2013 guide, which covers the 34460A/61A, and the data sheet); the
  InfiniiVision 2000X guide read is v02.30 (2013) and may predate a scope's firmware. The serial
  ports of the older supplies also need DTR/DSR handshaking set in VISA.
- **Renode:** the twin runs there for run, console and pad levels. Not on Renode: probed-pad
  waveforms (serial lines cannot be captured or decoded from their pads), the circuit
  co-simulation, analog pads beyond ideal levels at step resolution.
- **Not built yet:** Saleae analog channels, multi-board bench files, `set_pattern` in the CLI and
  MCP tools.

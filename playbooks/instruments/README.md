# Adding an instrument

You can add an instrument without touching the core. Most SCPI instruments need only a **model
file**, a page of YAML. An instrument with quirks adds a small **driver**, a Python class. Both can
live in your own directory, a pip package, or a pack. This follows the way boards are data
(`tools/pp/kits.py`, `playbooks/kits/`). The design is in `docs/design/bench.md`.

## 0. What you need

- The instrument's **programming manual**. Every fact in a model file comes from it, and the file
  must cite it (title, document number, edition). A model file without a manual does not load.
  Data sheet facts (ratings, bandwidth) come from the data sheet or user's guide, also cited.
- Its connection: VISA (USB-TMC, LAN, GPIB, serial), a vendor SDK, or a program such as
  `sigrok-cli`.
- `pip install -r requirements-bench.txt` (PyVISA, pyvisa-py, pyvisa-sim, logic2-automation).
  These are optional extras: the core does not need them.

## 1. Is it already there?

```
py -m tools.bench drivers        # drivers, and where each comes from
py -m tools.bench models         # model files
py -m tools.bench discover       # what is connected; VISA instruments by *IDN?
```

If `discover` shows your instrument with a `model`, you are done: wire it in a bench file (step 4).

## 2. A SCPI instrument: write a model file

Copy `tools/bench/models/keysight-e36100b.yaml` (a supply) and edit it. Put the new file in
`~/.pp/bench/models/` for yourself, or in `tools/bench/models/` to contribute it.

```yaml
schema: pp-instrument/1
id: acme-ps3000                  # unique; what bench files name
name: ACME PS3000 bench supply
manufacturer: ACME
driver: scpi                     # the generic driver reads the table below
manual:
  - {title: "PS3000 Programming Manual", document: "PS3-PM-01", edition: "Rev C, 2025",
     used: "SOURce and MEASure subsystems, Error Queue (ch. 4)"}
idn:                             # regular expressions on the *IDN? fields
  manufacturer: "ACME.*"
  model: "PS30[0-9]0"
capabilities: [supply]
channels:
  - {id: "1", capability: supply, max_v: 30, max_a: 3, readback_uncertainty_v: 0.01}
variants:                        # per model number (regex, first match): what differs
  "PS3010": {channels: {"supply:1": {max_v: 10, max_a: 5}}}
  # "PS3001": {channels: {"supply:2": null}}   # null: this model lacks the channel
scpi:
  write_termination: "\n"
  read_termination: "\n"
  init: ["*CLS"]                 # never anything that changes an output
  error_query: "SYST:ERR?"
  no_error: '^\+?0,'
  check_errors: true             # read the error queue after every write
  commands:                      # Python format strings
    set_voltage: "VOLT {volts:.3f}"
    set_current_limit: "CURR {amps:.3f}"
    output_on: "OUTP 1"
    output_off: "OUTP 0"
    output_query: "OUTP?"
    measure_voltage: "MEAS:VOLT?"
    measure_current: "MEAS:CURR?"
    set_ovp: "VOLT:PROT {volts:.3f}"   # optional: the instrument's own trips
    ovp_on: "VOLT:PROT:STAT ON"
    ocp_on: "CURR:PROT:STAT ON"
```

Template fields are `{channel}` (the channel's name), `{n}` (its number: `CH2` gives 2), and the
call's own arguments. The keys each capability uses:

| Capability | Keys |
|---|---|
| supply | `set_voltage {volts}`, `set_current_limit {amps}`, `output_on`, `output_off`, `output_query`, `measure_voltage`, `measure_current`; optional `set_ovp {volts}`, `ovp_on`, `ocp_on`, `ocp_off` |
| measure | a `measure:` table: quantity -> query (`vmax: ":MEAS:ITEM? VMAX,CHAN{n}"`); `invalid_value` if the instrument has one |
| dmm | a `read:` table: quantity -> query, with `{range}` (`AUTO` or a number); `invalid_value` (an overload reading) |
| source | `set_waveform` with `{shape}`, `{frequency_hz}`, `{amplitude_vpp}`, `{offset_v}`, `{duty_pct}`; a `shapes:` map (sine -> `SIN`...); `source_on`, `source_off`, `source_query` |

A template may chain commands with `;` when
the instrument takes compound messages (IEEE 488.2), as a multi-channel supply does to select its
channel first: `"INST:NSEL {n};:VOLT {volts:.3f}"`. The error check after the write then covers
both.

More the table can say, when an instrument needs it:
- **A list of lines.** Any command key may be a list, sent in order:
  `output_on: [":OUTP:LOAD INF", ":OUTP ON"]`.
- **One shape, its own command.** `set_waveform_square`, `set_waveform_dc`, ... win over the shared
  `set_waveform` (which then needs no `shapes:` entry for that shape). Templates may also name
  `{high_v}` and `{low_v}`.
- **ON/OFF replies.** `output_query` and `source_query` may answer ON/OFF or a number. A reply with
  more in it takes `on_reply`, a regular expression whose group 1 is the state
  (`'OUTP (ON|OFF)'` for `C1:OUTP ON,LOAD,HZ`).
- **Read and measure entries with setup.** A `read:` or `measure:` entry may be a mapping instead of
  one query: `setup` (lines sent first), `auto` (lines when no range is asked), `range` (lines with
  `{range}` and `{index}`), `ranges` (full-scale values, ascending; the smallest that holds the
  request is used, so a range is never rounded down into an overload) and `query`. A plain query
  may use `{range}` (`AUTO` or the chosen full scale). `invalid_value` also marks a DMM's overload.
- **No error queue.** `verify:` maps `set_voltage`, `set_current_limit` or `set_ovp` to a query
  that reads the setting back; a value that does not come back (within `verify_rel`, default
  0.1 %, or `verify_abs`, default 1 mV or mA) raises an error.
- **Serial ports.** `serial: {baud_rate: 9600, data_bits: 8, stop_bits: 1, parity: none}` for an
  `ASRL` resource; a bench file entry's own `baud_rate` (and the others) win.
- **Settings that must hold.** `require:` a list of `{query, match, why, models}`: settings the
  bench needs before it uses the instrument (a supply whose outputs are coupled, so that one turns
  on with another). Opening checks each (`match` is a regular expression on the reply; `models`
  limits it to some model numbers) and refuses the instrument if one does not hold. It never
  changes the setting itself.
- **Variants.** A variant can drop a channel the family has: `"33511B": {channels:
  {"source:2": null}}`. Every variant whose pattern matches the model number applies, in file
  order, so one entry can say how many channels a model has and another its bandwidth.

Two rules:
- `init` must not change an output. Opening a bench turns outputs off itself.
- With `check_errors`, a setting the instrument refuses raises an error. The bench never assumes a
  refused setting was applied. An instrument without an error queue reads its settings back
  (`verify:`), or its driver does. A query the instrument refuses (no reply) raises with the
  error queue's entries.

## 3. An instrument that needs code: write a driver

A driver is a subclass of `Instrument` and of the interfaces for its capabilities
(`tools/bench/capabilities.py`). It needs a `driver` name and must implement every method of
those interfaces, in the units their docstrings give.
- A SCPI instrument with one awkward part subclasses `ScpiInstrument` and keeps the rest in its
  model file. `tools/bench/drivers/rigol_ds1000z.py` is the example: its waveform comes back as a
  binary block that a preamble scales.
- An instrument with a vendor SDK derives from `Instrument` directly. See `drivers/saleae.py`.

```python
from tools.bench.capabilities import Instrument, LogicAnalyzer, InstrumentError
from tools.bench.results import DigitalTrace

class AcmeLogic(Instrument, LogicAnalyzer):
    driver = "acme-logic"
    description = "ACME LA-16 through its SDK"

    def open(self):                      # connect; change no output
        ...
        self.log("api", "connect")       # every command goes to the audit log
        self.is_open = True

    def channels(self, capability):
        return [str(i) for i in range(16)]

    def start_logic(self, channels, *, duration_s, sample_rate_hz=None,
                    threshold_v=None, trigger=None):
        ...                              # arm, return at once

    def fetch_logic(self, timeout_s=60.0):
        ...                              # wait; seconds from the capture's start
        return {ch: DigitalTrace(initial, edges, 0.0, duration_s,
                                 resolution_s=1 / rate) for ch in ...}
```

Rules for drivers:
- Log every command with `self.log(kind, command, response=..., error=...)`.
- Raise `Unsupported` for a capability that one channel or quantity lacks. The bench then falls
  back. Raise `InstrumentError` for a failure.
- Report times in seconds and values in SI units, with the probe applied (analog values are at the
  probe tip).
- An output driver must turn its outputs off in `all_off()`. The default implementation calls
  `set_supply_output` and `set_source_output` for every output channel.

A driver on a vendor SDK (see `drivers/digilent.py`, `joulescope.py`, `ppk2.py`):
- Import the SDK only when the instrument opens, through `drivers/sdk.py`'s `need()`, so a
  missing SDK is an `InstrumentError` with its install line and never breaks the registry or the
  tests. Take the SDK object as a constructor argument too, so tests can hand in a fake.
- `open()` must not change an output. If the SDK's open applies defaults (Joulescope's would
  connect the board), ask it not to.
- Ask the device for its ranges when the SDK can tell you, and refuse a request outside them
  before sending it. Claim a rating in the model file only with the manual cited.
- A supply that cannot limit current calls `drivers/sdk.no_current_limit()`.
- A class-level `discover()` (a static method returning dicts) makes
  `py -m tools.bench discover --sdk` list your devices. It must only list.

A programmer derives from `drivers/programmer.GuardedProgrammer`, which holds the bench-file
permission (`serial`, `allow`, `flash`), the image check (ELF or Intel hex, only program flash)
and the refusal to erase. It implements `_probes()`, optionally `_device_flash()`, and calls
`self.permit(action)` and `self.check_image(image)` before touching the target. Follow
`docs/silicon-harness.md` section 13: never chip erase, never the user row, fuses or security
bits, never unlock a part.

Where the file goes:
- **Yourself:** `~/.pp/bench/drivers/acme.py`. It is loaded by path.
- **A package:** add an entry point:
  ```toml
  [project.entry-points."peripheral_pretender.bench_drivers"]
  acme-logic = "acme_pp.driver:AcmeLogic"
  ```
- **Contributing:** add the class to `tools/bench/drivers/` and to `registry.BUILTIN`.

## 4. Wire it on a bench file

```yaml
schema: pp-bench/1
board: ev66e56a
instruments:
  psu: {model: acme-ps3000, resource: "USB0::0x1234::0x5678::SN1::0::INSTR"}
wiring:
  rail:VBUS_VIN: psu.1          # the Nano Base's J16 input
limits:
  rail:VBUS_VIN: {max_a: 0.1}   # tightens the board's 4.5-5.25 V, 0.5 A
safety: {approval: arm, ramp_v_per_s: 5}
```

Nets are the board's (`pin:<pad>`, `rail:<name>`), as the web bench names them. A board's
board.json `"power"` block gives the limits of its rails and pins, from its user guide and data
sheet (`playbooks/onboard-board.md`, Phase 2 step 6); a bench file's `limits` can only tighten them. Give limits for
any other output net: an output without a known limit cannot be armed, and a rail the board marks
`feed: false` (VBUS, a regulator's output) is never driven.
`playbooks/instruments/examples/sim-desk.yaml` is a whole bench that runs with nothing attached.

## 5. Test it without the instrument

- **SCPI:** describe the instrument for pyvisa-sim, as `tools/bench/sim/scpi-pair.yaml` does
  (dialogues for queries, properties with `specs` for range checks, an `error_queue`). Then open
  it with `visa_backend: "<file>@sim"`. Test what it accepts and what it refuses, as
  `tests/bench/test_scpi_sim.py` does:
  - the instrument's own refusal surfaces as an `InstrumentError`;
  - an over-limit request is refused before anything is sent.

  pyvisa-sim splits a message at `;` by default. For chained templates give the device
  `delimiter: ""` and a property per channel whose setter is the whole message, as
  `tools/bench/sim/rstek.yaml` does. Its responses are UTF-8 text with trailing spaces stripped,
  so a binary block must be printable ASCII that does not end in a space.
- **Other drivers:** test against the vendor's simulator if there is one, as Logic 2 has simulated
  devices. Otherwise, inject a transport or a fake SDK object: `tests/bench/fakes_sdk.py` has
  fakes for the dwf library (at the ctypes level), the joulescope API, a PPK2 serial port,
  pyOCD, pymcuprog, IPECMD/MDB and pylink. Test the refusals as well as the happy path: no
  output on open, all off on close and on error, limits refused before anything is sent.
- Then on the instrument itself:
  - `py -m tools.bench describe <bench>` must identify it;
  - `py -m tools.bench all-off <bench>` must turn its outputs off;
  - read the audit log (`safety.audit_log`) to check each command against the manual.

## 6. Hand back

- **Model files:** cite the manual and its edition. Add the instrument to the work list in
  `docs/design/bench.md`, section 8.
- **Drivers:** add a test that needs no hardware, and say what is not verified on the real
  instrument.
- If this playbook fell short anywhere, fix it.

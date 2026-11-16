# Saleae Logic 2 `.sal` format, digital channels (2026-11-10)

Logic 2 cannot import data. Its only way in is its own capture file, `.sal`. `tools/instruments/sal.py` writes
those files so the twin's pad waveforms open in Logic as ordinary captures, with Logic's UI, analyzers and
exports. The format is private to Saleae and may change in any release. The project owner chose this route
knowing that.

**Logic versions checked:** 2.4.48 (Windows, commit ac822d14) with `logic2-automation` 1.0.11 (API 1.0.0).

**Method, black-box only.** We captured with Logic's simulated devices (Logic Pro 16 F4241, Logic Pro 8 F4244)
at 6.25, 50 and 500 MHz, on 1, 2, 3 and 16 channels, for 0.1 s to 1 s. Each capture was saved as `.sal` and also
exported through the automation API as binary (the documented export: version 0, digital) and as CSV. The
API's raw binary export is version 0 only, and the API has no VCD export. That gave matched pairs: every byte of
the `.sal` against Logic's own list of transitions. Hypotheses were then tested by writing `.sal` files by hand,
loading them with `Manager.load_capture`, exporting them, and reading the errors Logic returns. Nothing of
Logic's executables or JavaScript was read, disassembled or debugged.

**How sure each part is:**
- *Known*: decoded and matched against Logic's export on every channel of every capture (25 channels,
  10 000+ runs), and also written by us and read back correctly by Logic.
- *Observed*: what Logic does with a variation we wrote.
- *Guess*: unexplained, or a meaning we named.

## Container

A ZIP (deflate), with:

| entry | content |
|---|---|
| `meta.json` | session metadata (below) |
| `digital-<n>.bin` | one per enabled digital channel `n` (device channel number) |
| `trigger-store.bin` | 32 bytes; *observed*: **required** (without it, load fails "File not found") |
| `analog-<n>.bin` | analog channels: not decoded here |

The ZIP has no comment and no extra fields. Logic's own app version appears **nowhere** in the file. The only
version marks are `meta.json`'s `"version": 22` and each `.bin` header's version 4.

## `digital-<n>.bin`

Little-endian and packed (fields are not aligned):

| off | type | value | status |
|---|---|---|---|
| 0x00 | 8 bytes | `<SALEAE>` | known |
| 0x08 | u32 | 4: format version | known (the same in trigger-store.bin) |
| 0x0C | u32 | 100: a digital channel (trigger-store.bin: 103) | known |
| 0x10 | u8 | 1 | guess: "data valid". *Observed*: 0 makes the load time out ("waiting for loaded channel data"); 2 loads, and Logic writes 1 back |
| 0x11 | f64 | sample rate, Hz | known |
| 0x19 | u64 | capture start, Unix ms | known: equals `meta.captureStartTime.unixTimeMilliseconds` |
| 0x21 | f64 | the start's fractional ms | known: equals `fractionalMilliseconds` (Logic writes 4 decimals) |
| 0x29 | u16 | 0 | guess. *Observed*: 1 loads but leaves "no available data to export" |
| 0x2B | u64 | number of chunks | known |
| 0x33 | chunks | | |

**Chunk:** `u64 start` (sample), `u64 end` (sample), `u16 level` (the level from `start`), `u64 n` (data bytes),
then `n` bytes of run lengths. Known.

- Each run is the number of samples the level holds. Every run boundary is a transition, except the last run of
  the last chunk, which ends the capture. The first chunk starts at sample 0.
- Logic ends each chunk on a transition. The next chunk starts at that sample with the level after the
  transition. Logic's chunks hold about 100 to 200 runs (one per device buffer, *guess*). *Observed*: any count
  loads, including 200 000 runs in one chunk. A boundary in the middle of a run also loads, and on save Logic
  moves the boundary to a transition.
- *Observed*: `end` is not trusted. Logic recomputes it from the runs and writes the corrected value when it
  saves.

**Run length:** stored as length - 1, in a variable-length code. Known; Logic itself writes values under 64 as
one byte.
- First byte: bit 6 (0x40) means more bytes follow. Bits 5..0 hold the most significant value bits. Bit 7 has
  always been 0 (meaning unknown).
- Each following byte holds 7 value bits, most significant group first. Bit 7 (0x80) is set on every following
  byte except the last.
- Logic uses the shortest form: under 64 → `vv`; under 2^13 → `0x40|v>>7, v&0x7F`; under 2^20 → 3 bytes; and so on.
  Examples from Logic's files: 0x7A → `40 7a`, 0x1ED9 → `7d 59`, 0x3D3D → `40 fa 3d`, 0x6572 → `41 ca 72`.
  Runs of 300 000 000 samples load correctly.

**The "rendering metadata" from the forum thread** (discuss.saleae.com/t/utilities-for-sal-files/725) is
not present in 2.4.48's digital .bin files. Every byte of every file decodes as header plus chunks, and
nothing is left over (25 channels, 6.25 to 500 MHz). That includes dense data: 200 000 runs of 1 to 3
samples, written by us, loaded and re-saved by Logic. Logic adds no summary to it. If summaries exist, Logic
rebuilds them at load time. Whatever the staff comment described, it is either from an older format version
or not in these files.

## Time

- The start time in each .bin header must equal `meta.captureStartTime`. *Observed*: if they differ, Logic
  shifts the channel by the difference. A 0.3104 ms mismatch moved every edge by 15 520 samples at 50 MHz.
- The capture ends at the end of the **shortest** channel. *Observed*: the other channels are cut there, and
  the export keeps the run that contains the cut. So every channel must end on the same sample.
- The export's time 0 is sample 0 (`timeManager.t0 = startOfCapture`). Export times are `sample / rate`.
- *Observed*: any whole-number sample rate loads, including ones the device lacks: 1 GHz and 12 345 678 Hz were
  tried. `sal.py` defaults to 1 GHz for the twin, whose recorder counts virtual ns.

## `trigger-store.bin`

`<SALEAE>`, u32 4, u32 103, then u8 1 and 15 zero bytes, for captures without a trigger. *Guess*: a list of
trigger events, empty here. `sal.py` writes Logic's bytes unchanged.

## `meta.json`

`{"version": 22, "data": {...}, "binData": [...]}`.

- `version`: the schema version. *Observed*: 21 is upgraded on load. 23 fails: "Cannot upgrade from version 23
  to 22". So a newer Logic has probably raised it, and 2.4.48 refuses files from a newer Logic.
- `binData[]`: `{dataId: {value: "<deviceId>/digital/<n>"}, category: "legacy", type: "Digital",
  deviceChannel: n, file: "./digital-<n>.bin"}`. This list, not `legacySettings`, is what tells Logic which
  channels exist. Without an entry, the export says "digital channel that does not exist". When Logic saves,
  it rewrites `dataId` as `LogicPro16/Digital/<n>`.
- `data`: *observed*, Logic validates the schema ("Invalid schema"). Removing any one of these keys fails:
  `renderViewState`, `timingMarkers`, `measurements`, `highLevelAnalyzers`, `analyzers`, `rowsSettings`,
  `captureSettings`, `digitalTriggerTime`, `name`, `dataTable`, and every key of `legacyDevice` (`deviceId`, `name`,
  `deviceType`, `isSimulation`, `capabilities`). The same holds for `legacySettings`' `enabledChannels`,
  `sampleRate` and `glitchFilter`.
  - Without `captureStartTime`, the load fails: "Cannot set undefined capture start time".
  - Without `legacyDevice` or `legacySettings`: "missing device in persisted data".
  - Optional: `analyzerTrigger`, `timeManager`, `captureNotes`, `legacySettings.digitalThreshold`.
  - Logic tolerates unknown keys and drops them when it saves.
- `legacyDevice.deviceType` must name a device that has the channels used. `"LogicPro16"` gives 16; channel 20
  fails with "Channel manager must exist". `name` and `deviceId` are free text: `sal.py` writes "Peripheral
  Pretender twin" and `pp-twin`.
- `rowsSettings`: the channel rows (`name` is the label Logic shows). An empty list loads, and Logic fills in
  defaults. `sal.py` writes one row per channel, named after the pad.
- `captureNotes`: kept by Logic and shown in the UI. `sal.py` uses it to say which writer made the file and which
  format it follows.
- `renderViewState.timeScaleSeconds`: the visible span. *Guess*. `sal.py` sets it to the whole capture.

## What `sal.py` does about versions

`LOGIC_CHECKED = ("2.4.48",)`. `write_sal(..., logic_version=...)` and `check_logic_version()` warn with
`SalVersionWarning` on any other Logic version, or raise when `strict=True`. The live test passes in Logic's
`get_app_info().app_version`. `read_sal()` warns on a meta version other than 22, and refuses any .bin that is
not version 4, type 100.

## Tests (`tests/test_sal.py`)

- Unit tests run everywhere, against `tests/assets/saleae/logic-2.4.48-pro8.sal`: a 50 MHz capture that Logic
  2.4.48 wrote from a simulated Logic Pro 8, channels 2 and 5, saved together with Logic's own binary export of
  the same capture.
  - `read_sal` must equal Logic's export.
  - Given Logic's chunk boundaries, the writer must reproduce Logic's .bin byte for byte.
  - The `meta.json` key tree must equal Logic's.
  - Also covered: round trips, edge cases, the VCD and Store helpers, and the version pin.
- Live tests run when Logic is listening on 10430 and are skipped otherwise. They write a capture, load it,
  export it and compare edge for edge.
  - Logic's Async Serial analyzer must decode `hello 1\r\n` at 115200 baud. The capture is saved again by Logic
    and must read back the same.
  - At scale: 1 000 000 edges over five channels at 1 GHz, plus 1 800 UART bytes. 1.5 MB file, written in
    0.7 s, loaded, exported and compared in 0.8 s.

## Not done / unknown

- Analog channels (`analog-<n>.bin`).
- The meaning of header byte 0x10, of the u16 at 0x29, and of the first byte's bit 7.
- Pre-configured analyzers in `meta.json` (`analyzers`). Add them through the API instead.
- Captures from real hardware: only simulated devices were captured. The format did not vary between devices
  or sample rates.
- Logic's rendering of our files was not looked at by eye. Load, analyzers, export and re-save all work
  through the API.

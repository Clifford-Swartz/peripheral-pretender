# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Saleae Logic 2 captures (.sal) from plain edge lists.

Logic 2 has no import feature, so the twin's pad waveforms reach it as
ordinary .sal capture files, which open in Logic like any capture: its UI,
its analyzers, its exports. The .sal format is private to Saleae and may
change; this module writes the format as Logic 2.4.48 writes it, decoded
black-box from files Logic wrote and checked by loading the result back into
Logic (docs/research/saleae-sal-format.md). Digital channels only.

  write_sal("out.sal", {"TX": (1, [t0, t1, ...]), "PA05": (0, [...])},
            sample_rate=1_000_000_000)

A channel is (initial level, transition times in seconds from the capture
start); every transition toggles the level. read_sal() reads the same back,
from our files and from Logic's. Helpers: write_sal_from_vcd() for a VCD,
channels_from_store() / write_sal_from_store() for the twin recorder's Store
(tools/pp/trace.py).

  py -m tools.instruments.sal vcd IN.vcd OUT.sal [--rate HZ]
  py -m tools.instruments.sal trace REC.bin OUT.sal --pads PC0,PC1 [--rate HZ]
  py -m tools.instruments.sal dump IN.sal
"""

from __future__ import annotations

import argparse
import json
import math
import re
import struct
import sys
import time
import uuid
import warnings
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

# -- what was checked ------------------------------------------------------

# Logic 2 releases whose .sal files this module's format was checked against
# (files written by Logic decoded, files written here loaded back by Logic).
LOGIC_CHECKED = ("2.4.48",)
META_VERSION = 22           # meta.json "version": Logic 2.4.48's schema
BIN_VERSION = 4             # every .bin header's version
TYPE_DIGITAL = 100          # .bin type: one digital channel
TYPE_TRIGGER = 103          # .bin type: trigger-store.bin
MAX_CHANNELS = 16           # a Logic Pro 16: Logic refuses channels it lacks
MAGIC = b"<SALEAE>"
RUNS_PER_CHUNK = 4096       # Logic writes ~100-200; any count loads

_HEAD = struct.Struct("<8sIIBdQdHQ")    # magic .. chunk count
_CHUNK = struct.Struct("<QQHQ")         # start, end, level, data bytes
# trigger-store.bin as Logic writes it for a capture without a trigger
_TRIGGER_STORE = (MAGIC + struct.pack("<II", BIN_VERSION, TYPE_TRIGGER)
                  + bytes([1]) + bytes(15))
WRITER = "Peripheral Pretender tools/instruments/sal.py"


class SalError(ValueError):
    """A .sal this module cannot write or read"""


class SalVersionWarning(UserWarning):
    """Logic is a version this module has not been checked against"""


def check_logic_version(version: str | None, strict: bool = False) -> bool:
    """True if @version is a Logic 2 release the format was checked against.
    Otherwise warn (SalVersionWarning), or raise SalError if @strict."""
    if version is None or version in LOGIC_CHECKED:
        return True
    msg = (f"Logic {version}: the .sal format was checked against Logic "
           f"{', '.join(LOGIC_CHECKED)} only (meta v{META_VERSION}, bin "
           f"v{BIN_VERSION}); load the file in Logic and check it")
    if strict:
        raise SalError(msg)
    warnings.warn(msg, SalVersionWarning, stacklevel=2)
    return False


# -- run lengths -----------------------------------------------------------

def encode_run(v: int) -> bytes:
    """One run length minus one. A first byte of 6 value bits, 0x40 set if
    7-bit groups follow (most significant first, 0x80 on all but the last).
    Minimal: Logic writes a value under 64 as one byte."""
    if v < 0:
        raise SalError(f"run length {v + 1} < 1")
    if v < 0x40:
        return bytes([v])
    k = 1
    while v >> (7 * k) >= 0x40:
        k += 1
    out = bytearray([0x40 | (v >> (7 * k))])
    for i in range(k - 1, -1, -1):
        out.append(((v >> (7 * i)) & 0x7F) | (0x80 if i else 0))
    return bytes(out)


def decode_runs(data: bytes) -> list[int]:
    """The run lengths (in samples) in a chunk's data"""
    out, i, n = [], 0, len(data)
    while i < n:
        b = data[i]
        i += 1
        v = b & 0x3F
        if b & 0x40:
            while True:
                if i >= n:
                    raise SalError("run length cut short")
                c = data[i]
                i += 1
                v = (v << 7) | (c & 0x7F)
                if not c & 0x80:
                    break
        out.append(v + 1)
    return out


# -- one channel's .bin ----------------------------------------------------

def _split_start(start_time: float | tuple[int, float]) -> tuple[int, float]:
    if isinstance(start_time, tuple):
        return int(start_time[0]), float(start_time[1])
    ms = start_time * 1000.0
    whole = math.floor(ms)
    frac = round(ms - whole, 4)             # Logic writes 4 decimals
    return (int(whole) + 1, 0.0) if frac >= 1.0 else (int(whole), frac)


def digital_bin(initial: int, transitions: list[int], end: int,
                sample_rate: int, start: tuple[int, float],
                runs_per_chunk: int = RUNS_PER_CHUNK,
                chunk_ends: list[int] | None = None) -> bytes:
    """One digital channel's .bin: @transitions are strictly increasing
    sample numbers in (0, @end). Chunks end on a transition (the last one on
    @end), as Logic writes them; @chunk_ends picks those transitions."""
    bounds = list(transitions) + [end]
    if chunk_ends is None:
        cuts = list(range(runs_per_chunk - 1, len(bounds) - 1, runs_per_chunk))
    else:
        index = {s: i for i, s in enumerate(transitions)}
        try:
            cuts = [index[s] for s in chunk_ends if s != end]
        except KeyError as e:
            raise SalError(f"chunk end {e} is not a transition") from None
    cuts.append(len(bounds) - 1)
    chunks, s0, i0, level = [], 0, 0, initial & 1
    for i1 in cuts:
        data = bytearray()
        prev = s0
        for s in bounds[i0:i1 + 1]:
            data += encode_run(s - prev - 1)
            prev = s
        chunks.append(_CHUNK.pack(s0, prev, level, len(data)) + bytes(data))
        level ^= (i1 + 1 - i0) & 1
        s0, i0 = prev, i1 + 1
    head = _HEAD.pack(MAGIC, BIN_VERSION, TYPE_DIGITAL, 1, float(sample_rate),
                      start[0], start[1], 0, len(chunks))
    return head + b"".join(chunks)


@dataclass
class DigitalBin:
    sample_rate: float
    start: tuple[int, float]           # unix ms, fractional ms
    initial: int
    transitions: list[int]             # sample numbers
    end: int                           # the last sample
    chunk_ends: list[int] = field(default_factory=list)


def parse_digital_bin(data: bytes) -> DigitalBin:
    if len(data) < _HEAD.size or data[:8] != MAGIC:
        raise SalError("not a Saleae .bin")
    (_, ver, typ, _flag, rate, ms, frac, _u16, nchunks) = _HEAD.unpack_from(data)
    if ver != BIN_VERSION or typ != TYPE_DIGITAL:
        raise SalError(f".bin version {ver} type {typ}: only version "
                       f"{BIN_VERSION} type {TYPE_DIGITAL} (digital) is known")
    off = _HEAD.size
    trans, ends, initial, s = [], [], None, 0
    for _ in range(nchunks):
        start, end, level, n = _CHUNK.unpack_from(data, off)
        off += _CHUNK.size
        runs = decode_runs(data[off:off + n])
        off += n
        if initial is None:
            initial = level
        s = start
        for r in runs:
            s += r
            trans.append(s)
        ends.append(s)
    if not trans:
        raise SalError("a digital .bin without runs")
    end = trans.pop()                   # the last run ends the capture
    return DigitalBin(rate, (ms, frac), initial or 0, trans, end, ends)


# -- meta.json -------------------------------------------------------------

_RATES = (500_000_000, 250_000_000, 125_000_000, 100_000_000, 50_000_000,
          25_000_000, 20_000_000, 12_500_000, 10_000_000, 6_250_000,
          5_000_000, 4_000_000, 2_500_000, 2_000_000, 1_000_000)
DEVICE_ID = "pp-twin"


def _device(name: str) -> dict:
    caps = []
    for i in range(MAX_CHANNELS):
        caps += [{"type": "Digital", "index": i, "capability": "Toggleable"},
                 {"type": "Analog", "index": i, "capability": "Toggleable"}]
    return {"deviceId": DEVICE_ID, "name": name, "deviceType": "LogicPro16",
            "isSimulation": True, "capabilities": {
                "channelCapabilities": caps,
                "sampleRateOptions": [{"digital": r} for r in _RATES],
                "digitalThresholdOptions": [{"description": d} for d in
                                            ("1.2 Volts", "1.8 Volts",
                                             "3.3+ Volts")],
                "isPhysicalDevice": False}}


def _channel(i: int) -> dict:
    return {"category": "legacy", "type": "Digital", "deviceChannel": i}


def build_meta(names: list[str], sample_rate: int, seconds: float,
               start: tuple[int, float], session: str, notes: str,
               device_name: str) -> dict:
    """meta.json for digital channels 0..len(@names)-1. Logic's schema
    check wants every one of these keys (docs/research/saleae-sal-format.md)."""
    chans = range(len(names))
    trigger = {
        "eventChannel": _channel(0), "triggerSourceGeneration": 0,
        "scopeEventType": "Rising", "scopeThreshold": 1,
        "scopeHysteresisPercentage": 0.02, "digitalEventType": "Rising",
        "digitalLinkedChannels": [], "digitalLegacyPostTriggerBufferSeconds": 1,
        "mode": "Auto", "holdOffSeconds": 0.001,
        "pulseDuration": {"min": 0.001, "max": 0.01},
        "realTriggerTimeoutViewRatio": 4, "minRealTriggerTimeoutSeconds": 1,
        "autoTriggerTimeoutViewRatio": 2}
    column = {"isActive": True, "isDefault": True, "excludeFromSearch": True}
    data = {
        "renderViewState": {"type": "PanAndZoom", "leftEdgeTimeSec": 0,
                            "timeScaleSeconds": seconds},
        "captureStartTime": {"unixTimeMilliseconds": start[0],
                             "fractionalMilliseconds": start[1]},
        "timingMarkers": {"markers": {}, "pairs": {}},
        "measurements": [],
        "highLevelAnalyzers": [],
        "analyzers": [],
        "rowsSettings": [{"id": str(uuid.uuid4()), "height": 100,
                          "isMarkedHidden": False, "type": "channel",
                          "name": names[i], "channel": _channel(i)}
                         for i in chans],
        "captureSettings": {
            "bufferSizeMb": 3072,
            "timerModeSettings": {"stopAfterSeconds": seconds},
            "commonCaptureSettings": {"trimAfterCapture": False,
                                      "trimTimeSeconds": 0},
            "triggerSettings": trigger, "captureMode": "Timer",
            "captureTriggerType": "Signal"},
        "legacyDevice": _device(device_name),
        "legacySettings": {
            "enabledChannels": [{"type": "Digital", "index": i} for i in chans],
            "sampleRate": {"digital": sample_rate},
            "digitalThreshold": {"description": "3.3+ Volts"},
            "glitchFilter": {"enabled": False, "channels": []}},
        "digitalTriggerTime": -1,
        "name": session,
        "dataTable": {"columns": {
            "analyzerIdentifier": {**column, "width": 18,
                                   "baseKey": "analyzerIdentifier"},
            "frameType": {**column, "width": 75, "baseKey": "frameType",
                          "excludeFromSearch": False},
            "start": {**column, "width": 110, "baseKey": "start"},
            "duration": {**column, "width": 80, "baseKey": "duration"}}},
        "analyzerTrigger": {"settings": {"searchQuery": "",
                                         "holdoffSeconds": 0.2}},
        "timeManager": {"t0": {"type": "startOfCapture"}},
        "captureNotes": notes,
    }
    bins = [{"dataId": {"value": f"{DEVICE_ID}/digital/{i}"},
             "category": "legacy", "type": "Digital", "deviceChannel": i,
             "file": f"./digital-{i}.bin"} for i in chans]
    return {"version": META_VERSION, "data": data, "binData": bins}


# -- writing ---------------------------------------------------------------

@dataclass
class WriteReport:
    path: Path
    sample_rate: int
    end: int                                   # samples in the capture
    edges: dict[str, int] = field(default_factory=dict)
    merged: dict[str, int] = field(default_factory=dict)   # sub-sample pulses
    outside: dict[str, int] = field(default_factory=dict)  # past the end


def to_samples(initial: int, times: list[float], rate: int,
               end: int | None = None) -> tuple[int, list[int], int, int]:
    """(initial level, transition samples, merged, outside): times round to
    the nearest sample; two toggles on one sample cancel (a pulse shorter
    than a sample, "merged"); toggles at or before sample 0 fold into the
    initial level; toggles at or after @end are dropped ("outside")."""
    level, out, merged, outside = initial & 1, [], 0, 0
    for t in sorted(times):
        s = round(t * rate)
        if s <= 0:
            level ^= 1
        elif end is not None and s >= end:
            outside += 1
        elif out and out[-1] == s:
            out.pop()
            merged += 2
        else:
            out.append(s)
    return level, out, merged, outside


def write_sal(path, channels: dict[str, tuple[int, list[float]]],
              sample_rate: int, *, seconds: float | None = None,
              start_time: float | tuple[int, float] | None = None,
              session: str | None = None, notes: str = "",
              device_name: str = "Peripheral Pretender twin",
              logic_version: str | None = None, strict: bool = False,
              runs_per_chunk: int = RUNS_PER_CHUNK) -> WriteReport:
    """Write @channels ({name: (initial level, [transition times, s])}) as a
    Logic 2 capture. @sample_rate is any whole number of Hz (Logic loads
    rates its devices lack, 1 GHz included). @seconds: the capture's length
    (default: the last edge plus 10%, at least 1 ms). @start_time: wall
    clock of the first sample, Unix seconds (default now). @logic_version:
    the Logic that will open it, checked against LOGIC_CHECKED."""
    check_logic_version(logic_version, strict)
    if not channels:
        raise SalError("no channels")
    if len(channels) > MAX_CHANNELS:
        raise SalError(f"{len(channels)} channels: a .sal holds at most "
                       f"{MAX_CHANNELS} (Logic Pro 16)")
    rate = int(sample_rate)
    if rate <= 0 or rate != sample_rate:
        raise SalError(f"sample rate {sample_rate}: a whole number of Hz")
    if seconds is None:
        last = max((max(t) for _, t in channels.values() if t), default=0.0)
        seconds = last + max(1e-3, 0.1 * last)
    end = round(seconds * rate)
    if end < 2:
        raise SalError(f"a capture of {seconds} s is under two samples")
    start = _split_start(time.time() if start_time is None else start_time)
    path = Path(path)
    report = WriteReport(path, rate, end)
    names = list(channels)
    bins = {}
    for i, name in enumerate(names):
        initial, times = channels[name]
        level, trans, merged, outside = to_samples(initial, times, rate, end)
        report.edges[name] = len(trans)
        report.merged[name] = merged
        report.outside[name] = outside
        bins[i] = digital_bin(level, trans, end, rate, start, runs_per_chunk)
    note = notes or f"Written by {WRITER} in the .sal format of Logic " \
                    f"{', '.join(LOGIC_CHECKED)} (meta v{META_VERSION}, " \
                    f"bin v{BIN_VERSION})."
    meta = build_meta(names, rate, end / rate, start, session or path.stem,
                      note, device_name)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for i, b in bins.items():
            z.writestr(f"digital-{i}.bin", b)
        z.writestr("meta.json", json.dumps(meta, separators=(",", ":")))
        z.writestr("trigger-store.bin", _TRIGGER_STORE)
    return report


# -- reading ---------------------------------------------------------------

@dataclass
class SalCapture:
    sample_rate: float
    end: int                                       # samples
    channels: dict[str, tuple[int, list[int]]]     # name: (initial, samples)
    numbers: dict[str, int]                        # name: device channel
    meta: dict
    bins: dict[int, DigitalBin]

    @property
    def seconds(self) -> float:
        return self.end / self.sample_rate

    def times(self, name: str) -> tuple[int, list[float]]:
        """(initial, transition times in s) for channel @name"""
        initial, samples = self.channels[name]
        return initial, [s / self.sample_rate for s in samples]


def read_sal(path) -> SalCapture:
    """The digital channels of a .sal (ours or Logic's). Analog channels are
    not decoded and are skipped."""
    with zipfile.ZipFile(path) as z:
        meta = json.loads(z.read("meta.json"))
        version = meta.get("version")
        if version != META_VERSION:
            warnings.warn(f"{path}: meta.json version {version}; this module "
                          f"knows {META_VERSION} (Logic "
                          f"{', '.join(LOGIC_CHECKED)})", SalVersionWarning,
                          stacklevel=2)
        rows = {r["channel"]["deviceChannel"]: r["name"]
                for r in meta["data"].get("rowsSettings", [])
                if r.get("channel", {}).get("type") == "Digital"}
        bins, channels, numbers = {}, {}, {}
        for b in meta.get("binData", []):
            if b.get("type") != "Digital":
                continue
            n = b["deviceChannel"]
            d = parse_digital_bin(z.read(b["file"].removeprefix("./")))
            bins[n] = d
            name = rows.get(n, f"Channel {n}")
            channels[name] = (d.initial, d.transitions)
            numbers[name] = n
    if not bins:
        raise SalError(f"{path}: no digital channels")
    rate = next(iter(bins.values())).sample_rate
    end = min(d.end for d in bins.values())
    return SalCapture(rate, end, channels, numbers, meta, bins)


# -- from other sources ----------------------------------------------------

_UNITS = {"s": 1.0, "ms": 1e-3, "us": 1e-6, "ns": 1e-9, "ps": 1e-12,
          "fs": 1e-15}


def read_vcd(path) -> tuple[dict[str, tuple[int, list[float]]], float, float]:
    """({name: (initial, [toggle times, s])}, timescale s, last time s) for
    the 1-bit signals of a VCD. x and z read as 0."""
    text = Path(path).read_text(errors="replace")
    head, _, body = text.partition("$enddefinitions")
    m = re.search(r"\$timescale\s+(\d+)\s*([munpf]?s)\s+\$end", head)
    unit = int(m.group(1)) * _UNITS[m.group(2)] if m else 1e-9
    ids, scope = {}, []
    for tok in re.finditer(r"\$(scope|upscope|var)\b(.*?)\$end", head, re.S):
        kind, args = tok.group(1), tok.group(2).split()
        if kind == "scope":
            scope.append(args[1] if len(args) > 1 else "")
        elif kind == "upscope":
            scope.pop() if scope else None
        elif len(args) >= 4 and args[1] == "1":
            ids.setdefault(args[2], args[3])
    names = {}
    for code, name in ids.items():          # unique names, scope-qualified if needed
        names[code] = name if list(ids.values()).count(name) == 1 else \
            f"{name}_{code}"
    level, initial, toggles = {}, {}, {c: [] for c in ids}
    t, skip = 0, False
    for tok in body.split()[1:]:            # [1:]: the "$end" of enddefinitions
        c0 = tok[0]
        if skip:                            # a vector's or real's identifier
            skip = False
        elif c0 in "bBrR":
            skip = True
        elif c0 == "#":
            t = int(tok[1:])
        elif c0 in "01xXzZ" and tok[1:] in ids:
            code, v = tok[1:], 1 if c0 == "1" else 0
            if code not in level:
                initial[code] = v if t == 0 else 0
                if t != 0 and v:
                    toggles[code].append(t * unit)
            elif level[code] != v:
                toggles[code].append(t * unit)
            level[code] = v
    channels = {names[c]: (initial.get(c, 0), toggles[c]) for c in ids}
    return channels, unit, t * unit


def write_sal_from_vcd(vcd, path, sample_rate: int | None = None,
                       **kw) -> WriteReport:
    """A VCD's 1-bit signals as a .sal; the sample rate defaults to one
    sample per timescale unit, at most 1 GHz."""
    channels, unit, last = read_vcd(vcd)
    rate = sample_rate or min(1_000_000_000, round(1 / unit))
    kw.setdefault("seconds", last if last > 0 else None)
    return write_sal(path, channels, rate, **kw)


def channels_from_store(store, pads: list[str], t0: int | None = None,
                        t1: int | None = None) -> tuple[dict, float]:
    """({pad: (initial, [toggle times, s from @t0])}, seconds) for pads of
    a twin recorder's Store (tools.pp.trace), from @t0 to @t1 in virtual ns
    (default: all it keeps). Warns where the recorder summarised a pad
    (PAD_BUSY): its edges are incomplete there."""
    from tools.pp import trace
    t0 = store.start if t0 is None else t0
    t1 = store.now if t1 is None else t1
    w = store.window(t0, t1)
    pins = [store.pad_number(p) for p in pads]
    out = {}
    for pin, info in trace.pad_trace(w, pins).items():
        level = info["level"]
        edges = info["edges"]
        if level is None:
            level = 1 - edges[0][1] if edges else 0
        if info["busy"]:
            warnings.warn(f"{pin}: the recorder summarised {len(info['busy'])}"
                          f" ms windows (PAD_BUSY); edges there are missing",
                          stacklevel=2)
        times, cur = [], level
        for t, v in edges:
            if v != cur:
                times.append((t - t0) / 1e9)
                cur = v
        out[pin] = (level, times)
    return out, (t1 - t0) / 1e9


def write_sal_from_store(store, path, pads: list[str],
                         sample_rate: int = 1_000_000_000,
                         t0: int | None = None, t1: int | None = None,
                         **kw) -> WriteReport:
    """Pads of a twin recorder's Store as a .sal. The recorder's time is in
    ns, so 1 GHz keeps every edge where it was."""
    channels, seconds = channels_from_store(store, pads, t0, t1)
    kw.setdefault("seconds", seconds)
    return write_sal(path, channels, sample_rate, **kw)


# -- command line ----------------------------------------------------------

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m tools.instruments.sal",
                                 description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("vcd", help="a VCD's 1-bit signals as a .sal")
    v.add_argument("vcd")
    v.add_argument("out")
    v.add_argument("--rate", type=int)
    t = sub.add_parser("trace", help="pads from a twin recorder file")
    t.add_argument("rec")
    t.add_argument("out")
    t.add_argument("--pads", required=True, help="comma-separated: PC0,PA05")
    t.add_argument("--rate", type=int, default=1_000_000_000)
    d = sub.add_parser("dump", help="summarise a .sal's digital channels")
    d.add_argument("sal")
    a = ap.parse_args(argv)
    if a.cmd == "vcd":
        r = write_sal_from_vcd(a.vcd, a.out, a.rate)
    elif a.cmd == "trace":
        from tools.pp import trace
        store = trace.Store()
        store.feed(Path(a.rec).read_bytes())
        r = write_sal_from_store(store, a.out, a.pads.split(","), a.rate)
    else:
        c = read_sal(a.sal)
        print(f"{a.sal}: {c.sample_rate:.0f} Hz, {c.seconds:.6f} s, "
              f"meta v{c.meta.get('version')}")
        for name, (initial, s) in c.channels.items():
            print(f"  ch{c.numbers[name]:<2} {name}: initial {initial}, "
                  f"{len(s)} transitions")
        return 0
    print(f"{r.path}: {r.sample_rate} Hz, {r.end} samples, edges {r.edges}")
    if any(r.merged.values()):
        print(f"  sub-sample pulses dropped: {r.merged}")
    if any(r.outside.values()):
        print(f"  edges past the end dropped: {r.outside}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

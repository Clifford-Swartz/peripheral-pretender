# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""tools/instruments/sal.py: .sal captures for Saleae Logic 2.

The unit tests run everywhere, against a .sal that Logic 2.4.48 wrote itself
(a simulated Logic Pro 8, channels 2 and 5) and the binary export Logic made
of the same capture. The live tests close the loop through Logic: write a
.sal, load it with the automation API, export it and decode it with Logic's
own Async Serial analyzer. They need Logic 2 running with --automation on
port 10430 (docs/research/twin-vs-instruments.md) and logic2-automation, and
are skipped otherwise.
"""

import json
import random
import socket
import struct
import time
import warnings
import zipfile
from pathlib import Path

import pytest

from tools.instruments import sal

ASSETS = Path(__file__).parent / "assets" / "saleae"
LOGIC_SAL = ASSETS / "logic-2.4.48-pro8.sal"
PORT = 10430


def read_export(path):
    """Logic's documented binary export, digital, version 0: (initial,
    begin s, end s, [transition times s])"""
    b = Path(path).read_bytes()
    assert b[:8] == b"<SALEAE>"
    version, kind = struct.unpack_from("<ii", b, 8)
    assert (version, kind) == (0, 0), (version, kind)
    initial, t0, t1, n = struct.unpack_from("<Iddq", b, 16)
    return initial, t0, t1, list(struct.unpack_from(f"<{n}d", b, 44))


# -- the format, against what Logic wrote ------------------------------------

@pytest.mark.parametrize("v,raw", [
    (0, "00"), (9, "09"), (63, "3f"),           # Logic: one byte under 64
    (0x7A, "407a"), (0x1ED9, "7d59"),           # from Logic-written files
    (0x3D3D, "40fa3d"), (0x6572, "41ca72"),
])
def test_run_encoding_matches_logic(v, raw):
    assert sal.encode_run(v).hex() == raw
    assert sal.decode_runs(bytes.fromhex(raw)) == [v + 1]


def test_run_encoding_round_trips():
    values = [0, 1, 63, 64, 127, 128, 8191, 8192, (1 << 20) - 1, 1 << 20,
              (1 << 27) - 1, 1 << 27, 300_000_000, (1 << 40) + 12345]
    data = b"".join(sal.encode_run(v) for v in values)
    assert sal.decode_runs(data) == [v + 1 for v in values]
    with pytest.raises(sal.SalError):
        sal.decode_runs(sal.encode_run(1 << 20)[:-1])


def test_reads_logic_file_as_logic_exports_it():
    cap = sal.read_sal(LOGIC_SAL)
    assert cap.sample_rate == 50_000_000
    assert sorted(cap.numbers.values()) == [2, 5]
    for name, n in cap.numbers.items():
        initial, t0, t1, times = read_export(
            ASSETS / f"logic-2.4.48-pro8.export-digital_{n}.bin")
        got_initial, samples = cap.channels[name]
        assert got_initial == initial
        assert samples == [round(t * cap.sample_rate) for t in times]
        assert cap.bins[n].end == round(t1 * cap.sample_rate)
        assert len(samples) > 300


def test_writer_reproduces_logic_bytes():
    """Given Logic's chunk boundaries, each channel's .bin comes out byte
    for byte as Logic wrote it."""
    cap = sal.read_sal(LOGIC_SAL)
    with zipfile.ZipFile(LOGIC_SAL) as z:
        for n, d in cap.bins.items():
            ours = sal.digital_bin(d.initial, d.transitions, d.end,
                                   int(d.sample_rate), d.start,
                                   chunk_ends=d.chunk_ends)
            assert ours == z.read(f"digital-{n}.bin")


def _shape(x):
    if isinstance(x, dict):
        return {k: _shape(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_shape(x[0])] if x else []
    return type(x).__name__ if not isinstance(x, (int, float)) else "number"


def test_meta_has_logic_schema():
    """Logic checks meta.json's schema; ours has every key Logic's has."""
    with zipfile.ZipFile(LOGIC_SAL) as z:
        logic = json.loads(z.read("meta.json"))
    d = logic["data"]
    ours = sal.build_meta(["a", "b"], 50_000_000, 0.1,
                          (d["captureStartTime"]["unixTimeMilliseconds"],
                           d["captureStartTime"]["fractionalMilliseconds"]),
                          "s", "n", "dev")
    assert ours["version"] == logic["version"] == sal.META_VERSION
    # digital rows only: Logic also lists the device's analog channels
    d["rowsSettings"] = [r for r in d["rowsSettings"]
                         if r["channel"]["type"] == "Digital"]
    assert _shape(ours) == _shape(logic)


def test_header_matches_logic():
    with zipfile.ZipFile(LOGIC_SAL) as z:
        logic = z.read("digital-2.bin")
        assert z.read("trigger-store.bin") == sal._TRIGGER_STORE
    head = sal._HEAD.unpack_from(logic)
    assert head[:4] == (sal.MAGIC, sal.BIN_VERSION, sal.TYPE_DIGITAL, 1)
    assert head[7] == 0


# -- the writer ----------------------------------------------------------------

def test_round_trip(tmp_path):
    rng = random.Random(7)
    rate = 1_000_000_000
    channels = {}
    for k, name in enumerate(["TX", "RX", "PA05", "SCK"]):
        t, times = 0.0, []
        for _ in range(5000 + 1000 * k):
            t += rng.choice([1e-9, 3e-9, 1e-6, 1e-3 * rng.random()])
            times.append(round(t * rate) / rate)
        channels[name] = (k & 1, times)
    p = tmp_path / "rt.sal"
    r = sal.write_sal(p, channels, rate, runs_per_chunk=777)
    cap = sal.read_sal(p)
    assert list(cap.channels) == list(channels)
    assert cap.sample_rate == rate and cap.end == r.end
    for name, (initial, times) in channels.items():
        got_initial, samples = cap.channels[name]
        assert got_initial == initial
        assert samples == [round(t * rate) for t in times]
        assert r.edges[name] == len(times)
    # every channel's .bin carries the meta's start time (Logic shifts the
    # export by the difference) and the same end (Logic cuts at the shortest)
    st = cap.meta["data"]["captureStartTime"]
    for d in cap.bins.values():
        assert d.start == (st["unixTimeMilliseconds"],
                           st["fractionalMilliseconds"])
        assert d.end == r.end


def test_edges_that_cannot_be_samples(tmp_path):
    rate = 1_000_000
    p = tmp_path / "e.sal"
    r = sal.write_sal(p, {"a": (0, [0.0, 10e-6, 10.2e-6, 10.4e-6, 20e-6,
                                    5e-3])}, rate, seconds=1e-3)
    # 0.0 folds into the initial level; 10.2/10.4 us round to one sample and
    # cancel; 5 ms is past the end
    initial, samples = sal.read_sal(p).channels["a"]
    assert (initial, samples) == (1, [10, 20])
    assert (r.merged["a"], r.outside["a"]) == (2, 1)


def test_flat_channel(tmp_path):
    p = tmp_path / "flat.sal"
    sal.write_sal(p, {"idle": (1, []), "one": (0, [1e-3])}, 1_000_000)
    cap = sal.read_sal(p)
    assert cap.channels["idle"] == (1, [])
    assert cap.channels["one"] == (0, [1000])


def test_limits(tmp_path):
    p = tmp_path / "x.sal"
    with pytest.raises(sal.SalError):
        sal.write_sal(p, {f"c{i}": (0, [1e-3]) for i in range(17)}, 1_000_000)
    with pytest.raises(sal.SalError):
        sal.write_sal(p, {"a": (0, [1e-3])}, 1.5e6 + 0.5)
    with pytest.raises(sal.SalError):
        sal.write_sal(p, {}, 1_000_000)


def test_logic_version_pin(tmp_path):
    assert sal.check_logic_version("2.4.48")
    with pytest.warns(sal.SalVersionWarning):
        assert not sal.check_logic_version("2.5.0")
    with pytest.raises(sal.SalError):
        sal.check_logic_version("2.5.0", strict=True)
    with pytest.raises(sal.SalError):
        sal.write_sal(tmp_path / "v.sal", {"a": (0, [1e-3])}, 1_000_000,
                      logic_version="3.0.0", strict=True)
    # a meta.json newer than the one we know: read, but warn
    p = tmp_path / "new.sal"
    sal.write_sal(p, {"a": (0, [1e-3])}, 1_000_000)
    with zipfile.ZipFile(p) as z:
        files = {n: z.read(n) for n in z.namelist()}
    meta = json.loads(files["meta.json"])
    meta["version"] = sal.META_VERSION + 1
    files["meta.json"] = json.dumps(meta).encode()
    with zipfile.ZipFile(p, "w") as z:
        for n, b in files.items():
            z.writestr(n, b)
    with pytest.warns(sal.SalVersionWarning):
        sal.read_sal(p)
    # and notes say which format we wrote
    assert "2.4.48" in meta["data"]["captureNotes"]


def test_from_vcd(tmp_path):
    vcd = tmp_path / "t.vcd"
    vcd.write_text("$timescale 1 us $end\n$scope module twin $end\n"
                   "$var wire 1 ! tx $end\n$var wire 1 \" clk $end\n"
                   "$var wire 8 # bus $end\n$upscope $end\n"
                   "$enddefinitions $end\n#0\n$dumpvars\n1!\n0\"\n"
                   "b00000000 #\n$end\n#104\n0!\n1\"\n#208\n1!\n#209\n1!\n"
                   "b00000001 #\n#300\n0\"\n#1000\n")
    p = tmp_path / "t.sal"
    r = sal.write_sal_from_vcd(vcd, p)
    assert r.sample_rate == 1_000_000 and r.end == 1000
    cap = sal.read_sal(p)
    assert cap.channels == {"tx": (1, [104, 208]), "clk": (0, [104, 300])}


def test_from_store(tmp_path):
    from tools.pp import trace
    store = trace.Store()
    pa05, pb10 = trace.pad_number("PA05"), trace.pad_number("PB10")
    recs = [(0, pa05, 1), (0, pb10, 0), (1_000, pa05, 0), (1_000, pb10, 1),
            (2_500, pa05, 1), (2_500, pa05, 1), (4_000, pb10, 0)]
    for t, pin, level in recs:
        store.add(t, trace.PAD, trace.SRC_PORT, pin, level)
    channels, seconds = sal.channels_from_store(store, ["PA05", "PB10"],
                                                t0=0, t1=5_000)
    assert seconds == 5e-6
    assert channels == {"PA05": (1, [1e-6, 2.5e-6]),
                        "PB10": (0, [1e-6, 4e-6])}
    p = tmp_path / "s.sal"
    sal.write_sal_from_store(store, p, ["PA05", "PB10"], t0=0, t1=5_000)
    cap = sal.read_sal(p)
    assert cap.channels == {"PA05": (1, [1000, 2500]), "PB10": (0, [1000, 4000])}
    assert cap.end == 5000


# -- closed loop through Logic 2 ----------------------------------------------

def uart_edges(text: bytes, baud: int, t0: float, gap_bits: float = 1.5):
    """8N1, idle high, LSB first: the line's toggle times and the end"""
    bit = 1.0 / baud
    times, level, t = [], 1, t0
    for byte in text:
        for b in [0] + [(byte >> i) & 1 for i in range(8)] + [1]:
            if b != level:
                times.append(t)
                level = b
            t += bit
        t += gap_bits * bit
    return times, t


@pytest.fixture(scope="module")
def logic():
    automation = pytest.importorskip("saleae.automation")
    try:
        socket.create_connection(("127.0.0.1", PORT), timeout=1).close()
    except OSError:
        pytest.skip(f"Logic 2 is not listening on {PORT} (--automation)")
    manager = automation.Manager.connect(port=PORT, connect_timeout_seconds=10)
    version = manager.get_app_info().app_version
    with warnings.catch_warnings():
        warnings.simplefilter("always")
        sal.check_logic_version(version)
    yield manager, automation, version
    manager.close()


def _export(capture, out: Path, chans: list[int]) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    capture.export_raw_data_binary(directory=str(out), digital_channels=chans)
    return {n: read_export(out / f"digital_{n}.bin") for n in chans}


def _uart_bytes(capture, automation, channel: int, baud: int, csv: Path):
    a = capture.add_analyzer("Async Serial", label="uart", settings={
        "Input Channel": channel, "Bit Rate (Bits/s)": baud})
    capture.export_data_table(filepath=str(csv), analyzers=[
        automation.DataTableExportConfiguration(a, automation.RadixType.HEXADECIMAL)])
    rows = csv.read_text().splitlines()[1:]
    return bytes(int(r.rsplit(",", 1)[1].strip('"'), 16) for r in rows if r)


def _check_edges(exports, channels, rate, report):
    for n, (name, (initial, times)) in enumerate(channels.items()):
        e_initial, _, t1, e_times = exports[n]
        level, want, _, _ = sal.to_samples(initial, times, rate, report.end)
        assert e_initial == level, name
        got = [round(t * rate) for t in e_times]
        assert got == want, f"{name}: {len(got)} edges vs {len(want)}"
        assert round(t1 * rate) == report.end


def test_live_edges_and_uart(logic, tmp_path):
    manager, automation, _ = logic
    rate, baud = 1_000_000_000, 115200
    text = b"hello 1\r\n"
    tx, t_end = uart_edges(text, baud, 50e-6)
    rng = random.Random(3)
    clk = [k * 0.5e-6 for k in range(1, 2 * int(t_end / 1e-6))]
    noise = sorted(rng.uniform(0, t_end) for _ in range(500))
    channels = {"TX": (1, tx), "CLK": (0, clk), "noise": (1, noise)}
    p = tmp_path / "live.sal"
    r = sal.write_sal(p, channels, rate, seconds=t_end + 100e-6)
    with manager.load_capture(filepath=str(p)) as cap:
        _check_edges(_export(cap, tmp_path / "exp", [0, 1, 2]), channels,
                     rate, r)
        assert _uart_bytes(cap, automation, 0, baud, tmp_path / "u.csv") == text
        cap.save_capture(filepath=str(tmp_path / "resaved.sal"))
    # Logic's own save of our capture reads back the same
    again = sal.read_sal(tmp_path / "resaved.sal")
    assert again.channels == sal.read_sal(p).channels


def test_live_large(logic, tmp_path):
    """1e6 edges over five channels; UART on one of them, decoded by Logic"""
    manager, automation, _ = logic
    rate, baud = 1_000_000_000, 115200
    text = b"hello 1\r\n" * 200
    tx, t_end = uart_edges(text, baud, 10e-6)
    rng = random.Random(11)
    channels = {"TX": (1, tx)}
    left = 1_000_000 - len(tx)
    for k in range(4):
        n = left // (4 - k)
        left -= n
        ns = sorted(rng.sample(range(1, round(t_end * rate)), n))
        channels[f"ch{k + 1}"] = (k & 1, [s / rate for s in ns])
    p = tmp_path / "large.sal"
    t = time.perf_counter()
    r = sal.write_sal(p, channels, rate, seconds=t_end + 100e-6)
    t_write = time.perf_counter() - t
    assert sum(r.edges.values()) == 1_000_000 and not any(r.merged.values())
    t = time.perf_counter()
    with manager.load_capture(filepath=str(p)) as cap:
        t_load = time.perf_counter() - t
        _check_edges(_export(cap, tmp_path / "exp", list(range(5))), channels,
                     rate, r)
        t_check = time.perf_counter() - t
        assert _uart_bytes(cap, automation, 0, baud, tmp_path / "u.csv") == text
    print(f"\n1e6 edges: {p.stat().st_size} bytes, write {t_write:.1f} s, "
          f"Logic load {t_load:.1f} s, load+export+compare {t_check:.1f} s, "
          f"edges {r.edges}")

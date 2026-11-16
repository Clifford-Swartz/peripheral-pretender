# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Saleae Logic 2's digital binary export, sample-rate pairs and the
twin-vs-Saleae edge comparison (tools/instruments/saleae_export.py).

The files are written here, byte by byte, to Saleae's published layouts
("Binary export format - Logic 2" for version 0, "Binary and CSV export
formats (2025 update)" for version 1), not with the module's own writer,
so that the reader is checked against the spec rather than itself.
"""
import struct

import pytest

from tools.instruments import saleae_export as sx


def v0_bytes(initial, begin, end, times):
    return (b"<SALEAE>" + struct.pack("<ii", 0, 0)
            + struct.pack("<I", initial) + struct.pack("<dd", begin, end)
            + struct.pack("<Q", len(times))
            + b"".join(struct.pack("<d", t) for t in times))


def v1_bytes(chunks):
    out = b"<SALEAE>" + struct.pack("<ii", 1, 0) + struct.pack("<Q",
                                                              len(chunks))
    for initial, rate, begin, end, times in chunks:
        out += (struct.pack("<I", initial) + struct.pack("<d", rate)
                + struct.pack("<dd", begin, end)
                + struct.pack("<Q", len(times))
                + b"".join(struct.pack("<d", t) for t in times))
    return out


def test_version0_layout(tmp_path):
    data = v0_bytes(1, -0.001, 0.5, [0.0, 0.25, 0.375])
    assert len(data) == 44 + 3 * 8         # the fixed part is 44 bytes
    path = tmp_path / "digital_0.bin"
    path.write_bytes(data)
    e = sx.read_digital(path)
    assert e.version == 0 and e.initial_state == 1
    assert e.sample_rate is None            # version 0 has none
    assert (e.begin_time, e.end_time) == (-0.001, 0.5)
    assert e.edges() == [(0.0, 0), (0.25, 1), (0.375, 0)]
    assert e.gaps() == []


def test_version1_chunks(tmp_path):
    chunks = [(1, 500e6, 0.0, 1.0, [0.5]),
              (0, 500e6, 1.5, 2.0, [1.75, 1.8]),     # a gap: 1.0 to 1.5
              (1, 500e6, 2.0, 3.0, [])]
    data = v1_bytes(chunks)
    # 16-byte header, chunk_count, 36 bytes a chunk and 8 a transition
    assert len(data) == 16 + 8 + sum(36 + 8 * len(c[4]) for c in chunks)
    path = tmp_path / "digital_1.bin"
    path.write_bytes(data)
    e = sx.read_digital(path)
    assert e.version == 1 and len(e.chunks) == 3
    assert e.sample_rate == 500e6
    assert e.gaps() == [(1.0, 1.5)]
    # Chunk 2 starts low, as chunk 1 ended: no edge at the gap; chunk 3
    # starts high after chunk 2 ended low: an edge at its start
    assert e.edges() == [(0.5, 0), (1.75, 1), (1.8, 0), (2.0, 1)]


def test_writer_round_trips_both_versions(tmp_path):
    for e in (sx.DigitalExport(0, [sx.Chunk(0, 0.0, 1.0, [0.1, 0.2])]),
              sx.DigitalExport(1, [sx.Chunk(1, 0.0, 1.0, [0.3], 1e6),
                                   sx.Chunk(0, 1.0, 2.0, [], 1e6)])):
        p = sx.write_digital(tmp_path / f"v{e.version}.bin", e)
        assert sx.read_digital(p) == e
    assert sx.write_digital(tmp_path / "a.bin", sx.DigitalExport(
        0, [sx.Chunk(1, -0.001, 0.5, [0.0, 0.25, 0.375])])).read_bytes() == \
        v0_bytes(1, -0.001, 0.5, [0.0, 0.25, 0.375])


@pytest.mark.parametrize("data,why", [
    (b"<SALEAX>" + struct.pack("<ii", 0, 0), "not a Saleae"),
    (b"<SALEAE>" + struct.pack("<ii", 0, 1), "not digital"),
    (b"<SALEAE>" + struct.pack("<ii", 2, 0), "version 2"),
    (v0_bytes(0, 0, 1, [0.5])[:-4], "do not fit"),
    (v0_bytes(0, 0, 1, [0.5]) + b"\0", "after the data"),
    (v1_bytes([(0, 1.0, 0, 1, [])])[:-3], "file ends"),
])
def test_bad_files(data, why):
    with pytest.raises(sx.ExportError, match=why):
        sx.parse_digital(data)


# -- sample rates -----------------------------------------------------------

PAIRS = [(500_000_000, 0), (250_000_000, 0), (100_000_000, 0),
         (50_000_000, 6_250_000), (25_000_000, 3_125_000),
         (12_500_000, 1_562_500), (6_250_000, 781_250)]


def test_nearest_pair_from_a_list():
    assert sx.nearest_sample_rates(50e6, 6.25e6, PAIRS) == \
        (50_000_000, 6_250_000)
    # 40 MS/s is not allowed: 50 still resolves the signal, 25 does not
    assert sx.nearest_sample_rates(40e6, 6e6, PAIRS) == \
        (50_000_000, 6_250_000)
    # No analog wanted: a digital-only pair
    assert sx.nearest_sample_rates(200e6, 0, PAIRS) == (250_000_000, 0)
    # More than the device can: its fastest
    assert sx.nearest_sample_rates(1e9, 0, PAIRS) == (500_000_000, 0)
    # Analog wanted: the analog rate decides between equal digital rates
    pairs = [(50_000_000, 0), (50_000_000, 6_250_000),
             (50_000_000, 1_562_500)]
    assert sx.nearest_sample_rates(50e6, 2e6, pairs) == \
        (50_000_000, 1_562_500)
    with pytest.raises(ValueError):
        sx.nearest_sample_rates(1e6, 0, [])


def test_nearest_pair_from_an_error_message():
    msg = ("InvalidRequestError: Invalid sample rate combination. Valid "
           "(digital, analog) pairs: (500000000, 0), (50000000, 6250000), "
           "(12500000, 1562500)")
    assert sx.parse_rate_pairs(msg) == [(12_500_000, 1_562_500),
                                        (50_000_000, 6_250_000),
                                        (500_000_000, 0)]
    assert sx.nearest_sample_rates(20e6, 2e6, msg) == (50_000_000, 6_250_000)
    words = ("digital: 500 MS/s, analog: 0 MS/s; digital: 50 MS/s, "
             "analog: 6.25 MS/s")
    assert sx.parse_rate_pairs(words) == [(50_000_000, 6_250_000),
                                          (500_000_000, 0)]


# -- comparison ---------------------------------------------------------------

def uart_edges(text, baud, t0, scale=1.0, flip=None):
    """Edges (t, level) of @text at @baud, 8N1, from @t0; @scale stretches
    time (a clock error), @flip = (character, bit) inverts one data bit."""
    bit = scale / baud
    edges, level, t = [], 1, t0
    for n, ch in enumerate(text):
        bits = [0] + [(ch >> k) & 1 for k in range(8)] + [1]
        if flip and flip[0] == n:
            bits[1 + flip[1]] ^= 1
        for b in bits:
            if b != level:
                edges.append((t, b))
                level = b
            t += bit
        t += bit                            # an idle bit between characters
    return edges


def test_compare_identical_lines():
    s = uart_edges(b"hello", 115200, 0.012)                 # Saleae: s
    tw = [(t * 1e9, v) for t, v in uart_edges(b"hello", 115200, 0.0004)]
    c = sx.compare_uart_edges(s, 1, tw, 1, 115200)
    assert c.match and c.edges == len(s)
    assert c.max_error_ns < 1e-3
    assert c.bits >= 5 * 11 - 2


def test_compare_reports_timing_error_per_edge():
    # The twin's clock 2 % slow: edges drift by up to about a fifth of a bit
    s = uart_edges(b"U", 9600, 0.0)
    tw = [(t * 1e9, v) for t, v in uart_edges(b"U", 9600, 0.0, scale=1.02)]
    c = sx.compare_uart_edges(s, 1, tw, 1, 9600)
    assert c.match                          # bits still sample right
    assert c.errors_ns[0] == pytest.approx(0, abs=1e-6)
    assert c.errors_ns[-1] == pytest.approx(0.02 * 9 * 1e9 / 9600, rel=1e-6)
    assert "0 mismatched" in c.report()


def test_compare_finds_a_wrong_bit():
    s = uart_edges(b"AB", 115200, 0.0)
    tw = [(t * 1e9, v) for t, v in uart_edges(b"AB", 115200, 0.0,
                                               flip=(1, 3))]
    c = sx.compare_uart_edges(s, 1, tw, 1, 115200)
    assert not c.match
    # Character 1 starts at bit 11 (10 bits + an idle bit); data bit 3 is
    # the frame's bit 4
    assert [m[0] for m in c.mismatched_bits] == [11 + 4]
    assert c.extra_edges > 0


def test_rate_pairs_as_logic_2_4_48_lists_them():
    """Logic 2.4.48 on a simulated Logic Pro 16 (2026-11-10, asking for
    3 MS/s): JSON objects, no analog key without analog channels"""
    msg = ('Invalid supplied sample rate. Allowed sample rates with channel '
           'configuration: {"digital":500000000,"isAnalogDownsampled":false}'
           ', {"digital":2000000,"isAnalogDownsampled":false}, '
           '{"digital":1000000,"isAnalogDownsampled":false}')
    assert sx.parse_rate_pairs(msg) == [(1_000_000, 0), (2_000_000, 0),
                                        (500_000_000, 0)]
    assert sx.nearest_sample_rates(3e6, 0, msg) == (500_000_000, 0)

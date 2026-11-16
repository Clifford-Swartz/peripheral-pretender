# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""A twin's probed pads, as a logic analyzer would see them.

pp-qemu draws a serial model's frames on the pads it reaches while one of
them is probed (`-global pp-trace.probe=PC0`; docs/design/timeline.md,
"Probes"), and its recorder then sends every edge of a probed pad. This
module runs firmware with probes, reads the edges back, writes them as a
VCD (sigrok-cli reads it) and decodes a UART line itself, as an
independent check that needs nothing installed.

Edges are (t_ns, level) pairs in virtual time, as tools.pp.trace gives
them.
"""
from __future__ import annotations

import bisect
import os
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from tools.pp import kits, trace
from tools.pp.qemu import find_qemu, machine_target, qemu_env


@dataclass
class ProbedRun:
    """What a run with probes recorded."""
    store: trace.Store
    console: bytes

    def pad(self, name: str) -> dict:
        """{"level": level at the start, "edges": [(t, level)], "busy": [...]}"""
        w = self.store.window(self.store.start, self.store.now)
        pin = self.store.pad_number(name)
        return trace.pad_trace(w, [pin])[self.store.pad_name(pin)]

    def uart_tx(self, source: str) -> bytes:
        """The characters model @source sent (the recorder's UART_TX)."""
        w = self.store.window(self.store.start, self.store.now)
        src = self.store.source(source)
        if src is None:
            raise KeyError(f"no source {source!r}; the recorder names "
                           f"{sorted(self.store.names.values())}")
        return bytes(r[3] & 0xFF for r in w.of(src, (trace.UART_TX,)))

    def busy_records(self, name: str) -> int:
        """PAD_BUSY records of pad @name (the recorder summarised it)."""
        w = self.store.window(self.store.start, self.store.now)
        pin = self.store.pad_number(name)
        return sum(1 for r in w.of(trace.SRC_PORT, (trace.PAD_BUSY,))
                   if r[3] == pin)


def run_probed(elf, machine: str, probes: list[str], *, until: bytes | None =
               b"PP:EXIT", timeout_s: float = 30.0, icount: str =
               "shift=4,sleep=off", extra: list[str] | None = None,
               workdir: str | os.PathLike | None = None,
               gdb_port: int | None = None, before_run=None,
               virtual_s: float | None = None, stop=None) -> ProbedRun:
    """Run @elf on @machine with pads @probes probed until the console
    shows @until (None: never), the twin's virtual time passes @virtual_s
    seconds, @stop (a threading.Event) is set, or @timeout_s of wall time
    passes; recorder and console go to files. With @gdb_port QEMU starts
    halted with its gdbstub there and @before_run(port) gets it before the
    run goes on."""
    qemu = find_qemu(target=machine_target(machine))
    tmp = Path(workdir or tempfile.mkdtemp(prefix="pp-wire-"))
    tmp.mkdir(parents=True, exist_ok=True)
    rec, con = tmp / "trace.bin", tmp / "vcom.txt"
    for f in (rec, con):
        f.unlink(missing_ok=True)
    cmd = [str(qemu), "-M", kits.expand(machine + ",trace=pptrace"),
           "-kernel", str(elf), "-display", "none", "-monitor", "none",
           "-icount", icount,
           "-global", "pp-trace.probe=" + ",".join(probes),
           "-chardev", f"file,id=pptrace,path={rec}",
           "-chardev", f"file,id=vcom,path={con}", "-serial", "chardev:vcom"]
    if gdb_port is not None:
        cmd += ["-S", "-gdb", f"tcp:127.0.0.1:{gdb_port}"]
    cmd += extra or []
    store = trace.Store()
    offset = 0

    def read_more() -> None:
        nonlocal offset
        if not rec.exists():
            return
        with open(rec, "rb") as f:
            f.seek(offset)
            data = f.read()
        offset += len(data)
        store.feed(data)

    proc = subprocess.Popen(cmd, env=qemu_env(), stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE)
    try:
        if gdb_port is not None and before_run:
            before_run(gdb_port)
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline and proc.poll() is None:
            if until is not None and con.exists() and                     until in con.read_bytes():
                break
            if stop is not None and stop.is_set():
                break
            if virtual_s is not None:
                read_more()
                if store.now >= virtual_s * 1e9:
                    break
            time.sleep(0.05)
        time.sleep(0.2)                 # the recorder's last records
    finally:
        proc.kill()
        _, err = proc.communicate()
    if not rec.exists() or rec.stat().st_size == 0:
        raise RuntimeError("no recorder output; qemu said: "
                           + err.decode(errors="replace")[-800:])
    read_more()
    return ProbedRun(store, con.read_bytes() if con.exists() else b"")


def level_at(edges, level0: int, t: float) -> int:
    """The level at time @t of a line that starts at @level0."""
    i = bisect.bisect_right([e[0] for e in edges], t)
    return edges[i - 1][1] if i else level0


@dataclass
class UartChar:
    t: float            # start bit's falling edge
    value: int
    framing_ok: bool    # every stop bit high
    parity_ok: bool = True


def uart_decode(edges, level0: int, baud: float, *, data_bits: int = 8,
                parity: str | None = None, stop_bits: int = 1,
                lsb_first: bool = True, t_end: float | None = None
                ) -> list[UartChar]:
    """Decode a UART line from its edges as a receiver at @baud would: a
    falling edge while idle starts a frame, each bit is sampled at its
    middle, the next start is searched from the first stop bit's middle."""
    times = [e[0] for e in edges]
    bit = 1e9 / baud
    nbits = 1 + data_bits + (parity is not None) + stop_bits
    out: list[UartChar] = []
    t_end = t_end if t_end is not None else (times[-1] + nbits * bit
                                             if times else 0)

    def at(t):
        i = bisect.bisect_right(times, t)
        return edges[i - 1][1] if i else level0

    i = 0
    search = None
    while i < len(edges):
        t, v = edges[i]
        if search is not None and t < search:
            i += 1
            continue
        if v != 0 or at(t - 1e-3) != 1:
            i += 1
            continue
        start = t
        if start + (nbits - 0.5) * bit > t_end:
            break
        if at(start + bit / 2) != 0:        # a glitch, not a start bit
            i += 1
            continue
        bits = [at(start + (k + 1.5) * bit) for k in range(data_bits)]
        if not lsb_first:
            bits.reverse()
        value = sum(b << k for k, b in enumerate(bits))
        k = 1 + data_bits
        par_ok = True
        if parity is not None:
            p = at(start + (k + 0.5) * bit)
            par_ok = (sum(bits) + p) % 2 == (1 if parity == "odd" else 0)
            k += 1
        stops = [at(start + (k + s + 0.5) * bit) for s in range(stop_bits)]
        out.append(UartChar(start, value, all(stops), par_ok))
        search = start + (k + 0.5) * bit
        i += 1
    return out


def bit_period_ns(edges, nominal_ns: float) -> float:
    """The bit time the edges show: an interval between edges within a
    quarter bit of a whole number of bits (1 to 10, a frame) of
    @nominal_ns is that many bits; their least-squares bit time. Edges sit
    on the first instruction at or after their time (-icount: up to
    2^shift ns late), which this averages out."""
    num = den = 0.0
    for (a, _), (b, _) in zip(edges, edges[1:]):
        n = round((b - a) / nominal_ns)
        if 1 <= n <= 10 and abs(b - a - n * nominal_ns) < nominal_ns / 4:
            num += (b - a) * n
            den += n * n
    return num / den if den else 0.0


def spi_decode(sck, sck0: int, mosi, mosi0: int, *, cpol: int = 0,
               cpha: int = 0, bits: int = 8, msb_first: bool = True
               ) -> list[tuple[float, int]]:
    """Characters an SPI device reads off SCK and MOSI edges: MOSI at each
    sampling edge of SCK (the leading one, from CPOL, with CPHA 0, else the
    trailing one), @bits a character. Returns (time of its first sample,
    value); an unfinished last character is left out."""
    times = [e[0] for e in mosi]

    def at(t):
        i = bisect.bisect_right(times, t)
        return mosi[i - 1][1] if i else mosi0

    level = sck0
    samples = []
    for t, v in sck:
        if v == level:
            continue
        leading = level == cpol
        level = v
        if leading != bool(cpha):
            samples.append((t, at(t)))
    out = []
    for i in range(0, len(samples) - bits + 1, bits):
        chunk = [b for _, b in samples[i:i + bits]]
        if not msb_first:
            chunk.reverse()
        out.append((samples[i][0], sum(b << (bits - 1 - k)
                                       for k, b in enumerate(chunk))))
    return out


def i2c_decode(scl, scl0: int, sda, sda0: int) -> list[tuple]:
    """An I2C bus from its SCL and SDA edges: ("S", t) for a START or
    repeated START, ("P", t) for a STOP, and (byte, ack, t) for each nine
    bits (SDA at each SCL rise; ack True when the ninth bit is low)."""
    events = sorted([(t, 0, v) for t, v in scl] + [(t, 1, v) for t, v in sda],
                    key=lambda e: (e[0], e[1]))
    lscl, lsda = scl0, sda0
    out, bits, t_byte = [], [], None
    for t, line, v in events:
        if line == 1:                       # SDA
            if lscl == 1 and v != lsda:
                out.append(("S" if v == 0 else "P", t))
                bits = []
            lsda = v
        else:                               # SCL
            if v == 1 and lscl == 0:
                if not bits:
                    t_byte = t
                bits.append(lsda)
                if len(bits) == 9:
                    out.append((sum(b << (7 - k) for k, b in
                                    enumerate(bits[:8])), bits[8] == 0,
                                t_byte))
                    bits = []
            lscl = v
    return out


def write_vcd(path, edges, level0: int, t_end_ns: float, *,
              timescale_ns: int = 1, name: str = "tx") -> Path:
    """The edges as a one-wire VCD; @timescale_ns is sigrok's sample time."""
    path = Path(path)
    with open(path, "w", newline="\n") as f:
        f.write(f"$timescale {timescale_ns} ns $end\n$scope module twin $end\n"
                f"$var wire 1 ! {name} $end\n$upscope $end\n"
                "$enddefinitions $end\n")
        f.write(f"#0\n{level0}!\n")
        last = 0
        for t, v in edges:
            ts = max(last + 1, round(t / timescale_ns))
            f.write(f"#{ts}\n{v}!\n")
            last = ts
        f.write(f"#{max(last + 1, round(t_end_ns / timescale_ns))}\n")
    return path


def sigrok_cli() -> Path | None:
    """sigrok-cli ($SIGROK_CLI, ~/tools/sigrok-cli, PATH), if it runs."""
    import shutil
    for c in (os.environ.get("SIGROK_CLI"),
              str(Path.home() / "tools" / "sigrok-cli" / "sigrok-cli.exe"),
              shutil.which("sigrok-cli")):
        if c and Path(c).is_file():
            try:
                subprocess.run([c, "--version"], capture_output=True,
                               timeout=20, check=True)
                return Path(c)
            except (OSError, subprocess.SubprocessError):
                continue
    return None


def sigrok_uart(vcd, baud: int, sigrok: Path, channel: str = "tx") -> bytes:
    """sigrok's UART decode of the VCD's line @channel at @baud."""
    res = subprocess.run([str(sigrok), "-I", "vcd", "-i", str(vcd),
                          "-P", f"uart:rx={channel}:baudrate={baud}",
                          "-A", "uart=rx-data"],
                         capture_output=True, text=True, timeout=120)
    return bytes(int(line.split(":")[1].strip(), 16)
                 for line in res.stdout.splitlines()
                 if line.startswith("uart") and ":" in line)


class GdbRemote:
    """Just enough of the GDB remote protocol to poke a halted QEMU."""

    def __init__(self, port: int, timeout_s: float = 10.0):
        import socket
        deadline = time.monotonic() + timeout_s
        while True:
            try:
                self.sock = socket.create_connection(("127.0.0.1", port),
                                                     timeout=timeout_s)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.05)
        self.buf = b""

    def _packet(self) -> str:
        import re
        while True:
            m = re.search(rb"\$([^#]*)#..", self.buf)
            if m:
                self.buf = self.buf[m.end():]
                self.sock.sendall(b"+")
                return m.group(1).decode()
            self.buf += self.sock.recv(4096)

    def cmd(self, payload: str) -> str:
        checksum = sum(payload.encode()) % 256
        self.sock.sendall(f"${payload}#{checksum:02x}".encode())
        return self._packet()

    def read(self, addr: int, n: int) -> bytes:
        return bytes.fromhex(self.cmd(f"m{addr:x},{n:x}"))

    def write(self, addr: int, data: bytes) -> None:
        assert self.cmd(f"M{addr:x},{len(data):x}:{data.hex()}") == "OK"

    def resume(self) -> None:
        checksum = sum(b"c") % 256
        self.sock.sendall(f"$c#{checksum:02x}".encode())

    def close(self) -> None:
        self.sock.close()

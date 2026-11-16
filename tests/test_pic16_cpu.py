# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The PIC16 CPU against the MPLAB X simulator.

firmware/pic16-insn builds instruction test images (pic-as) that log what
each instruction leaves behind into linear data memory. The simulator's logs
are in golden/pic16f18446-sim/<image>-log.bin (harness/mdb_pic16.py; the
simulator is Microchip's model, not silicon). Here the same images run on
qemu-system-pic16 and the logs must match byte for byte.

Rebuild the images: py firmware/pic16-insn/gen_insn.py firmware/pic16-insn/build
then make -C firmware/pic16-insn (MSYS2); a new golden:
py -m harness.mdb_pic16 firmware/pic16-insn/build/<image>.elf --out ...
"""

from __future__ import annotations

import json
import socket
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
IMAGES = ROOT / "firmware" / "pic16-insn" / "build"
GOLDEN = ROOT / "golden" / "pic16f18446-sim"
MACHINE = "pic16-kit,chip=pic16f18446-soc,led0-pad=RA2,sw0-pad=RC2"
DATA = 0x10000              # OFFSET_DATA: the data space on the bus
GPR_BANK = 80
LINEAR = 2032               # the PIC16F18446's GPRs, as linear memory


def banked(linear: int) -> int:
    return (linear // GPR_BANK) * 0x80 + 0x20 + linear % GPR_BANK


class Qmp:
    """qemu-system-pic16 stopped at reset, driven through QMP."""

    def __init__(self, qemu: Path, image: Path, machine: str = MACHINE,
                 extra: tuple[str, ...] = ()):
        from tools.pp.qemu import qemu_env
        from tools.pp.ports import free_port
        port = free_port()
        self.proc = subprocess.Popen(
            [str(qemu), "-M", machine, "-S", "-display", "none",
             "-serial", "null", "-monitor", "none", "-kernel", str(image),
             "-qmp", f"tcp:127.0.0.1:{port},server=on,wait=off",
             *extra],
            env=qemu_env(), stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE)
        deadline = time.monotonic() + 20
        while True:
            try:
                self.sock = socket.create_connection(("127.0.0.1", port),
                                                     timeout=10)
                break
            except OSError:
                if time.monotonic() > deadline or \
                        self.proc.poll() is not None:
                    self.close()
                    raise RuntimeError("QEMU did not open its QMP socket")
                time.sleep(0.1)
        self.f = self.sock.makefile("rw", encoding="utf-8")
        self._recv()
        self.cmd("qmp_capabilities")

    def _recv(self) -> dict:
        while True:
            msg = json.loads(self.f.readline())
            if "event" not in msg:
                return msg

    def cmd(self, name: str, **args) -> object:
        self.f.write(json.dumps({"execute": name, "arguments": args}) + "\n")
        self.f.flush()
        reply = self._recv()
        if "error" in reply:
            raise RuntimeError(reply["error"])
        return reply["return"]

    def hmp(self, line: str) -> str:
        return str(self.cmd("human-monitor-command", **{"command-line": line}))

    def read(self, addr: int, n: int) -> bytes:
        """Bytes at bus address @addr (xp: the data space is I/O)."""
        out = bytearray()
        for line in self.hmp(f"xp /{n}bx 0x{addr:x}").splitlines():
            out += bytes(int(v, 16) for v in line.split(":", 1)[1].split())
        return bytes(out)

    def close(self) -> None:
        if getattr(self, "sock", None):
            self.sock.close()
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(timeout=10)


def run_image(qemu: Path, image: Path, nbytes: int = LINEAR,
              seconds: float = 20.0) -> tuple[int, bytes]:
    """(done byte at 0x7F, the linear log) once the image is done, or
    after @seconds."""
    q = Qmp(qemu, image)
    try:
        q.cmd("cont")
        deadline = time.monotonic() + seconds
        while True:
            time.sleep(0.1)
            done = q.read(DATA + 0x7F, 1)[0]
            if done == 0xA5 or time.monotonic() > deadline:
                break
        q.cmd("stop")
        log = bytearray()
        for start in range(0, nbytes, GPR_BANK):
            count = min(GPR_BANK, nbytes - start)
            log += q.read(DATA + banked(start), count)
        return done, bytes(log)
    finally:
        q.close()


@pytest.fixture(scope="module")
def pic16_qemu():
    from tools.pp.qemu import QemuNotFound, find_qemu
    try:
        return find_qemu(target="pic16")
    except QemuNotFound as e:
        pytest.skip(str(e))


def first_difference(a: bytes, b: bytes) -> str:
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            return (f"first difference at log byte {i}: twin 0x{x:02x}, "
                    f"simulator 0x{y:02x}")
    return f"lengths differ: {len(a)} and {len(b)}"


def alu_vectors() -> list[tuple]:
    """(op, d, f, W, STATUS in) of each ALU vector, in log order."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "gen_insn", ROOT / "firmware" / "pic16-insn" / "gen_insn.py")
    g = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g)
    out = []
    for op in g.BINARY + g.CARRY:
        for d in (0, 1):
            for i, a in enumerate(g.VALUES):
                for j, b in enumerate(g.VALUES):
                    sts = (0, 7) if op in g.CARRY else ((0, 7)[(i + j) % 2],)
                    out += [(op, d, a, b, st) for st in sts]
    for op in g.LITERAL:
        for i, a in enumerate(g.VALUES):
            for j, b in enumerate(g.VALUES):
                out.append((op, 0, a, b, (0, 7)[(i + j) % 2]))
    for op in g.UNARY + ("clrf",):
        for d in ((0, 1) if op != "clrf" else (1,)):
            for a in g.VALUES:
                for st in ((0, 7) if op in ("rlf", "rrf") else
                           ((0, 7)[a & 1],)):
                    out.append((op, d, a, 0x5A, st))
    return out


def datasheet_dc(op: str, f: int, w: int, status: int) -> int:
    """DC of ADDWFC (f + W + C) and SUBWFB (f + ~W + C, the borrow being
    the complement of C) as the data sheet defines it: the carry out of bit
    3 of the whole sum (DS40001985B 37.2.1 and 5.8.4)."""
    c = status & 1
    b = w if op == "addwfc" else ~w & 0xFF
    return int((f & 0xF) + (b & 0xF) + c > 0xF)


@pytest.mark.qemu
@pytest.mark.parametrize("image", ["alu", "core", "reset"])
def test_image_matches_simulator(pic16_qemu, image):
    elf = IMAGES / f"{image}.elf"
    golden = (GOLDEN / f"{image}-log.bin").read_bytes()
    if not elf.is_file():
        pytest.skip(f"{elf} not built (make -C firmware/pic16-insn)")
    done, log = run_image(pic16_qemu, elf, len(golden))
    assert done == 0xA5, "the image did not finish"
    if image != "alu":
        assert log == golden, first_difference(log, golden)
        return
    # Where the twin and the simulator differ, it is DC after ADDWFC and
    # SUBWFB with a carry in: the MPLAB X v6.20 simulator does not take the
    # carry into DC (for ADDWFC it adds C to W first, then W to f). The twin
    # follows the data sheet there; silicon has not decided it yet.
    vectors = alu_vectors()
    assert len(log) >= 2 * len(vectors)
    for i, (twin, sim) in enumerate(zip(log, golden)):
        if twin == sim:
            continue
        op, d, f, w, st = vectors[i // 2]
        status_byte = (i % 2 == 1) == (d == 0)
        where = (f"log byte {i} ({op} f=0x{f:02x} W=0x{w:02x} "
                 f"STATUS=0x{st:02x} d={d}): twin 0x{twin:02x}, "
                 f"simulator 0x{sim:02x}")
        # The log holds STATUS nibble-swapped: DC is bit 5
        assert op in ("addwfc", "subwfb") and status_byte and             twin ^ sim == 0x20, where
        assert (twin >> 5) & 1 == datasheet_dc(op, f, w, st), where

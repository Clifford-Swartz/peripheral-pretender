# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The PIC18 instruction test image (firmware/pic18-hello/isa.s) on the
twin and in the MPLAB X simulator: the result buffer each leaves in data
memory.

The image writes its results from data address 0x1000 on and FSR2, the end
of them, to 0x05FE/0x05FF, then loops. Both runs stop after a moment and
read the buffer back: the twin through QMP (xp of PIC18_OFFSET_DATA +
address), the simulator through MDB's "x /tr" (file registers).

  py -m harness.pic18_isa sim  <isa.elf> --device PIC18F57Q43 --out sim.bin
  py -m harness.pic18_isa twin <isa.elf> --machine pic18-kit,chip=... --out twin.bin

The simulator is Microchip's model of the core, not silicon: the golden
it gives is evidence of what the data sheet means, checked by a second
implementation.
"""
from __future__ import annotations

import argparse
import json
import re
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

MPLABX = Path("C:/Program Files/Microchip/MPLABX/v6.20")
RESULTS = 0x1000
END = 0x05FE
DATA_OFFSET = 0x800000          # PIC18_OFFSET_DATA in target/pic18/cpu.h
MAX = 0x800


def _hexbytes(text: str) -> dict[int, int]:
    """'0x1000:\t0x11\t0x22 ...' lines (MDB x and QEMU xp) -> bytes."""
    out = {}
    for line in text.splitlines():
        m = re.match(r"\s*(?:0x)?([0-9a-fA-F]+):\s*(.*)$", line)
        if not m:
            continue
        addr = int(m.group(1), 16)
        for i, v in enumerate(re.findall(r"0x([0-9a-fA-F]{2})\b", m.group(2))):
            out[addr + i] = int(v, 16)
    return out


def _span(mem: dict[int, int], base: int = 0) -> bytes:
    end = mem.get(base + END, 0) | (mem.get(base + END + 1, 0) << 8)
    if not RESULTS < end <= RESULTS + MAX:
        raise RuntimeError(f"the image did not finish (FSR2 = 0x{end:04X})")
    return bytes(mem.get(base + a, 0) for a in range(RESULTS, end))


def _mdb_bytes(text: str) -> list[int]:
    """The bytes of every "x /r...xb" dump: rows of "00   04   ..." """
    return [int(v, 16) for line in text.splitlines()
            if re.fullmatch(r"(?:[0-9a-f]{2}\s+)*[0-9a-f]{2}", line.strip())
            for v in line.split()]


def run_sim(elf: Path, device: str, mplabx: Path = MPLABX,
            wait_ms: int = 60000) -> bytes:
    mdb = mplabx / "mplab_platform" / "bin" / "mdb.bat"
    with tempfile.TemporaryDirectory(prefix="pp-mdb-") as tmp:
        cmd = Path(tmp) / "cmd.txt"
        cmd.write_text("\n".join([
            f"device {device}", "hwtool SIM",
            f"program {elf.resolve().as_posix()}", "run", f"wait {wait_ms}",
            "halt", f"x /r2xb 0x{END:x}", f"x /r{MAX}xb 0x{RESULTS:x}",
            "quit"]) + "\n")
        proc = subprocess.run(["cmd.exe", "/c", str(mdb), str(cmd)],
                              capture_output=True, text=True,
                              errors="replace", timeout=600)
    vals = _mdb_bytes(proc.stdout)
    if len(vals) < 2 + MAX:
        raise RuntimeError("MDB printed no memory:\n" + proc.stdout[-2000:])
    mem = {END: vals[0], END + 1: vals[1]}
    mem.update({RESULTS + i: v for i, v in enumerate(vals[2:2 + MAX])})
    return _span(mem)


class Qmp:
    def __init__(self, port: int):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=10)
        self.buf = b""
        self._read()
        self.cmd("qmp_capabilities")

    def _read(self) -> dict:
        while b"\n" not in self.buf:
            self.buf += self.sock.recv(65536)
        line, self.buf = self.buf.split(b"\n", 1)
        return json.loads(line)

    def cmd(self, name: str, **args) -> dict:
        self.sock.sendall(json.dumps({"execute": name,
                                      "arguments": args}).encode())
        while True:
            msg = self._read()
            if "return" in msg or "error" in msg:
                return msg

    def hmp(self, line: str) -> str:
        return self.cmd("human-monitor-command",
                        **{"command-line": line}).get("return", "")


def run_twin(elf: Path, machine: str, qemu: Path, port: int = 13341,
             env: dict | None = None) -> bytes:
    proc = subprocess.Popen(
        [str(qemu), "-M", machine, "-kernel", str(elf), "-display", "none",
         "-serial", "null", "-monitor", "none",
         "-qmp", f"tcp:127.0.0.1:{port},server=on,wait=off"],
        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        for _ in range(100):
            try:
                q = Qmp(port)
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise RuntimeError("QEMU did not open its QMP port")
        time.sleep(1.0)
        q.cmd("stop")
        mem = _hexbytes(q.hmp(f"xp /2bx 0x{DATA_OFFSET + END:x}"))
        mem.update(_hexbytes(q.hmp(f"xp /{MAX}bx "
                                   f"0x{DATA_OFFSET + RESULTS:x}")))
        q.cmd("quit")
    finally:
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
    return _span(mem, DATA_OFFSET)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="py -m harness.pic18_isa",
                                 description=__doc__.splitlines()[0])
    ap.add_argument("where", choices=("sim", "twin"))
    ap.add_argument("elf", type=Path)
    ap.add_argument("--device", default="PIC18F57Q43")
    ap.add_argument("--machine", default="pic18-kit,chip=pic18f57q43-soc,"
                    "led0-pad=RF3,sw0-pad=RB4")
    ap.add_argument("--qemu", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    if args.where == "sim":
        data = run_sim(args.elf, args.device)
    else:
        from tools.pp.qemu import find_qemu, qemu_env
        data = run_twin(args.elf, args.machine,
                        args.qemu or find_qemu(target="pic18"),
                        env=qemu_env())
    args.out.write_bytes(data)
    print(f"{len(data)} result bytes -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

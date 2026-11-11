# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Run one image on pp-qemu and on Renode in lockstep over GDB and compare
the CPU after every instruction (playbooks/renode-cores.md, "Testing").

    py -m tools.pp_renode lockstep <elf> --core avr [--steps N] [--until SYM]

Both engines run the image from reset, one instruction per GDB step ('s');
after each step the general registers ('g': the same layout on both, the
one pp-qemu's gdbstub has) are compared. The first difference stops the
run with the instruction before it. pp-qemu, which runs the kits against
silicon, is the reference: a difference is Renode's to explain.

The image must keep to the CPU and its memories: the Renode platform here
has the core, its flash and its RAM, nothing else. pp-qemu runs the whole
kit; a peripheral access would read differently.

Each core: CORES[name] says pp-qemu's machine and binary, Renode's CPU
class, its cpuType and the memories (playbooks/renode-cores.md).
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from typing import Callable
from pathlib import Path

from .run import _monitor_path, find_renode, own_config

MODELS = Path(__file__).resolve().parent / "models"


@dataclass
class Core:
    qemu_target: str        # pp-qemu's target (tools.pp.qemu.find_qemu)
    machine: str            # pp-qemu's machine
    cpu_class: str          # Renode's CPU class (a .cs in models/)
    cpu_type: str
    cpu_args: dict          # more constructor arguments
    memories: list          # (name, base, size) on Renode's system bus
    reg_layout: list        # ('g' packet) (name, bytes), in order
    # [renode/pic18] memory compared after every step too: (name, base,
    # size) read over GDB on both engines; core registers that live in
    # the bus space and not in the 'g' packet
    step_memory: list = field(default_factory=list)
    # more peripherals on Renode's platform (repl lines), their classes in
    # the CPU class's .cs
    extra: list = field(default_factory=list)
    until: str = "done"     # where a run stops by default
    # [renode/pic18] more constructor arguments from the image (what the
    # SoC would take from its configuration bits)
    elf_args: Callable[[Path], dict] | None = None


CORES = {
    # AVR64EA48 (AVRxt): flash at 0, data space at 0x800000; SRAM
    # 0x6800-0x7FFF (DS40002324, Memory Map); SP after reset 0x7FFF
    "avr": Core("avr", "avr64ea48-cnano", "PP_AvrCpu", "avrxt", {"initSp": "0x7FFF"},
                [("flash", 0x0, 0x10000), ("sram", 0x806800, 0x1800)],
                [(f"r{i}", 1) for i in range(32)] + [("sreg", 1), ("sp", 2), ("pc", 4)]),
    # PIC18F57Q43 (pic18v6): program memory at 0, data memory at 0x800000,
    # the GPRs 0x500-0x25FF again at 0xC00000 (pp-qemu's PIC18_OFFSET_RAM;
    # DS40002147H 9.4: SFRs 0x000-0x4FF, GPRs from 0x500); the access bank
    # 0x500-0x55F and 0x460-0x4FF; a 127-entry return stack. pp-qemu's 'g'
    # packet is PC, WREG, STATUS, BSR: the other core registers (FSRs,
    # PROD, TBLPTR, TABLAT, PCLATH/U, STKPTR, TOS: 0x4D8-0x4FF but PCON0-2
    # at 0x4F0-0x4F2) are read
    # as memory after every step, and the access RAM with them.
    "pic18": Core("pic18",
                  "pic18-kit,chip=pic18f57q43-soc,led0-pad=RF3,sw0-pad=RB4,"
                  "vcom-tx-pad=RF0,vcom-rx-pad=RF1",
                  "PP_Pic18Cpu", "pic18v6",
                  {"ramBase": "0x500", "ramEnd": "0x2600", "accessRam": "0x500",
                   "accessSfr": "0x400", "stackDepth": "127"},
                  [("flash", 0x0, 0x20000), ("config", 0x300000, 0x400),
                   ("gpr", 0xC00400, 0x2400)],
                  [("pc", 4), ("wreg", 1), ("status", 1), ("bsr", 1)],
                  step_memory=[("core", 0x8004D8, 0x18), ("core2", 0x8004F3, 0x0D),
                               ("access", 0xC00500, 0x60)],
                  extra=["core: Miscellaneous.PP_Pic18CoreRegs @ sysbus 0x8004D8",
                         "    cpu: cpu", ""],
                  until="loop", elf_args=lambda elf: pic18_config_args(elf)),
}


def pic18_config_args(elf: Path, device: str = "pic18f57q43") -> dict:
    """What PP_Pic18Soc takes from the configuration bits, for a platform
    without it: XINST = 0 turns the extended instruction set on
    (DS40002147H 8.5); the field from devices/<device>.json."""
    import json

    from elftools.elf.elffile import ELFFile
    from tools import store
    dev = json.loads(store.path(f"devices/{device}.json").read_text(encoding="utf-8"))
    cfg = {c["address"]: c for c in dev["config"]}
    data = {a: c["default"] for a, c in cfg.items()}
    with elf.open("rb") as f:
        for seg in ELFFile(f).iter_segments():
            if seg["p_type"] == "PT_LOAD" and seg["p_filesz"]:
                for i, b in enumerate(seg.data()):
                    if seg["p_paddr"] + i in data:
                        data[seg["p_paddr"] + i] = b
    for a, c in cfg.items():
        for fl in c["fields"]:
            if fl["name"] == "XINST":
                return {"xinst": "true" if not (data[a] >> fl["shift"]) & 1 else "false"}
    return {}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Rsp:
    """A GDB remote serial protocol client: enough to step and read."""

    def __init__(self, port: int, timeout: float = 60.0):
        deadline = time.monotonic() + timeout
        while True:
            try:
                self.s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.2)
        self.buf = b""

    def _read(self) -> bytes:
        chunk = self.s.recv(65536)
        if not chunk:
            raise ConnectionError("GDB server closed")
        return chunk

    def command(self, data: str, want=None) -> str:
        """Send @data, return the first reply @want accepts (Renode sends
        a stop reply of its own after the first '?': skip such)."""
        cs = sum(data.encode()) & 0xFF
        self.s.sendall(f"${data}#{cs:02x}".encode())
        while True:
            pkt = self._packet()
            if want is None or want(pkt):
                return pkt

    def _packet(self) -> str:
        while True:
            # skip acks and notifications until a whole packet is in
            start = self.buf.find(b"$")
            if start >= 0:
                end = self.buf.find(b"#", start)
                if end >= 0 and len(self.buf) >= end + 3:
                    pkt = self.buf[start + 1:end].decode(errors="replace")
                    self.buf = self.buf[end + 3:]
                    self.s.sendall(b"+")
                    return pkt
            self.buf += self._read()

    def regs(self) -> str:
        return self.command("g", lambda p: p[:1] not in ("S", "T", "O", "W"))

    def step(self) -> str:
        return self.command("s", lambda p: p[:1] in ("S", "T"))

    def close(self) -> None:
        try:
            self.s.close()
        except OSError:
            pass


def decode(layout: list, g: str) -> dict:
    out, pos = {}, 0
    for name, size in layout:
        raw = bytes.fromhex(g[pos:pos + 2 * size])
        out[name] = int.from_bytes(raw, "little")
        pos += 2 * size
    return out


def start_qemu(core: Core, elf: Path, port: int, log: Path) -> subprocess.Popen:
    from tools.pp.qemu import find_qemu, qemu_env
    cmd = [str(find_qemu(target=core.qemu_target)), "-M", core.machine, "-display", "none", "-monitor", "none",
           "-serial", "null", "-kernel", str(elf),
           "-gdb", f"tcp:127.0.0.1:{port}", "-S"]
    return subprocess.Popen(cmd, stdout=log.open("wb"), stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, env=qemu_env())


def renode_platform(core: Core, out: Path, elf: Path | None = None) -> Path:
    cpu_args = dict(core.cpu_args)
    if core.elf_args and elf:
        cpu_args.update(core.elf_args(elf))
    args = "".join(f"\n    {k}: {v}" for k, v in cpu_args.items())
    lines = [f"cpu: CPU.{core.cpu_class} @ sysbus", f'    cpuType: "{core.cpu_type}"{args}', ""]
    for name, base, size in core.memories:
        lines += [f"{name}: Memory.MappedMemory @ sysbus 0x{base:X}", f"    size: 0x{size:X}", ""]
    lines += core.extra
    repl = out / "lockstep.repl"
    repl.write_text("\n".join(lines), encoding="utf-8")
    return repl


def start_renode(core: Core, elf: Path, port: int, out: Path, log: Path) -> subprocess.Popen:
    repl = renode_platform(core, out, elf)
    resc = out / "lockstep.resc"
    resc.write_text("\n".join([
        f"include @{_monitor_path(MODELS / (core.cpu_class + '.cs'))}",
        'mach create "lockstep"',
        f"machine LoadPlatformDescription @{_monitor_path(repl)}",
        f"sysbus LoadELF @{_monitor_path(elf)}",
        f"machine StartGdbServer {port}", ""]), encoding="utf-8")
    return subprocess.Popen(
        [str(find_renode()), "--disable-gui", "--plain", "--port", "-1",
         *own_config(out), _monitor_path(resc)],
        stdout=log.open("wb"), stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)


def symbol(elf: Path, name: str) -> int | None:
    """The address of @name in @elf (ELF32 little-endian symbol table)."""
    from elftools.elf.elffile import ELFFile        # pyelftools
    with elf.open("rb") as f:
        tab = ELFFile(f).get_section_by_name(".symtab")
        hits = tab.get_symbol_by_name(name) if tab else None
        return hits[0]["st_value"] if hits else None


# [renode/pic18] PIC18 BRA $ (BRA -1: 1101 0 11111111111, DS40002147H 44)
PIC18_BRA_SELF = b"\xff\xd7"


def stop_address(elf: Path, until: str) -> int | None:
    """Where a run stops: @until a symbol of @elf, an address ("0x1A2"), or
    "loop", the first branch to itself in the image's code (pic-as images
    carry no symbols for their labels: firmware/pic18-hello/isa.s ends
    "done: bra done")."""
    if until.startswith("0x"):
        return int(until, 16)
    if until != "loop":
        return symbol(elf, until)
    from elftools.elf.elffile import ELFFile
    with elf.open("rb") as f:
        for seg in ELFFile(f).iter_segments():
            if seg["p_type"] != "PT_LOAD" or not seg["p_filesz"] or seg["p_paddr"] >= 0x200000:
                continue
            data, base = seg.data(), seg["p_paddr"]
            for i in range(base % 2, len(data) - 1, 2):
                if data[i:i + 2] == PIC18_BRA_SELF:
                    return base + i
    return None


def read_memory(c: Rsp, spans: list) -> dict:
    """The (name, base, size) spans over GDB, as hex text by name."""
    return {name: c.command(f"m{base:x},{size:x}", lambda p: p[:1] not in ("S", "T", "O"))
            for name, base, size in spans}


def memory_diff(spans: list, a: dict, b: dict) -> str | None:
    for name, base, _ in spans:
        x, y = a[name], b[name]
        if x != y:
            i = next((i for i in range(0, min(len(x), len(y)), 2) if x[i:i + 2] != y[i:i + 2]), 0)
            return (f"{name} at {base + i // 2:#x}: qemu {x[i:i + 2] or '-'} "
                    f"renode {y[i:i + 2] or '-'}")
    return None


def run_to(elf: Path, core_name: str = "avr", until: str = "done",
           memory: tuple[int, int] | None = None, out: Path | None = None) -> Result:
    """Run both engines at full speed (translation blocks of many
    instructions, chained) to the symbol @until and compare the registers
    and @memory (data-space base, size: read over GDB) there."""
    core = CORES[core_name]
    tmp = Path(out or tempfile.mkdtemp(prefix="pp-lockstep-"))
    tmp.mkdir(parents=True, exist_ok=True)
    stop_pc = stop_address(elf, until)
    qport, rport = free_port(), free_port()
    procs = [start_qemu(core, elf, qport, tmp / "qemu.log"),
             start_renode(core, elf, rport, tmp, tmp / "renode.log")]
    q = r = None
    try:
        q, r = Rsp(qport, 30), Rsp(rport, 120)
        seen = {}
        for name, c in (("qemu", q), ("renode", r)):
            c.command("?")
            c.command(f"Z0,{stop_pc:x},2", lambda p: p in ("OK", "") or p.startswith("E"))
            c.command("c", lambda p: p[:1] in ("S", "T"))
            regs = decode(core.reg_layout, c.regs())
            mem = c.command(f"m{memory[0]:x},{memory[1]:x}",
                            lambda p: p[:1] not in ("S", "T", "O")) if memory else ""
            seen[name] = (regs, mem, read_memory(c, core.step_memory))
        (a, ma, sa), (b, mb, sb) = seen["qemu"], seen["renode"]
        if a != b:
            diff = ", ".join(f"{k}: qemu {a[k]:#x} renode {b[k]:#x}" for k in a if a[k] != b[k])
            return Result(0, f"at {until}: {diff}", a)
        if memory_diff(core.step_memory, sa, sb):
            return Result(0, f"at {until}: {memory_diff(core.step_memory, sa, sb)}", a)
        if ma != mb:
            first = next(i for i in range(0, min(len(ma), len(mb)), 2) if ma[i:i + 2] != mb[i:i + 2])
            return Result(0, f"at {until}: memory differs from {memory[0] + first // 2:#x}", a)
        return Result(0, None, a)
    finally:
        for c in (q, r):
            if c:
                c.close()
        for p in procs:
            p.kill()
            p.wait()


def renode_at(elf: Path, core_name: str = "avr", until: str = "done",
              out: Path | None = None) -> dict:
    """Renode alone: run @elf to the symbol @until, its registers there
    (for checks against the data sheet where pp-qemu differs)."""
    core = CORES[core_name]
    tmp = Path(out or tempfile.mkdtemp(prefix="pp-lockstep-"))
    tmp.mkdir(parents=True, exist_ok=True)
    port = free_port()
    proc = start_renode(core, elf, port, tmp, tmp / "renode.log")
    r = None
    try:
        r = Rsp(port, 120)
        r.command("?")
        r.command(f"Z0,{stop_address(elf, until):x},2", lambda p: p in ("OK", "") or p.startswith("E"))
        r.command("c", lambda p: p[:1] in ("S", "T"))
        return decode(core.reg_layout, r.regs())
    finally:
        if r:
            r.close()
        proc.kill()
        proc.wait()


def renode_read(elf: Path, core_name: str, until: str, spans: list,
                out: Path | None = None) -> dict:
    """[renode/pic18] Renode alone: run @elf to @until (as run_to()) and
    read the (name, base, size) @spans there, as bytes by name (for checks
    against a golden result buffer)."""
    core = CORES[core_name]
    tmp = Path(out or tempfile.mkdtemp(prefix="pp-lockstep-"))
    tmp.mkdir(parents=True, exist_ok=True)
    port = free_port()
    proc = start_renode(core, elf, port, tmp, tmp / "renode.log")
    r = None
    try:
        r = Rsp(port, 120)
        r.command("?")
        r.command(f"Z0,{stop_address(elf, until):x},2", lambda p: p in ("OK", "") or p.startswith("E"))
        r.command("c", lambda p: p[:1] in ("S", "T"))
        return {k: bytes.fromhex(v) for k, v in read_memory(r, spans).items()}
    finally:
        if r:
            r.close()
        proc.kill()
        proc.wait()


@dataclass
class Result:
    steps: int
    mismatch: str | None        # None: identical all the way
    last: dict                  # the reference's registers at the end


def lockstep(elf: Path, core_name: str = "avr", steps: int = 100000,
             until: str | None = "done", out: Path | None = None) -> Result:
    core = CORES[core_name]
    tmp = Path(out or tempfile.mkdtemp(prefix="pp-lockstep-"))
    tmp.mkdir(parents=True, exist_ok=True)
    stop_pc = stop_address(elf, until) if until else None
    qport, rport = free_port(), free_port()
    procs = [start_qemu(core, elf, qport, tmp / "qemu.log"),
             start_renode(core, elf, rport, tmp, tmp / "renode.log")]
    q = r = None
    try:
        q = Rsp(qport, 30)
        r = Rsp(rport, 120)
        q.command("?")
        r.command("?")
        prev = None
        for n in range(steps + 1):
            gq, gr = q.regs(), r.regs()
            a, b = decode(core.reg_layout, gq), decode(core.reg_layout, gr)
            where = f"after the instruction at {prev['pc']:#x}" if prev else "at reset"
            if a != b:
                diff = ", ".join(f"{k}: qemu {a[k]:#x} renode {b[k]:#x}"
                                 for k in a if a[k] != b[k])
                return Result(n, f"step {n}, {where}: {diff}", a)
            if core.step_memory:
                diff = memory_diff(core.step_memory, read_memory(q, core.step_memory),
                                   read_memory(r, core.step_memory))
                if diff:
                    return Result(n, f"step {n}, {where}: {diff}", a)
            if stop_pc is not None and a["pc"] == stop_pc:
                return Result(n, None, a)
            prev = a
            q.step()
            r.step()
        return Result(steps, None, a)
    finally:
        for c in (q, r):
            if c:
                c.close()
        for p in procs:
            p.kill()
            p.wait()


def main(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="py -m tools.pp_renode lockstep")
    ap.add_argument("elf", type=Path)
    ap.add_argument("--core", default="avr", choices=sorted(CORES))
    ap.add_argument("--steps", type=int, default=100000)
    ap.add_argument("--until", default=None,
                    help="stop at this symbol, address (0x...) or 'loop' (the "
                         "first branch to itself); default: the core's")
    ap.add_argument("--out", type=Path, help="keep the logs here")
    ap.add_argument("--run", action="store_true",
                    help="run at full speed to --until, compare registers and --memory")
    ap.add_argument("--memory", help="base,size (hex) of memory to compare with --run")
    a = ap.parse_args(argv)
    a.until = a.until or CORES[a.core].until
    if a.run:
        mem = tuple(int(x, 16) for x in a.memory.split(",")) if a.memory else None
        res = run_to(a.elf, a.core, a.until, mem, a.out)
        if res.mismatch:
            print(f"DIFFER {res.mismatch}")
            return 1
        print(f"SAME at {a.until} (pc {res.last['pc']:#x})")
        return 0
    res = lockstep(a.elf, a.core, a.steps, a.until, a.out)
    if res.mismatch:
        print(f"DIFFER {res.mismatch}")
        return 1
    print(f"SAME for {res.steps} instructions (pc {res.last['pc']:#x})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

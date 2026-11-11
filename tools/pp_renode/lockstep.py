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
from dataclasses import dataclass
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
    # Monitor commands that load the image (elf, out folder); None: LoadELF
    loader: object = None
    # A breakpoint's address for a symbol's value (PIC24: program word P
    # is at bus address 2 * P, as in pp-qemu)
    bp_scale: int = 1
    # The kit whose whole Renode platform runs the image (its SFRs read as
    # pp-qemu's do); "" for the core and memories alone
    board: str = ""


def _pic24_loader(elf: Path, out: Path) -> list[str]:
    from .pic24 import load_commands
    return load_commands(elf, out, _monitor_path)


_PIC24_REGS = [(f"w{i}", 2) for i in range(16)] + [("pc", 4), ("sr", 2)]


CORES = {
    # AVR64EA48 (AVRxt): flash at 0, data space at 0x800000; SRAM
    # 0x6800-0x7FFF (DS40002324, Memory Map); SP after reset 0x7FFF
    "avr": Core("avr", "avr64ea48-cnano", "PP_AvrCpu", "avrxt", {"initSp": "0x7FFF"},
                [("flash", 0x0, 0x10000), ("sram", 0x806800, 0x1800)],
                [(f"r{i}", 1) for i in range(32)] + [("sreg", 1), ("sp", 2), ("pc", 4)]),
    # PIC24FJ256GA705 (PIC24F): flash 0x2AF00 words, the bus at twice the
    # program address; the CPU's registers below 0x56, RAM 0x0800-0x47FF
    # (DS30010118E, Table 4-1, Figure 4-3); the data space at 0x04000000
    # (pp-qemu). The memories serve a run without the kit (board "")
    "pic24f": Core("pic24", "pic24fj256ga7-curiosity", "PP_Pic24Cpu", "pic24f",
                   {"coreRegsEnd": "0x56"},
                   [("flash", 0x0, 0x56000), ("sfr", 0x04000000, 0x800),
                    ("ram", 0x04000800, 0x4000)],
                   _PIC24_REGS, _pic24_loader, 2, "dm240016"),
    # dsPIC33CK64MC105 (dsPIC33C): flash 0xAF00 words, the CPU's registers
    # below 0x5C, SFRs to 0x0FFF, RAM 0x1000-0x2FFF (DS70005399)
    "dspic33": Core("pic24", "dspic33ck64mc105-cnano", "PP_Pic24Cpu", "dspic33",
                    {"coreRegsEnd": "0x5C"},
                    [("flash", 0x0, 0x16000), ("sfr", 0x04000000, 0x1000),
                     ("ram", 0x04001000, 0x2000)],
                    _PIC24_REGS, _pic24_loader, 2, "ev88g73a"),
}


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
    from tools.pp.kits import expand
    from tools.pp.qemu import find_qemu, qemu_env
    cmd = [str(find_qemu(target=core.qemu_target)), "-M", expand(core.machine), "-display", "none",
           "-monitor", "none",
           "-serial", "null", "-kernel", str(elf),
           "-gdb", f"tcp:127.0.0.1:{port}", "-S"]
    return subprocess.Popen(cmd, stdout=log.open("wb"), stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, env=qemu_env())


def renode_platform(core: Core, out: Path) -> Path:
    args = "".join(f"\n    {k}: {v}" for k, v in core.cpu_args.items())
    lines = [f"cpu: CPU.{core.cpu_class} @ sysbus", f'    cpuType: "{core.cpu_type}"{args}', ""]
    for name, base, size in core.memories:
        lines += [f"{name}: Memory.MappedMemory @ sysbus 0x{base:X}", f"    size: 0x{size:X}", ""]
    repl = out / "lockstep.repl"
    repl.write_text("\n".join(lines), encoding="utf-8")
    return repl


def start_renode(core: Core, elf: Path, port: int, out: Path, log: Path) -> subprocess.Popen:
    if core.board:
        from .platform import generate
        plat = generate(core.board, out / "platform", elf=elf)
        script = [f"include @{_monitor_path(m)}" for m in plat.models] + [
            'mach create "lockstep"',
            f"machine LoadPlatformDescription @{_monitor_path(plat.repl)}",
            *plat.setup, *plat.load(elf)]
    else:
        repl = renode_platform(core, out)
        script = [
            f"include @{_monitor_path(MODELS / (core.cpu_class + '.cs'))}",
            'mach create "lockstep"',
            f"machine LoadPlatformDescription @{_monitor_path(repl)}",
            *(core.loader(elf, out) if core.loader else [f"sysbus LoadELF @{_monitor_path(elf)}"])]
    resc = out / "lockstep.resc"
    resc.write_text("\n".join([*script, f"machine StartGdbServer {port}", ""]), encoding="utf-8")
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


def run_to(elf: Path, core_name: str = "avr", until: str = "done",
           memory: tuple[int, int] | None = None, out: Path | None = None) -> Result:
    """Run both engines at full speed (translation blocks of many
    instructions, chained) to the symbol @until and compare the registers
    and @memory (data-space base, size: read over GDB) there."""
    core = CORES[core_name]
    tmp = Path(out or tempfile.mkdtemp(prefix="pp-lockstep-"))
    tmp.mkdir(parents=True, exist_ok=True)
    stop_pc = symbol(elf, until)
    qport, rport = free_port(), free_port()
    procs = [start_qemu(core, elf, qport, tmp / "qemu.log"),
             start_renode(core, elf, rport, tmp, tmp / "renode.log")]
    q = r = None
    try:
        q, r = Rsp(qport, 30), Rsp(rport, 120)
        seen = {}
        for name, c in (("qemu", q), ("renode", r)):
            c.command("?")
            c.command(f"Z0,{stop_pc * core.bp_scale:x},2", lambda p: p in ("OK", "") or p.startswith("E"))
            c.command("c", lambda p: p[:1] in ("S", "T"))
            regs = decode(core.reg_layout, c.regs())
            mem = c.command(f"m{memory[0]:x},{memory[1]:x}",
                            lambda p: p[:1] not in ("S", "T", "O")) if memory else ""
            seen[name] = (regs, mem)
        (a, ma), (b, mb) = seen["qemu"], seen["renode"]
        if a != b:
            diff = ", ".join(f"{k}: qemu {a[k]:#x} renode {b[k]:#x}" for k in a if a[k] != b[k])
            return Result(0, f"at {until}: {diff}", a)
        if memory and not (len(ma) == len(mb) == 2 * memory[1]):
            return Result(0, f"at {until}: memory read short (qemu {len(ma) // 2}, "
                             f"renode {len(mb) // 2} of {memory[1]} bytes)", a)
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
        r.command(f"Z0,{symbol(elf, until) * core.bp_scale:x},2",
                  lambda p: p in ("OK", "") or p.startswith("E"))
        r.command("c", lambda p: p[:1] in ("S", "T"))
        return decode(core.reg_layout, r.regs())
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
    stop_pc = symbol(elf, until) if until else None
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
            if a != b:
                diff = ", ".join(f"{k}: qemu {a[k]:#x} renode {b[k]:#x}"
                                 for k in a if a[k] != b[k])
                where = f"after the instruction at {prev['pc']:#x}" if prev else "at reset"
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
    ap.add_argument("--until", default="done", help="stop at this symbol")
    ap.add_argument("--out", type=Path, help="keep the logs here")
    ap.add_argument("--run", action="store_true",
                    help="run at full speed to --until, compare registers and --memory")
    ap.add_argument("--memory", help="base,size (hex) of memory to compare with --run")
    a = ap.parse_args(argv)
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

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
class, its cpuType and the memories (playbooks/renode-cores.md). A core
whose CPU cannot run without its device (the PIC16: GPRs and SFRs share the
data space) names a board instead, and Renode runs the board's platform
(platform.generate()) with its loader, pp-qemu the kit.

--until takes a symbol, or a byte address (0x...). PIC images (pic-as)
carry no symbol table: their list file's (<image>.lst) is read, in words.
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
    board: str | None = None    # renode/pic16: the board's platform instead


CORES = {
    # AVR64EA48 (AVRxt): flash at 0, data space at 0x800000; SRAM
    # 0x6800-0x7FFF (DS40002324, Memory Map); SP after reset 0x7FFF
    "avr": Core("avr", "avr64ea48-cnano", "PP_AvrCpu", "avrxt", {"initSp": "0x7FFF"},
                [("flash", 0x0, 0x10000), ("sram", 0x806800, 0x1800)],
                [(f"r{i}", 1) for i in range(32)] + [("sreg", 1), ("sp", 2), ("pc", 4)]),
    # renode/pic16: the PIC16F18446 Curiosity Nano (DM164144), whose chip
    # firmware/pic16-insn targets; pp-qemu's 'g' packet (gdbstub.c)
    "pic16": Core("pic16", "pic16-kit,chip=pic16f18446-soc,led0-pad=RA2,sw0-pad=RC2",
                  "PP_Pic16Cpu", "pic16f1", {}, [],
                  [("w", 1), ("status", 1), ("bsr", 1), ("pclath", 1), ("fsr0", 2),
                   ("fsr1", 2), ("stkptr", 1), ("pc", 4)], board="dm164144"),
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
    from tools.pp.qemu import find_qemu, qemu_env
    cmd = [str(find_qemu(target=core.qemu_target)), "-M", core.machine, "-display", "none", "-monitor", "none",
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
        # renode/pic16: the board's platform, its models and loader
        from .platform import generate, load_command
        plat = generate(core.board, out / "plat")
        lines = [f"include @{_monitor_path(m)}" for m in plat.models] + [
            'mach create "lockstep"',
            f"machine LoadPlatformDescription @{_monitor_path(plat.repl)}",
            *plat.setup, load_command(plat, elf)]
    else:
        repl = renode_platform(core, out)
        lines = [f"include @{_monitor_path(MODELS / (core.cpu_class + '.cs'))}",
                 'mach create "lockstep"',
                 f"machine LoadPlatformDescription @{_monitor_path(repl)}",
                 f"sysbus LoadELF @{_monitor_path(elf)}"]
    resc = out / "lockstep.resc"
    resc.write_text("\n".join(lines + [f"machine StartGdbServer {port}", ""]),
                    encoding="utf-8")
    return subprocess.Popen(
        [str(find_renode()), "--disable-gui", "--plain", "--port", "-1",
         *own_config(out), _monitor_path(resc)],
        stdout=log.open("wb"), stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)


def symbol(elf: Path, name: str) -> int | None:
    """The address of @name in @elf (ELF32 little-endian symbol table); a
    byte address "0x..." as it is; a pic-as image's symbol from its list
    file, a word address, as a byte address."""
    import re
    if name.startswith("0x"):
        return int(name, 16)
    from elftools.elf.elffile import ELFFile        # pyelftools
    with elf.open("rb") as f:
        tab = ELFFile(f).get_section_by_name(".symtab")
        hits = tab.get_symbol_by_name(name) if tab else None
        if hits:
            return hits[0]["st_value"]
    lst = elf.with_suffix(".lst")
    if lst.is_file():
        # the list file's symbol table: "name ADDR" pairs, words
        m = re.search(rf"(?:^|\s){re.escape(name)} ([0-9A-F]{{4}})\b",
                      lst.read_text(errors="replace").split("Symbol Table")[-1])
        if m:
            return int(m.group(1), 16) * 2
    return None


def run_to(elf: Path, core_name: str = "avr", until: str = "done",
           memory: tuple[int, int] | list | None = None, out: Path | None = None) -> Result:
    """Run both engines at full speed (translation blocks of many
    instructions, chained) to the symbol @until and compare the registers
    and @memory (data-space base, size: read over GDB; or a list of such)
    there."""
    ranges = [memory] if isinstance(memory, tuple) else list(memory or [])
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
            c.command(f"Z0,{stop_pc:x},2", lambda p: p in ("OK", "") or p.startswith("E"))
            c.command("c", lambda p: p[:1] in ("S", "T"))
            regs = decode(core.reg_layout, c.regs())
            mem = [c.command(f"m{base:x},{size:x}", lambda p: p[:1] not in ("S", "T", "O"))
                   for base, size in ranges]
            seen[name] = (regs, mem)
        (a, ma), (b, mb) = seen["qemu"], seen["renode"]
        if a != b:
            diff = ", ".join(f"{k}: qemu {a[k]:#x} renode {b[k]:#x}" for k in a if a[k] != b[k])
            return Result(0, f"at {until}: {diff}", a)
        for (base, _), x, y in zip(ranges, ma, mb):
            if x != y:
                first = next((i for i in range(0, min(len(x), len(y)), 2) if x[i:i + 2] != y[i:i + 2]),
                             min(len(x), len(y)))
                return Result(0, f"at {until}: memory differs from {base + first // 2:#x}", a)
        return Result(0, None, a)
    finally:
        for c in (q, r):
            if c:
                c.close()
        for p in procs:
            p.kill()
            p.wait()


def renode_at(elf: Path, core_name: str = "avr", until: str = "done",
              out: Path | None = None, memory: list | None = None) -> dict:
    """Renode alone: run @elf to the symbol @until, its registers there
    (for checks against the data sheet where pp-qemu differs); with
    @memory ((base, size), ...) the bytes there too, under "memory"."""
    core = CORES[core_name]
    tmp = Path(out or tempfile.mkdtemp(prefix="pp-lockstep-"))
    tmp.mkdir(parents=True, exist_ok=True)
    port = free_port()
    proc = start_renode(core, elf, port, tmp, tmp / "renode.log")
    r = None
    try:
        r = Rsp(port, 120)
        r.command("?")
        r.command(f"Z0,{symbol(elf, until):x},2", lambda p: p in ("OK", "") or p.startswith("E"))
        r.command("c", lambda p: p[:1] in ("S", "T"))
        regs = decode(core.reg_layout, r.regs())
        if memory:
            regs["memory"] = b"".join(
                bytes.fromhex(r.command(f"m{base:x},{size:x}",
                                        lambda p: p[:1] not in ("S", "T", "O")))
                for base, size in memory)
        return regs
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
    ap.add_argument("--memory", action="append",
                    help="base,size (hex) of memory to compare with --run (repeatable)")
    a = ap.parse_args(argv)
    if a.run:
        mem = [tuple(int(x, 16) for x in m.split(",")) for m in a.memory or []]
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

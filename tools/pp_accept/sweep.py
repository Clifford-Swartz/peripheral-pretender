# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Every register of every kit, with no firmware and no compiler.

devices/<chip>.json says what each register of a chip does; QEMU's qtest mode
reads and writes them from outside with the CPU stopped. So a kit nobody has
written a test for still gets three checks:

    reset   every register reads its reset value after power-on
    mask    a write sticks in the bits the chip lets it, and only those
    fuzz    seeded random writes to everything, with time passing, must not
            bring the simulator down: firmware cannot crash a real chip

Findings are data, not failures, until someone has read them: each is a
(kind, ip, register) so one IP's mistake on 30 chips counts once, and what has
been read and accepted goes in acceptance/sweep-known.yaml with its reason.

    py -m tools.pp_accept sweep [--boards ...] [--seed N] [--jobs N]
"""

from __future__ import annotations

import collections
import json
import random
import re
import socket
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

import yaml

from tools import store
from tools.pp import kits
from tools.pp.ports import free_port
from tools.pp.qemu import find_qemu, machine_target, qemu_env

AVR_DATA = 0x800000     # where QEMU's AVR machines keep data space
# SP, SREG and the RAMPs: stock QEMU's AVR traps a store there back into the
# CPU that made it. From outside there is no such CPU, and it faults. Firmware
# has no other way in, and an AVR has no DMA to come from elsewhere.
AVR_TRAPPED = range(AVR_DATA + 0x38, AVR_DATA + 0x40)
WAIT_S = 20


@dataclass
class Finding:
    kind: str           # reset | mask | crash | hang | unmapped
    board: str
    device: str
    ip: str
    reg: str
    detail: str


class Dead(Exception):
    """QEMU went away, or stopped answering."""


class QTest:
    """QEMU's qtest protocol over a socket: one line out, one line back."""

    def __init__(self, machine: str, log: Path | None = None,
                 wait_s: float = WAIT_S):
        qemu = find_qemu(target=machine_target(machine))
        # From this process's block (tools/pp/ports.py): a port the kernel
        # picks is free again when closed here, for anyone, until QEMU binds
        port = free_port()
        args = [str(qemu), "-M", kits.expand(machine), "-accel", "qtest",
                "-display", "none", "-monitor", "none", "-serial", "null",
                "-chardev",
                f"socket,id=qt,host=127.0.0.1,port={port},server=on,wait=on",
                "-qtest", "chardev:qt", "-qtest-log", "none"]
        if log:
            args += ["-d", "unimp,guest_errors", "-D", str(log)]
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.PIPE,
                                     stdin=subprocess.DEVNULL, env=qemu_env())
        self.sock = None
        for _ in range(200):
            try:
                self.sock = socket.create_connection(("127.0.0.1", port), 1)
                break
            except OSError:
                if self.proc.poll() is not None:
                    raise Dead(self.stderr())
                time.sleep(0.05)
        if self.sock is None:
            self.close()
            raise Dead("no qtest socket")
        self.sock.settimeout(wait_s)
        self.wait_s = wait_s
        self.buf = b""
        # The AVR's bus is 8 bits: its firmware has no wider access to make
        self.bytewise = machine_target(machine) == "avr"

    def stderr(self) -> str:
        try:
            _, err = self.proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            return ""
        lines = err.decode("utf-8", "replace").strip().splitlines()
        lines = [x for x in lines if "waiting for connection" not in x]
        return " ".join(lines)[-300:] + f" (exit 0x{self.proc.returncode & 0xFFFFFFFF:x})"

    def ask(self, line: str) -> str:
        try:
            self.sock.sendall(line.encode() + b"\n")
            while True:
                while b"\n" not in self.buf:
                    chunk = self.sock.recv(4096)
                    if not chunk:
                        raise Dead(self.stderr() or "socket closed")
                    self.buf += chunk
                reply, self.buf = self.buf.split(b"\n", 1)
                if not reply.startswith(b"IRQ"):
                    return reply.decode()
        except TimeoutError:
            raise Dead(f"no answer in {self.wait_s:g} s to {line!r}") from None
        except OSError as e:
            raise Dead(self.stderr() or str(e)) from None

    def read(self, addr: int, size: int) -> int:
        if self.bytewise and size > 1:
            return sum(self.read(addr + i, 1) << (8 * i) for i in range(size))
        name = {1: "readb", 2: "readw", 4: "readl", 8: "readq"}[size]
        return int(self.ask(f"{name} 0x{addr:x}").split()[1], 16)

    def write(self, addr: int, size: int, value: int) -> None:
        if self.bytewise and size > 1:
            for i in range(size):
                self.write(addr + i, 1, (value >> (8 * i)) & 0xFF)
            return
        name = {1: "writeb", 2: "writew", 4: "writel", 8: "writeq"}[size]
        self.ask(f"{name} 0x{addr:x} 0x{value:x}")

    def step(self, ns: int) -> None:
        self.ask(f"clock_step {ns}")

    def close(self) -> None:
        if self.sock:
            self.sock.close()
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()


def registers(device: dict):
    """(instance, ip, reg, element, address): every register of the default view of
    every instance, each element of an array."""
    offset = AVR_DATA if device["core"].get("arch", "").upper().startswith(
        "AVR") or device["device"]["name"].upper().startswith(
        ("AVR", "ATMEGA", "ATTINY")) else 0
    for inst in device["instances"]:
        ip = device["ips"].get(inst.get("ip") or "")
        if not ip or inst.get("base") is None or not ip.get("views"):
            continue
        view = next((v for v in ip["views"]
                     if v["mode"] == ip.get("default_view")), ip["views"][0])
        for reg in view["registers"]:
            if reg.get("alias_of"):
                continue
            for i in range(reg.get("count") or 1):
                yield inst, ip, reg, i, (offset + inst["base"] + reg["offset"]
                                         + i * (reg.get("stride") or 0))


def ours(ip: dict) -> bool:
    """Not the Arm core's: NVIC, SysTick and the like are QEMU's own, and the
    table has only their outline."""
    return not ip.get("core")


def readable(reg: dict) -> bool:
    return "R" in reg.get("access", "R") and not reg.get("read_side_effect")


def reset_of(ip: dict, reg: dict, element: int) -> tuple[int, int]:
    """(value, mask of the bits it covers) of @reg's @element after power-on:
    the table's reset, its overrides by element, without what fuses load."""
    view = next((v for v in ip["views"]
                 if v["mode"] == ip.get("default_view")), ip["views"][0])
    offset = reg["offset"] + element * (reg.get("stride") or 0)
    value, mask = reg["reset"], (1 << (8 * reg["size"])) - 1
    for o in view.get("reset_overrides") or ():
        if o["offset"] == offset:
            value = o["value"]
    for f in view.get("reset_from") or ():
        if f["reg_offset"] == offset:
            mask &= ~f["reg_mask"]
    return value & mask, mask


def sweep_reset(q: QTest, board: str, device: dict, out: list) -> None:
    name = device["device"]["name"]
    for inst, ip, reg, element, addr in registers(device):
        if not readable(reg) or not ours(ip):
            continue
        want, mask = reset_of(ip, reg, element)
        got = q.read(addr, reg["size"]) & mask
        if got != want:
            out.append(Finding("reset", board, name, inst["ip"], reg["name"],
                               f"{inst['name']}.{reg['name']}[{element}] reads "
                               f"0x{got:x}, table 0x{want:x}"))


# Commands, not storage: a strobe, a key, a request that clears itself
NOT_STORAGE = re.compile(
    r"(TGL|CLR|SET|KEY|READREQ|DFLLSYNC|ULPRREQ|WPMR|_FIFO|PINCTRLUPD)$")


def plain(reg: dict) -> bool:
    """A register a write can be judged on: no hook, no clear bits, no side
    effect, no protection, no synchronisation, and no SWRST, which a write of
    all ones would pull."""
    flags = set(reg.get("flags") or ())
    if NOT_STORAGE.search(reg["name"]) or any(
            f["name"] in ("SWRST", "RST") for f in reg.get("fields") or ()):
        return False
    return (reg.get("access") == "RW" and not reg.get("w1c")
            and not reg.get("enprot") and not reg.get("syncbusy")
            and not reg.get("read_side_effect") and reg.get("wmask")
            and not any(f.startswith("HOOK") for f in flags))


def sweep_mask(q: QTest, board: str, device: dict, out: list) -> None:
    name = device["device"]["name"]
    for inst, ip, reg, _, addr in registers(device):
        if not plain(reg) or not ours(ip) or addr in AVR_TRAPPED:
            continue
        size, wmask = reg["size"], reg["wmask"]
        ones = (1 << (8 * size)) - 1
        before = q.read(addr, size)
        for pattern in (ones, 0):
            q.write(addr, size, pattern)
            got = q.read(addr, size)
            want = (pattern & wmask) | (before & ~wmask & ones)
            if got != want:
                out.append(Finding(
                    "mask", board, name, inst["ip"], reg["name"],
                    f"{inst['name']}.{reg['name']} wrote 0x{pattern:x}, reads "
                    f"0x{got:x}, wmask says 0x{want:x}"))
                break
        q.write(addr, size, before)


# What a register is given: extremes find the divides by zero and the loops
FUZZ_VALUES = (0, 1, 2, 0xFF, 0xFFFF, 0xFFFFFFFF, 0x80000000, 0x55555555,
               0xAAAAAAAA)


def fuzz_ops(device: dict, board: str, seed: int, writes: int) -> list[tuple]:
    """The whole of a fuzz run, decided before any of it runs: replaying a
    list is what makes a death reducible. ("w", addr, size, value, name),
    ("r", addr, size), ("s", ns)."""
    rng = random.Random(f"{seed}/{board}")
    regs = [r for r in registers(device) if "W" in r[2].get("access", "")
            and r[4] not in AVR_TRAPPED]
    ops: list[tuple] = []
    for n in range(writes if regs else 0):
        inst, ip, reg, _, addr = rng.choice(regs)
        size = reg["size"]
        value = rng.choice((rng.choice(FUZZ_VALUES),
                            rng.getrandbits(8 * size)))
        value &= (1 << (8 * size)) - 1
        ops.append(("w", addr, size, value, f"{inst['name']}.{reg['name']}"))
        if n % 7 == 0:
            ops.append(("s", rng.choice((1000, 100000, 2000000))))
        if n % 11 == 0:
            inst, ip, reg, _, addr = rng.choice(regs)
            if readable(reg):
                ops.append(("r", addr, reg["size"]))
    if ops:
        ops.append(("s", 10_000_000))
    return ops


def play_ops(machine: str, ops: list[tuple], wait_s: float = WAIT_S) -> str | None:
    """Why @ops bring a fresh machine down, or None if they do not."""
    q = QTest(machine, wait_s=wait_s)
    try:
        for op in ops:
            if op[0] == "w":
                q.write(op[1], op[2], op[3])
            elif op[0] == "r":
                q.read(op[1], op[2])
            else:
                q.step(op[1])
        return None
    except Dead as e:
        return str(e)
    finally:
        try:
            q.proc.kill()
        except OSError:
            pass
        q.close()


def same_death(a: str, b: str) -> bool:
    """Two deaths of one cause: a hang is a hang, a crash its first words."""
    if "no answer" in a or "no answer" in b:
        return "no answer" in a and "no answer" in b
    return a[:60] == b[:60]


def reduce_ops(machine: str, ops: list[tuple], death: str,
               wait_s: float = 4, budget: int = 400) -> list[tuple]:
    """The fewest of @ops that still die the same way, by ddmin: drop chunks,
    halving them until single ops, within @budget replays. Time steps stay
    with the writes they follow, as any other op."""
    runs = 0
    chunk = max(len(ops) // 2, 1)
    while chunk >= 1 and runs < budget:
        i, dropped = 0, False
        while i < len(ops) and runs < budget:
            trial = ops[:i] + ops[i + chunk:]
            runs += 1
            why = play_ops(machine, trial, wait_s) if trial else None
            if why and same_death(death, why):
                ops, dropped = trial, True
            else:
                i += chunk
        if chunk == 1 and not dropped:
            break
        chunk = max(chunk // 2, 1) if chunk > 1 else 1
    return ops


def describe(ops: list[tuple]) -> str:
    out = []
    for op in ops:
        if op[0] == "w":
            out.append(f"{op[4]}=0x{op[3]:x}")
        elif op[0] == "r":
            out.append(f"read 0x{op[1]:x}")
        else:
            out.append(f"step {op[1]}")
    return " ".join(out)


def sweep_fuzz(machine: str, board: str, device: dict, seed: int,
               writes: int, reduce: bool = False) -> list[Finding]:
    """@writes random writes at a fresh machine; a death is reported with what
    it takes to replay it."""
    name = device["device"]["name"]
    ops = fuzz_ops(device, board, seed, writes)
    if not ops:
        return []
    death = play_ops(machine, ops)
    if death is None:
        return []
    kind = "hang" if "no answer" in death else "crash"
    tail = [op for op in ops if op[0] == "w"][-6:]
    small = reduce_ops(machine, ops, death) if reduce else tail
    last = next((op for op in reversed(small) if op[0] == "w"), tail[-1])
    return [Finding(kind, board, name, last[4].split(".")[0], last[4],
                    f"seed {seed}: {death[:200]} after {describe(small)}")]


def boards() -> dict[str, dict]:
    """Board id -> board.json, with a device file, for every board here.
    PIC18 device files (from .PIC files) list SFRs, not instances: the
    sweep does not cover them yet."""
    found = {}
    for key, folder in store.boards().items():
        board = json.loads((folder / "board.json").read_text(encoding="utf-8"))
        path = store.find(f"devices/{board.get('device', '').lower()}.json")
        if path and '"instances"' in path.read_text(encoding="utf-8"):
            found[key] = board
    return dict(found)


def sweep_board(key: str, board: dict, seed: int, writes: int,
                kinds: tuple[str, ...], reduce: bool = False) -> list[Finding]:
    device = json.loads(store.path(
        f"devices/{board['device'].lower()}.json").read_text(encoding="utf-8"))
    machine, out = board["machine"], []
    name = device["device"]["name"]
    with tempfile.TemporaryDirectory() as d:
        try:
            q = QTest(machine)
        except Dead as e:
            return [Finding("crash", key, name, "", "", f"will not start: {e}")]
        try:
            if "reset" in kinds:
                sweep_reset(q, key, device, out)
            if "mask" in kinds:
                sweep_mask(q, key, device, out)
        except Dead as e:
            out.append(Finding("crash", key, name, "", "", str(e)[:300]))
        finally:
            try:
                q.proc.kill()
            except OSError:
                pass
            q.close()
    if "fuzz" in kinds and writes:
        out += sweep_fuzz(machine, key, device, seed, writes, reduce)
    return out


def run(keys: list[str] | None = None, seed: int = 1, writes: int = 20000,
        jobs: int = 8, kinds=("reset", "mask", "fuzz"),
        reduce: bool = False) -> list[Finding]:
    # A Renode-only kit has no QEMU machine: Renode's sweep covers it
    # (renode_kits.run, over these same boards())
    found = {k: b for k, b in boards().items() if not kits.renode_only(b)}
    chosen = {k: b for k, b in found.items() if not keys or k in keys}
    with ThreadPoolExecutor(jobs) as pool:
        results = pool.map(lambda kv: sweep_board(*kv, seed, writes, kinds, reduce),
                           chosen.items())
        return [f for r in results for f in r]


def grouped(findings: list[Finding]) -> dict:
    """(kind, ip, reg) -> the boards it shows on and one example."""
    out: dict = {}
    for f in findings:
        k = (f.kind, f.ip, f.reg)
        e = out.setdefault(k, {"boards": [], "detail": f.detail})
        e["boards"].append(f.board)
    return out


def load_known(path: Path) -> list[dict]:
    """acceptance/known/sweep.yaml: what has been read, and why it stands."""
    rules = yaml.safe_load(path.read_text(encoding="utf-8"))["known"]
    for r in rules:
        r["_ip"], r["_reg"] = re.compile(r["ip"]), re.compile(r["reg"])
    return rules


def explained(f: Finding, rules: list[dict]) -> dict | None:
    return next((r for r in rules if f.kind in r["kinds"]
                 and r["_ip"].search(f.ip) and r["_reg"].search(f.reg)), None)


def to_json(findings: list[Finding]) -> str:
    return json.dumps([asdict(f) for f in findings], indent=1)

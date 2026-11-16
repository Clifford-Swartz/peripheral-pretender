# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Acceptance scenarios on Renode: the steps scenario.py plays on QEMU and
the verdicts fleet.py gives, on the board's Renode platform through the
bench's RenodeSession (tools/pp_renode/session.py).

    py -m tools.pp_accept fleet --engine renode [--suites ...]
    py -m tools.pp_accept one <suite.yaml> <example> --elves DIR --engine renode

What carries across, and how:

- wait, press, release, send, reset: as on QEMU. SW0 is its pad driven low
  while pressed, the console a socket, reset Renode's machine Reset. A wait
  is in Renode's virtual time, the CPU at the chip's rate: QEMU keeps up
  with the host's clock, Renode often cannot, and a slow host must not
  change a verdict. "set" steps before any other apply before the CPU
  starts.
- set /machine/soc/<inst> <prop> <value>: the C# model's property, named as
  the QOM one in CamelCase: "sysbus.<inst> <Prop> <value>" ("ain" -> Ain,
  "tamper-in" -> TamperIn). probe reads one the same way, every few ms.
- qemu_args "-global mchp-<x>.<prop>=<v>": <Prop> set on every instance of
  the C# model PP_<X> before the CPU starts ("mchp-sercom.spi-loopback=on":
  sysbus.sercomN SpiLoopback true).
- the backlog, from Renode's log: accesses that reach no peripheral (QEMU's
  invalid_mem and unimplemented devices) and writes to an instance that is
  a plain PP_RegBlock, a register file with no behaviour (QEMU's generic
  block "write ... not modelled"), counted by instance as QEMU's are.
- a crash: Renode gone, or its log saying the CPU aborted.

What does not, so the row is skipped with the reason (state "skip"): a
machine option (",jumpers=..."), another QEMU argument, a property the
Renode model does not have, a board Renode cannot generate. An expectation
Renode cannot observe (pads: edges, frequency and duty come from pp-qemu's
event recorder) is left unchecked and named in the row; the others are
judged exactly as on QEMU.
"""

from __future__ import annotations

import asyncio
import json
import re
import tempfile
import time
from collections import Counter
from pathlib import Path

from tools import store

UNOBSERVED = ("pads",)          # expectations Renode cannot see yet
# Renode's log lines that mean the emulation is over
FATAL = re.compile(r"CPU abort|Unhandled exception|Lockup|\bFATAL\b")
# sysbus: [cpu: 0x1A2] ReadDoubleWord from non existing peripheral at 0x...
UNMAPPED = re.compile(r"(Read|Write)\w* (?:from|to) non existing peripheral "
                      r"at (0x[0-9A-Fa-f]+)")
# LogPeripheralAccess: "mclk: [cpu: 0x476] WriteUInt32 to 0x1C (unknown), ..."
ACCESS = re.compile(r"(\w+): \[cpu: [^\]]*\] (Write\w*) to (0x[0-9A-Fa-f]+)")
# pp-qemu logs 8 writes a register, then "further writes not logged"
PER_REGISTER = 9
# A wait of N virtual seconds may take this many times N of the host's
WAIT_LIMIT = 20
REPL_ENTRY = re.compile(r"^(\w+): ([\w.]+) @", re.M)


class Unsupported(Exception):
    """What the scenario asks for that this board on Renode cannot do."""


def board_of(machine: str) -> dict | None:
    """The board.json whose QEMU machine is @machine (options dropped)."""
    base = machine.split(",")[0]
    for folder in store.boards().values():
        board = json.loads((folder / "board.json").read_text(encoding="utf-8"))
        if board.get("machine") == base:
            return board
    return None


def why_not(machine: str) -> str | None:
    """Why @machine's board cannot play on Renode here; None if it can."""
    from tools.pp_renode.platform import console_sercom, has_cpu
    from tools.pp_renode.run import RenodeNotFound, find_renode
    from tools.pp_renode.session import _architecture
    try:
        find_renode()
    except RenodeNotFound as exc:
        return str(exc)
    board = board_of(machine)
    if board is None:
        return f"no board for machine {machine.split(',')[0]}"
    arch = _architecture(board.get("device", ""))
    if not has_cpu(arch, board.get("device", "")):
        return f"no Renode CPU for {arch or 'its device'}"
    if not console_sercom(board):
        return f"console {board.get('vcom', '?')[:20]!r} is not a SERCOM"
    return None


def camel(prop: str) -> str:
    """"tamper-in" -> "TamperIn": a QOM property's C# name."""
    return "".join(w[:1].upper() + w[1:] for w in re.split(r"[-_]", prop))


def monitor_value(value: str) -> str:
    """@value as the monitor takes it: numbers and booleans bare, the rest
    quoted ("3=1650")."""
    if value in ("on", "off", "true", "false"):
        return "true" if value in ("on", "true") else "false"
    try:
        int(value, 0)
        return value
    except ValueError:
        return '"' + value.replace('"', '\\"') + '"'


def instance(path: str) -> str:
    """"/machine/soc/adc0" -> "sysbus.adc0"."""
    m = re.fullmatch(r"/machine/soc/(\w+)", path)
    if not m:
        raise Unsupported(f"{path}: not a peripheral of the chip")
    return f"sysbus.{m.group(1)}"


def instances(repl: str) -> dict[str, str]:
    """Peripheral name -> its model's type name, from a platform's .repl. A
    register file the clock tree reads (clockSource: OSCCTRL, OSC32KCTRL)
    has behaviour through PP_Gclk, as pp-qemu's clock models have: it is
    "PP_RegBlock/clock", not a plain one."""
    out, name = {}, None
    for line in repl.splitlines():
        m = REPL_ENTRY.match(line)
        if m:
            name = m.group(1)
            out[name] = m.group(2).rsplit(".", 1)[-1]
        elif name and line.strip() == "clockSource: true":
            out[name] += "/clock"
    return out


def globals_to_commands(qemu_args: tuple[str, ...],
                        models: dict[str, str]) -> list[str]:
    """QEMU's "-global type.prop=value" as monitor commands on each instance
    of the matching C# model; anything else is Unsupported."""
    out, args = [], list(qemu_args)
    while args:
        flag = args.pop(0)
        if flag != "-global" or not args:
            raise Unsupported(f"QEMU argument {flag} (QEMU only)")
        m = re.fullmatch(r"mchp-([\w-]+)\.([\w-]+)=(.*)", args.pop(0))
        if not m:
            raise Unsupported(f"-global {flag}: not an mchp model's property")
        model = "PP_" + camel(m.group(1))
        names = sorted(n for n, k in models.items() if k == model)
        if not names:
            raise Unsupported(f"no {model} on this platform for "
                              f"-global mchp-{m.group(1)}")
        out += [f"sysbus.{n} {camel(m.group(2))} {monitor_value(m.group(3))}"
                for n in names]
    return out


def backlog(log: str, models: dict[str, str]) -> dict:
    """Renode's log as a model backlog, in the shape of tools/pp/unimp's:
    unmapped accesses (instance "unmapped") and writes to plain register
    files, by instance."""
    inst: Counter = Counter()
    regs: Counter = Counter()
    for kind, addr in UNMAPPED.findall(log):
        inst["unmapped"] += 1
        regs[f"unmapped {kind.lower()} {addr}"] += 1
    for name, _, offset in ACCESS.findall(log):
        key = f"{name} write {offset}"
        if models.get(name) == "PP_RegBlock" and regs[key] < PER_REGISTER:
            inst[name] += 1
            regs[key] += 1
    return {"total": sum(inst.values()), "instances": dict(inst),
            "entries": dict(regs.most_common(40)), "source": "renode log"}


def watched(models: dict[str, str]) -> list[str]:
    """Monitor commands that log every access to a plain register file."""
    return [f"sysbus LogPeripheralAccess sysbus.{n} true"
            for n, k in sorted(models.items()) if k == "PP_RegBlock"]


async def _probe(s, target: str, prop: str, out: list) -> None:
    while True:
        said = await s.monitor.execute(f"{target} {prop}")
        try:
            out.append(int(said.strip().split()[-1], 0))
        except (ValueError, IndexError):
            out.append(said.strip())
        await asyncio.sleep(0.003)


def _words(said: str) -> str:
    """Renode's answer on one line."""
    return " ".join(said.split())[-240:]


def set_command(arg: str) -> str:
    """A "set" step's monitor command."""
    path, prop, value = arg.split()
    return f"{instance(path)} {camel(prop)} {monitor_value(value)}"


async def wait_virtual(s, seconds: float, start: float | None = None) -> None:
    """Until Renode's virtual time is @seconds past @start (now if None):
    the board's own time, however fast the host carries it."""
    start = await s.virtual_s() if start is None else start
    if start is None:
        raise RuntimeError("Renode gives no virtual time")
    limit = time.monotonic() + WAIT_LIMIT * seconds + 30
    while True:
        t = await s.virtual_s()
        if t is not None and t - start >= seconds:
            return
        if time.monotonic() > limit:
            raise TimeoutError(f"{seconds:g} s of virtual time took over "
                               f"{WAIT_LIMIT * seconds + 30:.0f} s")
        await asyncio.sleep(0.02)


async def play(elf: Path, machine: str, steps: list[tuple[str, str]],
               leds=None, qemu_args: tuple[str, ...] = ()):
    """scenario.play on Renode: a ScenarioResult with the same records.

    Two differences from QEMU's, both so that the host's speed cannot
    change a verdict: the CPU runs at the chip's rate (no pacing), and a
    wait is in Renode's virtual time; the "set" steps before the first
    other step apply before the CPU starts (the input is there from the
    start, as the scenario means)."""
    from tools.pp_renode.platform import generate
    from tools.pp_renode.session import (MONITOR_ERROR, RenodeSession,
                                         SetupError)
    from .scenario import ScenarioResult, board_leds

    reason = why_not(machine)
    if reason:
        raise Unsupported(reason)
    if "," in machine:
        raise Unsupported(f"machine option {machine.split(',', 1)[1]} "
                          "(QEMU only)")
    board = board_of(machine)
    leds = board_leds(machine) if leds is None else leds
    lead = 0
    while lead < len(steps) and steps[lead][0] == "set":
        lead += 1
    with tempfile.TemporaryDirectory(prefix="pp-accept-") as d:
        models = instances(generate(board["id"], Path(d) / "plat").repl
                           .read_text(encoding="utf-8"))
        setup = (globals_to_commands(qemu_args, models) + watched(models) +
                 [set_command(arg) for _, arg in steps[:lead]])
        res = ScenarioResult(machine, str(elf), leds={l.id: [] for l in leds})
        res.engine, res.unobserved = "renode", list(UNOBSERVED)
        res.steps = [(0.0, f"set {arg}") for _, arg in steps[:lead]]
        uart: list[str] = []
        t0 = time.monotonic()
        now = lambda: round(time.monotonic() - t0, 3)

        def emit(msg: dict) -> None:
            if msg["type"] == "pins":
                for led in leds:
                    g = msg["pins"].get(led.pin[1].lower())
                    if not g:
                        continue
                    on = g[int(led.pin[2:])][1 if led.active_low else 0] > 0.5
                    trace = res.leds[led.id]
                    if not trace or trace[-1][1] != on:
                        trace.append((now(), on))
            elif msg["type"] == "uart":
                uart.append(msg["data"])
            elif msg["type"] == "status" and msg["state"] == "stopped":
                res.stopped = ("Renode stopped: "
                               + msg.get("stderr", ""))[-500:]

        log = Path(d) / "renode.log"
        s = RenodeSession(board, Path(elf), emit, log_file=log,
                          before_start=tuple(setup), pace=False)
        probes = []
        try:
            try:
                await s.start()
            except SetupError as exc:
                raise Unsupported(f"Renode: {_words(str(exc))}") from None
            t0 = time.monotonic()
            for kind, arg in steps[lead:]:
                res.steps.append((now(), f"{kind} {arg}".strip()))
                if kind == "wait":
                    await wait_virtual(s, float(arg))
                elif kind in ("press", "release"):
                    await s.press("sw0", kind == "press")
                elif kind == "send":
                    await s.uart_send(arg)
                elif kind == "reset":
                    await s.press("reset", True)
                elif kind == "set":
                    cmd = set_command(arg)
                    said = await s.monitor.execute(cmd)
                    if MONITOR_ERROR in said:
                        raise Unsupported(f"Renode: {_words(said)}")
                elif kind == "probe":
                    path, prop = arg.split()
                    target = instance(path)
                    said = await s.monitor.execute(f"{target} {camel(prop)}")
                    if MONITOR_ERROR in said:
                        raise Unsupported(f"Renode: {_words(said)}")
                    res.probes[arg] = []
                    probes.append(asyncio.create_task(
                        _probe(s, target, camel(prop), res.probes[arg])))
            await asyncio.sleep(0.2)            # the last frame
            res.virtual_s = await s.virtual_s()
        finally:
            for task in probes:
                task.cancel()
            await s.stop()
        text = log.read_text(encoding="utf-8", errors="replace") \
            if log.is_file() else ""
    res.backlog = backlog(text, models)
    fatal = FATAL.search(text)
    if fatal and res.stopped is None:
        line = text[text.rfind("\n", 0, fatal.start()) + 1:]
        res.stopped = line.split("\n", 1)[0][-300:]
    res.uart = "".join(uart).replace("\r", "")
    return res


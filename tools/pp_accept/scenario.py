# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Play a scenario on the twin and record what the board shows.

Examples never print PP:EXIT, and many need a button or UART input, so
the twin runs paced to the host clock (as in the web view) while a
scenario presses SW0, sends text or resets. Recorded: each LED's on/off
transitions with times, the UART output, and the model backlog (QEMU's
unimp/guest-error log). Always read the backlog before calling a run a
pass: a peripheral that only stores its registers can make an example
print "Success".

Steps, separated by ";":  wait <s> | press | release | send <text> | reset
| set <QOM path> <property> <value> | probe <QOM path> <property>
(<text> takes \\r and \\n escapes; set drives what a bench would: an ADC
input, a pad, e.g. "set /machine/soc/adc0 ain 4=1650").

probe samples a property from then on, every few milliseconds, into
ScenarioResult.probes: a DAC's output, say.

The event recorder, where the machine has one, also gives every pad that
changed in the run: its edges, frequency and duty (ScenarioResult.pads),
which the board's frame-rate LED view cannot see.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from tools import store
from tools.pp import trace as pptrace
from tools.pp.unimp import summarize_log
from tools.pp_web.session import Session

LOG_ITEMS = "unimp,guest_errors,invalid_mem"
# Harmony's PORT_Initialize leaves a pad low for a moment before main turns the
# LED off. The firmware does that, and a short frame on a busy host catches it.
BOOT_BLIP_S = 0.2


@dataclass
class Led:
    id: str
    pin: str                    # "PC05"
    active_low: bool


@dataclass
class ScenarioResult:
    machine: str
    elf: str
    steps: list[tuple[float, str]] = field(default_factory=list)
    leds: dict[str, list[tuple[float, bool]]] = field(default_factory=dict)
    uart: str = ""
    backlog: dict = field(default_factory=dict)
    stopped: str | None = None  # QEMU exited early: its last stderr
    pads: dict[str, dict] = field(default_factory=dict)  # edges, hz, duty
    probes: dict[str, list] = field(default_factory=dict)  # "path prop": values
    engine: str = "qemu"
    unobserved: list[str] = field(default_factory=list)   # expectations it cannot see
    virtual_s: float | None = None     # the engine's own time at the end, if it says

    def toggles(self, led: str) -> int:
        """Changes of @led, without a blip as the first thing seen"""
        trace = self.leds.get(led, [])
        if len(trace) > 1 and trace[1][0] - trace[0][0] < BOOT_BLIP_S:
            trace = trace[1:]
        return max(0, len(trace) - 1)

    def led_on(self, led: str) -> bool | None:
        """The LED at the end of the run (None: never seen)"""
        trace = self.leds.get(led)
        return trace[-1][1] if trace else None


def parse_steps(text: str) -> list[tuple[str, str]]:
    steps = []
    for part in text.split(";"):
        kind, _, arg = part.lstrip(" \t\n").partition(" ")
        if kind != "send":
            kind, arg = kind.strip(), arg.strip()
        if not kind:
            continue
        if kind not in ("wait", "press", "release", "send", "reset", "set",
                        "probe"):
            raise ValueError(f"unknown step {part!r}")
        if kind == "set" and len(arg.split()) != 3:
            raise ValueError(f"set takes a path, a property, a value: {part!r}")
        if kind == "probe" and len(arg.split()) != 2:
            raise ValueError(f"probe takes a path and a property: {part!r}")
        if kind == "wait":
            float(arg)
        steps.append((kind, arg.encode().decode("unicode_escape")
                      if kind == "send" else arg))
    return steps


def _qom_value(text: str) -> int | bool | str:
    if text in ("true", "false"):
        return text == "true"
    try:
        return int(text, 0)
    except ValueError:
        return text


def board_leds(machine: str) -> list[Led]:
    """The LEDs of the web board file that uses @machine."""
    base = machine.split(",")[0]
    for folder in store.boards().values():
        board = json.loads((folder / "board.json").read_text(encoding="utf-8"))
        if board["machine"] == base:
            return [Led(l["id"], l["pin"], l["active_low"]) for l in board["leds"]]
    return []


def pad_summary(store: pptrace.Store) -> dict[str, dict]:
    """Every pad that changed: edges, frequency in Hz and high fraction
    over the time from its first edge to its last. Virtual time: the
    firmware's own, whatever the host did."""
    seen: dict[int, list] = {}          # pin: [t0, t1, edges, high ns, t, level]
    for t, kind, src, a, b in store.records(0, store.now):
        if src != pptrace.SRC_PORT or kind not in (pptrace.PAD,
                                                   pptrace.PAD_BUSY):
            continue
        p = seen.setdefault(a, [t, t, 0, 0, t, 0])
        if p[5]:
            p[3] += t - p[4]
        if kind == pptrace.PAD:
            p[2] += 1
            p[5] = b & 1
            p[4] = t
        else:
            p[2] += b & 0xFFFFFF
            p[3] += pptrace.WINDOW_NS * (b >> 24) // 255
            p[5] = 0
            p[4] = t + pptrace.WINDOW_NS
        p[1] = p[4]
    out = {}
    for pin, (t0, t1, edges, high, _, _) in seen.items():
        span = t1 - t0
        out[store.pad_name(pin)] = {
            "edges": edges,
            "hz": round(edges / 2 * 1e9 / span, 1) if span else 0,
            "duty": round(high / span, 3) if span else 0}
    return out


async def _probe(s: Session, path: str, prop: str, out: list) -> None:
    while True:
        out.append(await s.qmp.execute("qom-get", path=path, property=prop))
        await asyncio.sleep(0.003)


async def play(elf: Path, machine: str, steps: list[tuple[str, str]],
               leds: list[Led] | None = None,
               qemu_args: tuple[str, ...] = (),
               icount: int | None = None,
               engine: str = "qemu") -> ScenarioResult:
    """@steps on @machine running @elf; @engine "renode": on the board's
    Renode platform (renode.py; raises renode.Unsupported for what it
    cannot do). @icount: a fixed CPU rate on QEMU (-icount shift, sleep
    on) for an example that races its own DMA or timers, which shift=auto
    makes depend on the host's load; Renode's CPU always runs at a fixed
    rate."""
    if engine == "renode":
        from . import renode
        return await renode.play(elf, machine, steps, leds, qemu_args)
    if engine != "qemu":
        raise ValueError(f"unknown engine {engine!r}")
    leds = board_leds(machine) if leds is None else leds
    # The LEDs' groups alone: a one-port chip (SAM D11) has no group b
    groups = tuple(sorted({l.pin[1].lower() for l in leds})) or ("a",)
    res = ScenarioResult(machine, str(elf), leds={l.id: [] for l in leds})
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
            res.stopped = msg.get("stderr", "")[-500:]

    with tempfile.TemporaryDirectory() as d:
        log = Path(d) / "qemu.log"
        s = Session(machine, elf, emit, groups=groups,
                    extra_args=("-d", LOG_ITEMS, "-D", str(log), *qemu_args,
                                *(("-icount", f"shift={icount},sleep=on")
                                  if icount is not None else ())))
        await s.start()
        probes = []
        try:
            for kind, arg in steps:
                res.steps.append((now(), f"{kind} {arg}".strip()))
                if kind == "wait":
                    # in the twin's time, as on Renode: a loaded host must
                    # not change a verdict
                    await s.sleep(float(arg))
                elif kind in ("press", "release"):
                    await s.press("sw0", kind == "press")
                elif kind == "send":
                    await s.uart_send(arg)
                elif kind == "reset":
                    await s.press("reset", True)
                elif kind == "set":
                    path, prop, value = arg.split()
                    await s.set_prop(path, prop, _qom_value(value))
                elif kind == "probe":
                    path, prop = arg.split()
                    res.probes[arg] = []
                    probes.append(asyncio.create_task(
                        _probe(s, path, prop, res.probes[arg])))
            await asyncio.sleep(0.2)            # the last frame
        finally:
            for task in probes:
                task.cancel()
            await s.stop()
        if s.trace_store:
            res.pads = pad_summary(s.trace_store)
        res.backlog = summarize_log(log).as_dict()
    res.uart = "".join(uart).replace("\r", "")
    return res


def to_json(res: ScenarioResult) -> str:
    return json.dumps(asdict(res), indent=1)

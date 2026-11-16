# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The lab_* MCP tools: test instruments and the twin behind one interface
(tools/bench, docs/design/bench.md).

Each tool names a bench: a bench file (YAML: instruments, which board net
each channel is wired to, limits, safety) or "twin:<board>" for the twin
of a board ("twin:<board>@renode" or "@qemu" picks the twin's engine;
by default the kit's own). Without one, $PP_LAB_BENCH. A bench stays open between calls
(armed outputs stay armed) until lab_disarm closes it or the server ends;
opening one turns every output off. Calls name board nets ("pin:PC0",
"rail:3V3"), never instrument channels, so the same call means the same
thing on the twin and on the bench.

A change the bench's approval policy reserves for a person (arming an
output; with "every", each change) is asked through MCP elicitation: the
client shows the question to the person. A client that cannot ask gets a
refusal, never an approval. These tools are thin: everything is in
tools/bench, which the CLI (py -m tools.bench) uses too.
"""


import os
from pathlib import Path
from typing import Any

import anyio
from pydantic import BaseModel

try:                    # mcp 2.x
    from mcp.server.mcpserver import Context
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:     # mcp 1.x
    from mcp.server.fastmcp import Context
    from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations

from .. import store

MAX_EDGES = 300                 # edges listed per net
MAX_FRAMES = 400
_BENCHES: dict[str, Any] = {}


def _bench_mod():
    try:
        from .. import bench
    except ImportError as e:
        raise ToolError("the bench layer is not installed (pack 'bench'): "
                        f"{e}") from None
    return bench


def _errors():
    b = _bench_mod()
    from ..bench.benchfile import BenchFileError
    return (b.BenchError, b.InstrumentError, b.SafetyError, BenchFileError,
            ValueError, OSError, KeyError)


def _key(bench: str | None) -> str:
    key = bench or os.environ.get("PP_LAB_BENCH")
    if not key:
        raise ToolError("name a bench: a bench file, or twin:<board> "
                        "(e.g. twin:ev66e56a); or set PP_LAB_BENCH")
    if key.startswith("twin:"):
        return key
    path = Path(key).expanduser()
    if not path.is_absolute() and not path.exists():
        path = store.find(path) or path
    return str(path.resolve())


def _open(bench: str | None):
    key = _key(bench)
    b = _BENCHES.get(key)
    if b is None or not b.is_open:
        mod = _bench_mod()
        b = mod.Bench.named(key)
        b.open()
        _BENCHES[key] = b
    return b


async def _run(fn, *args):
    try:
        return await anyio.to_thread.run_sync(fn, *args)
    except ToolError:
        raise
    except _errors() as e:
        raise ToolError(f"{type(e).__name__}: {e}") from e


class Approval(BaseModel):
    approve: bool = False


def _can_ask(ctx) -> bool:
    """Did the client say it can ask its user (the elicitation capability)?"""
    for path in ("request_context.session", "session"):
        obj = ctx
        try:
            for name in path.split("."):
                obj = getattr(obj, name)
            caps = obj.client_params.capabilities
        except AttributeError:
            continue
        return getattr(caps, "elicitation", None) is not None
    return True                     # cannot tell: ask, and see


async def _ask(ctx: Context | None, question: str) -> bool | None:
    """A person's answer, through the client; None if it cannot ask (the
    safety layer then refuses: nobody to approve)."""
    if ctx is None or not _can_ask(ctx):
        return None
    try:
        res = await ctx.elicit(question, Approval)
    except Exception:
        return None
    return getattr(res, "action", "") == "accept" and \
        bool(getattr(res.data, "approve", False))


async def _approved(ctx, b, change) -> bool | None:
    """None: no approval needed, or nobody could be asked; else the
    person's answer."""
    if not b.guard.needs_approval(change) or change.net in b.guard.armed \
            and change.action == "arm":
        return None
    return await _ask(ctx, "Peripheral Pretender bench "
                      f"'{b.spec.name}': approve {change.text()}?")


def _with_approval(b, decided, fn, *args):
    if decided is None:
        return fn(*args)
    with b.guard.approving(lambda change: decided):
        return fn(*args)


def _brief_trace(t) -> dict:
    edges = [[round(x * 1e3, 6), lv] for x, lv in t.edges]
    d = {"initial": t.initial, "edges_count": len(t.edges),
         "t_start_ms": round(t.t_start_s * 1e3, 6),
         "t_end_ms": round(t.t_end_s * 1e3, 6),
         "resolution_ns": (round(t.resolution_s * 1e9, 3)
                           if t.resolution_s else None),
         "edges_ms": edges[:MAX_EDGES]}
    if len(edges) > MAX_EDGES:
        d["edges_truncated"] = True
    if t.gaps:
        d["gaps_ms"] = [[round(a * 1e3, 6), round(c * 1e3, 6)]
                        for a, c in t.gaps][:20]
    return d


def _program(b, firmware: str | None) -> bool:
    if not firmware:
        return False
    from .server import resolve_elf
    b.arm("target", "lab tool")
    b.program(resolve_elf(firmware))
    b.reset(True)
    return True


def _capture(b, nets, duration_s, rate, firmware):
    b.start_logic(nets, duration_s, sample_rate_hz=rate)
    if _program(b, firmware):
        b.run()
    return b.fetch_logic(60.0 + duration_s)


async def lab_instruments(discover: bool = False, visa_backend: str = "",
                          sigrok_drivers: list[str] | None = None
                          ) -> dict[str, Any]:
    """The instrument drivers (built in, from installed packages, from
    ~/.pp/bench/drivers) and model files there are; with @discover, also
    what is connected: VISA instruments by their *IDN? reply (and the
    model file that matches it), Saleae Logic 2's devices, sigrok-cli's
    scan (@sigrok_drivers, e.g. ["demo"], limits it)."""
    _bench_mod()
    from ..bench import registry

    def work():
        out = {"drivers": registry.list_drivers(),
               "models": registry.list_models()}
        if discover:
            out["connected"] = registry.discover(
                visa_backend=visa_backend, sigrok_drivers=sigrok_drivers)
        return out
    return await _run(work)


async def lab_bench(bench: str | None = None) -> dict[str, Any]:
    """Open a bench (if not open: every output goes off) and describe it:
    its board, instruments (driver, model, identity, capabilities,
    channels, limits), which net each channel is wired to and through
    what probe, the limits per net and where they come from, the safety
    policy, what is armed. bench: a bench file or twin:<board>."""
    return await _run(lambda: _open(bench).describe())


async def lab_arm(net: str, reason: str = "", bench: str | None = None,
                  ctx: Context = None) -> dict[str, Any]:
    """Arm an output so it may be set and turned on: a supply or source
    on @net, or "target" for the programmer (program, reset, run, halt).
    The output stays off. Refused without limits for the net; the bench's
    approval policy may ask the person first. Arming a supply also sets
    its own over-voltage and over-current trips from the limits."""
    b = await _run(_open, bench)
    from ..bench.vocabulary import Change
    decided = await _approved(ctx, b, Change(net, "", "", "arm", {}, reason))
    change = await _run(_with_approval, b, decided, b.arm, net, reason)
    return {"armed": sorted(b.guard.armed), "change": change.to_json()}


async def lab_disarm(net: str | None = None, close: bool = False,
                     bench: str | None = None) -> dict[str, Any]:
    """Turn @net's output off and disarm it; without @net, every output
    of the bench off. close: also disconnect the instruments."""
    b = await _run(_open, bench)

    def work():
        problems = []
        if net:
            b.disarm(net)
        else:
            problems = b.all_off()
        if close:
            b.close()
            _BENCHES.pop(_key(bench), None)
        return {"armed": sorted(b.guard.armed), "problems": problems,
                "open": b.is_open}
    return await _run(work)


async def lab_capture(nets: list[str], duration_s: float,
                      sample_rate_hz: float | None = None,
                      firmware: str | None = None,
                      bench: str | None = None) -> dict[str, Any]:
    """Capture the logic levels of board nets ("pin:PC0") for @duration_s
    seconds: per net its initial level and edges [ms, level] (the first
    300). With @firmware (an ELF), the target is programmed, held in reset,
    the capture armed, then the target released: on the twin that is the
    run from reset (virtual time), on a bench it needs an armed
    programmer. Times are ms on the bench's timeline."""
    b = await _run(_open, bench)
    cap = await _run(_capture, b, nets, duration_s, sample_rate_hz, firmware)
    return {"source": cap.source, "meta": cap.meta,
            "nets": {n: _brief_trace(t) for n, t in cap.traces.items()}}


async def lab_decode(protocol: str, lines: dict[str, str],
                     settings: dict[str, Any] | None = None,
                     duration_s: float = 0.05, firmware: str | None = None,
                     using: str = "pp", bench: str | None = None
                     ) -> dict[str, Any]:
    """Capture and decode a bus: @protocol "uart" (lines {"rx": net},
    settings {"baud": 115200, "data_bits", "parity", "stop_bits"}), "spi"
    ({"sck", "mosi", "miso"}; cpol, cpha, bits) or "i2c" ({"scl", "sda"}).
    using "pp": the same decoder on twin and bench; "instrument": the
    instrument's own analyzer. Returns the frames [ms, value, flags] and
    the data as text."""
    b = await _run(_open, bench)

    def work():
        if using == "instrument":
            return b.decode(protocol, lines, settings, duration_s=duration_s,
                            using="instrument")
        cap = _capture(b, list(lines.values()), duration_s, None, firmware)
        return b.decode(protocol, lines, settings, capture=cap)
    fr = await _run(work)
    frames = [[round(f.t_s * 1e3, 6), f.value if f.kind == "data" else f.kind,
               f.flags] for f in fr.frames]
    return {"protocol": fr.protocol, "lines": fr.lines, "settings": fr.settings,
            "decoder": fr.decoder, "count": len(frames),
            "flagged": len(fr.errors()), "text": fr.text()[:4000],
            "frames": frames[:MAX_FRAMES],
            "truncated": len(frames) > MAX_FRAMES}


async def lab_measure(net: str, quantity: str, duration_s: float = 0.01,
                      firmware: str | None = None,
                      bench: str | None = None) -> dict[str, Any]:
    """Measure @quantity on @net: voltage_dc, voltage_rms, vmax, vmin, vpp,
    current_dc, frequency, period, duty (0..1), pulse_width_high/low,
    rise_time, fall_time, edges, baud. By the instrument when it can, else
    computed from a capture of @duration_s. The result has its unit,
    uncertainty (null: unknown), method and source."""
    b = await _run(_open, bench)

    def work():
        cap = None
        if firmware:
            cap = _capture(b, [net], duration_s, None, firmware)
        return b.measure(net, quantity, capture=cap, duration_s=duration_s)
    return (await _run(work)).to_json()


async def lab_supply(net: str, volts: float | None = None,
                     current_limit_a: float | None = None,
                     on: bool | None = None, bench: str | None = None,
                     ctx: Context = None) -> dict[str, Any]:
    """Set the supply on @net (armed first with lab_arm): @volts with a
    @current_limit_a, and on/off. Refused outside the limits, ramped under
    the ramp policy. Without volts: only on/off, or a readback. Returns
    the readback (voltage, current, on)."""
    b = await _run(_open, bench)
    from ..bench.vocabulary import Change
    decided = None
    if volts is not None or on:
        decided = await _approved(ctx, b, Change(
            net, "", "", "set", {"volts": volts, "amps": current_limit_a,
                                 "on": on}))

    def work():
        if volts is not None:
            if current_limit_a is None:
                raise ValueError("give current_limit_a with volts")
            b.set_supply(net, volts, current_limit_a, on=on)
        elif on is not None:
            b.supply_output(net, on)
        return b.read_supply(net)
    return await _run(_with_approval, b, decided, work)


async def lab_session(plan: dict[str, Any], bench: str | None = None,
                      dry_run: bool = False, ctx: Context = None
                      ) -> dict[str, Any]:
    """Run the same plan on the twin and on the bench and diff them. plan:
    {"firmware": ELF, "capture": [nets], "duration_s": s, "decode":
    [{"protocol", "lines", "settings"}], "measure": [{"net", "quantity",
    "abs_tol", "rel_tol"}], "supplies": [{"net", "volts",
    "current_limit_a"}], "align": "first_edge"|"frame"|"trigger"|"none"}.
    The twin goes first; dry_run: the bench's steps only pass through the
    safety layer (limits, wiring, arming; the audit log shows what would be
    sent). With bench twin:<board>, the plan runs on the twin alone.
    Returns ok, the report text, the comparison (per-edge timing error,
    mismatched bits and frames, measurements out of tolerance)."""
    mod = _bench_mod()
    key = _key(bench)
    p = await _run(mod.Plan.from_json, plan)
    if key.startswith("twin:"):
        s = mod.Session(twin=mod.Bench.named(key))
        decided = None
    else:
        b = await _run(_open, bench)
        s = mod.Session(b, dry_run=dry_run)
        decided = None
        if not dry_run and (p.supplies or p.firmware):
            from ..bench.vocabulary import Change
            decided = await _approved(ctx, b, Change(
                "session", "", "", "arm", {"supplies": [x.net for x in p.supplies],
                                           "firmware": p.firmware}))
    if decided is None:
        res = await _run(s.run, p)
    else:
        res = await _run(_with_approval, s.bench, decided, s.run, p)
    out = res.to_json()
    for side in ("twin", "bench"):
        if out.get(side):
            out[side].pop("capture", None)
            for f in out[side].get("frames", []):
                f["frames"] = f["frames"][:MAX_FRAMES]
    return {"ok": res.ok, "report": res.report(), **out}


TOOLS = [lab_instruments, lab_bench, lab_arm, lab_disarm, lab_capture,
         lab_decode, lab_measure, lab_supply, lab_session]
READ_ONLY = {"lab_instruments"}
DESTRUCTIVE = {"lab_arm", "lab_supply", "lab_session"}


def register(mcp) -> None:
    for tool in TOOLS:
        mcp.tool(annotations=ToolAnnotations(
            readOnlyHint=tool.__name__ in READ_ONLY,
            destructiveHint=tool.__name__ in DESTRUCTIVE,
            openWorldHint=True))(tool)

# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""How Renode is started and shared (tools/pp_renode/assembly.py, host.py):
the precompiled models load and behave as the sources do, and a shared
Renode cleared between uses keeps nothing from the use before."""

import time
from pathlib import Path

import pytest

from tools.pp_renode import assembly, host
from tools.pp_renode.run import RenodeNotFound, _monitor_path, find_renode, run
from tools.pp_renode.session import monitor

ROOT = Path(__file__).resolve().parents[2]
HELLO = ROOT / "firmware" / "hello" / "build" / "pic32cm_mc00_cpro" / "hello.elf"
MC00 = "ev15n46a"
# MC00 TC0 CC0 (COUNT16, offset 0x1C, reset 0), a register of a model
CC0 = 0x4200301C


def _renode():
    try:
        find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))


def _hello():
    if not HELLO.is_file():
        pytest.skip("hello.elf not built (make -C firmware/hello "
                    "BOARD=pic32cm_mc00_cpro)")
    return HELLO


def test_the_models_compile_into_one_assembly(tmp_path):
    """Every model compiles together (no clash between files), into
    <key>.dll for this Renode."""
    _renode()
    dll = assembly.build(out=tmp_path)
    assert dll.name == f"{assembly.key(find_renode())}.dll"
    assert dll.stat().st_size > 100_000


def test_hello_the_same_from_the_dll_and_the_sources(monkeypatch):
    """hello on the MC00, its own Renode each time: the precompiled models
    and the sources print the same, byte for byte."""
    _renode()
    elf = _hello()
    monkeypatch.setattr(host, "_shared", None)      # a Renode of its own
    t0 = time.monotonic()
    fast = run(elf, MC00, seconds=3)
    t_dll = time.monotonic() - t0
    monkeypatch.setenv("PP_RENODE_MODELS", "source")
    t0 = time.monotonic()
    slow = run(elf, MC00, seconds=3)
    t_src = time.monotonic() - t0
    assert fast.firmware_exit == 0, fast.uart + fast.log[-2000:]
    assert fast.uart == slow.uart
    print(f"hello: {t_dll:.1f} s with the DLL, {t_src:.1f} s from source")


def test_a_shared_renode_keeps_nothing_between_uses():
    """A write in one use is gone in the next (a new machine of a cleared
    emulation, at its reset values, its virtual time from zero)."""
    _renode()
    addr = f"0x{CC0:X}"
    with host.shared() as h:
        starts, uses = h.starts, h.uses
        first = monitor(MC00, [f"sysbus ReadWord {addr}",
                               f"sysbus WriteWord {addr} 0x1234",
                               f"sysbus ReadWord {addr}",
                               # No firmware: the CPU stays out of it
                               "cpu IsHalted true",
                               'emulation RunFor "0.01"'])
        second = monitor(MC00, [f"sysbus ReadWord {addr}",
                                "emulation GetTimeSourceInfo"])
        assert h.starts - starts <= 1 and h.uses - uses == 2
    value = [int(x.split()[-1], 16) for x in (first[0], first[2], second[0])]
    assert value == [0, 0x1234, 0], (first, second)
    assert "Elapsed Virtual Time: 00:00:00.000000" in second[1], second[1]


def test_a_shared_run_is_the_run_alone(monkeypatch):
    """hello twice in the shared Renode and once alone: the same console."""
    _renode()
    elf = _hello()
    with host.shared():
        one = run(elf, MC00, seconds=3)
        two = run(elf, MC00, seconds=3)
    monkeypatch.setattr(host, "_shared", None)
    alone = run(elf, MC00, seconds=3)
    assert one.firmware_exit == 0, one.uart + one.log[-2000:]
    assert one.uart == two.uart == alone.uart


def test_a_use_lets_go_of_its_files():
    """After a use, its console file and log can be removed (Windows keeps
    open files): the clear closes what the use opened."""
    import tempfile
    _renode()
    elf = _hello()
    from tools.pp_renode.platform import generate
    # Not tmp_path: the monitor takes no space in a path of a file that
    # does not exist yet (no 8.3 name for it)
    tmp = Path(tempfile.mkdtemp(prefix="pp-renode-"))
    plat = generate(MC00, tmp / "plat", elf=elf)
    uart, log = tmp / "uart.txt", tmp / "renode.log"
    with host.shared() as h:
        h.begin(log)
        for c in [f'mach create "{MC00}"',
                  f"machine LoadPlatformDescription @{_monitor_path(plat.repl)}",
                  *plat.setup, f"sysbus LoadELF @{_monitor_path(elf)}",
                  f"{plat.console} CreateFileBackend @{_monitor_path(uart)} true",
                  'emulation RunFor "3"']:
            h.execute(c)
        h.end()
        assert "PP:EXIT" in uart.read_text(encoding="utf-8", errors="replace")
        uart.unlink()
        log.unlink()


def test_a_dead_renode_is_replaced(monkeypatch):
    """The shared Renode killed between uses: the next use starts another."""
    _renode()
    with host.shared() as h:
        monitor(MC00, [f"sysbus ReadWord 0x{CC0:X}"])
        starts = h.starts
        h.proc.kill()
        h.proc.wait()
        out = monitor(MC00, [f"sysbus ReadWord 0x{CC0:X}"])
        assert int(out[0].split()[-1], 16) == 0 and h.starts == starts + 1

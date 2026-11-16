# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""A web session and the host's clock: what the page set is in place before
the firmware runs, and a wait is in the twin's time. Both used to lean on a
host with time to spare, which a parallel test run is not."""

import asyncio
import time
from pathlib import Path

import pytest

from tools.pp_web.session import Session

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "firmware" / "hello" / "build" / "pic32cm_mc00_cpro"
AMBIENT2 = BUILD / "ambient2.elf"
BLINKY = BUILD / "blinky.elf"


def _need(qemu_machines, elf: Path):
    if "pic32cm-mc00-cpro" not in qemu_machines:
        pytest.skip("QEMU build has no pic32cm-mc00-cpro machine")
    if not elf.is_file():
        pytest.skip(f"{elf.name} not built (make -C firmware/hello "
                    f"BOARD=pic32cm_mc00_cpro APP={elf.stem})")


@pytest.mark.qemu
def test_click_controls_are_set_before_the_firmware_runs(qemu_path,
                                                         qemu_machines,
                                                         monkeypatch):
    """The Ambient 2 Click's catalog default (300 lx) is what the firmware's
    first reading sees, however long setting it takes: here a second, as
    on a host that is busy. The session used to run from the start, and
    the demo printed the model's 250 lx first."""
    from tools.pp_web import server
    _need(qemu_machines, AMBIENT2)
    set_click = Session.set_click

    async def slow_set_click(self, slot, prop, value):
        await asyncio.sleep(1.0)
        await set_click(self, slot, prop, value)

    monkeypatch.setattr(Session, "set_click", slow_set_click)

    async def scenario():
        app = server.App("ev15n46a", AMBIENT2)
        await app.plug("ext1", "ambient2")
        try:
            end = time.monotonic() + 30
            while "lux " not in app.uart_log and time.monotonic() < end:
                await asyncio.sleep(0.05)
            await asyncio.sleep(0.2)
        finally:
            await app.session.stop()
        return app.uart_log

    uart = asyncio.run(scenario())
    first = next((line for line in uart.splitlines()
                  if line.startswith("lux ")), None)
    assert first == "lux 300.00", uart


@pytest.mark.qemu
def test_a_session_sleep_is_in_the_twins_time(qemu_path, qemu_machines):
    """Session.sleep(s) returns once the twin's virtual time has moved s on:
    a twin held up for a second (the VM stopped, as a starved one is)
    still gets its half second."""
    _need(qemu_machines, BLINKY)

    async def scenario():
        s = Session("pic32cm-mc00-cpro", BLINKY, lambda msg: None)
        await s.start()
        try:
            if s.trace_store is None:
                pytest.skip("this QEMU build has no event recorder")
            await asyncio.sleep(0.3)
            t0 = s.trace_store.now
            await s.qmp.execute("stop")

            async def resume():
                await asyncio.sleep(1.0)
                await s.qmp.execute("cont")

            task = asyncio.create_task(resume())
            w0 = time.monotonic()
            await s.sleep(0.5)
            waited = time.monotonic() - w0
            await task
            return s.trace_store.now - t0, waited
        finally:
            await s.stop()

    moved, waited = asyncio.run(scenario())
    assert moved >= 0.5e9, moved
    assert waited >= 1.0, waited

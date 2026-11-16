# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Compact firmware controls affect their selected target, not tool lifetimes."""
import asyncio

import pytest

from tools.pp_web.server import App, Twin


@pytest.mark.parametrize("change,error", [
    ({"action":"restart"},"choose a firmware"),
    ({"action":"anything"},"unknown firmware action"),
    ({"action":"stop","twin":"stale"},"no longer"),
])
def test_invalid_firmware_control(change,error):
    app=App("chip-avr64ea48-tqfp48",None)
    reply=asyncio.run(app.request({"type":"firmware-control",**change}))
    assert error in reply
    assert app.primary.session is None


def test_firmware_control_requires_a_target():
    app=App(None,None)
    assert "select" in asyncio.run(app.request({"type":"firmware-control","action":"restart"}))


def test_stop_restart_are_target_scoped_and_preserve_the_project(tmp_path,monkeypatch):
    app=App("chip-avr64ea48-tqfp48",None)
    second=Twin(app,"b2","chip-avr64ea48-vqfn48")
    app.twins.append(second)
    elf=tmp_path/"app.elf";elf.write_bytes(b"\x7fELF test")
    second.elf=elf
    calls=[]
    async def stop(t):
        calls.append(("stop",t.key));t.session=None
    async def run(t,firmware):
        calls.append(("run",t.key,firmware));return True
    monkeypatch.setattr(Twin,"stop",stop);monkeypatch.setattr(Twin,"run",run)
    before=app.project_document()["id"]
    for action in ("stop","restart"):
        assert asyncio.run(app.request({"type":"firmware-control","twin":"b2","action":action})) is None
    assert calls==[("stop","b2"),("run","b2",elf)]
    assert app.project_document()["id"]==before
    assert second.status_message()["state"]=="stopped"
    assert second.status_message()["elf"]=="app.elf"


def test_recording_blocks_toolbar_stop():
    app=App("chip-avr64ea48-tqfp48",None)
    app.primary.recording_since=1
    assert "recording" in asyncio.run(app.request({"type":"firmware-control","action":"stop"}))

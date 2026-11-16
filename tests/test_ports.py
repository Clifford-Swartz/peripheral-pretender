# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Ports a QEMU or Renode is told to listen on come from the worker's own
block (tools/pp/ports.py). A port the kernel picks and the picker closes is
the kernel's to give again: under the parallel gate a sweep's QEMU found its
qtest port taken ("Failed to find an available port: address in use")."""

import threading

import pytest

from tools.pp import ports

BASE, SPAN = 30400, 400


@pytest.fixture
def block(monkeypatch):
    monkeypatch.setenv("PP_PORT_BASE", str(BASE))
    monkeypatch.setenv("PP_PORT_SPAN", str(SPAN))
    monkeypatch.setattr(ports, "_next", None)


def test_threads_never_share_a_port(block, monkeypatch):
    """A sweep picks ports from eight threads at once."""
    monkeypatch.setattr(ports, "_bindable", lambda port: True)
    got, start = [], threading.Barrier(8)

    def pick():
        start.wait()
        got.extend(ports.free_port() for _ in range(40))
    threads = [threading.Thread(target=pick) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(got) == 320 and len(set(got)) == 320


@pytest.mark.qemu
def test_a_sweeps_qemu_listens_in_the_block(block, kit_qemu):
    from tools.pp_accept import sweep
    kit_qemu("samd21-xpro")
    q = sweep.QTest("samd21-xpro")
    try:
        port = q.sock.getpeername()[1]
        assert BASE <= port < BASE + SPAN, port
    finally:
        q.proc.kill()
        q.close()


def test_lockstep_ports_are_the_blocks(block):
    from tools.pp_renode import lockstep
    assert BASE <= lockstep.free_port() < BASE + SPAN

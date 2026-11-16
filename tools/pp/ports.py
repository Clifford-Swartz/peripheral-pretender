# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""A free TCP port on 127.0.0.1 for a server another process opens (QEMU's
QMP, gdbstub and serial sockets, Renode's monitor, a web view).

Picking a port and handing it on is a race: between the close here and the
bind there, another process can be given the same port. The kernel's
ephemeral range is where that happens, since every outgoing connection
takes a port from it. With PP_PORT_BASE set, ports come instead from a
block of PP_PORT_SPAN (default 400) ports at that base, which belongs to
one process tree: tests/conftest.py gives each pytest-xdist worker its own
block, below the ephemeral range (49152 up on Windows). Without it, the
kernel picks, as before.
"""

import os
import random
import socket
import threading

_next: int | None = None
_lock = threading.Lock()  # sweeps pick ports from threads


def _bindable(port: int) -> bool:
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def free_port() -> int:
    global _next
    base = os.environ.get("PP_PORT_BASE")
    if not base:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]
    base, span = int(base), int(os.environ.get("PP_PORT_SPAN", "400"))
    if _next is None:
        # a child process (a web view a test starts) shares the block: start
        # it somewhere else in it
        _next = random.randrange(span)
    for _ in range(span):
        with _lock:
            port = base + _next % span
            _next += 1
        if _bindable(port):
            return port
    raise OSError(f"no free port in {base}-{base + span - 1}")

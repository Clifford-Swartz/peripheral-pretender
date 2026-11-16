# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""What the vendor-SDK drivers share.

These drivers (Digilent WaveForms, Joulescope, Nordic PPK2, and the
programmers in programmer.py) talk to an instrument through a vendor
library or protocol rather than SCPI. Each library is an optional extra:
importing a driver module never imports its SDK, and opening an
instrument whose SDK is missing raises InstrumentError with the install
line, so the rest of the bench (and the test suite) carries on without
it. Tests hand each driver a fake SDK object instead.
"""

from __future__ import annotations

import importlib

from ..capabilities import InstrumentError


def need(module: str, install: str):
    """Import @module, or InstrumentError saying how to install it."""
    try:
        return importlib.import_module(module)
    except ImportError as e:
        raise InstrumentError(f"{module} is not installed ({e}): {install}") \
            from None


def no_current_limit(inst, channel: str, amps: float, why: str) -> None:
    """A supply channel that cannot limit its current (a pass-through
    meter, a source with a fixed rating). The bench asked for @amps; the
    instrument cannot honour it, so this refuses unless the bench file
    accepts it for this instrument (option `no_current_limit_ok: true`),
    and the audit log says so either way. The safety layer's max_a then
    bounds only what was asked for, not what flows."""
    text = (f"{inst.id} {channel}: cannot limit current to {amps:g} A "
            f"({why})")
    if not inst.options.get("no_current_limit_ok"):
        inst.log("safety", f"current limit {amps:g} A", error=text)
        raise InstrumentError(
            text + "; set no_current_limit_ok: true on this instrument in "
            "the bench file to accept that nothing limits it")
    inst.log("safety", f"current limit {amps:g} A not enforced: {why} "
             "(no_current_limit_ok)")

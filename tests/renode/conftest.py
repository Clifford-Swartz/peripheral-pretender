# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The Renode tests share one Renode (tools/pp_renode/host.py): run() and
monitor() cases each get a cleared emulation in it instead of a Renode of
their own. Tests that drive a Renode of their own (RenodeSession, the
fleet's rows, the kit Bench) still start one, with the models precompiled.

PP_RENODE_SHARE=0 gives every case its own Renode, as before."""

import os

import pytest


# Per module: the shared Renode ends with tests/renode's last module, not
# with the session (tests after it get their own Renodes, as they expect)
@pytest.fixture(scope="module", autouse=True)
def _shared_renode():
    if os.environ.get("PP_RENODE_SHARE", "1") == "0":
        yield None
        return
    from tools.pp_renode import host
    with host.shared() as h:
        yield h

# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Parallel runs with pytest-xdist (optional; docs/design/testing.md):

    py -m pytest tests harness/tests -n 12

Nothing here changes a run without -n. With it:

- each worker takes its TCP ports from its own block (tools/pp/ports.py),
  so a port picked for QEMU or Renode cannot be handed to another worker
  before the server binds it;
- distribution is loadgroup, and a test that uses a module-scoped fixture
  is grouped with the rest of its module, so the fixture is built once,
  on one worker, as in a serial run;
- tests marked xdist_group("name") run on one worker, one after another;
- the longest tests are sent first, so none of them starts last.
"""

import os

import pytest

PORT_BASE, PORT_SPAN = 30000, 400       # below Windows' 49152 ephemeral range

# The tests that take longest in a serial run (seconds on the 32-thread
# workstation, 2026-11-10). They go first, longest first; the rest keep
# their order. A stale entry only costs a little time.
SLOW = {}


def pytest_configure(config):
    worker = os.environ.get("PYTEST_XDIST_WORKER")      # gw0, gw1, ...
    if worker:
        index = int(worker[2:])
        os.environ["PP_PORT_BASE"] = str(PORT_BASE + PORT_SPAN * index)
        os.environ["PP_PORT_SPAN"] = str(PORT_SPAN)
        # a worker parses the command line again: -n alone says "load"
        if getattr(config, "workerinput", {}).get("pp_loadgroup"):
            config.option.loadgroup = True
    elif getattr(config.option, "numprocesses", None) and \
            getattr(config.option, "dist", "no") == "load":
        config.option.dist = "loadgroup"


@pytest.hookimpl(optionalhook=True)
def pytest_configure_node(node):
    """xdist, on the controller: tell each worker the distribution."""
    node.workerinput["pp_loadgroup"] = \
        node.config.getoption("dist") == "loadgroup"


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(config, items):
    if not os.environ.get("PYTEST_XDIST_WORKER"):
        return
    for item in items:
        if item.get_closest_marker("xdist_group"):
            continue
        info = getattr(item, "_fixtureinfo", None)
        defs = info.name2fixturedefs.values() if info else ()
        if any(d[-1].scope in ("module", "class", "package") for d in defs):
            item.add_marker(pytest.mark.xdist_group(item.nodeid.split("::")[0]))

    def weight(item):
        base = item.nodeid.split("[")[0]
        return -SLOW.get(item.nodeid, SLOW.get(base, 0.0))
    items.sort(key=weight)              # stable: ties keep their order

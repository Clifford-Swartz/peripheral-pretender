# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Parallel runs with pytest-xdist (optional; docs/design/testing.md):

    py -m pytest tests harness/tests -n 12

Nothing here changes a run without -n. With it:

- each worker takes its TCP ports from its own block (tools/pp/ports.py),
  so a port picked for QEMU or Renode cannot be handed to another worker
  before the server binds it;
- distribution is loadgroup, and the tests of a module that share a
  module-scoped fixture go to one worker together, so the fixture is
  built once, as in a serial run;
- tests marked xdist_group("name") run on one worker, one after another;
- Renode's tests run in RENODE_LANES groups, so only that many Renodes
  run at once;
- the longest tests (and groups) are sent first, so none of them starts
  last.
"""

import json
import os
from pathlib import Path

import pytest

PORT_BASE, PORT_SPAN = 30000, 400       # below Windows' 49152 ephemeral range
RENODE_TESTS = ("tests/renode/", "tests/test_pp_renode.py",
                # elsewhere, but each starts a Renode: in a lane too
                "tests/bench/test_bench_backends.py::"
                "test_twin_on_renode_against_the_twin_on_qemu",
                "tests/web/test_workspace.py::test_bench_switches_engine",
                "tests/web/test_engines.py")
RENODE_LANES = 8

# The tests of 10 s or more in a serial run (seconds, --durations=0 on the
# 32-thread workstation, 2026-11-10). Regenerate when the gate changes
# shape; a stale entry only costs a little time.
SLOW_FILE = Path(__file__).resolve().parent / "tests" / "slow.json"
try:
    SLOW = json.loads(SLOW_FILE.read_text(encoding="utf-8"))
except (OSError, ValueError):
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
        # the order the workers send (longest first), not the group sizes
        config.option.loadscopereorder = False
    if worker or getattr(config.option, "numprocesses", None):
        # Each worker collects every module, and pyvisa (the bench tests)
        # imports numpy, whose OpenBLAS commits a buffer per hardware
        # thread when it loads: 750 MB of commit per process on the
        # 32-thread workstation, 10 GB for the gate's workers, for no work.
        # Set before the workers start, so they and their children have it.
        os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")


@pytest.hookimpl(optionalhook=True)
def pytest_configure_node(node):
    """xdist, on the controller: tell each worker the distribution."""
    node.workerinput["pp_loadgroup"] = \
        node.config.getoption("dist") == "loadgroup"


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(config, items):
    if not os.environ.get("PYTEST_XDIST_WORKER"):
        return
    # Tests of a module that share a module-scoped fixture, directly or
    # through another test, form a group (union-find on fixture names)
    parent: dict[str, str] = {}

    def find(k):
        while parent.setdefault(k, k) != k:
            k = parent[k]
        return k

    shared: dict[object, list[str]] = {}
    for item in items:
        if item.get_closest_marker("xdist_group"):
            continue
        info = getattr(item, "_fixtureinfo", None)
        module = item.nodeid.split("::")[0]
        for name, defs in (info.name2fixturedefs.items() if info else ()):
            if defs[-1].scope in ("module", "class", "package"):
                shared.setdefault((module, name), []).append(item.nodeid)
    for nodeids in shared.values():
        for nid in nodeids[1:]:
            parent[find(nid)] = find(nodeids[0])
    groups: dict[str, str] = {}
    for item in items:
        mark = item.get_closest_marker("xdist_group")
        if mark:
            groups[item.nodeid] = str(mark.args[0] if mark.args else
                                      mark.kwargs.get("name", "default"))
        elif item.nodeid in parent:
            root = find(item.nodeid)
            groups[item.nodeid] = root.split("::")[0] + "::" + \
                root.split("::", 1)[1].split("[")[0]

    def key(item):
        return groups.get(item.nodeid, item.nodeid)

    def slow(nodeid):
        return SLOW.get(nodeid, SLOW.get(nodeid.split("[")[0], 0.0))
    weight: dict[str, float] = {}
    for item in items:
        weight[key(item)] = weight.get(key(item), 0.0) + slow(item.nodeid)

    # Renode's tests in RENODE_LANES lanes, each a group, longest first
    # into the lightest lane: at most that many Renodes from this run at
    # once. Each is a .NET process of half a gigabyte and several threads;
    # twelve at once starved each other past their host-time limits.
    lanes = [0.0] * RENODE_LANES
    lane_of: dict[str, str] = {}
    units = {key(i) for i in items if i.nodeid.startswith(RENODE_TESTS)}
    for unit in sorted(units, key=lambda u: (-weight[u], u)):
        k = lanes.index(min(lanes))
        lanes[k] += max(weight[unit], 5.0)      # unknown: a short one
        lane_of[unit] = f"renode-lane-{k}"
    for item in items:
        if key(item) in lane_of:
            groups[item.nodeid] = lane_of[key(item)]
    weight = {}
    for item in items:
        weight[key(item)] = weight.get(key(item), 0.0) + slow(item.nodeid)

    for item in items:
        label = groups.get(item.nodeid)
        if label and label not in {str(m.args[0]) for m in
                                   item.iter_markers("xdist_group")
                                   if m.args}:
            item.add_marker(pytest.mark.xdist_group(label))
    # The longest first: a group goes as a whole, so it weighs its total
    items.sort(key=lambda item: -weight[key(item)])  # stable otherwise

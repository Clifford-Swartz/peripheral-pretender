# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Peripheral Pretender host tools: the ``pp`` runner and its MCP server.

Tools that come in a pack (the MCP server, Renode's models) join this package
here, so that ``python -m tools.pp_mcp`` finds them (docs/design/packs.md).
"""

from . import store


def refresh() -> None:
    """Pick up what packs carry; again after installing one."""
    for folder in store.activate():
        if folder not in __path__:
            __path__.append(folder)


refresh()

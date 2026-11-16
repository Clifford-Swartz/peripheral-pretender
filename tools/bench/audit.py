# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The audit log: every command sent to an instrument, in order.

Drivers call AuditLog.record() for each thing they send (a SCPI line, a
vendor API call, a command line) with what came back or what failed. The
safety layer records its decisions in the same log (refusals, arming,
approvals), so one file tells what happened on the bench. Entries are
JSON lines; times are host seconds since the epoch (wall clock, for a
person) and seconds since the log opened (monotonic, for ordering).
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path


class AuditLog:
    """In memory, and appended to @path (JSON lines) when given."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else None
        self.entries: list[dict] = []
        self._t0 = time.monotonic()
        self._lock = threading.Lock()
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)

    def record(self, instrument: str, kind: str, command: str, *,
               response: str | None = None, error: str | None = None,
               **extra) -> dict:
        """@kind: "write", "query", "api", "exec" (a driver's traffic),
        "safety" (a decision), "dry-run" (what would have been sent)."""
        entry = {"t": round(time.monotonic() - self._t0, 6),
                 "wall": round(time.time(), 3), "instrument": instrument,
                 "kind": kind, "command": command}
        if response is not None:
            entry["response"] = response if len(response) <= 200 else \
                response[:200] + f"... ({len(response)} chars)"
        if error is not None:
            entry["error"] = error
        entry.update(extra)
        with self._lock:
            self.entries.append(entry)
            if self.path:
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(entry) + "\n")
        return entry

    def tail(self, n: int = 50) -> list[dict]:
        with self._lock:
            return list(self.entries[-n:])

    def of(self, instrument: str) -> list[dict]:
        with self._lock:
            return [e for e in self.entries if e["instrument"] == instrument]

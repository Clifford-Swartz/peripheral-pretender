# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The safety layer between a session and the instruments that can hurt a
board: supplies, signal sources and programmers.

What it guarantees, while this process runs:
- Every output is off unless the session armed it. Opening a bench turns
  every output off; disarming one turns it off; closing the bench, an
  exception out of a session, and interpreter exit (atexit) turn all off.
- A setting outside the limits is refused before anything is sent. Limits
  come from the board (board.json "power" rails) and the bench file; when
  both give one, the tighter wins. An output with no known limit cannot be
  armed.
- Supplies move in steps no faster than the ramp policy (V/s), from the
  last voltage set, so an armed supply never jumps.
- With an approval policy, a person approves each arming (or each change)
  through a callback; without someone to ask, the change is refused.
- Every decision (armed, refused, approved, declined, off) is in the audit
  log with the instrument commands.
- When the instrument has its own protection (over-voltage, over-current
  trips), arming programs it from the same limits: that holds even if this
  process dies.

What it does not guarantee:
- Nothing here survives a hard kill, a crash of Python itself or a power
  cut on the host: outputs then stay as they were. Only the instrument's
  own protection (above) and hardware interlocks act then.
- It knows the wiring only from the bench file. A wrong file (a supply on
  a pin the file calls a rail) defeats it.
- It does not limit what the firmware does, or what a person does at the
  instrument's front panel while the session runs.
- Limits are checked against the setpoints sent, not against what the
  board draws: a current limit is the instrument's job.
"""

from __future__ import annotations

import contextlib
import fnmatch
import math
import time
from dataclasses import dataclass, field
from typing import Callable

from .audit import AuditLog
from .vocabulary import Change, Waveform

APPROVAL_POLICIES = ("none", "arm", "every")


class SafetyError(RuntimeError):
    """A request the safety layer refused."""


class ApprovalDenied(SafetyError):
    pass


@dataclass
class Limit:
    """What a net may be driven to: volts min..max, at most @max_a amps.
    @source says where each bound came from. @feed false: the net must not
    be driven at all (a board's own output, such as VBUS); no other limit
    lifts that."""
    min_v: float | None = None
    max_v: float | None = None
    max_a: float | None = None
    source: list[str] = field(default_factory=list)
    feed: bool = True

    def tighter(self, other: "Limit") -> "Limit":
        def lo(a, b):
            return b if a is None else a if b is None else max(a, b)

        def hi(a, b):
            return b if a is None else a if b is None else min(a, b)
        return Limit(lo(self.min_v, other.min_v), hi(self.max_v, other.max_v),
                     hi(self.max_a, other.max_a), self.source + other.source,
                     self.feed and other.feed)

    def to_json(self) -> dict:
        return {"min_v": self.min_v, "max_v": self.max_v,
                "max_a": self.max_a, "source": self.source,
                **({} if self.feed else {"feed": False})}

    @classmethod
    def from_json(cls, d: dict, source: str) -> "Limit":
        unknown = set(d) - {"min_v", "max_v", "max_a"}
        if unknown:
            raise ValueError(f"limit keys are min_v, max_v, max_a (not "
                             f"{', '.join(sorted(unknown))})")
        return cls(d.get("min_v"), d.get("max_v"), d.get("max_a"), [source])


Approver = Callable[[Change], bool]


class Guard:
    """Arming, limits, ramps and approvals for one bench."""

    def __init__(self, audit: AuditLog, *, limits: dict[str, Limit] | None = None,
                 ramp_v_per_s: float | None = None, ramp_step_v: float = 0.1,
                 approval: str = "arm", approver: Approver | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        if approval not in APPROVAL_POLICIES:
            raise ValueError(f"approval policy {approval!r}: one of "
                             f"{', '.join(APPROVAL_POLICIES)}")
        self.audit = audit
        self.limits = dict(limits or {})
        self.ramp_v_per_s = ramp_v_per_s
        self.ramp_step_v = ramp_step_v
        self.approval = approval
        self.approver = approver
        self.sleep = sleep
        self.armed: dict[str, Change] = {}
        self.rehearse = False           # dry run: approvals are not asked

    # -- limits ------------------------------------------------------------------

    def limit_for(self, net: str) -> Limit | None:
        """The tightest of every limit whose key matches @net (a net name
        or a glob such as "pin:*")."""
        found = None
        for key, lim in self.limits.items():
            if key == net or fnmatch.fnmatchcase(net, key):
                found = lim if found is None else found.tighter(lim)
        return found

    def _refuse(self, net: str, why: str):
        self.audit.record("safety", "safety", f"refused {net}: {why}")
        raise SafetyError(f"{net}: {why}")

    def check_voltage(self, net: str, volts: float) -> None:
        lim = self.limit_for(net)
        if lim is not None and not lim.feed:
            self._refuse(net, "must not be driven (from "
                         f"{', '.join(lim.source)})")
        if lim is None or lim.max_v is None:
            self._refuse(net, "no voltage limit known: add one to the bench "
                         "file's limits (or the board's power rails)")
        if not math.isfinite(volts):
            self._refuse(net, f"{volts} V is not a voltage")
        if volts > lim.max_v or (lim.min_v is not None and volts < lim.min_v):
            lo = f"{lim.min_v:g}" if lim.min_v is not None else "-"
            self._refuse(net, f"{volts:g} V is outside {lo}..{lim.max_v:g} V "
                         f"(from {', '.join(lim.source)})")

    def check_current(self, net: str, amps: float) -> None:
        lim = self.limit_for(net)
        if lim is None or lim.max_a is None:
            self._refuse(net, "no current limit known: add max_a to the "
                         "bench file's limits")
        if not (math.isfinite(amps) and amps > 0):
            self._refuse(net, f"current limit {amps} A must be above 0")
        if amps > lim.max_a:
            self._refuse(net, f"current limit {amps:g} A is above "
                         f"{lim.max_a:g} A (from {', '.join(lim.source)})")

    def check_waveform(self, net: str, wf: Waveform) -> None:
        if wf.shape not in Waveform.SHAPES:
            self._refuse(net, f"unknown waveform {wf.shape!r}")
        self.check_voltage(net, wf.high_v())
        self.check_voltage(net, wf.low_v())

    # -- arming and approval ---------------------------------------------------------

    def ask(self, change: Change) -> None:
        """A person's approval of @change, or ApprovalDenied. In a dry run
        nobody is asked: the log says who would have been."""
        if self.rehearse:
            self.audit.record("safety", "dry-run", "would ask approval: "
                              + change.text())
            return
        if self.approver is None:
            self.audit.record("safety", "safety", "declined: no approver: "
                              + change.text())
            raise ApprovalDenied(f"{change.text()}: needs a person's "
                                 "approval and there is no one to ask "
                                 "(bench file safety.approval)")
        ok = False
        try:
            ok = bool(self.approver(change))
        finally:
            self.audit.record("safety", "safety", ("approved: " if ok else
                                                   "declined: ")
                              + change.text())
        if not ok:
            raise ApprovalDenied(f"{change.text()}: declined")

    def needs_approval(self, change: Change) -> bool:
        return self.approval == "every" or (self.approval == "arm"
                                            and change.action == "arm")

    def arm(self, change: Change) -> None:
        if change.net in self.armed:
            return
        if self.needs_approval(change):
            self.ask(change)
        self.armed[change.net] = change
        self.audit.record("safety", "safety", "armed: " + change.text())

    def require_armed(self, net: str, action: str) -> None:
        if net not in self.armed:
            self._refuse(net, f"not armed: arm it before {action}")

    def change(self, change: Change) -> None:
        """A change to an armed output: armed? approved if the policy says."""
        self.require_armed(change.net, change.action)
        if self.needs_approval(change):
            self.ask(change)

    def disarmed(self, net: str) -> None:
        if self.armed.pop(net, None) is not None:
            self.audit.record("safety", "safety", f"disarmed: {net}")

    @contextlib.contextmanager
    def approving(self, approver: Approver):
        """Use @approver for the changes made inside the block."""
        old = self.approver
        self.approver = approver
        try:
            yield
        finally:
            self.approver = old

    # -- ramps -------------------------------------------------------------------------

    def ramp(self, start_v: float, target_v: float) -> list[tuple[float, float]]:
        """The (volts, seconds to wait after) steps from @start_v to
        @target_v under the ramp policy; one step without a policy."""
        if self.ramp_v_per_s is None or start_v == target_v:
            return [(target_v, 0.0)]
        step = max(self.ramp_step_v, 1e-6)
        n = max(1, math.ceil(abs(target_v - start_v) / step))
        dv = (target_v - start_v) / n
        dwell = abs(dv) / self.ramp_v_per_s
        return [(round(start_v + dv * (k + 1), 6), dwell) for k in range(n)]

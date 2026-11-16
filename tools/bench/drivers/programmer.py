# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The guard every real programmer driver stands behind.

A programmer changes a board for good, so the bench file must say, per
programmer entry, which board it may touch and what it may do:

    instruments:
      prog:
        driver: pyocd                    # or pymcuprog, mplab, jlink
        serial: ATML3203081800001234     # the probe/debugger's serial
        allow: [program, reset, run, halt]   # default: nothing
        flash: [[0x1000, 0x80000]]       # optional: narrow where images go
    wiring:
      target: prog

- Nothing is done to the target without `serial`: the driver checks the
  connected probe is that one before each action, so a bench file can
  never program "whatever is plugged in".
- Each action (program, reset, run, halt) must be in `allow`. On top of
  this the bench's safety layer needs arm("target") and its approval
  policy (tools/bench/safety.py).
- An image is refused unless every byte lies in the target's program
  flash (the driver's knowledge of the part, narrowed by `flash`): never
  configuration words, fuses, lock bits, the user row or security bits,
  so a part cannot be locked from here. Images are ELF (Arm) or Intel hex.
- erase() is never done: chip erase is how a locked part is unlocked and
  how the factory bootloader and BOOTPROT are lost (docs/silicon-harness.md
  section 13, docs/handoff.md). Page or sector erases of the flash an
  image covers are each driver's business, inside program().

These mirror the silicon harness's rules (harness/hw_run.py,
harness/nano_run.py), whose image readers this module reuses.
"""

from __future__ import annotations

from pathlib import Path

from ..capabilities import Instrument, InstrumentError, Programmer, Unsupported
from ..safety import SafetyError

ACTIONS = ("program", "reset", "run", "halt")


def image_ranges(path: str | Path) -> list[tuple[int, int]]:
    """[start, end) load addresses an image writes: Intel hex data
    records, or the PT_LOAD segments of an Arm ELF."""
    p = Path(path)
    if not p.is_file():
        raise InstrumentError(f"{p}: no such image")
    if p.suffix.lower() in (".hex", ".ihex"):
        from harness.nano_run import NanoRunError, hex_ranges
        try:
            ranges = hex_ranges(p.read_text(encoding="ascii"))
        except (NanoRunError, ValueError, UnicodeDecodeError) as e:
            raise InstrumentError(f"{p}: {e}") from None
    else:
        from harness.hw_run import HwRunError, read_image
        try:
            ranges = list(read_image(p).segments)
        except HwRunError as e:
            raise InstrumentError(str(e)) from None
    if not ranges:
        raise InstrumentError(f"{p}: writes nothing")
    return merge(ranges)


def merge(ranges) -> list[tuple[int, int]]:
    out: list[list[int]] = []
    for s, e in sorted(ranges):
        if out and s <= out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(s, e) for s, e in out]


def intersect(a, b) -> list[tuple[int, int]]:
    """The parts of ranges @a that are also in ranges @b."""
    out = []
    for s1, e1 in a:
        for s2, e2 in b:
            s, e = max(s1, s2), min(e1, e2)
            if s < e:
                out.append((s, e))
    return merge(out)


def outside(ranges, allowed) -> list[tuple[int, int]]:
    """The parts of @ranges not covered by @allowed."""
    bad = []
    for s, e in ranges:
        cur = s
        for a, b in sorted(allowed):
            if b <= cur or a >= e:
                continue
            if a > cur:
                bad.append((cur, a))
            cur = max(cur, b)
            if cur >= e:
                break
        if cur < e:
            bad.append((cur, e))
    return bad


def parse_ranges(value, where: str) -> list[tuple[int, int]] | None:
    """The `flash` option: [[start, end], ...] or one [start, end]."""
    if value is None:
        return None
    if isinstance(value, (list, tuple)) and len(value) == 2 and \
            all(isinstance(x, (int, str)) for x in value):
        value = [value]
    try:
        ranges = [(int(str(s), 0), int(str(e), 0)) for s, e in value]
    except (TypeError, ValueError):
        raise InstrumentError(f"{where}: flash wants [[start, end], ...]") \
            from None
    if any(s >= e for s, e in ranges):
        raise InstrumentError(f"{where}: flash ranges need start < end")
    return merge(ranges)


def _fmt(ranges) -> str:
    return ", ".join(f"0x{s:X}-0x{e - 1:X}" for s, e in ranges)


class GuardedProgrammer(Instrument, Programmer):
    """Base class: the bench-file permission, the probe's serial and the
    image check. Subclasses implement _probes() (serials connected now)
    and the _program/_reset/_run/_halt steps."""

    def __init__(self, id, **kw):
        super().__init__(id, **kw)
        self.serial = str(self.options.get("serial") or "").strip()
        allow = self.options.get("allow") or []
        allow = [allow] if isinstance(allow, str) else list(allow)
        unknown = sorted(set(allow) - set(ACTIONS))
        if unknown:
            raise InstrumentError(
                f"{id}: allow takes {', '.join(ACTIONS)} (not "
                f"{', '.join(unknown)}; erase is never allowed)")
        self.allow = set(allow)
        self.flash = parse_ranges(self.options.get("flash"), id)

    # -- what each driver provides -------------------------------------------------

    def _probes(self) -> list[dict]:
        """[{"serial", "description"}] of the tools connected now."""
        raise NotImplementedError

    def _device_flash(self) -> list[tuple[int, int]] | None:
        """The part's program flash in image addresses, if the driver
        knows it (pyOCD's memory map, pymcuprog's device data)."""
        return None

    # -- the guard -------------------------------------------------------------------

    def open(self):
        probes = self._probes()
        self.log("api", "list tools", response=", ".join(
            p["serial"] for p in probes) or "none")
        if self.serial and not any(p["serial"].upper() == self.serial.upper()
                                   for p in probes):
            raise InstrumentError(
                f"{self.id}: no tool with serial {self.serial} (connected: "
                f"{', '.join(p['serial'] for p in probes) or 'none'})")
        self._probe = next((p for p in probes if self.serial and
                            p["serial"].upper() == self.serial.upper()), None)
        self.is_open = True

    def identify(self):
        p = getattr(self, "_probe", None) or {}
        return {"manufacturer": p.get("manufacturer", ""),
                "model": p.get("description", self.driver),
                "serial": self.serial, "firmware": p.get("firmware", "")}

    def channels(self, capability):
        return []

    def permit(self, action: str) -> None:
        """Refuse @action unless the bench file allows it for this board."""
        why = ""
        if not self.serial:
            why = ("the bench file names no serial for it, so which board "
                   "it may touch is unknown")
        elif action not in self.allow:
            why = (f"the bench file does not allow {action} (allow: "
                   f"{', '.join(sorted(self.allow)) or 'nothing'})")
        if why:
            self.log("safety", f"refused {action}", error=why)
            raise SafetyError(f"{self.id}: {action} refused: {why}")

    def allowed_flash(self) -> list[tuple[int, int]]:
        dev = self._device_flash()
        if dev is None and self.flash is None:
            raise SafetyError(
                f"{self.id}: where the program flash is, is unknown for "
                "this part: give the flash ranges in the bench file "
                "(flash: [[start, end]])")
        if dev is None:
            return list(self.flash)
        return intersect(dev, self.flash) if self.flash is not None else dev

    def check_image(self, image: Path) -> list[tuple[int, int]]:
        """The image's ranges, or SafetyError if any byte lies outside the
        program flash it may write."""
        ranges = image_ranges(image)
        allowed = self.allowed_flash()
        bad = outside(ranges, allowed)
        if bad:
            msg = (f"{image} writes {_fmt(bad)}, outside the program flash "
                   f"it may write ({_fmt(allowed)}): configuration, fuses, "
                   "lock bits, the user row and protected boot areas are "
                   "never written from here")
            self.log("safety", f"refused program {image}", error=msg)
            raise SafetyError(f"{self.id}: {msg}")
        self.log("safety", f"image {image}: {_fmt(ranges)} inside "
                 f"{_fmt(allowed)}")
        return ranges

    def erase(self):
        self.log("safety", "refused erase", error="never done by the bench")
        raise Unsupported(
            f"{self.id}: the bench never erases a part (a chip erase loses "
            "the factory bootloader and BOOTPROT; docs/silicon-harness.md "
            "section 13). program() erases only the flash an image covers.")

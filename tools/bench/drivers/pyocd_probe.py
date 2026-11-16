# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Arm targets through pyOCD: CMSIS-DAP probes, the EDBG and nEDBG of
Microchip's Curiosity Pro and Nano kits.

Reuses the silicon harness (harness/silicon.py, harness/hw_run.py): the
same pyOCD options (auto_unlock off, so a locked part is never
mass-erased), the same probe listing, and for the PIC32CM JH and MC
families the same pre-flight, which reads the security bit, BOOTPROT and
the region locks and refuses an image they forbid.

    prog:
      driver: pyocd
      serial: ATML3203081800001234      # the probe's unique id
      target: pic32cm5164jh01100        # pyOCD target name
      pack: ~/.mchp_packs/Microchip/PIC32CM-JH_DFP/1.3.221   # its DFP
      frequency: 4000000
      allow: [program, reset, run]
      # protection_check: none          # needed for a family the driver
      #                                 # has no BOOTPROT/security check for

Behaviour (pyOCD's API, pyocd 0.45: ConnectHelper.session_with_chosen_probe,
FileProgrammer, Target.reset_and_halt/reset/resume/halt):
- open() only lists probes. The session is opened in "attach" mode (no
  halt, no reset) at the first action and kept until close(), which
  leaves the core as it is (resume_on_disconnect off).
- program(): pre-flight, reset and halt, then FileProgrammer with sector
  erase and smart flash (only the sectors the image covers; never a chip
  erase), and the core is left halted at its reset vector.
- reset(halt), run() (resume), halt().
"""

from __future__ import annotations

import re
from pathlib import Path

from ..capabilities import InstrumentError
from ..safety import SafetyError
from .programmer import GuardedProgrammer, merge
from .sdk import need

# Families whose protection harness/silicon.py knows (DSU STATUSB.PROT,
# user row BOOTPROT and region locks at the same addresses).
CHECKED = re.compile(r"pic32cm\d+(jh|mc)\d+", re.I)


def list_probes() -> list[tuple[str, str]]:
    need("pyocd", "pip install pyocd (requirements-bench.txt)")
    from harness import silicon
    return silicon.list_probes()


def discover() -> list[dict]:
    return [{"kind": "pyocd", "serial": uid, "description": desc,
             "driver": "pyocd"} for uid, desc in list_probes()]


def _default_session(serial: str, options: dict):
    need("pyocd", "pip install pyocd (requirements-bench.txt)")
    from pyocd.core.helpers import ConnectHelper
    sess = ConnectHelper.session_with_chosen_probe(
        blocking=False, unique_id=serial, options=options)
    if sess is None:
        raise InstrumentError(f"probe {serial} is not connected")
    sess.open()
    return sess


def _file_programmer(sess, **kw):
    from pyocd.flash.file_programmer import FileProgrammer
    return FileProgrammer(sess, **kw)


class PyocdProbe(GuardedProgrammer):
    driver = "pyocd"
    description = "Arm targets through pyOCD (CMSIS-DAP, EDBG, nEDBG)"

    @staticmethod
    def discover() -> list[dict]:
        """What is connected (listing only; registry.discover_drivers)."""
        return discover()

    def __init__(self, id, *, session_factory=None, probe_lister=None,
                 file_programmer=None, preflight=None, **kw):
        super().__init__(id, **kw)
        self._factory = session_factory or _default_session
        self._lister = probe_lister or list_probes
        self._file_programmer = file_programmer or _file_programmer
        self._preflight = preflight
        self.target_name = str(self.options.get("target") or "")
        self.sess = None

    def _probes(self):
        return [{"serial": uid, "description": desc}
                for uid, desc in self._lister()]

    def _session(self):
        if self.sess is None:
            if not self.target_name:
                raise InstrumentError(f"{self.id}: no pyOCD target name "
                                      "(option target)")
            opts = {"connect_mode": "attach",
                    "target_override": self.target_name,
                    "frequency": int(self.options.get("frequency",
                                                      4_000_000)),
                    "auto_unlock": False,       # never mass-erase a locked part
                    "resume_on_disconnect": False,
                    "hide_programming_progress": True}
            if self.options.get("pack"):
                opts["pack"] = str(Path(str(self.options["pack"]))
                                   .expanduser())
            self.log("api", f"session {self.serial} {opts}")
            self.sess = self._factory(self.serial, opts)
        return self.sess

    def _device_flash(self):
        if self.sess is None:
            return None
        boot = self.sess.target.memory_map.get_boot_memory()
        if boot is None:
            return None
        return [(boot.start, boot.end + 1)]     # pyOCD's end is inclusive

    def close(self):
        if self.sess is not None:
            try:
                self.sess.close()
                self.log("api", "session close")
            finally:
                self.sess = None
        self.is_open = False

    # -- protection ---------------------------------------------------------------

    def _check_protection(self, ranges) -> None:
        if CHECKED.fullmatch(self.target_name):
            preflight = self._preflight
            if preflight is None:
                from harness.silicon import preflight
            info = preflight(self.sess)
            self.log("api", "preflight", response="; ".join(info.describe()))
            if info.protection is None:
                why = ("user row or STATUSB unreadable: "
                       + "; ".join(info.errors))
            else:
                why = "; ".join(info.protection.conflicts(ranges))
            if why:
                self.log("safety", "refused program", error=why)
                raise SafetyError(f"{self.id}: refusing to program: {why}")
            return
        if str(self.options.get("protection_check", "")).lower() != "none":
            why = (f"no BOOTPROT/security check is known for target "
                   f"{self.target_name}: set protection_check: none on this "
                   "instrument to program it with only the flash range "
                   "checked")
            self.log("safety", "refused program", error=why)
            raise SafetyError(f"{self.id}: {why}")
        self.log("safety", f"{self.target_name}: protection not checked "
                 "(protection_check: none)")

    # -- the programmer -------------------------------------------------------------

    def program(self, image):
        self.permit("program")
        image = Path(image)
        sess = self._session()
        ranges = self.check_image(image)
        self._check_protection(merge(ranges))
        target = sess.target
        # Start from a reset: a sticky NVMCTRL error left by the running
        # firmware fails the first sector erase (harness/hw_run.py)
        target.reset_and_halt()
        self.log("api", "reset_and_halt")
        fmt = "hex" if image.suffix.lower() in (".hex", ".ihex") else "elf"
        try:
            self._file_programmer(sess, chip_erase="sector",
                                  smart_flash=True).program(
                str(image), file_format=fmt)
        except Exception as e:
            self.log("api", f"program {image}", error=str(e))
            raise InstrumentError(f"{self.id}: {e}") from None
        self.log("api", f"program {image} (sector erase, smart flash)")
        target.reset_and_halt()
        self.log("api", "reset_and_halt")

    def reset(self, halt=False):
        self.permit("reset")
        target = self._session().target
        if halt:
            target.reset_and_halt()
        else:
            target.reset()
        self.log("api", "reset_and_halt" if halt else "reset")

    def run(self):
        self.permit("run")
        self._session().target.resume()
        self.log("api", "resume")

    def halt(self):
        self.permit("halt")
        self._session().target.halt()
        self.log("api", "halt")

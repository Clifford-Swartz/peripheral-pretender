# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""SEGGER J-Link probes through pylink-square (pip install pylink-square;
API of pylink 1.7: JLink.open(serial_no), set_tif, connect(chip_name,
speed), flash_file(path, addr), reset(ms, halt), restart(), halt(),
connected_emulators(), close()).

    prog:
      driver: jlink
      serial: "000123456789"       # the J-Link's serial number
      device: ATSAME51J20A         # J-Link's device name
      interface: swd               # swd | jtag
      speed: 4000                  # kHz, or auto
      flash: [[0x0, 0x100000]]     # required: pylink gives no memory map
      allow: [program, reset, run, halt]

- program() takes ELF (Arm) or Intel hex, checked against `flash`, and
  hands it to J-Link's own flash download (JLINK_DownloadFile through
  pylink's flash_file, which halts the core first). The core is left
  halted. JLink.erase() (a chip erase) is never called.
- Dialog boxes are left on, on purpose: pylink's disable_dialog_boxes()
  answers each one with its default after a few seconds, and on a secured
  part J-Link's dialog offers to unsecure it by a mass erase. A person
  must answer that.

Not verified with a probe attached: which flash sectors J-Link erases for
a download (its documentation, the J-Link User Guide UM08001, was not
read here).
"""

from __future__ import annotations

from pathlib import Path

from ..capabilities import InstrumentError
from .programmer import GuardedProgrammer
from .sdk import need

INSTALL = "pip install pylink-square (requirements-bench.txt)"


def _pylink():
    mod = need("pylink", INSTALL)
    if not hasattr(mod, "JLink"):
        raise InstrumentError(f"the installed pylink is not pylink-square: "
                              f"{INSTALL}")
    return mod


def discover() -> list[dict]:
    jl = _pylink().JLink()
    return [{"kind": "jlink", "serial": str(e.SerialNumber),
             "description": "J-Link", "driver": "jlink"}
            for e in jl.connected_emulators()]


class JLinkProbe(GuardedProgrammer):
    driver = "jlink"
    description = "SEGGER J-Link (pylink-square)"

    @staticmethod
    def discover() -> list[dict]:
        """What is connected (listing only; registry.discover_drivers)."""
        return discover()

    def __init__(self, id, *, sdk=None, **kw):
        """@sdk: a module with JLink and enums.JLinkInterfaces (tests)."""
        super().__init__(id, **kw)
        self._sdk = sdk
        self.jlink = None

    def _api(self):
        if self._sdk is None:
            self._sdk = _pylink()
        return self._sdk

    def _probes(self):
        jl = self._api().JLink()
        return [{"serial": str(e.SerialNumber), "description": "J-Link"}
                for e in jl.connected_emulators()]

    def _connect(self):
        if self.jlink is None:
            api = self._api()
            if not self.options.get("device"):
                raise InstrumentError(f"{self.id}: no J-Link device name "
                                      "(option device)")
            jl = api.JLink()
            jl.open(serial_no=int(self.serial))
            tif = str(self.options.get("interface", "swd")).upper()
            jl.set_tif(getattr(api.enums.JLinkInterfaces, tif))
            jl.connect(self.options["device"],
                       speed=self.options.get("speed", "auto"))
            self.jlink = jl
            self.log("api", f"open {self.serial}; set_tif {tif}; connect "
                     f"{self.options['device']}")
        return self.jlink

    def _do(self, what, fn, *args, **kw):
        try:
            out = fn(*args, **kw)
        except Exception as e:
            self.log("api", what, error=str(e))
            raise InstrumentError(f"{self.id}: {what}: {e}") from None
        self.log("api", what)
        return out

    def program(self, image):
        self.permit("program")
        image = Path(image)
        if image.suffix.lower() not in (".hex", ".ihex", ".elf"):
            raise InstrumentError(f"{self.id}: J-Link takes ELF or Intel hex")
        ranges = self.check_image(image)
        jl = self._connect()
        self._do(f"flash_file {image}", jl.flash_file, str(image.resolve()),
                 ranges[0][0])
        self._do("reset halt", jl.reset, ms=0, halt=True)

    def reset(self, halt=False):
        self.permit("reset")
        self._do(f"reset halt={halt}", self._connect().reset, ms=0, halt=halt)

    def run(self):
        self.permit("run")
        self._do("restart", self._connect().restart)

    def halt(self):
        self.permit("halt")
        self._do("halt", self._connect().halt)

    def close(self):
        if self.jlink is not None:
            try:
                self.jlink.close()
                self.log("api", "close")
            finally:
                self.jlink = None
        self.is_open = False

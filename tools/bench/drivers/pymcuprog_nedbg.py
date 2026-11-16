# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""AVR (UPDI) and PIC Curiosity Nanos through their nEDBG, with Microchip's
pymcuprog (pip install pymcuprog; MIT; API of pymcuprog 3.19,
pymcuprog/backend.py: Backend, SessionConfig, ToolUsbHidConnection).

    prog:
      driver: pymcuprog
      serial: MCHP3290021800001234   # the nEDBG's USB serial number
      device: avr64ea48              # pymcuprog's device name
      # tool: nedbg                  # USB product short name (optional)
      # packpath: .../scripts        # PIC parts: the DFP's Python scripts
      allow: [program, reset, run]

What it does, and what it never does:
- open() lists the connected tools only (Backend.get_available_hid_tools)
  and checks the serial is there. The tool connection and the programming
  session start at the first action. Starting a session puts the target
  in programming mode, which holds it in reset.
- program() takes Intel hex only, and refuses any record outside the
  flash's hex-file region (pymcuprog's device data: flash at hex address
  0 for AVR, EEPROM, fuses, lock bits and the user row above it), so
  fuses and lock bits are never written and the part cannot be locked.
  The flash is erased first with pymcuprog's flash erase (page erases of
  the flash only: Backend.erase("flash") refuses unless the device can
  erase flash in isolation), never a chip erase; then written and
  verified. The target stays in programming mode (held in reset).
- run() releases the target (pymcuprog ends the session as it does);
  reset(halt) holds it in reset and, without @halt, releases it.
- halt() is not possible: pymcuprog programs; it does not debug.
- close() always ends the session and disconnects from the tool, even
  after an error: an nEDBG left streaming dropped off USB and needed a
  replug (docs/handoff.md, "EDBG data gateway").
"""

from __future__ import annotations

from pathlib import Path

from ..capabilities import InstrumentError, Unsupported
from .programmer import GuardedProgrammer
from .sdk import need

INSTALL = "pip install pymcuprog (requirements-bench.txt)"


def _backend_module():
    return need("pymcuprog.backend", INSTALL)


def discover() -> list[dict]:
    tools = _backend_module().Backend.get_available_hid_tools()
    return [{"kind": "pymcuprog", "serial": t.serial_number,
             "description": t.product_string, "driver": "pymcuprog"}
            for t in tools]


class PymcuprogNedbg(GuardedProgrammer):
    driver = "pymcuprog"
    description = "AVR UPDI / PIC Curiosity Nanos through nEDBG (pymcuprog)"

    @staticmethod
    def discover() -> list[dict]:
        """What is connected (listing only; registry.discover_drivers)."""
        return discover()

    def __init__(self, id, *, backend=None, sdk=None, **kw):
        """@backend: a pymcuprog Backend (or a fake); @sdk: a namespace
        with Backend, SessionConfig, ToolUsbHidConnection and
        flash_info(device) -> {"hexfile_address", "size"} (tests)."""
        super().__init__(id, **kw)
        self.device = str(self.options.get("device") or "").lower()
        self._sdk = sdk
        self.backend = backend
        self.connected = False
        self.in_session = False

    def _api(self):
        if self._sdk is None:
            mod = _backend_module()
            from pymcuprog.deviceinfo import deviceinfo
            from pymcuprog.toolconnection import ToolUsbHidConnection

            def flash_info(device):
                info = deviceinfo.DeviceMemoryInfo(
                    deviceinfo.getdeviceinfo(device))
                m = info.memory_info_by_name("flash")
                return {"hexfile_address": m["hexfile_address"],
                        "size": m["hexfile_size"]}

            class Api:
                Backend = mod.Backend
                SessionConfig = mod.SessionConfig
            Api.ToolUsbHidConnection = ToolUsbHidConnection
            Api.flash_info = staticmethod(flash_info)
            self._sdk = Api
        return self._sdk

    def _probes(self):
        api = self._api()
        tools = api.Backend.get_available_hid_tools()
        return [{"serial": t.serial_number, "description": t.product_string,
                 "manufacturer": getattr(t, "manufacturer_string", "")}
                for t in tools]

    def _device_flash(self):
        if not self.device:
            return None
        try:
            f = self._api().flash_info(self.device)
        except Exception as e:          # an unknown device name
            raise InstrumentError(f"{self.id}: pymcuprog does not know "
                                  f"{self.device}: {e}") from None
        return [(f["hexfile_address"], f["hexfile_address"] + f["size"])]

    def _session(self):
        api = self._api()
        if not self.device:
            raise InstrumentError(f"{self.id}: no device (option device, "
                                  "for example avr64ea48)")
        if self.backend is None:
            self.backend = api.Backend()
        if not self.connected:
            self.backend.connect_to_tool(api.ToolUsbHidConnection(
                serialnumber=self.serial,
                tool_name=self.options.get("tool")))
            self.connected = True
            self.log("api", f"connect_to_tool {self.serial}")
        if not self.in_session:
            cfg = api.SessionConfig(self.device)
            if self.options.get("packpath"):
                cfg.packpath = str(Path(str(self.options["packpath"]))
                                   .expanduser())
            self.backend.start_session(cfg)
            self.in_session = True
            self.log("api", f"start_session {self.device} (target held in "
                     "programming mode)")
        return self.backend

    def _do(self, what, fn, *args):
        try:
            out = fn(*args)
        except Exception as e:
            self.log("api", what, error=str(e))
            raise InstrumentError(f"{self.id}: {what}: {e}") from None
        self.log("api", what, **({"response": str(out)}
                                 if out is not None else {}))
        return out

    # -- the programmer -------------------------------------------------------------

    def program(self, image):
        self.permit("program")
        image = Path(image)
        if image.suffix.lower() not in (".hex", ".ihex"):
            raise InstrumentError(f"{self.id}: pymcuprog takes Intel hex "
                                  f"(.hex), not {image.name}")
        self.check_image(image)
        b = self._session()
        self._do("erase flash (pages only)", b.erase, "flash")
        self._do(f"write_hex_to_target {image}", b.write_hex_to_target,
                 str(image))
        if not self._do(f"verify_hex {image}", b.verify_hex, str(image)):
            raise InstrumentError(f"{self.id}: {image} did not verify")

    def reset(self, halt=False):
        self.permit("reset")
        b = self._session()
        self._do("hold_in_reset", b.hold_in_reset)
        if not halt:
            self._release()

    def _release(self):
        self._do("release_from_reset", self.backend.release_from_reset)
        self.in_session = False         # pymcuprog ended the session

    def run(self):
        self.permit("run")
        self._session()
        self._release()

    def halt(self):
        raise Unsupported(f"{self.id}: pymcuprog programs, it cannot halt a "
                          "running CPU; reset(halt=True) holds it in reset")

    def close(self):
        try:
            if self.backend is not None and self.in_session:
                self.in_session = False
                self.backend.end_session()
                self.log("api", "end_session")
        finally:
            if self.backend is not None and self.connected:
                self.connected = False
                self.backend.disconnect_from_tool()
                self.log("api", "disconnect_from_tool")
            self.is_open = False

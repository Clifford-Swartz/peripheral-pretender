# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""MPLAB PICkit 4/5, ICD 4/5, Snap (and the on-board EDBG/nEDBG/PKOB)
through MPLAB X's command lines: IPECMD to program, MDB as an
alternative.

Sources (both shipped with MPLAB X IDE v6.20, January 2024):
- "Release Notes for IPE Command Line Interface" (docs/Readme for
  IPECMD.htm), section 13 Command Line Options and 14 Using Multiple
  Tools: -P<part> (PIC parts without "PIC": 16F18446), -TP<tool> (short
  names PK4, PK5, ICD4, ICD5, SNAP, PKOB4, EDBG, NEDBG, ...), -TS<serial>,
  -F<hex>, -M<region> (P = program memory; no region = the whole
  device), -E erase (never sent), -OL release from reset (the default is
  hold in reset). The exit code is 0 on success.
- MDB's built-in help (mplab_platform/lib/mdb.jar, MPLAB X v6.20):
  "Device devicename", "Hwtool [toolType] [-p] [index]" ("Use the -p
  option to connect to the tool for programming only"; "hwtool toolType
  sn ... the sn need to start with <sn>"), "Program executableImageFile"
  (prints "Program succeeded." or "Program failed."), "Quit". The MDB
  User's Guide is DS50002102 (rev H per the v6.20 MDB readme); not read
  here (Microchip's site refused the download).

    prog:
      driver: mplab
      serial: BUR123456789         # the tool's serial number
      tool: PK5                    # IPECMD short name
      part: 16F18446               # IPECMD part name
      flash: [[0x0, 0x8000]]       # program memory, in hex-file addresses
      allow: [program, run]
      # via: mdb, mdb_tool: PICkit5, device: PIC16F18446    # MDB instead

The hex is checked before anything runs: every record must lie in
`flash` (hex-file addresses: a PIC16's are twice its word addresses), so
configuration words never reach the part even through MDB, whose Program
writes every memory in the image. IPECMD is told -MP (program memory
only) as well. Nothing here erases (-E) or programs configuration.

Not verified with a tool attached: that IPECMD with -OL and no other
operation releases the target (run), and that without -OL it holds the
target in reset (reset(halt=True)). halt() is not possible: these are
programmer command lines, not a debug session.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from ..capabilities import InstrumentError, Unsupported
from .programmer import GuardedProgrammer

MPLABX = [Path(os.environ.get("ProgramFiles", "C:/Program Files"))
          / "Microchip" / "MPLABX", Path("/opt/microchip/mplabx"),
          Path("/Applications/microchip/mplabx")]


def find_mplab_tool(name: str) -> str | None:
    """ipecmd or mdb: on PATH, else the newest MPLAB X install."""
    exe = {"ipecmd": ("ipecmd.exe", "ipecmd.sh"),
           "mdb": ("mdb.bat", "mdb.sh")}[name]
    for e in exe:
        found = shutil.which(e)
        if found:
            return found
    for root in MPLABX:
        for ver in sorted(root.glob("v*"), reverse=True):
            for sub in ("mplab_platform/mplab_ipe", "mplab_platform/bin"):
                for e in exe:
                    p = ver / sub / e
                    if p.is_file():
                        return str(p)
    return None


def run_command(cmd: list[str], timeout: float) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise InstrumentError(f"{cmd[0]}: {e}") from None
    return r.returncode, (r.stdout or "") + (r.stderr or "")


class MplabCli(GuardedProgrammer):
    driver = "mplab"
    description = ("PICkit 4/5, ICD 4/5, Snap, EDBG/nEDBG via MPLAB IPECMD "
                   "(or MDB)")

    def __init__(self, id, *, runner=None, **kw):
        """@runner(cmd, timeout_s) -> (exit code, output): subprocess by
        default, a fake in tests."""
        super().__init__(id, **kw)
        self.runner = runner or run_command
        self.via = str(self.options.get("via", "ipecmd")).lower()
        if self.via not in ("ipecmd", "mdb"):
            raise InstrumentError(f"{id}: via is ipecmd or mdb")
        self.timeout = float(self.options.get("timeout_s", 120))

    def _exe(self, name):
        exe = self.options.get(name) or find_mplab_tool(name)
        if not exe:
            raise InstrumentError(f"{self.id}: {name} not found: install "
                                  f"MPLAB X or set the {name} option")
        return str(exe)

    def _run(self, cmd: list[str]) -> str:
        code, out = self.runner(cmd, self.timeout)
        tail = out.strip().splitlines()[-1] if out.strip() else ""
        self.log("exec", " ".join(cmd), response=f"exit {code}: {tail}",
                 **({"error": out.strip()[-500:]} if code else {}))
        if code:
            raise InstrumentError(f"{self.id}: {Path(cmd[0]).name} exit "
                                  f"{code}: {out.strip()[-300:]}")
        return out

    def _probes(self):
        # IPECMD lists tools with -T ("1) PICkit 5 S.No: BUR...", readme 14.3)
        out = self._run([self._exe("ipecmd"), "-T"]) \
            if self.via == "ipecmd" else ""
        probes = []
        for line in out.splitlines():
            if "S.No:" in line:
                desc, _, sn = line.partition("S.No:")
                probes.append({"serial": sn.strip(),
                               "description": desc.split(")", 1)[-1].strip()})
        if self.via == "mdb":       # MDB lists by index; trust the serial
            probes = [{"serial": self.serial, "description": "MDB tool"}] \
                if self.serial else []
        return probes

    def _ipe(self, *extra) -> list[str]:
        for k in ("part", "tool"):
            if not self.options.get(k):
                raise InstrumentError(f"{self.id}: option {k} is needed")
        return [self._exe("ipecmd"), f"-P{self.options['part']}",
                f"-TP{self.options['tool']}", f"-TS{self.serial}", *extra]

    # -- the programmer -------------------------------------------------------------

    def program(self, image):
        self.permit("program")
        image = Path(image)
        if image.suffix.lower() not in (".hex", ".ihex"):
            raise InstrumentError(f"{self.id}: IPECMD and MDB take Intel hex")
        self.check_image(image)
        if self.via == "ipecmd":
            # -MP: program memory only; no -OL: the target stays in reset
            self._run(self._ipe(f"-F{image}", "-MP"))
            return
        for k in ("mdb_tool", "device"):
            if not self.options.get(k):
                raise InstrumentError(f"{self.id}: option {k} is needed for "
                                      "via: mdb")
        script = (f"device {self.options['device']}\n"
                  f"hwtool {self.options['mdb_tool']} -p <sn>{self.serial}\n"
                  f'program "{image.resolve().as_posix()}"\nquit\n')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "program.mdb"
            path.write_text(script, encoding="ascii")
            self.log("api", "mdb script", response=script.replace("\n", "; "))
            out = self._run([self._exe("mdb"), str(path)])
        if "Program succeeded." not in out:
            raise InstrumentError(f"{self.id}: MDB did not report success: "
                                  f"{out.strip()[-300:]}")

    def _need_ipecmd(self, what):
        if self.via != "ipecmd":
            raise Unsupported(f"{self.id}: {what} goes through IPECMD "
                              "(via: ipecmd)")

    def run(self):
        self.permit("run")
        self._need_ipecmd("run")
        self._run(self._ipe("-OL"))

    def reset(self, halt=False):
        self.permit("reset")
        self._need_ipecmd("reset")
        self._run(self._ipe() if halt else self._ipe("-OL"))

    def halt(self):
        raise Unsupported(f"{self.id}: IPECMD programs; it cannot halt a "
                          "running CPU (reset(halt=True) holds it in reset)")

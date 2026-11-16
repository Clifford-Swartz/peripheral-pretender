# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Locate the QEMU system emulator of a firmware's CPU family, build its
environment and query its machines.

Each CPU family runs on its own QEMU binary, built from the same pp-qemu
checkout into its own build folder: build/ for Arm (qemu-system-arm),
build-avr/ for 8-bit AVR (qemu-system-avr), build-mips/ for PIC32 MIPS
(qemu-system-mipsel, target "mips"), build-pic16/ for the enhanced
mid-range PIC16 (qemu-system-pic16), build-pic18/ for PIC18
(qemu-system-pic18), build-pic24/ for PIC24 and dsPIC (qemu-system-pic24).
The target comes from the firmware's ELF header (elf_target) or the
machine name (machine_target). XC8's 8-bit PIC images all say EM 204
whatever the core: for them the machine decides.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .. import store
from . import kits

DEFAULT_MACHINE = "pic32cm-jh01-cpro"
DEFAULT_AVR_MACHINE = "avr64ea48-cnano"

PROJECT_ROOT = Path(__file__).resolve().parents[2]

TARGETS = ("arm", "avr", "mips", "pic16", "pic18", "pic24")

# ELF e_machine of each target; EM_PIC (XC8, 8-bit PIC: PIC10/12/16 and
# PIC18 alike) names no core
EM_ARM = 40
EM_AVR = 83
EM_MIPS = 8
EM_PIC = 204
EM_PIC24 = 118      # XC16 images: "Microchip dsPIC30F", the 16-bit family
_EM_TARGET = {EM_ARM: "arm", EM_AVR: "avr", EM_MIPS: "mips",
              EM_PIC24: "pic24"}

# Compiled machines of 8-bit AVR boards (everything else is Arm); a kit that is
# data says which generic machine it runs on (tools/pp/kits.py)
AVR_MACHINES = ("avr64ea48-cnano", "avr8x-kit", "avr64ea48-chip")
# PIC32 MIPS kits: all data, on the generic machine
MIPS_MACHINES = ("pic32m-kit",)

# Machines of the enhanced mid-range PIC16 kits
PIC16_MACHINES = ("pic16-kit",)

# Machines of PIC18 kits (qemu-system-pic18)
PIC18_MACHINES = ("pic18-kit",)

# Machines of PIC24 and dsPIC kits (qemu-system-pic24)
PIC24_MACHINES = ("pic24-kit",)

# The generic kit machines of each target: they list their chips
KIT_MACHINES = {"arm": ("mchp-kit", "mchp-sam-kit", "mchp-mpu-kit"),
                "avr": ("avr8x-kit",), "mips": MIPS_MACHINES,
                "pic16": PIC16_MACHINES, "pic18": PIC18_MACHINES,
                "pic24": PIC24_MACHINES}

# QEMU's name of each target's system emulator: the PIC32 is little endian
_QEMU_TARGET = {"mips": "mipsel"}


def exe_name(target: str = "arm") -> str:
    name = f"qemu-system-{_QEMU_TARGET.get(target, target)}"
    return name + ".exe" if sys.platform == "win32" else name


def build_dir_name(target: str = "arm") -> str:
    """The pp-qemu build folder of @target: build/ (Arm), build-avr/."""
    return "build" if target == "arm" else f"build-{target}"


def env_var(target: str = "arm") -> str:
    """$PP_QEMU names the Arm binary, $PP_QEMU_AVR the AVR one,
    $PP_QEMU_MIPS the PIC32 MIPS one, $PP_QEMU_PIC16 and $PP_QEMU_PIC18
    the 8-bit PIC ones."""
    return "PP_QEMU" if target == "arm" else f"PP_QEMU_{target.upper()}"


_EXE = exe_name("arm")

# The fork is checked out next to the project because QEMU's configure
# rejects paths with spaces (docs/design/v0-vertical-slice.md section 2).
DEFAULT_QEMU = PROJECT_ROOT.parent / "pp-qemu" / "build" / _EXE


def default_qemu(target: str = "arm") -> Path:
    if target == "arm":
        return DEFAULT_QEMU
    return (PROJECT_ROOT.parent / "pp-qemu" / build_dir_name(target) /
            exe_name(target))


def elf_target(path: str | os.PathLike[str]) -> str | None:
    """"arm", "avr", "mips" or "pic24" from an ELF header, None for anything
    else (an XC8 PIC image too: its header does not say which core)."""
    try:
        with open(path, "rb") as f:
            header = f.read(20)
    except OSError:
        return None
    if header[:4] != b"\x7fELF" or len(header) < 20:
        return None
    machine = int.from_bytes(header[18:20],
                             "big" if header[5] == 2 else "little")
    return _EM_TARGET.get(machine)


def machine_target(machine: str | None) -> str:
    """The target a machine runs on: AVR, MIPS, PIC16, PIC18 and PIC24
    boards by name, else Arm."""
    board = kits.find(machine)
    name = board["kit"]["qemu"] if board else (machine or "").split(",")[0]
    if name in AVR_MACHINES:
        return "avr"
    if name in MIPS_MACHINES:
        return "mips"
    if name in PIC18_MACHINES:
        return "pic18"
    if name in PIC24_MACHINES:
        return "pic24"
    return "pic16" if name in PIC16_MACHINES else "arm"


def is_pic_elf(path: str | os.PathLike[str]) -> bool:
    """An XC8 image for an 8-bit PIC (EM 204)."""
    try:
        with open(path, "rb") as f:
            header = f.read(20)
    except OSError:
        return False
    return header[:4] == b"\x7fELF" and len(header) == 20 and \
        int.from_bytes(header[18:20], "little") == EM_PIC

DEFAULT_MSYS2_BIN = Path("C:/msys64/ucrt64/bin")


class QemuNotFound(RuntimeError):
    pass


@dataclass(frozen=True)
class Machine:
    name: str
    description: str


def find_qemu(explicit: str | os.PathLike[str] | None = None,
              target: str = "arm") -> Path:
    """Return the QEMU binary for @target ("arm", "avr"): explicit path,
    then $PP_QEMU ($PP_QEMU_AVR), then the pp-qemu build next to this
    project, then an engine pack, then qemu-system-<target> on PATH.

    The explicit path and the variable may also name a pp-qemu checkout or
    its build directory. For AVR, a $PP_QEMU that names the Arm binary,
    build folder or checkout also finds build-avr/ beside it.
    """
    var = env_var(target)
    for candidate, origin in ((explicit, "--qemu"),
                              (os.environ.get(var), var)):
        if candidate:
            path = _binary_at(Path(candidate), target)
            if path is None:
                raise QemuNotFound(
                    f"{origin} names no QEMU binary: {candidate}")
            return path
    if target != "arm" and os.environ.get("PP_QEMU"):
        path = _sibling_build(Path(os.environ["PP_QEMU"]), target)
        if path:
            return path
    default = default_qemu(target)
    if default.is_file():
        return default
    packed = store.find(f"qemu/{exe_name(target)}")
    if packed:
        return packed
    found = shutil.which(f"qemu-system-{target}")
    if found:
        return Path(found)
    raise QemuNotFound(
        f"qemu-system-{target} not found (looked at {default} and PATH); "
        f"build pp-qemu, set {var} or pass --qemu")


def _binary_at(path: Path, target: str = "arm") -> Path | None:
    exe = exe_name(target)
    if path.is_file():
        return path
    for candidate in (path / exe, path / build_dir_name(target) / exe):
        if candidate.is_file():
            return candidate
    return None


def _sibling_build(arm: Path, target: str) -> Path | None:
    """<checkout>/build-<target>/qemu-system-<target> beside the Arm
    binary, build folder or checkout that $PP_QEMU names."""
    exe, folder = exe_name(target), build_dir_name(target)
    for checkout in (arm, arm.parent, arm.parent.parent):
        candidate = checkout / folder / exe
        if candidate.is_file():
            return candidate
    return None


def qemu_env(base: dict[str, str] | None = None) -> dict[str, str]:
    """Environment for launching QEMU.

    A QEMU built in MSYS2 UCRT64 needs that environment's DLLs. They are on
    PATH inside the MSYS2 shell but not for a process started from Windows
    Python, so the directory ($PP_MSYS2_BIN, default C:/msys64/ucrt64/bin)
    is prepended when it exists.
    """
    env = dict(os.environ if base is None else base)
    if sys.platform == "win32":
        msys2_bin = Path(env.get("PP_MSYS2_BIN") or DEFAULT_MSYS2_BIN)
        if msys2_bin.is_dir():
            env["PATH"] = str(msys2_bin) + os.pathsep + env.get("PATH", "")
    return env


# The translation cache for a run, in MiB. QEMU's default is 1 GiB
# (tcg/region.c DEFAULT_CODE_GEN_BUFFER_SIZE), and on Windows it commits the
# whole buffer when it starts: every QEMU took a gigabyte of the commit
# limit while it used 20-30 MB, and a parallel gate's dozen QEMUs filled
# it. An MCU's firmware (CircuitPython: about 1 MiB of code) translates
# into a few MiB; a full cache is flushed and refilled, which changes
# nothing the guest sees.
TB_SIZE_MIB = 64


def accel_args(extra: Sequence[str] = ()) -> list[str]:
    """-accel for a QEMU run: TCG with a TB_SIZE_MIB cache, unless @extra
    (the caller's own options) chooses the accelerator itself."""
    if any(a in ("-accel", "--accel") or a.startswith("accel=") or
           ",accel=" in a for a in extra):
        return []
    return ["-accel", f"tcg,tb-size={TB_SIZE_MIB}"]


def _query(qemu: Path, *args: str) -> str:
    proc = subprocess.run([str(qemu), *args], env=qemu_env(),
                          stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, errors="replace", timeout=30)
    if proc.returncode != 0:
        raise RuntimeError(f"{qemu.name} {' '.join(args)} failed "
                           f"({proc.returncode}): {proc.stderr.strip()}")
    return proc.stdout


_MACHINE_LINE = re.compile(r"^(\S+)\s+(.*?)\s*$")


def parse_machine_list(text: str) -> list[Machine]:
    """Parse the output of ``qemu-system-arm -M help``."""
    machines = []
    for line in text.splitlines():
        if not line.strip() or line.startswith("Supported machines"):
            continue
        m = _MACHINE_LINE.match(line)
        if m:
            machines.append(Machine(m.group(1), m.group(2)))
    return machines


def list_machines(qemu: Path) -> list[Machine]:
    """What @qemu runs: its compiled machines and every kit on a generic
    machine it has. A kit can still need a chip it lacks: see list_chips()."""
    machines = parse_machine_list(_query(qemu, "-M", "help"))
    names = {m.name for m in machines}
    return machines + [Machine(name, board["name"])
                       for name, board in sorted(kits.kits().items())
                       if board["kit"]["qemu"] in names
                       and not kits.renode_only(board)]


def list_chips(qemu: Path, target: str = "arm") -> list[str]:
    """The chips (SoC types) a kit can name on this @target's QEMU."""
    return sorted(line.strip() for machine in KIT_MACHINES[target]
                  for line in _query(qemu, "-display", "none", "-M",
                                     f"{machine},chip=help").splitlines()
                  if line.strip())


def trace_events(qemu: Path) -> list[str]:
    """Names of the trace events the binary knows (``-trace help``)."""
    return [line.strip() for line in _query(qemu, "-trace", "help")
            .splitlines() if re.fullmatch(r"\s*[A-Za-z_]\w*\s*", line)]


def qemu_version(qemu: Path) -> str:
    """First line of ``qemu-system-arm --version``."""
    out = _query(qemu, "--version")
    return out.splitlines()[0].strip() if out else ""


def machines_info(explicit: str | os.PathLike[str] | None = None,
                  target: str = "arm") -> dict:
    """The QEMU binary in use and the machines it offers."""
    qemu = find_qemu(explicit, target)
    machines = list_machines(qemu)
    return {
        "qemu": str(qemu),
        "qemu_version": qemu_version(qemu),
        "default_machine": DEFAULT_MACHINE,
        "default_machine_available":
            any(m.name == DEFAULT_MACHINE for m in machines),
        "machines": [{"name": m.name, "description": m.description}
                     for m in machines],
    }

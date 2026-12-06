# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Unified engine adapter registry for Peripheral Pretender.

Every execution backend (pp-qemu Arm/AVR/RISC-V/MIPS, pp_renode, and future
pp-pic8 / pp-pic16 / pp-dspic33a cores) registers behind one SimEngine
contract so board.json, devices/*.json, tools/pp_web, tools/pp_mcp, and
tools/pp_accept stay 100% engine-agnostic.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol, runtime_checkable


@dataclass(frozen=True)
class EngineCapabilities:
    """Static feature flags advertised by a simulation backend."""
    name: str
    cores: tuple[str, ...]
    supports_gdb: bool = True
    supports_icount: bool = False
    supports_pinmux_router: bool = False
    supports_linux_dtb: bool = False
    license: str = "MIT"
    status: str = "ready"  # ready | experimental | planned


@dataclass
class EngineRunRequest:
    """Engine-agnostic execution request built from board.json + firmware."""
    firmware: Path
    kit: str
    device: str
    core: str
    timeout_s: float = 10.0
    gdb_port: int | None = None
    uart_input: bytes = b""
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class EngineRunResult:
    """Normalized outcome returned by any registered backend."""
    engine: str
    status: str          # exit | timeout | fault | error
    exit_code: int
    uart_output: str
    stderr_tail: str = ""
    elapsed_s: float = 0.0
    diagnostics: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class SimEngine(Protocol):
    """Minimal contract every Peripheral Pretender execution engine implements."""
    capabilities: EngineCapabilities

    def is_available(self) -> bool:
        """Return True if the host binary/runtime for this engine is installed."""
        ...

    def run(self, req: EngineRunRequest) -> EngineRunResult:
        """Execute firmware for the requested kit/device and return normalized output."""
        ...


class EngineRegistry:
    """Maps Microchip core tags (ATDF / index.idx `core`) to execution engines."""

    def __init__(self) -> None:
        self._engines: dict[str, SimEngine] = {}

    def register(self, engine: SimEngine) -> None:
        self._engines[engine.capabilities.name] = engine

    def get(self, name: str) -> SimEngine | None:
        return self._engines.get(name)

    def all_capabilities(self) -> list[EngineCapabilities]:
        return [e.capabilities for e in self._engines.values()]

    def resolve_for_core(self, core: str, *, prefer: str | None = None) -> SimEngine | None:
        c_norm = core.strip().lower()
        if prefer and prefer in self._engines:
            cand = self._engines[prefer]
            if any(c.lower() == c_norm for c in cand.capabilities.cores):
                return cand
        for eng in self._engines.values():
            if eng.capabilities.status == "ready" and any(c.lower() == c_norm for c in eng.capabilities.cores):
                return eng
        for eng in self._engines.values():
            if any(c.lower() == c_norm for c in eng.capabilities.cores):
                return eng
        return None


# Concrete lightweight adapters delegating to existing pp.runner & pp_renode
class _QemuArmAvrEngine:
    capabilities = EngineCapabilities(
        name="pp-qemu",
        cores=("Cortex-M0+", "Cortex-M4", "Cortex-M4F", "Cortex-M7", "Cortex-M23", "Cortex-M33", "AVR8X", "AVR8"),
        supports_gdb=True,
        supports_icount=True,
        supports_pinmux_router=True,
        license="GPL-2.0-only (QEMU fork)",
        status="ready",
    )

    def is_available(self) -> bool:
        from .qemu import find_qemu
        try:
            return find_qemu("arm") is not None
        except Exception:
            return False

    def run(self, req: EngineRunRequest) -> EngineRunResult:
        from .runner import RunOptions, run_firmware
        res = run_firmware(RunOptions(
            elf=req.firmware,
            machine=req.extra.get("machine", req.kit.lower()),
            timeout_s=req.timeout_s,
            gdb_port=req.gdb_port,
        ))
        return EngineRunResult(
            engine="pp-qemu",
            status=res.status,
            exit_code=res.exit_code,
            uart_output=res.uart_text,
            stderr_tail="\n".join(res.stderr_tail),
            elapsed_s=res.elapsed_s,
        )


class _RenodeEngine:
    capabilities = EngineCapabilities(
        name="pp-renode",
        cores=(
            "Cortex-M0+", "Cortex-M4", "Cortex-M4F", "Cortex-M7",
            "Cortex-M23", "Cortex-M33", "RISC-V", "RV64GC", "MIPS32", "32xxxx",
        ),
        supports_gdb=True,
        supports_icount=False,
        supports_pinmux_router=True,
        license="MIT (Renode)",
        status="ready",
    )

    def is_available(self) -> bool:
        from ..pp_renode.run import RenodeNotFound, find_renode
        try:
            find_renode()
            return True
        except RenodeNotFound:
            return False

    def run(self, req: EngineRunRequest) -> EngineRunResult:
        import time
        from ..pp_renode.run import run as renode_run
        t0 = time.monotonic()
        res = renode_run(
            Path(req.firmware),
            board=req.kit.lower(),
            seconds=float(req.extra.get("seconds", 3.0)),
            timeout_s=req.timeout_s,
        )
        elapsed = time.monotonic() - t0
        ok = res.firmware_exit == 0
        return EngineRunResult(
            engine="pp-renode",
            status="ok" if ok else ("exit" if res.firmware_exit is not None else "timeout"),
            exit_code=res.firmware_exit if res.firmware_exit is not None else 124,
            uart_output=res.uart,
            stderr_tail="\n".join(res.log.splitlines()[-20:]),
            elapsed_s=elapsed,
        )


class _QemuRiscvEngine:
    """Upstream QEMU RISC-V backend for Microchip PIC64GX1000 & PolarFire SoC (Icicle/Discovery)."""
    capabilities = EngineCapabilities(
        name="pp-qemu-riscv",
        cores=("RISC-V", "RV64GC", "RV32IMAC"),
        supports_gdb=True,
        supports_icount=True,
        supports_linux_dtb=True,
        license="GPL-2.0-only (QEMU)",
        status="experimental",
    )

    def _binary(self) -> str | None:
        import shutil
        return shutil.which("qemu-system-riscv64")

    def is_available(self) -> bool:
        return self._binary() is not None

    def build_command(self, req: EngineRunRequest) -> list[str]:
        exe = self._binary() or "qemu-system-riscv64"
        machine = req.extra.get("machine", "microchip-icicle-kit")
        cmd = [exe, "-M", machine, "-nographic", "-serial", "stdio"]
        if req.extra.get("bios"):
            cmd += ["-bios", str(req.extra["bios"])]
        if req.extra.get("dtb"):
            cmd += ["-dtb", str(req.extra["dtb"])]
        cmd += ["-kernel", str(req.firmware)]
        if req.gdb_port is not None:
            cmd += ["-gdb", f"tcp:127.0.0.1:{req.gdb_port}", "-S"]
        return cmd

    def run(self, req: EngineRunRequest) -> EngineRunResult:
        import subprocess
        import time

        if not self.is_available():
            raise FileNotFoundError("qemu-system-riscv64 not found on PATH")
        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                self.build_command(req),
                input=req.uart_input,
                capture_output=True,
                timeout=req.timeout_s,
            )
            return EngineRunResult(
                engine="pp-qemu-riscv",
                status="exit" if proc.returncode == 0 else "fault",
                exit_code=proc.returncode,
                uart_output=proc.stdout.decode("utf-8", errors="replace"),
                stderr_tail=proc.stderr.decode("utf-8", errors="replace")[-2000:],
                elapsed_s=round(time.monotonic() - t0, 3),
            )
        except subprocess.TimeoutExpired as e:
            out = (e.stdout or b"").decode("utf-8", errors="replace")
            err = (e.stderr or b"").decode("utf-8", errors="replace")[-2000:]
            return EngineRunResult(
                engine="pp-qemu-riscv",
                status="timeout",
                exit_code=-1,
                uart_output=out,
                stderr_tail=err,
                elapsed_s=round(time.monotonic() - t0, 3),
            )


class _PlannedCoreEngine:
    def __init__(self, caps: EngineCapabilities) -> None:
        self.capabilities = caps

    def is_available(self) -> bool:
        return False

    def run(self, req: EngineRunRequest) -> EngineRunResult:
        raise NotImplementedError(f"Engine {self.capabilities.name!r} is planned (cores={self.capabilities.cores})")


def default_registry() -> EngineRegistry:
    reg = EngineRegistry()
    reg.register(_QemuArmAvrEngine())
    reg.register(_RenodeEngine())
    reg.register(_QemuRiscvEngine())
    reg.register(_PlannedCoreEngine(EngineCapabilities(
        name="pp-qemu-mips-pic32",
        cores=("32xxxx", "MIPS32", "MIPS"),
        license="GPL-2.0-only (QEMU + PIC32 SRS/EIC)",
        status="planned",
    )))
    reg.register(_PlannedCoreEngine(EngineCapabilities(
        name="pp-pic8",
        cores=("16Exxx", "16xxxx", "18xxxx", "PIC"),
        license="MIT",
        status="planned",
    )))
    reg.register(_PlannedCoreEngine(EngineCapabilities(
        name="pp-pic16",
        cores=("24xxxx", "33xxxx", "33Axxx", "dsPIC"),
        license="MIT",
        status="planned",
    )))
    reg.register(_PlannedCoreEngine(EngineCapabilities(
        name="pp-qemu-arm-mpu",
        cores=("ARM926EJ-S", "Cortex-A5", "Cortex-A7", "MPU"),
        supports_linux_dtb=True,
        license="GPL-2.0-only (QEMU)",
        status="planned",
    )))
    return reg


# Wave classification helper shared by catalog_sync & board_gap
CORE_TO_WAVE: dict[str, tuple[int, str, str]] = {
    "Cortex-M0+":  (1, "Wave 1: Arm Cortex-M / AVR / RISC-V", "pp-qemu"),
    "Cortex-M4":   (1, "Wave 1: Arm Cortex-M / AVR / RISC-V", "pp-qemu"),
    "Cortex-M4F":  (1, "Wave 1: Arm Cortex-M / AVR / RISC-V", "pp-qemu"),
    "Cortex-M7":   (1, "Wave 1: Arm Cortex-M / AVR / RISC-V", "pp-qemu"),
    "Cortex-M23":  (1, "Wave 1: Arm Cortex-M / AVR / RISC-V", "pp-qemu"),
    "Cortex-M33":  (1, "Wave 1: Arm Cortex-M / AVR / RISC-V", "pp-qemu"),
    "ARMV8MML":    (1, "Wave 1: Arm Cortex-M / AVR / RISC-V", "pp-qemu"),
    "AVR8X":       (1, "Wave 1: Arm Cortex-M / AVR / RISC-V", "pp-qemu"),
    "AVR8":        (1, "Wave 1: Arm Cortex-M / AVR / RISC-V", "pp-qemu"),
    "AVR8_XMEGA":  (1, "Wave 1: Arm Cortex-M / AVR / RISC-V", "pp-qemu"),
    "RISC-V":      (1, "Wave 1: Arm Cortex-M / AVR / RISC-V", "pp-qemu-riscv"),
    "32xxxx":      (3, "Wave 3: PIC32 MIPS", "pp-qemu-mips-pic32"),
    "MIPS":        (3, "Wave 3: PIC32 MIPS", "pp-qemu-mips-pic32"),
    "18xxxx":      (4, "Wave 4: 8-bit PIC16/PIC18", "pp-pic8"),
    "16Exxx":      (4, "Wave 4: 8-bit PIC16/PIC18", "pp-pic8"),
    "16xxxx":      (4, "Wave 4: 8-bit PIC16/PIC18", "pp-pic8"),
    "24xxxx":      (5, "Wave 5: 16/32-bit PIC24 & dsPIC33", "pp-pic16"),
    "33xxxx":      (5, "Wave 5: 16/32-bit PIC24 & dsPIC33", "pp-pic16"),
    "33Axxx":      (5, "Wave 5: 16/32-bit PIC24 & dsPIC33", "pp-pic16"),
    "dsPIC":       (5, "Wave 5: 16/32-bit PIC24 & dsPIC33", "pp-pic16"),
    "ARM926EJ-S":  (6, "Wave 6: Arm Linux MPUs", "pp-qemu-arm-mpu"),
    "Cortex-A5":   (6, "Wave 6: Arm Linux MPUs", "pp-qemu-arm-mpu"),
    "Cortex-A7":   (6, "Wave 6: Arm Linux MPUs", "pp-qemu-arm-mpu"),
    "MPU":         (6, "Wave 6: Arm Linux MPUs", "pp-qemu-arm-mpu"),
}

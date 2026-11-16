# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Configuration Change Protection on the avr64ea48-cnano twin.

docs/research/twin-vs-instruments.md, finding 1: the repro
(tools/instruments/repro/avr64ea48_ccp) writes CLKCTRL.MCLKCTRLB = 0x00
without the CCP unlock. On an EV66E56A, silicon ignored the write: CLK_PER
stayed 20 MHz / 6 and a line came every 6.0 s (6.031 s and 6.016 s
measured). The twin must do the same; before the fix it took the write and
printed a line every 1.00 s. ccpwin checks the window itself (DS40002324
7.4.6.1, 7.6.1). Build the firmware first: make -C firmware/avr-hello
APP="ccp ccpwin" (MPLAB XC8 avr-gcc, AVR-Ex DFP).
"""

import subprocess
import time
from pathlib import Path

import pytest

from tools.pp import RunOptions, kits, run, trace
from tools.pp.qemu import QemuNotFound, find_qemu, list_machines, qemu_env

pytestmark = pytest.mark.qemu

ROOT = Path(__file__).resolve().parents[2]
MACHINE = "avr64ea48-cnano"
BUILD = ROOT / "firmware" / "avr-hello" / "build"
SILICON_PERIOD_S = 6.0          # measured 6.031 s and 6.016 s


@pytest.fixture(scope="module")
def qemu_avr() -> Path:
    try:
        qemu = find_qemu(target="avr")
    except QemuNotFound as exc:
        pytest.skip(str(exc))
    if MACHINE not in {m.name for m in list_machines(qemu)}:
        pytest.skip(f"{qemu} has no {MACHINE} machine")
    return qemu


def _elf(app: str) -> Path:
    elf = BUILD / f"{app}.elf"
    if not elf.is_file():
        pytest.skip(f"{elf} not built (make -C firmware/avr-hello APP={app})")
    return elf


def _line_times(qemu: Path, elf: Path, tmp: Path, lines: int,
                wall_s: float = 120.0) -> list[float]:
    """Virtual time (s) of the first @lines line ends on the VCOM (USART1),
    from the event recorder; instruction-counted time, so the host's speed
    does not matter."""
    rec = tmp / "trace.bin"
    cmd = [str(qemu), "-M", kits.expand(MACHINE + ",trace=pptrace"),
           "-kernel", str(elf), "-display", "none", "-monitor", "none",
           "-icount", "shift=5,sleep=off",
           "-chardev", f"file,id=pptrace,path={rec}",
           "-serial", "null"]
    parser = trace.Parser()
    usart, ends, done = None, [], 0
    proc = subprocess.Popen(cmd, env=qemu_env(), stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + wall_s
        while len(ends) < lines and time.monotonic() < deadline:
            time.sleep(0.2)
            if not rec.exists():
                continue
            with open(rec, "rb") as f:
                f.seek(done)
                data = f.read()
            done += len(data)
            for t, kind, src, a, _ in parser.feed(data):
                if usart is None:
                    usart = next((i for i, n in parser.names.items()
                                  if n.lower() == "usart1"), None)
                if kind == trace.UART_TX and src == usart \
                        and a & 0xFF == ord("\n"):
                    ends.append(t / 1e9)
    finally:
        proc.kill()
        proc.wait()
    assert len(ends) >= lines, f"{len(ends)} lines in {wall_s} s: {ends}"
    return ends[:lines]


def test_unprotected_write_keeps_reset_clock(qemu_avr, tmp_path):
    """The repro's line period is silicon's 6 s, not the 1 s the write
    would give"""
    ends = _line_times(qemu_avr, _elf("ccp"), tmp_path, 3)
    periods = [b - a for a, b in zip(ends, ends[1:])]
    for p in periods:
        assert p == pytest.approx(SILICON_PERIOD_S, rel=0.01), periods


def test_ccp_window(qemu_avr):
    """ccpwin: _PROTECTED_WRITE still lands, the window is four
    instructions, the SPM key and another write do not unlock, CPU.CCP
    reads the window; every dropped write is a guest error"""
    result = run(RunOptions(elf=_elf("ccpwin"), machine=MACHINE,
                            qemu=qemu_avr, timeout_s=20))
    assert result.firmware_exit == 0, result.uart
    assert "\nprotected: 00\n" in result.uart, result.uart
    assert "FAIL" not in result.uart, result.uart
    # unprotected, 5th instruction, SPM key, after another write
    errors = result.unimplemented_summary["groups"]
    assert [(g["kind"], g["register"], g["writes"]) for g in errors] == \
        [("guest_error", "CLKCTRL", 4)], errors
    assert "MCLKCTRLB without the CCP IOREG signature" in \
        errors[0]["samples"][0]

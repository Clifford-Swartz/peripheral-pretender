# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""PIC32 MIPS on Renode (renode/mips; playbooks/renode-cores.md): tlib's
MIPS core, ported from QEMU 11's target/mips with pp-qemu's M4K, under
PP_MipsCpu, and the PIC32MX470 Curiosity's platform (tools/pp_renode/
mips.py, models/PP_Pic32m.cs).

- the core against pp-qemu, instruction by instruction over GDB
  (firmware/mips-insn: insn.elf), and at full speed with RAM compared;
- the kit: pic32m-hello's hello (the identity and clock registers, the
  blinks' delays on the core timer) and isa (the core's instructions,
  exceptions, the core timer and software interrupts through the EVIC,
  the shadow register set) give pp-qemu's console.

Renode needs the core: platform-lib/<rid>/translate-mips-le.so next to
renode.exe ($PP_RENODE), built from the pp/mips branch of tlib.
"""

import struct
import tempfile
from pathlib import Path

import pytest

from tools.pp.qemu import QemuNotFound, find_qemu
from tools.pp_renode import lockstep
from tools.pp_renode.mips import kseg_to_physical, loadable
from tools.pp_renode.platform import generate
from tools.pp_renode.run import RenodeNotFound, find_renode, run

ROOT = Path(__file__).resolve().parents[2]
INSN = ROOT / "firmware" / "mips-insn" / "build"
HELLO = ROOT / "firmware" / "pic32m-hello" / "build" / "pic32mx470_curiosity"
BOARD = "dm320103"


def _mips_renode() -> Path:
    try:
        renode = find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))
    if not list(renode.parent.glob("platform-lib/*/translate-mips-le.so")):
        pytest.skip(f"{renode} has no MIPS core (platform-lib/*/translate-mips-le.so)")
    return renode


def _pp_qemu_mips():
    try:
        return find_qemu(target="mips")
    except QemuNotFound as exc:
        pytest.skip(str(exc))


def _scratch() -> Path:
    """A folder for a Renode run under $TMP (no spaces: Renode's monitor)"""
    return Path(tempfile.mkdtemp(prefix="pp-renode-mips-"))


def _elf(folder: Path, app: str, how: str) -> Path:
    elf = folder / f"{app}.elf"
    if not elf.is_file():
        pytest.skip(f"{elf} not built ({how})")
    return elf


def test_platform_from_the_descriptor(tmp_path):
    """The M4K; RAM, program flash and boot flash at their physical
    addresses (DS60001185H, Memory Organization); the system blocks by
    module as pp-qemu's pic32m_models[]; UART1's three requests and the
    timers' on the EVIC by the descriptor's interrupt table; the console"""
    plat = generate(BOARD, tmp_path)
    repl = plat.repl.read_text(encoding="utf-8")
    assert plat.console == "uart1" and plat.port == "port"
    assert 'cpu: CPU.PP_MipsCpu @ sysbus\n    cpuType: "M4K"' in repl
    assert "ram: Memory.MappedMemory @ sysbus 0x0\n    size: 0x20000" in repl
    assert "flash: Memory.MappedMemory @ sysbus 0x1D000000\n    size: 0x80000" in repl
    assert "boot: Memory.MappedMemory @ sysbus 0x1FC00000\n    size: 0x3000" in repl
    assert "int: Miscellaneous.PP_Pic32mEvic @ sysbus 0x1F881000" in repl
    assert "    config: 0x1FC02FF0" in repl
    assert "osc: Miscellaneous.PP_Pic32mOsc @ sysbus 0x1F80F000" in repl
    assert "    poscHz: 20000000" in repl                 # the kit's crystal
    assert "uart1: Miscellaneous.PP_Pic32mUart @ sysbus 0x1F806000" in repl
    assert "    [0-2] -> int@[38, 39, 40]" in repl
    assert "tmr1: Miscellaneous.PP_Pic32mTmr @ sysbus 0x1F800600\n" in repl
    assert "    typeA: true\n    IRQ -> int@4" in repl
    assert "porte: Miscellaneous.PP_BzGpio @ sysbus 0x1F886400" in repl
    # Not modelled, as in pp-qemu's generic block: the backlog
    assert "spi1: Miscellaneous.PP_RegBlock @ sysbus 0x1F805800" in repl


def test_images_load_by_section(tmp_path):
    """XC32's boot flash segments overlap (the debug exception's spans the
    exception vectors' with zeros in the file): the copy Renode loads has a
    segment per section, at the physical address of its kseg address"""
    elf = _elf(HELLO, "isa", "make -C firmware/pic32m-hello")
    phys = loadable(elf, tmp_path)
    data = phys.read_bytes()
    phoff, = struct.unpack_from("<I", data, 0x1C)
    phnum, = struct.unpack_from("<H", data, 0x2C)
    segs = [struct.unpack_from("<8I", data, phoff + 32 * i) for i in range(phnum)]
    assert all(s[0] == 1 and s[3] == kseg_to_physical(s[2]) for s in segs)
    spans = sorted((s[3], s[3] + s[5]) for s in segs)
    assert all(a[1] <= b[0] for a, b in zip(spans, spans[1:]))
    assert any(s[3] == 0x1FC01180 for s in segs)      # .app_excpt
    assert kseg_to_physical(0xBFC00000) == 0x1FC00000
    assert kseg_to_physical(0x9D000000) == 0x1D000000


def test_core_lockstep_with_pp_qemu():
    """Every instruction of insn.elf (16818 with the exception handler's)
    leaves the registers, Status, LO, HI, BadVAddr, Cause and PC as
    pp-qemu's do, one GDB step at a time"""
    _mips_renode()
    _pp_qemu_mips()
    elf = _elf(INSN, "insn", "make -C firmware/mips-insn")
    res = lockstep.lockstep(elf, "mips", out=_scratch())
    assert res.mismatch is None, res.mismatch
    assert res.steps > 16000


def test_core_full_speed_with_pp_qemu():
    """insn.elf at full speed (translation blocks of many instructions):
    the same registers and all 128 KB of RAM at its end"""
    _mips_renode()
    _pp_qemu_mips()
    elf = _elf(INSN, "insn", "make -C firmware/mips-insn")
    res = lockstep.run_to(elf, "mips", "done", (0xA0000000, 0x20000), _scratch())
    assert res.mismatch is None, res.mismatch


def test_hello_gives_pp_qemus_console():
    """hello's identity and clock registers as pp-qemu prints them, and its
    six 150 ms delays on the core timer (SYSCLK / 2 from the configuration
    words): not done at 0.8 s, done by 1 s"""
    _mips_renode()
    elf = _elf(HELLO, "hello", "make -C firmware/pic32m-hello")
    early = run(elf, BOARD, seconds=0.8)
    assert early.firmware_exit is None, early.uart
    res = run(elf, BOARD, seconds=1.0)
    assert res.firmware_exit == 0, res.log[-2000:]
    assert "PIC32MX470F512H on PIC32MX470 Curiosity (DM320103)" in res.uart
    assert ("id: devid=0x0580A053 prid=0x00018700 config=0xA4010582 "
            "config1=0x80000006 config3=0x00000060") in res.uart
    assert "clock: osccon=0x012F3320" in res.uart


def test_isa_passes():
    """isa.elf: MIPS32r2 and MIPS16e results, exceptions, the core timer
    and software interrupts through the EVIC, the shadow register set"""
    _mips_renode()
    elf = _elf(HELLO, "isa", "make -C firmware/pic32m-hello")
    res = run(elf, BOARD, seconds=1.0)
    assert res.firmware_exit == 0, res.uart + res.log[-2000:]
    assert "isa: 00 failures" in res.uart

# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The AVR on Renode (renode/avr; playbooks/renode-cores.md): tlib's AVR
core, ported from pp-qemu's target/avr, under PP_AvrCpu, and the AVR64EA48
Curiosity Nano's platform (tools/pp_renode/avr.py, models/PP_Avr8x.cs).

- the core against pp-qemu, instruction by instruction over GDB
  (firmware/avr-insn: insn.elf), and at full speed with SRAM compared;
- stores to SREG and SP through the data space, against the data sheet
  (cpuregs.elf; pp-qemu reads them back as 0, see cpuregs.S);
- the kit: avr-hello's console byte for byte as silicon gave it
  (golden/avr64ea48-b1), and Configuration Change Protection as
  tests/golden/test_avr64ea48_ccp.py checks it on pp-qemu: the repro's
  6 s line period (silicon: 6.031 s, 6.016 s) and ccpwin's window.

Renode needs the core: platform-lib/<rid>/translate-avr-le.so next to
renode.exe ($PP_RENODE), built from the pp/avr branch of tlib.
"""

import asyncio
import re
import tempfile
from pathlib import Path

import pytest

from tools.pp.qemu import QemuNotFound, find_qemu
from tools.pp.runner import decode_uart
from tools.pp_renode import lockstep
from tools.pp_renode.platform import generate
from tools.pp_renode.run import RenodeNotFound, _monitor_path, find_renode, run
from tools.pp_renode.session import Monitor, _connect, _free_port
from tools.pp_renode.run import own_config

ROOT = Path(__file__).resolve().parents[2]
INSN = ROOT / "firmware" / "avr-insn" / "build"
HELLO = ROOT / "firmware" / "avr-hello" / "build"
GOLDEN = ROOT / "golden" / "avr64ea48-b1"
BOARD = "ev66e56a"
SILICON_PERIOD_S = 6.0          # measured 6.031 s and 6.016 s


def _avr_renode() -> Path:
    try:
        renode = find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))
    if not list(renode.parent.glob("platform-lib/*/translate-avr-le.so")):
        pytest.skip(f"{renode} has no AVR core (platform-lib/*/translate-avr-le.so)")
    return renode


def _pp_qemu_avr():
    try:
        return find_qemu(target="avr")
    except QemuNotFound as exc:
        pytest.skip(str(exc))


def _scratch() -> Path:
    """A folder for a Renode run under $TMP: Renode's monitor takes no
    spaces in a path, pytest's tmp_path has the user's name in it, and on a
    drive without 8.3 names there is no way round that"""
    return Path(tempfile.mkdtemp(prefix="pp-renode-avr-"))


def _elf(folder: Path, app: str, how: str) -> Path:
    elf = folder / f"{app}.elf"
    if not elf.is_file():
        pytest.skip(f"{elf} not built ({how})")
    return elf


def test_platform_from_the_descriptor(tmp_path):
    """The CPU by flash size with SP at the end of SRAM; the memories; the
    models by module; the CCP-protected registers from the profile (the
    data sheet), as pp-qemu's generated avr64ea48_ccp_regs[] has them; the
    NVM rows' contents; the vectors on the CPU's inputs."""
    plat = generate(BOARD, tmp_path)
    repl = plat.repl.read_text(encoding="utf-8")
    assert plat.console == "usart1" and plat.port == "port"
    assert 'cpu: CPU.PP_AvrCpu @ sysbus\n    cpuType: "avrxt"\n    initSp: 0x7FFF' in repl
    assert "sram: Memory.MappedMemory @ sysbus 0x806800\n    size: 0x1800" in repl
    assert "flashmap: Miscellaneous.PP_Avr8xFlashMap @ sysbus 0x808000" in repl
    assert "clkctrl: Miscellaneous.PP_Avr8xClkctrl @ sysbus 0x800060" in repl
    # CLKCTRL 0x60-63, 68, 78, 7C, 80; RSTCTRL.SWRR; CPUINT.CTRLA IVSEL|CVT;
    # BOD.CTRLA.SLEEP; WDT.CTRLA, STATUS.LOCK; NVMCTRL.CTRLA (SPM), CTRLB
    assert '    ccp: "0:0xFF:1,1:0xFF:1,2:0xFF:1,3:0xFF:1,8:0xFF:1,24:0xFF:1,' \
        '28:0xFF:1,32:0xFF:1"' in repl
    assert 'rstctrl: Miscellaneous.PP_Avr8xRstctrl @ sysbus 0x800040\n' in repl
    assert '    ccp: "1:0xFF:1"' in repl and '    ccp: "0:0x60:1"' in repl
    assert '    ccp: "0:0x3:1"' in repl and '    ccp: "0:0xFF:1,1:0x80:1"' in repl
    assert '    ccp: "0:0xFF:2,1:0xFF:1"' in repl
    # SIGROW: the signature and the desk part's TEMPSENSE0/1; SYSCFG.REVID B1
    assert '    image: "1E961E00CEFD7EEC' in repl
    assert '    image: "0021000000000000"' in repl
    assert "    [0-2] -> cpu@[29-31]" in repl          # USART1 RXC, DRE, TXC
    assert "tcb0: Miscellaneous.PP_Avr8xTcb @ sysbus 0x800B00" in repl
    assert "    IRQ -> cpu@13" in repl
    # Not modelled here, as in pp-qemu's generic block: the backlog
    assert "ccl: Miscellaneous.PP_RegBlock @ sysbus 0x8001C0" in repl


def test_other_avr_kits_generate_on_renode(tmp_path):
    """AVR Dx/Lx/Sx and tinyAVR now also generate Renode AVR8X platforms."""
    plat = generate("dm164151", tmp_path)
    repl = plat.repl.read_text(encoding="utf-8")
    assert 'cpu: CPU.PP_AvrCpu @ sysbus' in repl
    assert 'cpuType: "avrxt128"' in repl


def test_core_lockstep_with_pp_qemu():
    """Every instruction of insn.elf (4130 of them) leaves registers, SREG,
    SP and PC as pp-qemu's do, one GDB step at a time"""
    _avr_renode()
    _pp_qemu_avr()
    elf = _elf(INSN, "insn", "make -C firmware/avr-insn")
    res = lockstep.lockstep(elf, "avr", out=_scratch())
    assert res.mismatch is None, res.mismatch
    assert res.steps > 4000


def test_core_full_speed_with_pp_qemu():
    """insn.elf at full speed (translation blocks of many instructions):
    the same registers and SRAM at its end"""
    _avr_renode()
    _pp_qemu_avr()
    elf = _elf(INSN, "insn", "make -C firmware/avr-insn")
    res = lockstep.run_to(elf, "avr", "done", (0x806800, 0x800), _scratch())
    assert res.mismatch is None, res.mismatch


def test_cpu_registers_through_the_data_space():
    """ST/STS to SREG and SP: the store runs again as a TB of its own and
    lands; the registers read back (DS40002324, CPU)"""
    _avr_renode()
    elf = _elf(INSN, "cpuregs", "make -C firmware/avr-insn")
    r = lockstep.renode_at(elf, "avr", "done", _scratch())
    assert (r["r17"], r["r18"], r["r19"], r["r20"], r["r21"], r["r22"]) == \
        (0x15, 0x00, 0x6F, 0x15, 0x15, 0xFF)
    assert r["sreg"] == 0x15 and r["sp"] == 0x6EFF


def test_hello_matches_silicon():
    """avr-hello's console as an EV66E56A gave it, byte for byte"""
    _avr_renode()
    elf = _elf(HELLO, "hello", "make -C firmware/avr-hello")
    res = run(elf, BOARD, seconds=2)
    assert res.firmware_exit == 0, res.log[-2000:]
    assert res.uart.replace("\r\n", "\n") == \
        decode_uart((GOLDEN / "hello-vcom.bin").read_bytes())
    assert "non existing peripheral" not in res.log


async def _line_ends(elf: Path, seconds: float, tmp: Path) -> tuple[list[float], str]:
    """Virtual time (s) of every line end USART1 sent in @seconds, and
    Renode's log"""
    renode = find_renode()
    plat = generate(BOARD, tmp / "plat")
    log = tmp / "renode.log"
    port = _free_port()
    resc = tmp / "ccp.resc"
    resc.write_text("\n".join(
        [f"include @{_monitor_path(m)}" for m in plat.models] + [
            f"logFile @{_monitor_path(log)} true",
            f'mach create "{BOARD}"',
            f"machine LoadPlatformDescription @{_monitor_path(plat.repl)}",
            *plat.setup, f"sysbus LoadELF @{_monitor_path(elf)}", ""]), encoding="utf-8")
    proc = await asyncio.create_subprocess_exec(
        str(renode), "--disable-gui", "--plain", "--port", str(port),
        *own_config(tmp), _monitor_path(resc), stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    try:
        reader, writer = await _connect(port, proc, "monitor")
        mon = Monitor(reader, writer, BOARD)
        await asyncio.wait_for(mon.wait_prompt(), 120)
        await asyncio.wait_for(mon.execute(f'emulation RunFor "{seconds}"'), 600)
        said = await mon.execute("sysbus.usart1 LineEnds")
        writer.write(b"quit\n")
        await writer.drain()
        await asyncio.wait_for(proc.wait(), 20)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    ends = [float(x) for x in re.findall(r"\d+\.\d+", said)]
    return ends, log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""


def test_unprotected_write_keeps_reset_clock():
    """The CCP repro's line period is silicon's 6 s, not the 1 s the
    unprotected MCLKCTRLB write would give; the write is logged"""
    _avr_renode()
    elf = _elf(HELLO, "ccp", 'make -C firmware/avr-hello APP="ccp"')
    ends, log = asyncio.run(_line_ends(elf, 13, _scratch()))
    assert len(ends) >= 3, ends
    periods = [b - a for a, b in zip(ends, ends[1:])]
    for p in periods:
        assert p == pytest.approx(SILICON_PERIOD_S, rel=0.01), periods
    assert "to CLKCTRL.MCLKCTRLB without the CCP IOREG signature" in log


def test_ccp_window():
    """ccpwin: _PROTECTED_WRITE lands, the window is four instructions, the
    SPM key and another write do not unlock, CPU.CCP reads the window;
    four writes are dropped and logged (unprotected, 5th instruction, SPM
    key, after another write), as on pp-qemu"""
    _avr_renode()
    elf = _elf(HELLO, "ccpwin", 'make -C firmware/avr-hello APP="ccpwin"')
    res = run(elf, BOARD, seconds=2)
    assert res.firmware_exit == 0, res.uart
    assert "\nprotected: 00\n" in res.uart.replace("\r\n", "\n"), res.uart
    assert "FAIL" not in res.uart, res.uart
    drops = re.findall(r"MCLKCTRLB without the CCP IOREG signature.*?(?:\((\d+)\))?$",
                       res.log, re.M)
    assert sum(int(n) if n else 1 for n in drops) == 4, drops

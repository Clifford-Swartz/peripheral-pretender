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
# PIC32MM Curiosity: Renode only (microAptiv UC, microMIPS)
MM_HELLO = ROOT / "firmware" / "pic32m-hello" / "build" / "pic32mm_curiosity"
MM_BOARD = "dm320101"
MM_SIM = ROOT / "golden" / "pic32mm0064gpl036-mdb"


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


# -- the PIC32MM Curiosity (DM320101): Renode only, no pp-qemu reference ---
#
# No lockstep partner: the checks are the data sheet's (DS60001324B) and the
# MPLAB simulator's transcripts of the same images (golden/
# pic32mm0064gpl036-mdb). The simulator models no DEVID, no OSCCON and a
# generic microAptiv's CP0 (Config3 with DSP, no MCU-only ISA), and no
# PRISS shadow sets: those lines differ, by the data sheet.


def _sim(app: str) -> list[str]:
    return (MM_SIM / f"{app}.txt").read_text(encoding="utf-8").replace("\r\n", "\n").split("\n")


def test_mm_platform_from_the_descriptor(tmp_path):
    """The microAptiv UC; the clock and reset unit from FOSCSEL (Table
    23-3: 0x1FC017D4); the interrupt controller with INTCON.VS and PRISS;
    UART2 (the mikroBUS console) on vectors 42, 40, 41 (Table 7-2)"""
    plat = generate(MM_BOARD, tmp_path)
    repl = plat.repl.read_text(encoding="utf-8")
    assert plat.console == "uart2"
    assert 'cpuType: "microAptivUC"' in repl
    assert "ram: Memory.MappedMemory @ sysbus 0x0\n    size: 0x2000" in repl
    assert "cru: Miscellaneous.PP_Pic32mmCru @ sysbus 0x1F802000" in repl
    assert "    foscsel: 0x1FC017D4" in repl and "    soscHz: 32768" in repl
    assert "int: Miscellaneous.PP_Pic32mEvic @ sysbus 0x1F80F000" in repl
    assert "    intconVs: true" in repl
    assert "    [0-2] -> int@[42, 40, 41]" in repl
    assert "tmr1: Miscellaneous.PP_Pic32mTmr @ sysbus 0x1F808000" in repl


def test_mm_hello_data_sheet_and_simulator():
    """hello: DEVID (Table 23-1), PRId (DS60001192B Register 50-27),
    Config, Config1, Config3 (Registers 3-1 to 3-3), OSCCON on the system
    PLL (FOSCSEL FNOSC = PLL); the six 150 ms delays on the core timer at
    SYSCLK / 2 (24 MHz: FRC x 3); the rest as the simulator prints it"""
    _mips_renode()
    elf = _elf(MM_HELLO, "hello", "make -C firmware/pic32m-hello BOARD=pic32mm_curiosity")
    early = run(elf, MM_BOARD, seconds=0.8)
    assert early.firmware_exit is None, early.uart
    res = run(elf, MM_BOARD, seconds=1.0)
    assert res.firmware_exit == 0, res.log[-2000:]
    lines = res.uart.replace("\r\n", "\n").split("\n")
    assert ("id: devid=0x06B16053 prid=0x00019E00 config=0xA4210582 "
            "config1=0x80000012 config3=0x00237068") in lines
    assert "clock: osccon=0x00001100" in lines
    same = [l for l in _sim("hello") if not l.startswith(("id:", "clock:"))]
    assert [l for l in lines if not l.startswith(("id:", "clock:"))] == same


def test_mm_isa_passes():
    """isa.elf in microMIPS: the instruction results, exceptions, the core
    timer and software interrupts through INTCON.VS offsets, PRISS's shadow
    set for priority 7. The simulator agrees but for the shadow set it does
    not model"""
    _mips_renode()
    elf = _elf(MM_HELLO, "isa", "make -C firmware/pic32m-hello BOARD=pic32mm_curiosity")
    res = run(elf, MM_BOARD, seconds=1.0)
    assert res.firmware_exit == 0, res.uart + res.log[-2000:]
    assert "isa: 00 failures" in res.uart
    sim = _sim("isa")
    assert [l for l in sim if l.startswith("FAIL")] == [
        "FAIL srs CSS got=0x00000000 want=0x00000001",
        "FAIL srs rdpgpr sp got=0x80001FA8 want=0x80001FB0"]


def test_mm_blinky_starts():
    """blinky on Timer1 (no Timer2 on the PIC32MM): its banner. SW0 has the
    board's pull-up here; the simulator's RB7 reads low (pressed)"""
    _mips_renode()
    elf = _elf(MM_HELLO, "blinky", "make -C firmware/pic32m-hello BOARD=pic32mm_curiosity")
    res = run(elf, MM_BOARD, seconds=1.0)
    lines = res.uart.replace("\r\n", "\n").split("\n")
    assert lines[:2] == _sim("blinky")[:2]
    assert not any("SW0 pressed" in l for l in lines)


# -- UART1 on its pad through PPS, probed (pp-qemu patches 0139-0141) ---------

# hello: UART1 TX on RPF0 (PF00) by RPF0R = 3 (U1TX, the EDC's ppsval in
# group 2), BRGH, U1BRG 103 at PBCLK 48 MHz: PBCLK / (4 (U1BRG + 1))
# (DS60001107H Equation 21-2), as tests/instruments/test_probe_wire.py has
# it for pp-qemu
MX_BIT_NS = 4 * 104 * 1e9 / 48e6


def test_platform_routes_pps_outputs(tmp_path):
    """PPSOUT takes the generated remappable pins and outputs (the EDC's
    ppsgroup and ppsval); the UARTs know their number"""
    plat = generate(BOARD, tmp_path)
    repl = plat.repl.read_text(encoding="utf-8")
    assert plat.probes
    assert "ppsout: Miscellaneous.PP_Pic32mPpsout @ sysbus 0x1F80FB40" in repl
    pins = next(l for l in repl.split("\n") if l.startswith("    pins:"))
    outs = next(l for l in repl.split("\n") if l.startswith("    outs:"))
    assert "RPF0R:F0:2" in pins and "U1TX:2:3" in outs
    assert "uart1: Miscellaneous.PP_Pic32mUart @ sysbus 0x1F806000\n" in repl
    assert "    number: 1" in repl
    assert not generate(MM_BOARD, tmp_path / "mm").probes


def test_twin_on_renode_draws_uart1_on_its_pad():
    """The bench's Renode twin probes PF00: UART1's frames are on it bit by
    bit, decode to the console's bytes, at the bit time BRGH and U1BRG give
    to the nanosecond; PE04 (LED1, a GPIO) is recorded edge by edge too"""
    from tools.bench import Bench
    from tools.instruments import wire
    _mips_renode()
    elf = _elf(HELLO, "hello", "make -C firmware/pic32m-hello")
    bench = Bench.twin(BOARD, engine="renode", renode_step_s=0.01)
    tw = bench.instruments["twin"]
    assert tw.features["pad_waveforms"] is True
    with bench:
        bench.arm("target")
        bench.program(elf)
        bench.reset(halt=True)
        bench.start_logic(["pin:PF00", "pin:PE04"], 1.0)
        bench.run()
        cap = bench.fetch_logic()
        console = bytes(f.value for f in tw.console_frames())
    tr = cap.traces["pin:PF00"]
    assert tr.resolution_s < 1e-7                   # an instruction, not a step
    decoded = wire.uart_decode(tr.edges_ns(), tr.initial, 115200,
                               t_end=tr.t_end_s * 1e9)
    got = bytes(c.value for c in decoded)
    assert len(got) > 100 and all(c.framing_ok for c in decoded)
    assert got == console[:len(got)] and len(console) - len(got) <= 1
    assert b"PIC32MX470F512H on PIC32MX470 Curiosity" in got
    measured = wire.bit_period_ns(tr.edges_ns(), 1e9 / 115200)
    assert measured == pytest.approx(MX_BIT_NS, abs=1)
    assert len(cap.traces["pin:PE04"].edges) >= 6   # hello's blinks

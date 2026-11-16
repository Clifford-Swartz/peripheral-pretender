# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The PIC16 on Renode (renode/pic16; playbooks/renode-cores.md): tlib's
PIC16 core, ported from pp-qemu's target/pic16, under PP_Pic16Cpu, and the
PIC16 Curiosity Nanos' platform (tools/pp_renode/pic16.py,
models/PP_Pic16.cs, ported from pp-qemu's hw/pic16).

- the device table against the descriptor (what pp-qemu's generated
  hw/pic16/<device>_device.h holds, from the same devices/*.json);
- the core against pp-qemu, instruction by instruction over GDB
  (firmware/pic16-insn: lockstep.elf, every instruction class, seeded), and
  at full speed with every GPR bank compared;
- the instruction images of tests/test_pic16_cpu.py (alu, core: banks,
  FSRs, the stack, a Timer0 interrupt with the shadow registers; reset:
  RESET and a stack overflow, PCON0) against the MPLAB X simulator's logs
  (golden/pic16f18446-sim), with the one difference pp-qemu has (DC after
  ADDWFC and SUBWFB with a carry in: the data sheet's), and against
  pp-qemu's logs byte for byte;
- every kit's pic16-hello: its console as pp-qemu gives it;
- blinky on the DM164144: Timer0's interrupt paces LED0 at 2 Hz, SW0
  (the port, its pull-up) is seen and reported.

Renode needs the core: platform-lib/<rid>/translate-pic16-le.so next to
renode.exe ($PP_RENODE), built from the pp/pic16 branch of tlib.
"""

import asyncio
import json
import re
import tempfile
from pathlib import Path

import pytest

from tools.pp.qemu import QemuNotFound, find_qemu
from tools.pp_renode import lockstep, pic16
from tools.pp_renode.platform import generate
from tools.pp_renode.run import (RenodeNotFound, _monitor_path, find_renode,
                                 own_config, run)
from tools.pp_renode.session import Monitor, _connect, _free_port

ROOT = Path(__file__).resolve().parents[2]
INSN = ROOT / "firmware" / "pic16-insn" / "build"
HELLO = ROOT / "firmware" / "pic16-hello" / "build"
GOLDEN = ROOT / "golden" / "pic16f18446-sim"
BOARD = "dm164144"
KITS = {"dm164144": "pic16f18446_cnano", "dm164148": "pic16f15376_cnano",
        "ev35f40a": "pic16f15276_cnano", "ev53z50a": "pic16f18076_cnano",
        "ev72j15a": "pic16f17146_cnano"}
DATA = 0x10000
GPR_BANK = 80


def _pic16_renode() -> Path:
    try:
        renode = find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))
    if not list(renode.parent.glob("platform-lib/*/translate-pic16-le.so")):
        pytest.skip(f"{renode} has no PIC16 core (platform-lib/*/translate-pic16-le.so)")
    return renode


def _pp_qemu_pic16() -> Path:
    try:
        return find_qemu(target="pic16")
    except QemuNotFound as exc:
        pytest.skip(str(exc))


def _scratch() -> Path:
    """A folder for a Renode run under $TMP (no spaces: see
    test_renode_avr.py)"""
    return Path(tempfile.mkdtemp(prefix="pp-renode-pic16-"))


def _elf(path: Path, how: str) -> Path:
    if not path.is_file():
        pytest.skip(f"{path} not built ({how})")
    return path


def _banked(linear: int) -> int:
    return (linear // GPR_BANK) * 0x80 + 0x20 + linear % GPR_BANK


def _log_ranges(n: int) -> list[tuple[int, int]]:
    """The bus ranges of the first @n bytes of linear data memory"""
    return [(DATA + _banked(s), min(GPR_BANK, n - s)) for s in range(0, n, GPR_BANK)]


def test_platform_from_the_descriptor(tmp_path):
    """The CPU, the flash, the device on the data space with its table, the
    port and EUSARTs, the console on the kit's vcom EUSART, the LED's
    pull-up; the table holds the descriptor's SFRs with their writable and
    write-only bits from the EDC access strings, the PIR/PIE flags, the
    GPR sectors and common RAM, the configuration words"""
    plat = generate(BOARD, tmp_path)
    repl = plat.repl.read_text(encoding="utf-8")
    assert plat.console == "eusart1" and plat.port == "port"
    assert plat.load(tmp_path / "x.elf") == [
        f"sysbus.soc LoadFirmware @{_monitor_path(tmp_path / 'x.elf')}"]
    assert 'cpu: CPU.PP_Pic16Cpu @ sysbus\n    cpuType: "pic16f1"' in repl
    assert "flash: Memory.MappedMemory @ sysbus 0x0\n    size: 0x8000" in repl
    assert "soc: Miscellaneous.PP_Pic16Soc @ sysbus 0x10000" in repl
    assert "    [0-1] -> cpu@[0-1]" in repl
    assert plat.setup == ["sysbus.port Drive 2 1"]            # LED0 on RA2
    table = (tmp_path / "regs" / "device.txt").read_text(encoding="utf-8")
    assert "\ndevice 0x4000 256 0x30d4 0x2000 0x8007\n" in table
    # The EDC's ppsval (devices/*.json pps_out): pp-qemu's tx_pps
    assert "\npps TX1 0x0f\n" in table and plat.recorder
    # RC1STA nnnnnrrr, TX1STA nnnnnnrn (POR 0x02): as pp-qemu's header
    assert "\nsfr 0x011d RC1STA 0x00 0xff 0xf8 0x00\n" in table
    assert "\nsfr 0x011e TX1STA 0x02 0xff 0xfd 0x00\n" in table
    assert "\nflag 0x070c 5 TMR0IF\n" in table
    assert "\ngpr 0x0070 0x0080\n" in table and "\ngpr 0x0ca0 0x0cc0\n" in table
    assert "\ncfield 1 12 1 STVREN\n" in table
    # The PIC16F17146's clock comes from its profile
    t17 = pic16.device_table(json.loads((ROOT / "devices" / "pic16f17146.json")
                                        .read_text(encoding="utf-8")),
                             pic16.profile("pic16f17146"))
    assert "\nfrq 1000 2000 4000 8000 16000 32000 0 0\n" in t17
    assert "\nrstosc 0 2 5 0\n" in t17


def test_every_pic16_kit_has_a_platform(tmp_path):
    for board in KITS:
        plat = generate(board, tmp_path / board)
        assert plat.console in ("eusart1", "eusart2"), board
    assert generate("dm164148", tmp_path / "x").console == "eusart2"


def test_core_lockstep_with_pp_qemu():
    """Every instruction of lockstep.elf (8176 of them) leaves W, STATUS,
    BSR, PCLATH, the FSRs, STKPTR and the PC as pp-qemu's do, one GDB step
    at a time"""
    _pic16_renode()
    _pp_qemu_pic16()
    elf = _elf(INSN / "lockstep.elf", "make -C firmware/pic16-insn")
    res = lockstep.lockstep(elf, "pic16", out=_scratch())
    assert res.mismatch is None, res.mismatch
    assert res.steps > 8000


def test_core_full_speed_with_pp_qemu():
    """lockstep.elf at full speed (TBs of many instructions, chained): the
    same registers and every GPR bank and common RAM at its end"""
    _pic16_renode()
    _pp_qemu_pic16()
    elf = _elf(INSN / "lockstep.elf", "make -C firmware/pic16-insn")
    ranges = [(DATA + b * 0x80 + 0x20, 0x50) for b in range(25)] + [(DATA + 0x70, 0x10)]
    res = lockstep.run_to(elf, "pic16", "done", ranges, _scratch())
    assert res.mismatch is None, res.mismatch


def _renode_log(image: str, n: int) -> bytes:
    elf = _elf(INSN / f"{image}.elf", "make -C firmware/pic16-insn")
    return lockstep.renode_at(elf, "pic16", "done", _scratch(), _log_ranges(n))["memory"]


@pytest.mark.parametrize("image", ["core", "reset"])
def test_image_matches_simulator(image):
    """core (a Timer0 interrupt, the shadow registers, the stack registers,
    FSRs) and reset (RESET, a stack overflow, PCON0 across them) log what
    the MPLAB X simulator logs, byte for byte"""
    _pic16_renode()
    golden = (GOLDEN / f"{image}-log.bin").read_bytes()
    assert _renode_log(image, len(golden)) == golden


def test_alu_matches_simulator_but_dc():
    """alu: as tests/test_pic16_cpu.py has it for pp-qemu, the only
    difference from the simulator is DC after ADDWFC and SUBWFB with a carry
    in, where the twin follows the data sheet"""
    _pic16_renode()
    from tests.test_pic16_cpu import alu_vectors, datasheet_dc
    golden = (GOLDEN / "alu-log.bin").read_bytes()
    log = _renode_log("alu", len(golden))
    vectors = alu_vectors()
    diffs = 0
    for i, (twin, sim) in enumerate(zip(log, golden)):
        if twin == sim:
            continue
        diffs += 1
        op, d, f, w, st = vectors[i // 2]
        status_byte = (i % 2 == 1) == (d == 0)
        assert op in ("addwfc", "subwfb") and status_byte and twin ^ sim == 0x20, i
        assert (twin >> 5) & 1 == datasheet_dc(op, f, w, st), i
    assert diffs == 72


@pytest.mark.parametrize("image", ["alu", "core", "reset"])
def test_image_matches_pp_qemu(image):
    """Each instruction image's log on Renode is pp-qemu's, byte for byte"""
    _pic16_renode()
    qemu = _pp_qemu_pic16()
    from tests.test_pic16_cpu import run_image
    n = len((GOLDEN / f"{image}-log.bin").read_bytes())
    done, theirs = run_image(qemu, INSN / f"{image}.elf", n)
    assert done == 0xA5
    assert _renode_log(image, n) == theirs


@pytest.mark.parametrize("board", sorted(KITS))
def test_hello_matches_pp_qemu(board):
    """pic16-hello on every PIC16 kit: the banner, the device and revision
    IDs through NVMREG, the clock from RSTOSC, PP:EXIT 0; pp-qemu's console
    byte for byte"""
    _pic16_renode()
    elf = _elf(HELLO / KITS[board] / "hello.elf", "make -C firmware/pic16-hello")
    res = run(elf, board, seconds=2)
    assert res.firmware_exit == 0, res.log[-2000:]
    dev = json.loads((ROOT / "devices" / f"{KITS[board].split('_')[0]}.json")
                     .read_text(encoding="utf-8"))
    devid = dev["core"]["devid"]
    assert f"devid_h=0x{devid >> 8:02X} devid_l=0x{devid & 0xFF:02X}" in res.uart
    assert "not modelled" not in res.log
    try:
        find_qemu(target="pic16")
    except QemuNotFound:
        return
    from tools.pp.runner import RunOptions
    from tools.pp.runner import run as qemu_run
    theirs = qemu_run(RunOptions(elf, machine=json.loads(
        (ROOT / "tools" / "pp_web" / "boards" / board / "board.json")
        .read_text(encoding="utf-8"))["machine"], timeout_s=30))
    assert theirs.firmware_exit == 0
    assert res.uart.replace("\r\n", "\n") == theirs.uart.replace("\r\n", "\n")


async def _blinky(elf: Path, tmp: Path) -> tuple[list[float], str]:
    """LED0's toggles (virtual s) over 2 s, then SW0 held: the console"""
    renode = find_renode()
    plat = generate(BOARD, tmp / "plat")
    port = _free_port()
    resc = tmp / "blinky.resc"
    uart = tmp / "uart.txt"
    resc.write_text("\n".join(
        [f"include @{_monitor_path(m)}" for m in plat.models] + [
            f'mach create "{BOARD}"',
            f"machine LoadPlatformDescription @{_monitor_path(plat.repl)}",
            *plat.setup, *plat.load(elf),
            f"{plat.console} CreateFileBackend @{_monitor_path(tmp)}/uart.txt true",
            ""]), encoding="utf-8")
    proc = await asyncio.create_subprocess_exec(
        str(renode), "--disable-gui", "--plain", "--port", str(port),
        *own_config(tmp), _monitor_path(resc), stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    toggles, last = [], None
    try:
        reader, writer = await _connect(port, proc, "monitor")
        mon = Monitor(reader, writer, BOARD)
        await asyncio.wait_for(mon.wait_prompt(), 120)
        step = 0.02
        for n in range(100):
            await asyncio.wait_for(mon.execute(f'emulation RunFor "{step}"'), 120)
            state = await mon.execute("sysbus.port State")
            pads = int(state.split("\n")[0].split()[1], 16)      # port A
            led = pads >> 2 & 1                                     # RA2
            if last is not None and led != last:
                toggles.append(round((n + 1) * step, 3))
            last = led
        sw0 = pic16.pad("RC2")
        await mon.execute(f"sysbus.port Drive {sw0} 0")
        await asyncio.wait_for(mon.execute('emulation RunFor "0.1"'), 120)
        writer.write(b"quit\n")
        await writer.drain()
        await asyncio.wait_for(proc.wait(), 20)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    return toggles, uart.read_text(encoding="utf-8", errors="replace") if uart.is_file() else ""


def test_blinky_timer0_interrupt_and_sw0():
    """blinky (the board's demo): Timer0's 1 ms interrupt counts, LED0
    toggles every 250 ms (2 Hz); SW0 to ground is read through its pull-up
    and reported"""
    _pic16_renode()
    elf = _elf(HELLO / KITS[BOARD] / "blinky.elf", "make -C firmware/pic16-hello")
    toggles, text = asyncio.run(_blinky(elf, _scratch()))
    assert "PP blinky: " in text, text
    assert len(toggles) >= 6, toggles
    gaps = [b - a for a, b in zip(toggles, toggles[1:])]
    for g in gaps:
        assert g == pytest.approx(0.25, abs=0.03), toggles
    assert re.search(r"SW0 pressed count=0x0001", text), text


def test_bench_session():
    """The bench's Renode session on the DM164144 with blinky: the CPU at
    the chip's rate (Fosc/4: 8 MIPS from RSTOSC's 32 MHz, set by the
    device, not the session), LED0 (RA2) toggling, SW0 pressed and seen"""
    from tools.pp_renode.session import RenodeSession, available
    _pic16_renode()
    elf = _elf(HELLO / KITS[BOARD] / "blinky.elf", "make -C firmware/pic16-hello")
    board = json.loads((ROOT / "tools" / "pp_web" / "boards" / BOARD / "board.json")
                       .read_text(encoding="utf-8"))
    assert available(board)

    async def scenario():
        seen, uart = [], []

        def emit(m):
            if m["type"] == "levels":
                seen.append(m["levels"]["a"] >> 2 & 1)
            elif m["type"] == "uart":
                uart.append(m["data"])
        s = RenodeSession(board, elf, emit)
        await s.start()
        try:
            mips = s.mips
            await asyncio.sleep(3)
            await s.press("sw0", True)
            await asyncio.sleep(1)
            await s.press("sw0", False)
            await asyncio.sleep(0.5)
        finally:
            await s.stop()
        return mips, seen, "".join(uart)

    mips, seen, uart = asyncio.run(scenario())
    assert mips == 8
    assert "PP blinky: " in uart, uart
    assert {0, 1} <= set(seen), seen
    assert "SW0 pressed" in uart, uart


# -- probed pads, the event recorder, pad statistics ---------------------------
#
# As tests/instruments/test_probe_wire.py has them for pp-qemu: EUSARTn TX
# on the pad PPS gives it (the .PIC's ppsval, devices/*.json "pps_out"),
# BRG16 and BRGH, SPnBRG 68 at Fosc 32 MHz: a bit every Fosc / (4 (SPBRG +
# 1)) (DS40001985B, EUSART baud rate formulas).

PROBE_KITS = {"dm164144": "RB4", "dm164148": "RD0", "ev35f40a": "RB0",
              "ev53z50a": "RB4", "ev72j15a": "RB7"}
BIT_NS = 4 * 69 * 1e9 / 32e6


@pytest.mark.parametrize("board", sorted(PROBE_KITS))
def test_probed_uart_decodes_to_the_models_bytes(board):
    """The console's frames on its probed TX pad decode to the bytes the
    EUSART sent, every frame well formed, at the bit time the registers
    and the clock give, to the nanosecond"""
    from tools.instruments import wire
    from tools.pp_renode.probe import run_probed
    _pic16_renode()
    elf = _elf(HELLO / KITS[board] / "hello.elf", "make -C firmware/pic16-hello")
    pad = PROBE_KITS[board]
    run = run_probed(elf, board, [pad], seconds=1.0, out=_scratch())
    model = run.uart_tx()
    p = run.pad(pad)
    assert len(model) > 100, f"{len(model)} characters"
    decoded = wire.uart_decode(p["edges"], p["level"], 115200, t_end=run.now_ns)
    got = bytes(c.value for c in decoded)
    assert all(c.framing_ok for c in decoded)
    assert got == model[:len(got)] and len(model) - len(got) <= 1
    measured = wire.bit_period_ns(p["edges"], 1e9 / 115200)
    assert measured == pytest.approx(BIT_NS, abs=1)
    assert measured == pytest.approx(1e9 / 115200, rel=0.01)


def test_unprobed_pad_idles():
    """Not probed, TX drives its pad at the idle level only (pp-qemu draws
    frames only while a pad is probed); the recorder still sees that"""
    from tools.pp_renode.probe import run_probed
    _pic16_renode()
    elf = _elf(HELLO / KITS[BOARD] / "hello.elf", "make -C firmware/pic16-hello")
    run = run_probed(elf, BOARD, [], seconds=1.0, out=_scratch())
    assert len(run.uart_tx()) > 100
    assert run.pad("RB4")["edges"] == [(run.pad("RB4")["edges"][0][0], 1)]
    # LED0 (RA2, active low): hello's six toggles, __delay_ms(150) apart.
    # XC8's delay counts instruction cycles, two for a taken branch on the
    # part; Renode charges every instruction one (Fosc/4, 125 ns), so it
    # takes 100 ms (pp-qemu's probed runs, -icount shift=4: 16 ns an
    # instruction, 12.8 ms)
    led = run.pad("RA2")["edges"]
    toggles = [t for t, _ in led]
    gaps = [(b - a) / 1e9 for a, b in zip(toggles, toggles[1:])]
    assert len(toggles) == 6 and [lv for _, lv in led] == [0, 1, 0, 1, 0, 1], led
    assert all(g == pytest.approx(gaps[0], abs=1e-6) for g in gaps), led
    assert 0.09 < gaps[0] < 0.16, led


def test_twin_engine_draws_frames():
    """The bench's twin on Renode (tools/bench/drivers/twin_engines.py) on
    a PIC16 kit: pad waveforms, exact edges, the console with each
    character's time; the TX pad decodes to the console's bytes"""
    import threading
    from tools.bench import Bench
    from tools.bench.drivers.twin_engines import RenodeEngine
    from tools.instruments import wire
    _pic16_renode()
    elf = _elf(HELLO / KITS[BOARD] / "hello.elf", "make -C firmware/pic16-hello")
    tw = Bench.twin(BOARD, engine="renode").instruments["twin"]
    eng = RenodeEngine(tw)
    assert eng.available()[0]
    assert eng.features["pad_waveforms"] is True and eng.resolution_ns() == 1.0
    run = eng.run(elf, ["RB4", "RA2"], 1.0, threading.Event())
    p = run.pad("RB4")
    got = bytes(c.value for c in wire.uart_decode(p["edges"], p["level"], 115200,
                                                  t_end=run.now_ns))
    console = bytes(b for _, b in run.console)
    assert len(console) > 100 and got == console[:len(got)]
    times = [t for t, _ in run.console]
    assert times == sorted(times) and times[1] - times[0] >= 10 * BIT_NS - 1


async def _stats(elf: Path, tmp: Path, seconds: float) -> list[int]:
    renode = find_renode()
    plat = generate(BOARD, tmp / "plat")
    port = _free_port()
    resc = tmp / "stats.resc"
    resc.write_text("\n".join(
        [f"include @{_monitor_path(m)}" for m in plat.models] + [
            f'mach create "{BOARD}"',
            f"machine LoadPlatformDescription @{_monitor_path(plat.repl)}",
            *plat.setup, *plat.load(elf), ""]), encoding="utf-8")
    proc = await asyncio.create_subprocess_exec(
        str(renode), "--disable-gui", "--plain", "--port", str(port),
        *own_config(tmp), _monitor_path(resc), stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    try:
        reader, writer = await _connect(port, proc, "monitor")
        mon = Monitor(reader, writer, BOARD)
        await asyncio.wait_for(mon.wait_prompt(), 120)
        await asyncio.wait_for(mon.execute(f'emulation RunFor "{seconds}"'), 300)
        said = await mon.execute("sysbus.port Stats 0")
        writer.write(b"quit\n")
        await writer.drain()
        await asyncio.wait_for(proc.wait(), 20)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    return [int(v) for v in said.split() if v.isdigit()]


def test_pad_statistics():
    """pp-qemu's pX-stats: the time accounted to, then each pad's time
    driven high and low. blinky toggles LED0 (RA2) every 250 ms: driven
    about half the time each way, from the moment TRIS makes it an output"""
    _pic16_renode()
    elf = _elf(HELLO / KITS[BOARD] / "blinky.elf", "make -C firmware/pic16-hello")
    stats = asyncio.run(_stats(elf, _scratch(), 2.0))
    assert len(stats) == 1 + 2 * 8
    acc, high, low = stats[0], stats[1 + 2 * 2], stats[2 + 2 * 2]
    assert acc == pytest.approx(2e9, rel=0.01)
    assert high + low == pytest.approx(acc, rel=0.01)
    assert high == pytest.approx(low, rel=0.15)
    assert stats[1] == stats[2] == 0            # RA0: never driven

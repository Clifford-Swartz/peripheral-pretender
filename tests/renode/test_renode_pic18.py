# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The PIC18 on Renode (renode/pic18; playbooks/renode-cores.md): tlib's
PIC18 core, ported from pp-qemu's target/pic18, under PP_Pic18Cpu, and the
PIC18 kits' platform (tools/pp_renode/pic18.py, models/PP_Pic18.cs).

- the core against pp-qemu, instruction by instruction over GDB (PC, WREG,
  STATUS, BSR, the core registers in data memory, the access RAM) and at
  full speed with the GPRs compared: firmware/pic18-hello isa.elf and
  firmware/pic18-insn insn.elf and xinst.elf (XINST on);
- isa.elf's result buffer on Renode against the MPLAB X simulator's
  (golden/isa-sim.bin), with tests/test_pic18.py's departures;
- the kits: pic18-hello on the five PIC18 kits (Q43, Q40, Q41, K42
  Curiosity Nanos, Curiosity HPC) prints what pp-qemu prints, the chip's
  device ID from its .PIC; irq.elf (Q43) passes its 16 checks of the
  vectored interrupt controller and the resets; blinky's Timer0 interrupt
  toggles LED0 every 250 ms (vectored and legacy controllers).

Renode needs the core: platform-lib/<rid>/translate-pic18-le.so next to
renode.exe ($PP_RENODE), built from the pp/pic18 branch of tlib. Images
are not in git: make -C firmware/pic18-hello, make -C firmware/pic18-insn.
"""

import asyncio
import json
import re
import tempfile
from pathlib import Path

import pytest
import yaml

from tools.pp.qemu import QemuNotFound, find_qemu
from tools.pp_renode import lockstep
from tools.pp_renode.pic18 import CHIP_FACTS
from tools.pp_renode.platform import generate
from tools.pp_renode.run import RenodeNotFound, _monitor_path, find_renode, own_config, run
from tools.pp_renode.session import Monitor, _connect, _free_port

ROOT = Path(__file__).resolve().parents[2]
HELLO = ROOT / "firmware" / "pic18-hello"
INSN = ROOT / "firmware" / "pic18-insn" / "build"

# board id -> (firmware/pic18-hello BOARD, device, banner)
KITS = {
    "dm164150": ("pic18f57q43_cnano", "pic18f57q43",
                 "PIC18F57Q43 on PIC18F57Q43 Curiosity Nano (DM164150)"),
    "ev70c97a": ("pic18f16q40_cnano", "pic18f16q40",
                 "PIC18F16Q40 on PIC18F16Q40 Curiosity Nano (EV70C97A)"),
    "ev26q64a": ("pic18f16q41_cnano", "pic18f16q41",
                 "PIC18F16Q41 on PIC18F16Q41 Curiosity Nano (EV26Q64A)"),
    "dm182028": ("pic18f47k42_cnano", "pic18f47k42",
                 "PIC18F47K42 on PIC18F47K42 Curiosity Nano (DM182028)"),
    "dm164136": ("pic18f47q10_hpc", "pic18f47q10",
                 "PIC18F47Q10 on Curiosity HPC (DM164136)"),
}

# tests/test_pic18.py: result byte -> what the data sheet (and the twin)
# gives where the MPLAB X simulator departs from it
SIM_DEPARTS = {
    69: 0x02, 71: 0x02, 77: 0x1A, 79: 0x1A, 93: 0x03, 95: 0x03,   # ADDWFC
    209: 0x10, 211: 0x10, 217: 0x10, 219: 0x10, 233: 0x00,        # SUBWFB
    235: 0x00,
    353: 0x0D, 355: 0x0D,                                         # SUBFWB
    1565: 0x16,                       # SWAPF STATUS with TO = PD = 1
}


def _pic18_renode() -> Path:
    try:
        renode = find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))
    if not list(renode.parent.glob("platform-lib/*/translate-pic18-le.so")):
        pytest.skip(f"{renode} has no PIC18 core (platform-lib/*/translate-pic18-le.so)")
    return renode


def _pp_qemu_pic18():
    try:
        return find_qemu(target="pic18")
    except QemuNotFound as exc:
        pytest.skip(str(exc))


def _scratch() -> Path:
    """A folder for a Renode run under $TMP (no spaces: Renode's monitor)"""
    return Path(tempfile.mkdtemp(prefix="pp-renode-pic18-"))


def _elf(path: Path, how: str) -> Path:
    if not path.is_file():
        pytest.skip(f"{path} not built ({how})")
    return path


def _hello(board: str, app: str) -> Path:
    fw = KITS[board][0]
    return _elf(HELLO / "build" / fw / f"{app}.elf",
                f'make -C firmware/pic18-hello BOARD={fw} APP="{app}"')


# -- the platform -------------------------------------------------------------

def test_platform_from_the_descriptor(tmp_path):
    """The core and data memory layout from the .PIC (GPRs 0x500-0x25FF,
    the access bank 0x500/0x460, 127 stack levels: DS40002147H 9), the GPRs
    page aligned at 0xC00000, the SoC at 0x800000 with the kit's pads and
    the data sheet's PPS codes, erased program memory, the device ID."""
    plat = generate("dm164150", tmp_path)
    repl = plat.repl.read_text(encoding="utf-8")
    assert plat.console == "soc" and plat.port == "soc"
    assert ('cpu: CPU.PP_Pic18Cpu @ sysbus\n    cpuType: "pic18v6"\n    ramBase: 0x500\n'
            '    ramEnd: 0x2600\n    accessRam: 0x500\n    accessSfr: 0x400\n'
            '    stackDepth: 127') in repl
    assert "gpr: Memory.MappedMemory @ sysbus 0xC00400\n    size: 0x2400" in repl
    assert "soc: Miscellaneous.PP_Pic18Soc @ sysbus 0x800000" in repl
    assert '    uartTxPps: "0x20,0x23,0x26,0x29,0x2C"' in repl
    assert '    vcomTx: "RF0"\n    vcomRx: "RF1"\n    led0: "RF3"\n    led0High: false' in repl
    assert "sysbus.flash SetRange 0x0 0x20000 0xFF" in plat.setup
    assert "sysbus WriteWord 0x3FFFFE 0x74C0" in plat.setup
    table = plat.tables[0].read_text(encoding="utf-8")
    assert "sfr 0x04D6 INTCON0 0x07 0x07 0x00 0xE7 0xE7" in table
    assert "irq 31 TMR0 0x04B1 7 0x04A1 7" in table


def test_legacy_core_and_shared_pages(tmp_path):
    """The Curiosity HPC's PIC18F47Q10: the legacy core, 12-bit data
    addresses (DS40002043F), EUSART TX codes; the K42's DCI shares its page
    with the IDs (one memory)."""
    hpc = generate("dm164136", tmp_path / "hpc").repl.read_text(encoding="utf-8")
    assert 'cpuType: "pic18"' in hpc and "    size: 0x1000\n" in hpc
    assert '    eusartTxPps: "0x9,0xB"' in hpc
    k42 = generate("dm182028", tmp_path / "k42")
    repl = k42.repl.read_text(encoding="utf-8")
    assert "dci: Memory.MappedMemory @ sysbus 0x3FFC00" in repl
    assert "devid: Memory" not in repl
    assert "sysbus.dci SetRange 0x300 0xA 0xFF" in k42.setup


def test_chip_facts_are_the_kit_pages():
    """CHIP_FACTS repeats the kit pages' data sheet facts (pp-qemu's chip
    files come from the same pages): they must agree."""
    pages = {}
    for page in (ROOT / "playbooks" / "kits").glob("*.yaml"):
        kit = yaml.safe_load(page.read_text(encoding="utf-8"))
        if kit.get("arch") == "pic18":
            pages[kit["device"].lower()] = kit["qemu"]
    assert set(pages) == set(CHIP_FACTS)
    for dev, facts in CHIP_FACTS.items():
        q = pages[dev]
        assert facts["uart_tx_pps"][:len(q.get("uart_tx_pps", []))] == q.get("uart_tx_pps", [])
        assert facts["eusart_tx_pps"][:len(q.get("eusart_tx_pps", []))] == q.get("eusart_tx_pps", [])
        assert (facts["lfintosc_hz"], facts["mfintosc_hz"]) == (q["lfintosc_hz"], q["mfintosc_hz"])


# -- the core against pp-qemu -------------------------------------------------

IMAGES = {
    "isa": (HELLO / "build" / "pic18f57q43_cnano" / "isa.elf",
            "make -C firmware/pic18-hello BOARD=pic18f57q43_cnano APP=isa", 7000),
    "insn": (INSN / "insn.elf", "make -C firmware/pic18-insn", 7800),
    "xinst": (INSN / "xinst.elf", "make -C firmware/pic18-insn", 2800),
}


@pytest.mark.parametrize("image", sorted(IMAGES))
def test_core_lockstep_with_pp_qemu(image):
    """Every instruction leaves PC, WREG, STATUS, BSR, the core registers
    (FSRs, PROD, TABLAT, TBLPTR, PCLATH/U, STKPTR, TOS) and the access RAM
    as pp-qemu's do, one GDB step at a time"""
    _pic18_renode()
    _pp_qemu_pic18()
    path, how, at_least = IMAGES[image]
    res = lockstep.lockstep(_elf(path, how), "pic18", steps=300000, until="loop", out=_scratch())
    assert res.mismatch is None, res.mismatch
    assert res.steps > at_least


@pytest.mark.parametrize("image", sorted(IMAGES))
def test_core_full_speed_with_pp_qemu(image):
    """At full speed (translation blocks of many instructions, chained):
    the same registers and GPRs (0x400-0x25FF) at the image's end"""
    _pic18_renode()
    _pp_qemu_pic18()
    path, how, _ = IMAGES[image]
    res = lockstep.run_to(_elf(path, how), "pic18", "loop", (0xC00400, 0x2200), _scratch())
    assert res.mismatch is None, res.mismatch


def test_isa_matches_the_simulator():
    """isa.elf's 1600 result bytes on Renode are the MPLAB X simulator's
    (golden/isa-sim.bin) but where it departs from the data sheet, as
    tests/test_pic18.py holds pp-qemu to"""
    _pic18_renode()
    path, how, _ = IMAGES["isa"]
    mem = lockstep.renode_read(_elf(path, how), "pic18", "loop",
                               [("end", 0xC005FE, 2), ("results", 0xC01000, 0x800)], _scratch())
    end = int.from_bytes(mem["end"], "little")
    sim = (HELLO / "golden" / "isa-sim.bin").read_bytes()
    assert end == 0x1000 + len(sim), hex(end)
    got = mem["results"][:len(sim)]
    wrong = [f"{i}: renode {g:02x} want {SIM_DEPARTS.get(i, s):02x}"
             for i, (g, s) in enumerate(zip(got, sim)) if g != SIM_DEPARTS.get(i, s)]
    assert not wrong, "\n".join(wrong[:20])


# -- the kits -----------------------------------------------------------------

@pytest.mark.parametrize("board", sorted(KITS))
def test_hello_on_every_kit(board):
    """pic18-hello: the banner, the device ID (the .PIC's) and revision
    words through TBLRD, OSCCON2 and OSCFRQ after RSTOSC = HFINTOSC 64 MHz
    (Table 12-1), three blinks, PP:EXIT 0; as pp-qemu prints it"""
    _pic18_renode()
    _, device, banner = KITS[board]
    devid = json.loads((ROOT / "devices" / f"{device}.json").read_text(encoding="utf-8"))["devid"]
    res = run(_hello(board, "hello"), board, seconds=2)
    assert res.firmware_exit == 0, res.log[-2000:]
    assert res.uart.replace("\r\n", "\n") == (
        f"\nPP pic18-hello: {banner}\n"
        f"id: devid_h=0x{devid >> 8:02X} devid_l=0x{devid & 0xFF:02X} revid_h=0x00 revid_l=0x00\n"
        "clock: osccon2=0x60 oscfrq=0x08\nPP:EXIT 0\n")
    assert "non existing peripheral" not in res.log
    assert "not modelled" not in res.log


def test_interrupts_and_resets():
    """irq.elf (Q43): user priority with preemption and INTCON1.STAT, the
    natural order, the context save, the RESET instruction (PCON0.RI) and a
    stack overflow reset (STKOVF): its 16 checks, as on pp-qemu
    (tests/test_pic18.py)"""
    _pic18_renode()
    res = run(_hello("dm164150", "irq"), "dm164150", seconds=3)
    assert res.firmware_exit == 0, res.uart
    assert "FAIL" not in res.uart
    assert res.uart.count("ok   ") == 16, res.uart


async def _led_levels(elf: Path, board: str, group: int, step: float, n: int,
                      tmp: Path) -> list[int]:
    """The levels of pad group @group every @step s of virtual time"""
    plat = generate(board, tmp / "plat")
    port = _free_port()
    resc = tmp / "led.resc"
    resc.write_text("\n".join(
        [f"include @{_monitor_path(m)}" for m in plat.models] + [
            f"logFile @{_monitor_path(tmp / 'renode.log')} true",
            f'mach create "{board}"',
            f"machine LoadPlatformDescription @{_monitor_path(plat.repl)}",
            *plat.setup, f"sysbus LoadELF @{_monitor_path(elf)}", ""]), encoding="utf-8")
    proc = await asyncio.create_subprocess_exec(
        str(find_renode()), "--disable-gui", "--plain", "--port", str(port),
        *own_config(tmp), _monitor_path(resc), stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    levels = []
    try:
        reader, writer = await _connect(port, proc, "monitor")
        mon = Monitor(reader, writer, board)
        await asyncio.wait_for(mon.wait_prompt(), 180)
        for _ in range(n):
            await asyncio.wait_for(mon.execute(f'emulation RunFor "{step}"'), 900)
            said = await mon.execute(f"soc PadLevels {group}")
            levels.append(int(re.search(r"0x[0-9A-Fa-f]+", said).group(0), 16))
        writer.write(b"quit\n")
        await writer.drain()
        await asyncio.wait_for(proc.wait(), 20)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    return levels


@pytest.mark.parametrize("board,group,bit", [("dm164150", 5, 3), ("dm164136", 0, 4)])
def test_blinky_timer0_interrupt(board, group, bit):
    """blinky: a 1 ms Timer0 interrupt (Fosc/4, 1:64, period 250: DS40002147H
    24) counts; LED0 toggles every 250 ticks. Sampled every 125 ms from
    125 ms on, the LED holds for two samples and changes for the next two
    (the vectored controller on the Q43, the legacy high vector at 0x08 on
    the Q10)"""
    _pic18_renode()
    elf = _hello(board, "blinky")
    levels = asyncio.run(_led_levels(elf, board, group, 0.125, 6, _scratch()))
    led = [(v >> bit) & 1 for v in levels]
    assert led[0] == led[1] != led[2] == led[3] != led[4] == led[5], led


def test_blinky_on_the_bench():
    """The bench (tools/pp_renode/session.py) on a PIC18 kit: PP_Pic18Soc is
    its console and its port; LED0 (RF3) blinks in the levels it sends, and
    SW0 (RB4, to ground) pressed reaches the firmware"""
    from tools.pp_renode.session import RenodeSession, available
    _pic18_renode()
    elf = _hello("dm164150", "blinky")
    board = json.loads((ROOT / "tools" / "pp_web" / "boards" / "dm164150" / "board.json")
                       .read_text(encoding="utf-8"))
    assert available(board)

    async def until(cond, timeout):
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        while not cond() and loop.time() < end:
            await asyncio.sleep(0.2)

    async def scenario():
        seen, uart = [], []

        def emit(m):
            if m["type"] == "levels":
                seen.append(m["levels"]["f"] >> 3 & 1)
            elif m["type"] == "uart":
                uart.append(m["data"])
        s = RenodeSession(board, elf, emit)
        await s.start()
        try:
            await until(lambda: {0, 1} <= set(seen), 180)
            await s.press("sw0", True)
            await until(lambda: "SW0 pressed" in "".join(uart), 180)
            await s.press("sw0", False)
        finally:
            await s.stop()
        return seen, "".join(uart)

    seen, uart = asyncio.run(scenario())
    assert "PP blinky: " in uart, uart
    assert {0, 1} <= set(seen), seen
    assert "SW0 pressed count=0x0001" in uart, uart

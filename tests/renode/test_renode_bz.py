# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Renode, the PIC32-style BZ parts (WBZ45x / PIC32CX-BZ2, WBZ35x / BZ3,
PIC32WM-BZ6): their platforms, the system blocks of models/PP_Bz.cs (a port
of pp-qemu's hw/misc/mchp_bz.c), hello.elf and blinky on them."""

import asyncio
import json
import re
from pathlib import Path

import pytest

from tools.pp_renode.assembly import prelude
from tools.pp_renode.platform import generate
from tools.pp_renode.run import RenodeNotFound, find_renode, run

ROOT = Path(__file__).resolve().parents[2]
BOARDS = ROOT / "tools" / "pp_web" / "boards"
BUILD = ROOT / "firmware" / "hello" / "build"

# Board, its hello build, and what pp-qemu's hello prints on it
BZ = [
    ("ev96b94a", "wbz451_curiosity", "bz2", "irq13: sent by SERCOM1_Handler",
     "dsu: DID=0x00009B8F"),
    ("ev79y91a", "wbz451h_curiosity", "bz2", "irq13: sent by SERCOM1_Handler",
     "dsu: DID=0x00009B8F"),
    ("ev22l65a", "wbz450_curiosity", "bz2", "irq13: sent by SERCOM1_Handler",
     "dsu: DID=0x00009B0B"),
    ("ev19j06a", "wbz351_curiosity", "bz3", "irq12: sent by SERCOM0_Handler",
     "dsu: DID=0x00009E03"),
    ("ev31u42a", "pic32_bz6_curiosity", "bz6", "irq15: sent by SERCOM0_Handler",
     "dsu: DID=0x0001A800"),
]


def _renode():
    try:
        find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))


@pytest.mark.parametrize("board_id, build, family, irq, did", BZ)
def test_bz_platform(tmp_path, board_id, build, family, irq, did):
    """The descriptor of a part with a CRU (no SAM NVM rows) makes a
    platform: the BZ system blocks as their models, every register with
    its hooks, RCON in the hole of the CRU's slot, the pads on a PORT."""
    plat = generate(board_id, tmp_path)
    repl = plat.repl.read_text(encoding="utf-8")
    for model in ("PP_BzCfg", "PP_BzCru", "PP_BzRcon", "PP_BzWdt", "PP_BzDmt",
                  "PP_BzGpio", "PP_BzPps", "PP_BzRadio", "PP_BzSfr"):
        assert f"Miscellaneous.{model} @" in repl, model
    assert "port: GPIOPort.PP_Port @ sysbus 0x5F000000" in repl
    assert plat.port == "port" and plat.pydev == []
    assert f'family: "{family}"' in repl
    assert "[0-3] -> eic@[0-3]" in repl and "16 -> eic@16" in repl
    # CRU around RCON's registers, RCON at its own offsets
    cru = re.search(r"^cru: .*$", repl, re.M).group(0)
    rcon = re.search(r"^rcon: .*$", repl, re.M).group(0)
    assert cru.count("BusRangeRegistration") == 2, cru
    assert "offset: 0x0 }" in cru and "address: 0x44000A00;" in cru
    hole = re.search(r"address: (0x[0-9A-F]+); size: (0x[0-9A-F]+); "
                     r"offset: (0x[0-9A-F]+)", rcon)
    assert int(hole[1], 16) == 0x44000A00 + int(hole[3], 16)
    # Boot: BZ2's NVR at 0, BZ3/BZ6's boot ROM stand-in and image vectors
    if family == "bz2":
        assert "nvr: Memory.MappedMemory @ { sysbus 0x0; sysbus 0x40000 }" in repl
    else:
        assert "boot_rom: Memory.MappedMemory @ sysbus 0x0" in repl
        assert "cpu VectorTableOffset 0x1000200" in plat.setup
        assert "cpu InitVectorTableOffset 0x1000200" in plat.setup     # after resets
        assert "sysbus WriteDoubleWord 0xF2D0 0xF2E1" in plat.setup
    assert any("0x410FC241 if offset == 0xD00" in s for s in plat.setup)
    # The CORE's ITM, DWT... are not register blocks over the NVIC
    assert "0xE000E" not in repl.split("nvic: ")[1].split("\n\n", 1)[1]
    # Every BZ register has its hooks (HOOK_PRE_READ | HOOK_POST_WRITE)
    table = (tmp_path / "regs" / "cru.txt").read_text(encoding="utf-8")
    flags = [int(line.split()[14], 16) for line in table.splitlines()
             if line.startswith("reg ")]
    assert flags and all(f & 0x60 == 0x60 for f in flags)


def _monitor(board_id: str, commands: list[str]) -> list[str]:
    from tools.pp_renode.session import monitor
    _renode()
    return monitor(board_id, commands)


def _num(text: str) -> int:
    return int(text.strip().split()[-1], 0)


def test_bz_system_blocks():
    """CFG's system lock, the CRU's clock switch and clock tree (SysTick
    follows SYS_CLK), RCON's power-on cause, GPIO on the pads, the PPS
    feeding EXTINT0 (no firmware: the monitor writes)."""
    cfg, cru, gpiob, pps = 0x44000000, 0x44000A00, 0x44002300, 0x44001000
    out = _monitor("ev96b94a", [
        # Locked: NOSC SPLL1 with OSWEN is ignored
        f"sysbus WriteDoubleWord {cru:#x} 0x101",
        f"sysbus ReadDoubleWord {cru:#x}",
        # The keys, then the switch: COSC takes NOSC, OSWEN clears
        f"sysbus WriteDoubleWord {cfg + 0xB0:#x} 0",
        f"sysbus WriteDoubleWord {cfg + 0xB0:#x} 0xAA996655",
        f"sysbus WriteDoubleWord {cfg + 0xB0:#x} 0x556699AA",
        f"sysbus ReadDoubleWord {cfg + 0xB0:#x}",
        f"sysbus WriteDoubleWord {cru:#x} 0x101",
        f"sysbus ReadDoubleWord {cru:#x}",
        "cru SysHz",
        "nvic Frequency",
        # REFO1 on SPLL1 / 1, SERCOM channels (3, nibble of CFGPCLKGEN1) on it
        f"sysbus WriteDoubleWord {cru + 0x70:#x} 0x8001",
        f"sysbus WriteDoubleWord {cfg + 0x60:#x} 0x9000",
        "cru ChannelPeriod 3",
        f"sysbus ReadDoubleWord {cru + 0x70:#x}",              # ON, ACTIVE
        # RCON: POR and BOR
        f"sysbus ReadDoubleWord {cru + 0x30:#x}",
        # LED0 (PB07): an output, driven high
        f"sysbus WriteDoubleWord {gpiob + 0x38:#x} 0x80",        # LATSET
        f"sysbus WriteDoubleWord {gpiob + 0x14:#x} 0x80",        # TRISCLR
        "port State",
        # SW0 (PB04) digital, read through PORT, low then high
        f"sysbus WriteDoubleWord {gpiob + 0x4:#x} 0x10",         # ANSELCLR
        "port Drive 36 0",
        f"sysbus ReadDoubleWord {gpiob + 0x20:#x}",
        "port Drive 36 1",
        f"sysbus ReadDoubleWord {gpiob + 0x20:#x}",
    ])
    assert _num(out[1]) & 0xF000 == 0, out              # COSC still FRC
    assert _num(out[5]) == 1, out                       # SYSKEY: unlocked
    assert _num(out[7]) & 0xF001 == 0x1000, out         # COSC SPLL1, OSWEN 0
    assert _num(out[8]) == 64_000_000, out              # 96 MHz / 1.5
    assert _num(out[9]) == 64_000_000, out
    assert round(1e9 * 2**32 / _num(out[12])) == 64_000_000, out
    assert _num(out[13]) == 0x8101, out
    assert _num(out[14]) == 0x3, out
    groups = re.findall(r"([0-9A-F]{8}) ([0-9A-F]{8}) ([0-9A-F]{8})", out[17])
    driven, pads = int(groups[1][0], 16), int(groups[1][1], 16)
    assert driven >> 7 & 1 and pads >> 7 & 1, out[17]
    assert _num(out[20]) >> 4 & 1 == 0, out
    assert _num(out[22]) >> 4 & 1 == 1, out


def test_bz_pps_extint():
    """EXTINT0R on RPB4 (value 5 of input group 1) gives the EIC its pad's
    level; another value lets go of it."""
    pps, eic = 0x44001000, 0x40000800
    out = _monitor("ev96b94a", [
        "port Drive 36 0",
        f"sysbus WriteDoubleWord {eic + 0x1C:#x} 0x4",       # CONFIG: SENSE0 HIGH
        f"sysbus WriteByte {eic:#x} 0x2",                    # CTRLA.ENABLE
        f"sysbus WriteDoubleWord {pps:#x} 5",                # EXTINT0R: RPB4
        "port Drive 36 1",
        f"sysbus ReadDoubleWord {eic + 0x14:#x}",            # INTFLAG.EXTINT0
        f"sysbus WriteDoubleWord {eic + 0x14:#x} 1",
        f"sysbus WriteDoubleWord {pps:#x} 0",                # EXTINT0R: off
        f"sysbus WriteDoubleWord {eic + 0x14:#x} 1",
        f"sysbus ReadDoubleWord {eic + 0x14:#x}",
    ])
    assert _num(out[5]) & 1 == 1, out
    assert _num(out[9]) & 1 == 0, out


@pytest.mark.parametrize("board_id, build, family, irq, did", BZ)
def test_bz_hello(board_id, build, family, irq, did):
    """hello.elf passes every check, and prints what pp-qemu prints."""
    _renode()
    elf = BUILD / build / "hello.elf"
    if not elf.is_file():
        pytest.skip(f"hello.elf not built (make -C firmware/hello BOARD={build})")
    res = run(elf, board_id, seconds=3)
    assert res.firmware_exit == 0, res.uart + res.log[-2000:]
    assert "scb: CPUID=0x410FC241" in res.uart, res.uart
    assert irq in res.uart and did in res.uart, res.uart
    assert "led0: blink 3/3" in res.uart, res.uart


@pytest.mark.parametrize("board_id, build, family, irq, did", BZ)
def test_bz_blinky_virtual_time(board_id, build, family, irq, did):
    """blinky: LED0 toggles every 250 ms of virtual time, every 62 ms while
    SW0 (the board's pull-up) is held."""
    from tools.pp_renode.run import _monitor_path, own_config
    from tools.pp_renode.session import HEX3, Monitor, _connect, _free_port
    import tempfile
    _renode()
    elf = BUILD / build / "blinky.elf"
    if not elf.is_file():
        pytest.skip(f"blinky.elf not built (make -C firmware/hello "
                    f"BOARD={build} APP=blinky)")
    board = json.loads((BOARDS / board_id / "board.json").read_text(encoding="utf-8"))

    def pin(pad: str) -> int:
        return (ord(pad[1]) - ord("A")) * 32 + int(pad[2:])
    led = pin(board["leds"][0]["pin"])
    sw = pin(next(b["pin"] for b in board["buttons"] if b["action"] == "sw0"))

    async def scenario(out: Path) -> list[float]:
        plat = generate(board_id, out)
        resc = out / "b.resc"
        resc.write_text("\n".join(
            prelude(plat.models, out)[0] + [
                f'mach create "{board_id}"',
                f"machine LoadPlatformDescription @{_monitor_path(plat.repl)}",
                *plat.setup, f"sysbus LoadELF @{_monitor_path(elf)}", ""]),
            encoding="utf-8")
        port = _free_port()
        proc = await asyncio.create_subprocess_exec(
            str(find_renode()), "--disable-gui", "--plain", "--port", str(port),
            *own_config(out), _monitor_path(resc),
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL)
        edges, last, t = [], None, 0.0
        try:
            r, w = await _connect(port, proc, "monitor")
            mon = Monitor(r, w, board_id)
            await asyncio.wait_for(mon.wait_prompt(), 120)
            for i in range(160):                        # 1.6 s by 10 ms
                if i == 100:
                    await mon.execute(f"port Drive {sw} 0")
                await mon.execute('emulation RunFor "0.01"')
                t = round(t + 0.01, 3)
                state = list(HEX3.finditer(await mon.execute("port State")))
                level = int(state[led // 32].group(2), 16) >> (led % 32) & 1
                if last is not None and level != last:
                    edges.append(t)
                last = level
            w.write(b"quit\n")
            await w.drain()
            await asyncio.wait_for(proc.wait(), 20)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        return edges

    with tempfile.TemporaryDirectory(prefix="pp-renode-") as tmp:
        edges = asyncio.run(scenario(Path(tmp)))
    gaps = [round(b - a, 2) for a, b in zip(edges, edges[1:])]
    slow = [g for e, g in zip(edges[1:], gaps) if e <= 1.0]
    fast = [g for e, g in zip(edges[1:], gaps) if e > 1.1]
    assert slow and all(g == 0.25 for g in slow), (edges, gaps)
    assert len(fast) >= 5 and all(0.06 <= g <= 0.07 for g in fast), (edges, gaps)


def test_bz_dsu_crc32():
    """PP_Dsu on the BZ parts: CTRL.CRC gives the CRC32 of ADDR, LENGTH seeded by DATA
    (reversed polynomial, not complemented), STATUSA.DONE; unmapped
    memory gives BERR. A system reset (PP_Ccl's two LUTs) survives."""
    import zlib
    dsu, ram = 0x41000000, 0x20000000
    words = [0x12345678, 0x9ABCDEF0, 0x0BADF00D, 0xFFFFFFFF]
    out = _monitor("ev96b94a", [
        *[f"sysbus WriteDoubleWord {ram + 4 * i:#x} {w:#x}" for i, w in enumerate(words)],
        f"sysbus WriteDoubleWord {dsu + 4:#x} {ram:#x}",          # ADDR
        f"sysbus WriteDoubleWord {dsu + 8:#x} 16",                # LENGTH
        f"sysbus WriteDoubleWord {dsu + 0xC:#x} 0xFFFFFFFF",      # DATA: seed
        f"sysbus WriteByte {dsu:#x} 0x4",                         # CTRL.CRC
        f"sysbus ReadDoubleWord {dsu + 0xC:#x}",
        f"sysbus ReadByte {dsu + 1:#x}",                          # STATUSA
        f"sysbus WriteByte {dsu + 1:#x} 0x1F",
        f"sysbus WriteDoubleWord {dsu + 4:#x} 0x30000000",        # nothing there
        f"sysbus WriteByte {dsu:#x} 0x4",
        f"sysbus ReadByte {dsu + 1:#x}",
        "machine Reset",
        f"sysbus ReadDoubleWord {dsu + 0x18:#x}",                 # DID kept
    ])
    data = b"".join(w.to_bytes(4, "little") for w in words)
    want = ~zlib.crc32(data, 0) & 0xFFFFFFFF      # seed 0xFFFFFFFF, not complemented
    assert _num(out[8]) == want, out
    assert _num(out[9]) & 0x5 == 0x1, out          # DONE, no BERR
    assert _num(out[13]) & 0x5 == 0x5, out         # DONE, BERR
    assert _num(out[15]) == 0x9B8F, out


def test_bz_usart_paced():
    """SERCOM pace-tx, as pp-qemu gives the BZ parts: Harmony's ring buffer
    example sees its 10 characters still draining (free space 117, not
    127). Needs the suite's images (py -m tools.pp_accept build)."""
    _renode()
    elf = Path.home() / ".pp" / "elves" / "wbz451_curiosity" / \
        "sercom__usart__usart_ring_buffer_interrupt.elf"
    if not elf.is_file():
        pytest.skip(f"{elf} not built")
    res = run(elf, "ev96b94a", seconds=1.5)
    assert "Free Space in Transmit Buffer = 117" in res.uart, res.uart + res.log[-2000:]

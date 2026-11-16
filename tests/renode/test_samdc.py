# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Renode (docs/design/packs.md section 5) on the SAM D/DA/R/HA/W25 and C21
kits: the boards of the U22xx generation whose older system controllers
(SYSCTRL U2100, GCLK U2102, PM U2206) and peripheral versions the MC00's
models did not cover. hello.elf to PP:EXIT 0 and blinky on the bench per
board, and the models ported for them, each against pp-qemu's behaviour."""

import asyncio
import json
from pathlib import Path

import pytest

from tools.pp_renode.platform import generate
from tools.pp_renode.run import RenodeNotFound, find_renode, run

ROOT = Path(__file__).resolve().parents[2]
BOARDS = ROOT / "tools" / "pp_web" / "boards"
BUILD = ROOT / "firmware" / "hello" / "build"

# Board id -> firmware/hello build folder
KITS = {"atsamd21-xpro": "sam_d21_xpro", "atsamd11-xpro": "sam_d11_xpro",
        "atsamd20-xpro": "sam_d20_xpro", "dm320119": "sam_d21_cnano",
        "atsamda1-xpro": "sam_da1_xpro", "atsamw25-xpro": "sam_w25_xpro",
        "atsamr21-xpro": "sam_r21_xpro", "ev47p31a": "sam_ha1_xpro",
        "atsamc21-xpro": "sam_c21_xpro", "atsamc21n-xpro": "sam_c21n_xpro"}


def _renode():
    try:
        find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))


def _elf(build: str, app: str) -> Path:
    elf = BUILD / build / f"{app}.elf"
    if not elf.is_file():
        pytest.skip(f"{app}.elf not built (make -C firmware/hello "
                    f"BOARD={build} APP={app})")
    return elf


def test_platform_older_generation(tmp_path):
    """The SAM D21's system controllers and timers get the models ported
    from pp-qemu's U2100 family, with what pp-qemu's SoC wires to them."""
    repl = generate("atsamd21-xpro", tmp_path).repl.read_text(encoding="utf-8")
    assert "sysctrl: Miscellaneous.PP_Sysctrl @ sysbus 0x40000800" in repl
    assert "    dfllRef: 0\n    dpllRef: 1" in repl
    assert "gclk: Miscellaneous.PP_GclkU2102 @ sysbus 0x40000C00" in repl
    assert "    wdtChannel: 3\n    rtcChannel: 4\n    userWord: 0x" in repl
    assert "pm: Miscellaneous.PP_PmU2206 @ sysbus 0x40000400" in repl
    assert "tc3: Miscellaneous.PP_TcU2212 @ sysbus 0x42002C00" in repl
    assert 'tc4: Miscellaneous.PP_TcU2212 @ sysbus 0x42003000\n' \
        '    table:' in repl and '    client: "tc5"' in repl
    assert "rtc: Miscellaneous.PP_RtcU2202 @ sysbus 0x40001400" in repl


def test_clock_tree_u2102():
    """PP_GclkU2102 and PP_Sysctrl: a channel's rate as pp-qemu's U2100
    clock tree gives it, through the indirect CLKCTRL/GENCTRL/GENDIV."""
    from tools.pp_renode.session import monitor
    _renode()
    gclk, sysctrl = 0x40000C00, 0x40000800
    out = monitor("atsamd21-xpro", [
        "gclk ChannelPeriod 27",                             # TC3: off
        f"sysbus WriteWord {gclk + 2:#x} 0x401B",            # CLKEN, GEN0
        "gclk ChannelPeriod 27",                             # OSC8M / 8
        f"sysbus WriteDoubleWord {sysctrl + 0x20:#x} 0x87070082",  # PRESC 0
        "gclk ChannelPeriod 27",
        f"sysbus WriteDoubleWord {gclk + 8:#x} 0x2001",      # GENDIV1 32
        f"sysbus WriteDoubleWord {gclk + 4:#x} 0x10301",     # GEN1 ULP32K
        f"sysbus WriteWord {gclk + 2:#x} 0x411B",            # TC3 on GEN1
        "gclk ChannelPeriod 27",
        f"sysbus WriteByte {gclk + 2:#x} 0x1B",              # select ID 27
        f"sysbus ReadWord {gclk + 2:#x}",
        f"sysbus WriteWord {gclk + 2:#x} 0x4100",            # DFLL ref: GEN1
        f"sysbus WriteDoubleWord {sysctrl + 0x2C:#x} 0x5B9",  # MUL 1465
        f"sysbus WriteWord {sysctrl + 0x24:#x} 0x6",         # closed loop
        f"sysbus ReadDoubleWord {sysctrl + 0x0C:#x}",        # PCLKSR
        f"sysbus WriteDoubleWord {gclk + 4:#x} 0x10700",     # GEN0 DFLL48M
        f"sysbus WriteWord {gclk + 2:#x} 0x401B",
        "gclk ChannelPeriod 27",
    ])
    hz = [round(1e9 * 2**32 / int(o, 16)) if int(o, 16) else 0
          for o in out if o.startswith("0x") and len(o) == 18]
    assert hz == [0, 1_000_000, 8_000_000, 1024, 1465 * 1024], out
    regs = [int(o, 16) for o in out if o.startswith("0x") and len(o) < 18]
    assert regs[0] == 0x411B                                 # CLKCTRL[27]
    assert regs[1] & 0xD0 == 0xD0                            # DFLLRDY, LCKF/C


def test_eic_and_evsys_u2217_u2208():
    """PP_EicU2217: a level sense flags without GCLK_EIC, an edge needs it
    (DS 21.6.3). PP_EvsysU2208: CHANNEL and USER are indirect, the ID byte
    alone selects what reads return."""
    from tools.pp_renode.session import monitor
    _renode()
    eic, gclk, evsys = 0x40001800, 0x40000C00, 0x42000400
    out = monitor("atsamd21-xpro", [
        f"sysbus WriteDoubleWord {eic + 0x18:#x} 0x14",     # line 0 HIGH, 1 RISE
        f"sysbus WriteByte {eic:#x} 0x2",                   # CTRL.ENABLE
        "eic OnGPIO 0 true", "eic OnGPIO 1 true",
        f"sysbus ReadDoubleWord {eic + 0x10:#x}",           # INTFLAG: line 0
        "eic OnGPIO 1 false",
        f"sysbus WriteWord {gclk + 2:#x} 0x4005",           # GCLK_EIC on GEN0
        "eic OnGPIO 1 true",
        f"sysbus ReadDoubleWord {eic + 0x10:#x}",           # and line 1
        f"sysbus WriteWord {evsys + 8:#x} 0x0212",          # TC3_EVU <- ch 1
        f"sysbus WriteByte {evsys + 8:#x} 0x00",            # select user 0
        f"sysbus ReadWord {evsys + 8:#x}",
        f"sysbus WriteByte {evsys + 8:#x} 0x12",            # select user 18
        f"sysbus ReadWord {evsys + 8:#x}",
    ])
    regs = [int(o, 16) for o in out if o.startswith("0x")]
    assert regs == [0x1, 0x3, 0x0000, 0x0212], out


@pytest.mark.parametrize("board_id", sorted(KITS))
def test_hello(board_id):
    """hello.elf passes every check on the generated platform."""
    _renode()
    elf = _elf(KITS[board_id], "hello")
    res = run(elf, board_id, seconds=3)
    assert res.firmware_exit == 0, res.uart + res.log[-2000:]


@pytest.mark.parametrize("board_id", sorted(KITS))
def test_blinky(board_id):
    """blinky on a RenodeSession blinks LED0 and SW0 (driven low) counts a
    press."""
    from tools.pp_renode.session import RenodeSession, available
    _renode()
    elf = _elf(KITS[board_id], "blinky")
    board = json.loads((BOARDS / board_id / "board.json")
                       .read_text(encoding="utf-8"))
    assert available(board)
    led = board["leds"][0]["pin"]
    group, bit = led[1].lower(), int(led[2:])

    async def scenario():
        seen, uart = [], []

        def emit(m):
            if m["type"] == "levels":
                seen.append(m["levels"][group] >> bit & 1)
            elif m["type"] == "uart":
                uart.append(m["data"])
        s = RenodeSession(board, elf, emit)
        await s.start()
        try:
            await asyncio.sleep(3)
            await s.press("sw0", True)
            await asyncio.sleep(1)
            await s.press("sw0", False)
            await asyncio.sleep(0.5)
        finally:
            await s.stop()
        return seen, "".join(uart)

    seen, uart = asyncio.run(scenario())
    assert "PP blinky: " in uart, uart
    assert {0, 1} <= set(seen), seen
    assert "SW0 pressed" in uart, uart


@pytest.mark.parametrize("board_id", sorted(KITS))
def test_blinky_rate(board_id):
    """blinky's LED0 toggles every 250 ms of virtual time (2 Hz): sampled
    every 125 ms over 3 s, after a second for the start-up."""
    from tools.pp_renode.run import _monitor_path
    from tools.pp_renode.session import monitor
    _renode()
    elf = _elf(KITS[board_id], "blinky")
    board = json.loads((BOARDS / board_id / "board.json")
                       .read_text(encoding="utf-8"))
    dev = json.loads((ROOT / "devices" / f"{board['device']}.json")
                     .read_text(encoding="utf-8"))
    port = next(i["base"] for i in dev["instances"] if i["name"] == "PORT")
    led = board["leds"][0]["pin"]
    out = port + 0x80 * (ord(led[1]) - ord("A")) + 0x10    # GROUP[n].OUT
    bit = int(led[2:])
    cmds = [f"sysbus LoadELF @{_monitor_path(elf)}", 'emulation RunFor "1"']
    for _ in range(24):
        cmds += ['emulation RunFor "0.125"', f"sysbus ReadDoubleWord {out:#x}"]
    levels = [int(o, 16) >> bit & 1 for o in monitor(board_id, cmds)
              if o.startswith("0x")]
    toggles = sum(a != b for a, b in zip(levels, levels[1:]))
    assert len(levels) == 24 and 11 <= toggles <= 12, levels

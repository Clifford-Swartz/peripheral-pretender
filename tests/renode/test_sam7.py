# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The classic SAM boards on Renode (group sam7): the SAM V71 and E70
Xplained Ultra, the PIC32CZ CA70 Curiosity Ultra, the SAM G55 Xplained Pro
and the G55 audio board. Their platform comes from tools/pp_renode/sam.py,
their models (models/PP_Sam*.cs) are ports of pp-qemu's mchp_sam_*.c,
mchp_pio.c, mchp_sam_uart.c, mchp_sam_tc.c and mchp_sam_xdmac.c. Without
Renode, or without the images, the tests that run them skip."""

import re
from pathlib import Path

import pytest

from tools.pp_renode.platform import generate
from tools.pp_renode.run import RenodeNotFound, find_renode, run

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "firmware" / "hello" / "build"
# Board id -> firmware/hello board
BOARDS = {"atsamv71-xult": "sam_v71_xult", "dm320113": "sam_e70_xult",
          "ev56t44a": "pic32cz_ca70_cult", "atsamg55-xpro": "sam_g55_xpro",
          "ev78y10a": "sam_g55_audio"}
# With the PIC32CZ CA80 and CA90 (the base platform, PIC32CZ models)
ALL = dict(BOARDS, ev51s73a="pic32cz_ca80_cultra", ev16w43a="pic32cz_ca90_cultra")


def _renode():
    try:
        find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))


def _elf(board: str, app: str) -> Path:
    elf = BUILD / ALL[board] / f"{app}.elf"
    if not elf.is_file():
        pytest.skip(f"{elf.name} not built (make -C firmware/hello "
                    f"BOARD={ALL[board]} APP={app})")
    return elf


def _entry(repl: str, name: str) -> str:
    return repl[repl.index(f"\n{name}:"):].split("\n\n")[0]


def test_classic_sam_platforms(tmp_path):
    """sam.py: the CPU and its revision, the flash at IFLASH and at 0, the
    PIO bank as the port, the models, gates, lines and DMA requests as
    pp-qemu's mchp_sam_soc.c wires them."""
    plat = generate("atsamv71-xult", tmp_path / "v71")
    repl = plat.repl.read_text(encoding="utf-8")
    assert 'cpuType: "cortex-m7"' in repl
    assert "iflash: Memory.MappedMemory @ { sysbus 0x0; sysbus 0x400000 }" in repl
    assert "iram: Memory.MappedMemory @ sysbus 0x20400000" in repl
    assert "dtcm: Memory.MappedMemory @ sysbus 0x20000000" in repl
    assert "\nitcm:" not in repl                        # pp-qemu maps none
    assert plat.console == "usart1" and plat.port == "port"
    port = _entry(repl, "port")
    assert "PP_SamPioBank @ sysbus 0x400E0E00" in port
    assert 'pids: "10,11,12,16,17"' in port
    assert "    4 -> nvic@17" in port                     # PIOE
    assert "\"0:0:pwm0:PWMH:0,0:1:tc0:TIOA:0," in port  # PA0 B: TC0 channel 0
    assert ",69:1:tc2:TIOA:0," in port                   # PC5 B: TC2 channel 0
    usart1 = _entry(repl, "usart1")
    assert "PP_SamUart @ sysbus 0x40028000" in usart1
    for line in ("pid: 14", "usart: true", "dmaTx: 9", "dmaRx: 10",
                 "IRQ -> nvic@14"):
        assert f"    {line}" in usart1, usart1
    tc0 = _entry(repl, "tc0")
    for line in ("pid: 23", "pids: 3", "g55: false", "IRQ -> nvic@23",
                 "IRQ1 -> nvic@24", "IRQ2 -> nvic@25"):
        assert f"    {line}" in tc0, tc0
    assert "    pageSize: 512" in _entry(repl, "efc")
    assert "    rswdt: true" in _entry(repl, "rswdt")
    assert "PP_SamXdmac" in _entry(repl, "xdmac")
    assert "PP_SamMatrix" in _entry(repl, "matrix")
    assert "eeprom: Miscellaneous.PP_At24c @ twihs0 0x57" in repl
    assert "    xoscHz: 12000000" in _entry(repl, "pmc")
    assert "\nscb:" not in repl and "\nnvic_" not in repl   # Renode's core
    assert plat.setup[0] == ('sysbus SetHookAfterPeripheralRead nvic '
                             '"value = 0x411FC271 if offset == 0xD00 else '
                             'value" <0xD00 0x4>')         # Cortex-M7 r1p1
    assert "sysbus.port Drive 23 1" in plat.setup         # LED0 from VCC
    assert "cpu NumberOfMPURegions 16" in plat.setup      # Renode's M7 has 8
    # A table without the ...RDY bits reading 1: the models compute them
    pmc = (tmp_path / "v71" / "regs" / "pmc.txt").read_text(encoding="utf-8")
    sr = next(l for l in pmc.splitlines() if l.startswith("reg PMC_SR "))
    assert sr.endswith(" 0x0"), sr
    assert all(m.is_file() for m in plat.models)
    names = [m.name for m in plat.models]
    assert names[:3] == ["PP_RegBlock.cs", "PP_SamBlock.cs", "PP_SamPmc.cs"]

    g55 = generate("atsamg55-xpro", tmp_path / "g55").repl.read_text(encoding="utf-8")
    assert 'cpuType: "cortex-m4f"' in g55
    assert "    g55: true" in _entry(g55, "pmc")
    assert "    xoscHz: 0" in _entry(g55, "pmc")       # no main crystal
    # A FLEXCOM ORs its blocks' interrupts onto its line; they have a PDC
    assert "PP_SamQuiet" in _entry(g55, "flexcom7")
    assert "    IRQ -> nvic@7" in _entry(g55, "flexcom7")
    usart7 = _entry(g55, "usart7")
    for line in ("pid: 7", "pdc: true", "address: 0x40034200",
                 "IRQ -> flexcom7@0"):
        assert f"    {line}" in usart7, usart7
    assert "    IRQ -> flexcom7@2" in _entry(g55, "twi7")
    assert "    g55: true" in _entry(g55, "tc0")
    assert "PP_SamMem2mem" in _entry(g55, "mem2mem")
    assert "\ndtcm:" not in g55
    for board in ("dm320113", "ev56t44a", "ev78y10a"):
        p = generate(board, tmp_path / board)
        assert p.console in ("usart1", "uart1", "usart7"), board


def test_sam_pmc_pio_and_uart_registers():
    """The PMC's clock tree and gates, the PIO's pads, the USART's status,
    on the platform without firmware (sysbus accesses, as firmware's)."""
    from tools.pp_renode.session import monitor
    _renode()
    pmc, pioa, usart1 = 0x400E0600, 0x400E0E00, 0x40028000

    def w(addr, v):
        return f"sysbus WriteDoubleWord {addr:#x} {v:#x}"

    def r(addr):
        return f"sysbus ReadDoubleWord {addr:#x}"

    out = monitor("atsamv71-xult", [
        r(pmc + 0x68),                                  # PMC_SR at reset
        'sysbus.pmc Hz "mck"',                          # the 12 MHz Main RC
        # PLLA 12 MHz * 25 = 300 MHz, MCK = PLLA / 2
        w(pmc + 0x28, 0x20183F01), w(pmc + 0x30, 0x00000102),
        r(pmc + 0x68), 'sysbus.pmc Hz "mck"', 'sysbus.pmc Hz "hclk"',
        "nvic Frequency",                               # SysTick at HCLK
        # PIOA's clock (PID 10) and USART1's (PID 14)
        w(pmc + 0x10, (1 << 10) | (1 << 14)), r(pmc + 0x18),
        # PA23: PIO, output, low; PA9 pulled up, then driven low
        w(pioa + 0x00, 1 << 23), w(pioa + 0x10, 1 << 23), w(pioa + 0x34, 1 << 23),
        "sysbus.port State", r(pioa + 0x3C),
        "sysbus.port Drive 9 0", r(pioa + 0x3C),
        # USART1: TXEN and RXEN; TXRDY and TXEMPTY
        w(usart1 + 0x00, (1 << 4) | (1 << 6)), r(usart1 + 0x14),
    ])
    sr0, mck0, _, _, sr1, mck1, hclk, nvic, _, pcsr0 = out[:10]
    assert int(sr0, 16) & 0x0102_0008 == 0x0102_0008, sr0   # MOSCRCS, MCKRDY
    assert int(mck0, 0) == 12_000_000
    assert int(sr1, 16) & 0x0A == 0x0A, sr1                  # LOCKA, MCKRDY
    assert (int(mck1, 0), int(hclk, 0)) == (150_000_000, 300_000_000)
    assert int(nvic, 16) == 300_000_000
    assert int(pcsr0, 16) == (1 << 10) | (1 << 14)
    state, pdsr_up, _, pdsr_low = out[13], out[14], out[15], out[16]
    driven, pads, _ = (int(x, 16) for x in state.split()[:3])
    assert driven >> 23 & 1 and not pads >> 23 & 1, state   # LED0 on
    assert int(pdsr_up, 16) >> 9 & 1                        # SW0's pull-up
    assert not int(pdsr_low, 16) >> 9 & 1                   # SW0 pressed
    assert int(out[18], 16) & 0x202 == 0x202, out[18]       # TXRDY, TXEMPTY


@pytest.mark.parametrize("board", sorted(ALL))
def test_hello_on_classic_sam(board):
    """hello.elf passes its checks on each classic SAM board, and prints
    what pp-qemu's machine prints (its CPUID: the ATDF's revision)."""
    _renode()
    res = run(_elf(board, "hello"), board, seconds=3)
    assert res.firmware_exit == 0, res.uart + res.log[-2000:]
    assert "step 2 clock: " in res.uart, res.uart
    cpuid = "0x410FC241" if "g55" in board or board == "ev78y10a" else "0x411FC271"
    assert f"scb: CPUID={cpuid}" in res.uart, res.uart
    assert re.search(r"irq\d+: sent by \w+_Handler", res.uart), res.uart


def _pin(pad: str) -> int:
    return (ord(pad[1]) - ord("A")) * 32 + int(pad[2:])


@pytest.mark.parametrize("board", sorted(ALL))
def test_blinky_rate(board):
    """blinky: LED0 toggles every 250 ms of virtual time, every 62 ms while
    SW0 is held low (its pad driven as the bench presses it)."""
    import json
    from tools.pp_renode.run import _monitor_path
    from tools.pp_renode.session import monitor
    _renode()
    elf = BUILD / ALL[board] / "blinky.elf"
    if not elf.is_file():
        pytest.skip(f"blinky.elf not built (make -C firmware/hello "
                    f"BOARD={ALL[board]} APP=blinky)")
    kit = json.loads((ROOT / "tools" / "pp_web" / "boards" / board /
                      "board.json").read_text(encoding="utf-8"))
    led = _pin(kit["leds"][0]["pin"])
    sw0 = _pin(next(b["pin"] for b in kit["buttons"] if b["action"] == "sw0"))
    cmds = [f"sysbus LoadELF @{_monitor_path(elf)}"]
    for _ in range(40):
        cmds += ['emulation RunFor "0.05"', "sysbus.port State"]
    cmds += [f"sysbus.port Drive {sw0} 0"]
    for _ in range(40):
        cmds += ['emulation RunFor "0.025"', "sysbus.port State"]
    out = monitor(board, cmds)
    t, last, edges, press = 0.0, None, [], None
    for cmd, said in zip(cmds, out):
        if cmd.startswith("emulation RunFor"):
            t += float(cmd.split('"')[1])
        elif cmd.startswith("sysbus.port Drive"):
            press = t
        elif cmd == "sysbus.port State":
            level = int(said.split()[3 * (led // 32) + 1], 16) >> (led % 32) & 1
            if last is not None and level != last:
                edges.append(round(t, 3))
            last = level
    before = [e for e in edges if e < press]
    after = [e for e in edges if e > press + 0.1]
    gaps = [b - a for a, b in zip(before, before[1:])]
    assert len(before) >= 5 and all(abs(g - 0.25) < 0.051 for g in gaps), edges
    fast = [b - a for a, b in zip(after, after[1:])]
    assert len(after) >= 8 and 0.05 < sum(fast) / len(fast) < 0.075, edges


def test_pic32cz_ca_platform(tmp_path):
    """The PIC32CZ CA80 (and CA90): PORT 03720 as PP_Port, the clock tree
    of pp-qemu's mchp_pic32c.c, SERCOM 03715's seven lines in pp-qemu's
    order (_6, _5, then _0 to _4), SCB.CPUID with the ATDF's revision."""
    for board in ("ev51s73a", "ev16w43a"):
        plat = generate(board, tmp_path / board)
        repl = plat.repl.read_text(encoding="utf-8")
        assert plat.console == "sercom1" and plat.port == "port"
        assert ("port: GPIOPort.PP_Port @ { sysbus 0x40000000; sysbus 0x44840000 }"
                "\n    groups: 7") in repl                # IOBUS and APB
        osc = _entry(repl, "oscctrl")
        for line in ("xoscHz: 12000000", "dfllRefChannel: 0", "pll0RefChannel: 1",
                     "pll1RefChannel: 2"):
            assert f"    {line}" in osc, osc
        # The PIC32C system controllers (PP_Pic32c.cs, the PIC32CK's too) on
        # PP_Gclk with the PIC32CZ's GENCTRL.SRC numbering
        gclk = _entry(repl, "gclk")
        assert "PP_Gclk" in gclk and ('sources: "xosc,gclk-in,gen1,osculp32k,xosc32k,'
                                      'dfll48m,pll0-0,pll0-1,pll0-2,pll0-3,pll1-0,'
                                      'pll1-1,pll1-2,pll1-3"') in gclk, gclk
        assert "PP_Pic32cMclk" in _entry(repl, "mclk")
        assert "PP_Pic32cSupc" in _entry(repl, "supc")
        s1 = _entry(repl, "sercom1")
        assert "PP_Pic32cSercom" in s1
        assert "    Line0 -> nvic@64" in s1 and "    Line4 -> nvic@68" in s1
        assert "    Line5 -> nvic@63" in s1 and "    Line6 -> nvic@62" in s1
        assert plat.setup[0].startswith('sysbus SetHookAfterPeripheralRead nvic '
                                        '"value = 0x411FC271 ')
        assert "cpu VectorTableOffset 0x8000000" in plat.setup    # the BFM
        rtc = _entry(repl, "rtc")                 # TAMPER, OVF, PERIOD, COMPARE
        assert "PP_Pic32cRtc" in rtc and "    Line2 -> nvic@17" in rtc
        tcc0 = _entry(repl, "tcc0")
        assert "PP_Pic32cTcc" in tcc0 and "    Line0 -> nvic@125" in tcc0
        assert "    counterBits: 32" in tcc0 and "    channels: 8" in tcc0
        names = [m.name for m in plat.models]
        assert names.index("PP_Sercom.cs") < names.index("PP_Pic32cSercom.cs")

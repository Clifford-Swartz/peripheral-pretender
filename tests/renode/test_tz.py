# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Renode group tz: the ARMv8-M boards (SAM L10/L11, PIC32CM LE00/LS00/
LS60, PIC32CK SG01/GC01, and since the 2026-11-10 cleanup the PIC32CM
SG00/GC00, the PIC32CK's generation on a Cortex-M23) on Renode's cortex-m23
and cortex-m33, and the models they brought: the SAM L1x / PIC32CM Lx
OSCCTRL and SUPC (PP_Lx.cs, pp-qemu's mchp_lx.c), GCLK sources by name
(PP_Gclk), the CPU clock to SysTick (the MCLK models), PM's PLCFG, a CCL
with two LUTs. Platform tests run anywhere; the Renode runs skip without
Renode or without the images."""

import re
from pathlib import Path

import pytest

from tools.pp_renode.platform import generate, v8m_cpuid
from tools.pp_renode.run import RenodeNotFound, find_renode, run

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "firmware" / "hello" / "build"

# board id -> firmware/hello BOARD
BOARDS = {"dm320204": "sam_l10_xpro", "dm320205": "sam_l11_xpro",
          "ev80p12a": "pic32cm_le00_cpro", "ev12u44a": "pic32cm_ls00_cpro",
          "ev41c56a": "pic32cm_ls00_cnano", "ev76r77a": "pic32cm_ls60_cpro",
          "ev33a17a": "pic32ck_sg01_cultra", "ev44p93a": "pic32ck_gc01_cultra",
          "ev53v42a": "pic32cm_sg00_cpro", "ev17v75a": "pic32cm_gc00_cpro"}


def _renode():
    try:
        find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))


def _elf(board_id: str, app: str) -> Path:
    elf = BUILD / BOARDS[board_id] / f"{app}.elf"
    if not elf.is_file():
        pytest.skip(f"{elf.name} not built (make -C firmware/hello "
                    f"BOARD={BOARDS[board_id]} APP={app})")
    return elf


def _block(repl: str, name: str) -> str:
    m = re.search(rf"^{name}: .*?(?=^\S|\Z)", repl, re.S | re.M)
    assert m, name
    return m.group(0)


@pytest.mark.parametrize("board_id", sorted(BOARDS))
def test_v8m_platform(board_id, tmp_path):
    """Every board of the group generates: the core Renode has, the MPU,
    the NVIC's priority bits, nothing else in the System Control Space."""
    plat = generate(board_id, tmp_path)
    repl = plat.repl.read_text(encoding="utf-8")
    cpu = _block(repl, "cpu")
    assert re.search(r'cpuType: "cortex-m(23|33)"', cpu), cpu
    regions = 16 if board_id in ("ev33a17a", "ev44p93a") else \
        4 if board_id.startswith("dm3202") else \
        8 if board_id in ("ev53v42a", "ev17v75a") else 12
    assert f"numberOfMPURegions: {regions}" in cpu
    assert re.search(r"^    priorityMask: 0x[0-9A-F]+$", repl, re.M)
    for block in ("scb", "icb", "dwt", "coredebug", "dib"):
        assert not re.search(rf"^{block}: ", repl, re.M), block


@pytest.mark.parametrize("board_id, secure", [("dm320204", False),
                                              ("dm320205", True),
                                              ("ev80p12a", False),
                                              ("ev76r77a", True),
                                              ("ev33a17a", True),
                                              ("ev44p93a", False),
                                              ("ev53v42a", True),
                                              ("ev17v75a", False)])
def test_trustzone_where_the_chip_has_it(board_id, secure, tmp_path):
    """__SEC_ENABLED chips get Renode's TrustZone, no SAU (they attribute by
    IDAU) and the NVIC's non-secure alias; the others a plain core."""
    repl = generate(board_id, tmp_path).repl.read_text(encoding="utf-8")
    assert ("enableTrustZone: true" in repl) == secure
    assert ("numberOfSAURegions: 0" in repl) == secure
    assert ("address: 0xE002E000" in repl) == secure


def test_cpuid_and_clock_family(tmp_path):
    """SCB.CPUID as the chip's (Renode's cortex-m33 is r1p0, the PIC32CK
    r0p0); the L1x GCLK numbers XOSC32K at 4 (DS60001513J table 18-4) and
    the Lx a DFLL48M at 7 (DS60001615L table 17-4)."""
    import json
    from tools import store
    ck = json.loads(store.path("devices/pic32ck2051sg01144.json").read_text())
    l10 = json.loads(store.path("devices/atsaml10e16a.json").read_text())
    assert v8m_cpuid(ck) == 0x410FD210 and v8m_cpuid(l10) == 0x411CD200
    plat = generate("ev33a17a", tmp_path / "ck")
    assert any("0x410FD210 if offset == 0xD00" in s for s in plat.setup)
    # It starts from its boot flash, as pp-qemu's init-svtor (the sleep
    # image of the every-kit gate has no other way to say so)
    assert "cpu InitVectorTableOffset 0x8000000" in plat.setup
    l1x = _block(generate("dm320204", tmp_path / "l10").repl.read_text(), "gclk")
    assert 'sources: "xosc,gclk-in,gen1,osculp32k,xosc32k,osc16m,dfllulp,fdpll96m"' in l1x
    # The CPU clock is MCLK's (PP_Mclk), not GCLK's
    assert "cpuClock" not in l1x
    lx = _block(generate("ev80p12a", tmp_path / "le").repl.read_text(), "oscctrl")
    assert "PP_LxOscctrl" in lx and "dfllRefChannel: 3" in lx
    assert "dpllRefChannel: 0" in lx and "dfllUlpRefChannel: 2" in lx


def test_lx_oscillators_and_pm():
    """PP_LxOscctrl as mchp_lx.c: OSC16M at 4 MHz from reset and FSEL
    steps of 4 MHz, ready at once; the DPLL locks on a reference and
    FDPLL96M feeds a generator; PLCFG raises PLRDY, PL3 is discarded;
    SysTick runs at generator 0."""
    from tools.pp_renode.session import monitor
    _renode()
    out = monitor("dm320204", [
        # GENCTRL0 on OSC16M (its reset value here is the MC00's 0x106, the
        # U2122 overlay's: SRC 6 is DFLLULP on the L1x)
        "sysbus WriteDoubleWord 0x40001C20 0x00000105",
        "gclk GeneratorPeriod 0",                          # OSC16M 4 MHz
        "sysbus WriteByte 0x40001018 0x0E",                # OSC16MCTRL FSEL 16 MHz
        "gclk GeneratorPeriod 0",
        "sysbus ReadDoubleWord 0x40001010",                # STATUS
        "sysbus WriteByte 0x40000402 0x02",                # PM PLCFG PL2
        "sysbus ReadByte 0x40000406",                      # PM INTFLAG
        "sysbus WriteByte 0x40000406 0x01",                # clear PLRDY
        "sysbus WriteByte 0x40000402 0x03",                # PL3: discarded
        "sysbus ReadByte 0x40000402",
        "nvic Frequency",
    ])
    vals = [o for o in out if o.startswith("0x") or o.isdigit()]
    hz = [round(1e9 * 2**32 / int(v, 16)) for v in vals[:2]]
    assert hz == [4_000_000, 16_000_000], out
    assert int(vals[2], 16) & 0x10, out                    # OSC16MRDY
    assert int(vals[3], 16) & 0x01, out                    # PLRDY
    assert int(vals[4], 16) == 0x02, out                   # PL2 kept
    assert int(out[-1].strip(), 16) == 16_000_000, out


@pytest.mark.parametrize("board_id", sorted(BOARDS))
def test_hello_on_renode(board_id):
    """hello.elf passes every check on the board's Renode platform."""
    _renode()
    res = run(_elf(board_id, "hello"), board_id, seconds=3)
    assert res.firmware_exit == 0, res.uart + res.log[-2000:]
    assert "led0: blink 3/3" in res.uart, res.uart


@pytest.mark.parametrize("board_id", sorted(BOARDS))
def test_blinky_rate(board_id):
    """blinky's LED0 toggles every 250 ms of virtual time (2 Hz), every
    62 ms with SW0 held: SysTick at the CPU clock (32 MHz on the L10, the
    PIC32CK's PLL), whatever the clock tree the board sets up."""
    import json
    from tools import store
    from tools.pp_renode.session import monitor
    _renode()
    elf = _elf(board_id, "blinky")
    board = json.loads((store.board(board_id) / "board.json").read_text())
    led, sw = board["leds"][0]["pin"], board["buttons"][0]["pin"]
    g, n = ord(led[1]) - ord("A"), int(led[2:])
    swpin = (ord(sw[1]) - ord("A")) * 32 + int(sw[2:])
    cmds = [f"sysbus LoadELF @{elf.as_posix()}"]
    for i in range(160):                                   # 1.6 s by 10 ms
        if i == 100:
            cmds.append(f"port Drive {swpin} 0")
        cmds += ['emulation RunFor "0.01"', "port State"]
    out = monitor(board_id, cmds)
    lv = [(int(o.split()[3 * g + 1], 16) >> n) & 1 for o in out
          if re.fullmatch(r"([0-9A-F]{8} ?)+", o.strip())]
    edges = [i for i in range(1, len(lv)) if lv[i] != lv[i - 1]]
    slow = [b - a for a, b in zip(edges, edges[1:]) if b <= 100]
    fast = [b - a for a, b in zip(edges, edges[1:]) if a > 105]
    assert slow and all(24 <= d <= 26 for d in slow), edges
    assert fast and all(5 <= d <= 7 for d in fast), edges


def test_pic32c_sercom_lines(tmp_path):
    """A PIC32CK SERCOM's NVIC lines as pp-qemu's SoC wires them since its
    patch 0116: in NVIC order, the generator's masks saying which flags
    raise each (the upper line, _56, takes bits 5 and up; DRE is
    SERCOMn_0); the EIC's 17 lines all connected (EIC_NSCHK, INTFLAG bit
    31: MCHP_REGBLOCK_MAX_LINES is 32)."""
    plat = generate("ev33a17a", tmp_path)
    repl = plat.repl.read_text(encoding="utf-8")
    assert "    [0-5] -> nvic@[102-107]" in _block(repl, "sercom5")
    table = (tmp_path / "regs" / "sercom5.txt").read_text(encoding="utf-8")
    assert "\nlines 0xFFFFFFE0 0x1 0x2 0x4 0x8 0x10\n" in table
    assert "[0-16] -> nvic@[13-29]" in _block(repl, "eic")
    eic = (tmp_path / "regs" / "eic.txt").read_text(encoding="utf-8")
    assert re.search(r"\nlines 0x1 0x2 .* 0x8000 0x80000000\n", eic)


def test_nvmctrl_u2802_data_flash_busy():
    """PP_NvmctrlU2802 as mchp_nvmctrl_u2802.c on the PIC32CM LE00: a data
    flash row erase leaves READY low and DONE to come for 6 ms, then the
    row reads ones; Write Page ANDs the page buffer into the page; a main
    flash erase is done at once; a wrong key raises KEYE."""
    from tools.pp_renode.session import monitor
    _renode()
    nvm = 0x41004000
    out = monitor("ev80p12a", [
        "cpu IsHalted true",
        f"sysbus WriteDoubleWord {nvm + 0x1C:#x} 0x00400000",   # ADDR: data flash 0
        f"sysbus WriteWord {nvm:#x} 0xA502",                    # ER
        f"sysbus ReadWord {nvm + 0x18:#x}",                     # STATUS: busy
        f"sysbus ReadByte {nvm + 0x14:#x}",                     # INTFLAG: no DONE
        'emulation RunFor "0.007"',
        f"sysbus ReadWord {nvm + 0x18:#x}",                     # READY
        f"sysbus ReadByte {nvm + 0x14:#x}",                     # DONE
        f"sysbus WriteByte {nvm + 0x14:#x} 0x01",
        "sysbus WriteDoubleWord 0x400000 0x12345678",           # page buffer
        f"sysbus WriteWord {nvm:#x} 0xA504",                    # WP
        'emulation RunFor "0.003"',
        "sysbus ReadDoubleWord 0x400000",
        f"sysbus WriteByte {nvm + 0x14:#x} 0x01",
        f"sysbus WriteDoubleWord {nvm + 0x1C:#x} 0x00000100",   # main flash
        f"sysbus WriteWord {nvm:#x} 0xA502",
        f"sysbus ReadWord {nvm + 0x18:#x}",
        f"sysbus ReadByte {nvm + 0x14:#x}",
        f"sysbus WriteWord {nvm:#x} 0x1202",                    # wrong key
        f"sysbus ReadByte {nvm + 0x14:#x}",
    ])
    vals = [int(o.strip(), 16) for o in out if o.strip().startswith("0x")]
    busy, flag0, ready, done, page, mready, mdone, keye = vals
    assert busy & 0x4 == 0 and flag0 & 0x1 == 0, out
    assert ready & 0x4 and done & 0x1, out
    assert page == 0x12345678, out
    assert mready & 0x4 and mdone & 0x1, out
    assert keye & 0x10, out


def test_an_images_fuses_reach_the_platform(tmp_path):
    """A Harmony image's .config_* sections program the user row: the WDT
    the RSTC example enables by fuse is enabled at reset (CTRLA.ENABLE and
    CONFIG.PER from USER_WORD_0), as pp-qemu reads them from the loaded
    rows; without the image the descriptor's factory row stands."""
    from tools.pp_accept.fleet import elves_home
    elf = elves_home() / "sam_l10_xpro" / "rstc__rstc_reset_cause.elf"
    if not elf.is_file():
        pytest.skip(f"no {elf}")
    wdt = (generate("dm320204", tmp_path / "a", elf=elf).repl.parent /
           "regs" / "wdt.txt").read_text()
    assert "fuse 0 1 0x2 0x2" in wdt and "fuse 1 1 0xF 0x9" in wdt
    plain = (generate("dm320204", tmp_path / "b").repl.parent /
             "regs" / "wdt.txt").read_text()
    assert "fuse 0 1 0x2 0x0" in plain


def test_pic32cm_sg00_gc00_on_the_pic32ck_models(tmp_path):
    """The PIC32CM SG00/GC00 (the PIC32CK's generation behind a Cortex-M23)
    take the PIC32C system controllers, PP_Gclk with the PIC32CK's GENCTRL.SRC
    numbering (pp-qemu: GCLK 03588 is TYPE_MCHP_GCLK, family PIC32CK), DMAC
    dma_u2223_v2 on PP_Dmac and SERCOM 03715_cm on PP_Sercom with their seven
    lines in pp-qemu's order (_6, _5, then _0 to _4), and start from the
    boot flash (pp-qemu's init-svtor, init-nsvtor)."""
    for board in ("ev53v42a", "ev17v75a"):
        plat = generate(board, tmp_path / board)
        repl = plat.repl.read_text(encoding="utf-8")
        assert plat.console == "sercom4"
        for name, model in (("oscctrl", "PP_Pic32cOscctrl"), ("mclk", "PP_Pic32cMclk"),
                            ("gclk", "PP_Gclk"), ("dmac", "PP_Dmac"),
                            ("sercom4", "PP_Sercom"), ("tcc0", "PP_Tcc")):
            assert f"Miscellaneous.{model} @" in _block(repl, name), name
        assert ('sources: "xosc,gclk-in,gen1,osculp32k,xosc32k,dfll48m,'
                'pll0-0,pll0-1,pll0-2,pll0-3,pll0-4,pll0-5"') in _block(repl, "gclk")
        # SERCOM4_6 is line 104: in NVIC order (renode/gen's multi_wire()),
        # the masks put bits 6 and up on _6 (104), ERROR's bit 5 on _5, DRE
        # on _0 (106)
        assert "    [0-6] -> nvic@[104-110]" in _block(repl, "sercom4")
        table = (tmp_path / board / "regs" / "sercom4.txt").read_text(encoding="utf-8")
        assert "\nlines 0xFFFFFFC0 0x20 0x1 0x2 0x4 0x8 0x10\n" in table
        assert "cpu InitVectorTableOffset 0x8000000" in plat.setup

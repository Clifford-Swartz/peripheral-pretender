# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Renode, group pic32cm: the PIC32CM JH01, JH-VL, MC00 Nano and GV boards
and the SAM L21, L22, R34 and WLR089 ones (docs/design/packs.md section 5).

What it adds over the MC00's tests (tests/test_pp_renode.py): the SERCOM
1.x and the RTC 03608, NVMCTRL U2207 and DSU on the models of their pp-qemu
siblings, the oscillator controllers (PP_Oscctrl: OSCCTRL U2119 and its SAM
L2x variant) with the GCLK source numbering of each family, the SAM L2x SUPC
and PM.PLCFG, and hello and blinky on every board of the group."""

import asyncio
import json
from pathlib import Path

import pytest

from tools.pp_renode.platform import generate
from tools.pp_renode.run import RenodeNotFound, find_renode, run

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "firmware" / "hello" / "build"
BOARDS = ROOT / "tools" / "pp_web" / "boards"

# board id: firmware/hello BOARD
GROUP = {"ev81x90a": "pic32cm_jh01_cpro", "ev29g58a": "pic32cm_jh01_cnano",
         "ev16b95a": "pic32cm_jh_vl_cnano", "ev10n93a": "pic32cm_mc00_cnano",
         "ev80d90a": "pic32cm_gv_cnano", "atsaml21-xpro-b": "sam_l21_xpro",
         "atsaml22-xpro-b": "sam_l22_xpro", "dm320111": "sam_r34_xpro",
         "ev23m25a": "wlr089_xpro"}


def _renode():
    try:
        find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))


def _device(board_id: str) -> dict:
    board = json.loads((BOARDS / board_id / "board.json").read_text(encoding="utf-8"))
    return json.loads((ROOT / "devices" / f"{board['device']}.json")
                      .read_text(encoding="utf-8"))


def _inst(dev: dict, name: str) -> dict:
    return next(i for i in dev["instances"] if i["name"] == name)


def _reg(dev: dict, inst: str, reg: str) -> tuple[int, dict]:
    """(address, {field: mask}) of @inst.@reg in its default view."""
    i = _inst(dev, inst)
    r = next(r for r in dev["ips"][i["ip"]]["views"][0]["registers"]
             if r["name"] == reg)
    return i["base"] + r["offset"], {f["name"]: f["mask"] for f in r["fields"]}


def _block(repl: str, name: str) -> str:
    return repl[repl.index(f"\n{name}:"):].split("\n\n")[0]


@pytest.mark.parametrize("board_id", sorted(GROUP))
def test_platform_generates(board_id, tmp_path):
    plat = generate(board_id, tmp_path)
    assert plat.console and plat.port, board_id


def test_models_of_the_siblings(tmp_path):
    """Each IP version on the C# model of its pp-qemu model."""
    gv = generate("ev80d90a", tmp_path / "gv").repl.read_text(encoding="utf-8")
    assert "sercom2: Miscellaneous.PP_Sercom @ sysbus 0x42001000" in gv
    jh = generate("ev81x90a", tmp_path / "jh").repl.read_text(encoding="utf-8")
    assert "rtc: Miscellaneous.PP_Rtc @" in jh
    assert "dsu: Miscellaneous.PP_Dsu @" in jh
    osc = _block(jh, "oscctrl")
    assert "Miscellaneous.PP_Oscctrl" in osc and "    dpllRefChannel: 0" in osc
    l21 = generate("atsaml21-xpro-b", tmp_path / "l21").repl.read_text(encoding="utf-8")
    nvm = _block(l21, "nvmctrl")
    assert "Miscellaneous.PP_Nvmctrl" in nvm and "    gclkChannel: " in nvm
    assert '    arrays: "flash:0x0:0x40000,rww:0x400000:0x2000"' in nvm
    osc = _block(l21, "oscctrl")
    assert "    dpllRefChannel: 1" in osc and "    dfllRefChannel: 0" in osc
    assert "supc: Miscellaneous.PP_Supc @" in l21
    assert ('    sources: "xosc,gclk-in,gen1,osculp32k,osc32k,xosc32k,osc16m,'
            'dfll48m,fdpll96m"') in _block(l21, "gclk")
    l22 = generate("atsaml22-xpro-b", tmp_path / "l22").repl.read_text(encoding="utf-8")
    assert ('    sources: "xosc,gclk-in,gen1,osculp32k,xosc32k,osc16m,dfll48m,'
            'fdpll96m"') in _block(l22, "gclk")
    # The PIC32CM keeps PP_Gclk's own numbering
    assert "sources:" not in _block(jh, "gclk")


def _ready(table: Path, reg: str) -> int:
    """The READY bits of @reg in a generated table (its default view)."""
    for line in table.read_text(encoding="utf-8").splitlines():
        f = line.split()
        if f[:2] == ["reg", reg]:
            return int(f[-1], 16)
    raise KeyError(reg)


def test_ready_bits_only_as_a_stopgap(tmp_path):
    """PP_RegBlock reads ...RDY bits as 1 only where pp-qemu's model computes
    a status and Renode has none yet; never in a PLL's DPLLSTATUS, a stored
    register (USB EPSTATUS, the PCC's ISR) or an instance with a model of
    its own. On every device: the SAM D5x, SAM D2x, PIC32CK and PIC32CZ
    read their ready bits as the data sheets give them too (their
    oscillator models compute them, a plain register file stores them)."""
    from tools.pp_renode.platform import ready_stopgap
    generate("atsaml21-xpro-b", tmp_path)
    regs = tmp_path / "regs"
    assert _ready(regs / "oscctrl.txt", "STATUS") == 0          # PP_Oscctrl
    assert _ready(regs / "oscctrl.txt", "DPLLSTATUS") == 0
    assert _ready(regs / "osc32kctrl.txt", "STATUS") == 0       # PP_Osc32kctrl
    assert _ready(regs / "supc.txt", "STATUS") == 0             # PP_Supc
    assert _ready(regs / "usb.txt", "DEVICE_ENDPOINT[0].EPSTATUS") == 0
    for board, table, reg in (("atsame54-xpro", "oscctrl", "STATUS"),     # PP_Oscctrl5x
                              ("atsame54-xpro", "pcc", "ISR"),            # stored
                              ("atsamd21-xpro", "sysctrl", "PCLKSR"),     # PP_Sysctrl
                              ("ev33a17a", "supc", "STATUS"),             # PP_Pic32cSupc
                              ("ev33a17a", "usb", "DEVICE_ENDPOINT[0].EPSTATUS"),
                              ("ev51s73a", "oscctrl", "STATUS")):         # PP_Pic32cOscctrl
        generate(board, tmp_path / board)
        assert _ready(tmp_path / board / "regs" / f"{table}.txt", reg) == 0, (board, reg)
    status = {"name": "STATUS", "access": "R", "flags": ["DYNAMIC", "READ_ONLY"],
              "fields": [{"name": "XOSCRDY", "mask": 1}, {"name": "DFLLRDY", "mask": 0x100},
                         {"name": "RXRDY", "mask": 0x10}]}
    assert ready_stopgap(status) == 0x101                        # no model yet
    assert ready_stopgap(dict(status, name="DPLLSTATUS")) == 0
    assert ready_stopgap(dict(status, flags=["READ_ONLY"])) == 0  # stored


def _w(size: str, addr: int, v: int) -> str:
    return f"sysbus Write{size} {addr:#x} {v:#x}"


def _r(size: str, addr: int) -> str:
    return f"sysbus Read{size} {addr:#x}"


def _reads(out: list[str]) -> list[int]:
    return [int(o, 16) for o in out if o.startswith("0x")]


def test_l22_oscillators_and_clock_tree():
    """SAM L22: OSC16M feeds GCLK0 from reset (4 MHz); FDPLL96M locks on its
    GCLK reference (DPLLSTATUS, STATUS.DPLLLCKR, the INTFLAG edge) and runs
    at 4 MHz * (LDR + 1), the source GENCTRL.SRC 7 selects on this chip."""
    from tools.pp_renode.session import monitor
    _renode()
    dev = _device("atsaml22-xpro-b")
    gclk = _inst(dev, "GCLK")["base"]
    dpllstatus, _ = _reg(dev, "OSCCTRL", "DPLLSTATUS")
    status, smask = _reg(dev, "OSCCTRL", "STATUS")
    intflag, _ = _reg(dev, "OSCCTRL", "INTFLAG")
    ctrla, _ = _reg(dev, "OSCCTRL", "DPLLCTRLA")
    ctrlb, _ = _reg(dev, "OSCCTRL", "DPLLCTRLB")
    ratio, _ = _reg(dev, "OSCCTRL", "DPLLRATIO")
    out = monitor("atsaml22-xpro-b", [
        "gclk ChannelPeriod 1",                       # GCLK_ID_FDPLL: off
        _w("DoubleWord", gclk + 0x80 + 4, 0x40),      # PCHCTRL1: GEN0, CHEN
        "gclk ChannelPeriod 1",                       # OSC16M, 4 MHz
        _r("Byte", dpllstatus),
        _w("DoubleWord", ctrlb, 0x20),                # REFCLK GCLK
        _w("DoubleWord", ratio, 11),                  # LDR 11
        _w("Byte", ctrla, 0x02),                      # ENABLE
        _r("Byte", dpllstatus),
        _r("DoubleWord", status),
        _r("DoubleWord", intflag),
        _w("DoubleWord", gclk + 0x24, 0x107),         # GEN1: SRC 7, GENEN
        _w("DoubleWord", gclk + 0x80 + 8, 0x41),      # PCHCTRL2: GEN1
        "gclk ChannelPeriod 2",
    ])
    reads = _reads(out)
    hz = [round(1e9 * 2**32 / v) if v else 0 for v in (reads[0], reads[1], reads[6])]
    assert hz == [0, 4_000_000, 48_000_000], out
    assert reads[2] == 0 and reads[3] == 3, out           # LOCK | CLKRDY
    want = smask["DPLLLCKR"] | smask["OSC16MRDY"] | smask["DFLLRDY"]
    assert reads[4] & want == want, out
    assert reads[5] & smask["DPLLLCKR"], out               # the rising edge


def test_l2x_system_controllers():
    """SAM L21: PM.PLCFG raises PLRDY (the firmware waits for it); SUPC:
    B33SRDY reads 0 from reset and 1 after the first BOD33 write, VREGRDY
    and VCORERDY always."""
    from tools.pp_renode.session import monitor
    _renode()
    dev = _device("atsaml21-xpro-b")
    plcfg, _ = _reg(dev, "PM", "PLCFG")
    pmflag, pm = _reg(dev, "PM", "INTFLAG")
    bod33, _ = _reg(dev, "SUPC", "BOD33")
    status, st = _reg(dev, "SUPC", "STATUS")
    out = monitor("atsaml21-xpro-b", [
        _r("Byte", pmflag), _w("Byte", plcfg, 2), _r("Byte", pmflag),
        _r("Byte", plcfg),
        _r("DoubleWord", status), _w("DoubleWord", bod33, 0),
        _r("DoubleWord", status)])
    reads = _reads(out)
    assert reads[0] & pm["PLRDY"] == 0 and reads[1] & pm["PLRDY"], out
    assert reads[2] == 2, out
    ready = st["VREGRDY"] | st["VCORERDY"]
    assert reads[3] & ready == ready and not reads[3] & st["B33SRDY"], out
    assert reads[4] & st["B33SRDY"], out


def test_systick_at_the_cpu_clock():
    """PP_Mclk: SysTick counts the CPU clock, GCLK generator 0 / CPUDIV, as
    QEMU's armv7m cpuclk (SAM L22: OSC16M at 16 MHz, then CPUDIV 2), not
    Renode's fixed rate; a reserved CPUDIV is ignored and CKRDY sets."""
    from tools.pp_renode.session import monitor
    _renode()
    dev = _device("atsaml22-xpro-b")
    osc16m, f = _reg(dev, "OSCCTRL", "OSC16MCTRL")
    cpudiv, _ = _reg(dev, "MCLK", "CPUDIV")
    flag, m = _reg(dev, "MCLK", "INTFLAG")
    fsel = 3 << (f["FSEL"] & -f["FSEL"]).bit_length() - 1
    out = monitor("atsaml22-xpro-b", [
        _w("Byte", osc16m, f["ENABLE"] | f["ONDEMAND"] | fsel),
        "nvic Frequency",
        _w("Byte", flag, 0xFF), _w("Byte", cpudiv, 2), "nvic Frequency",
        _w("Byte", cpudiv, 3), _r("Byte", cpudiv), _r("Byte", flag)])
    nums = [int(o.split()[-1], 0) for o in out if o.strip()]
    assert nums[:2] == [16_000_000, 8_000_000], out
    assert nums[2] == 2 and nums[3] & m["CKRDY"], out


def test_sercom_bench_properties():
    """PP_Sercom's spi-loopback (MOSI wired to MISO) and pace-tx (DRE low
    while the character is on the wire), pp-qemu's bench properties, on a
    SAM L22 SPI host with DIPO on another pad than DOPO's and no device."""
    from tools.pp_renode.session import monitor
    _renode()
    dev = _device("atsaml22-xpro-b")
    s0 = _inst(dev, "SERCOM0")
    base, ch = s0["base"], s0["gclk_core"]
    gclk = _inst(dev, "GCLK")["base"]
    spim = next(v for v in dev["ips"][s0["ip"]]["views"] if v["mode"] == "SPIM")
    off = {r["name"]: r["offset"] for r in spim["registers"]}
    data, flag = base + off["DATA"], base + off["INTFLAG"]
    out = monitor("atsaml22-xpro-b", [
        _w("DoubleWord", gclk + 0x80 + 4 * ch, 0x40),     # GEN0 (OSC16M)
        _w("DoubleWord", base + off["CTRLA"], 3 << 2),     # SPI host
        _w("DoubleWord", base + off["CTRLB"], 1 << 17),    # RXEN
        _w("DoubleWord", base + off["CTRLA"], 3 << 2 | 3 << 20 | 2),
        _w("Byte", data, 0x5A), _r("Byte", data),          # MISO undriven
        "sysbus.sercom0 SpiLoopback true",
        _w("Byte", data, 0xA5), _r("Byte", data),          # the wire
        _r("Byte", flag),
        "sysbus.sercom0 PaceTx true",
        _w("Byte", data, 0x11), _r("Byte", flag)])
    reads = _reads(out)
    assert reads[:2] == [0xFF, 0xA5], out
    assert reads[2] & 1 and not reads[3] & 1, out          # DRE, then busy


def _crc32(data: bytes, crc: int) -> int:
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = crc >> 1 ^ 0xEDB88320 if crc & 1 else crc >> 1
    return crc


def test_dsu_crc32():
    """PIC32CM JH01: DSU.CTRL.CRC over 64 bytes of SRAM (zeros at start),
    seeded by DATA, as pp-qemu's mchp_dsu_crc32(); an unmapped range sets
    STATUSA.BERR."""
    from tools.pp_renode.session import monitor
    _renode()
    dev = _device("ev81x90a")
    ctrl, c = _reg(dev, "DSU", "CTRL")
    statusa, s = _reg(dev, "DSU", "STATUSA")
    addr, _ = _reg(dev, "DSU", "ADDR")
    length, _ = _reg(dev, "DSU", "LENGTH")
    data, _ = _reg(dev, "DSU", "DATA")
    out = monitor("ev81x90a", [
        _w("DoubleWord", addr, 0x20000000), _w("DoubleWord", length, 64),
        _w("DoubleWord", data, 0xFFFFFFFF), _w("Byte", ctrl, c["CRC"]),
        _r("DoubleWord", data), _r("Byte", statusa),
        _w("Byte", statusa, 0xFF),                    # W1C
        _w("DoubleWord", addr, 0x10000000), _w("Byte", ctrl, c["CRC"]),
        _r("Byte", statusa)])
    reads = _reads(out)
    assert reads[0] == _crc32(bytes(64), 0xFFFFFFFF), out
    assert reads[1] & s["DONE"] and not reads[1] & s["BERR"], out
    assert reads[2] & s["BERR"] and reads[2] & s["DONE"], out


@pytest.mark.parametrize("board_id", sorted(GROUP))
def test_hello_on_renode(board_id):
    """hello.elf passes its checks on every board of the group (its UART is
    QEMU's, byte for byte, when run by hand: see the group's report)."""
    _renode()
    elf = BUILD / GROUP[board_id] / "hello.elf"
    if not elf.is_file():
        pytest.skip(f"hello.elf not built (make -C firmware/hello "
                    f"BOARD={GROUP[board_id]})")
    res = run(elf, board_id, seconds=3, timeout_s=300)
    assert res.firmware_exit == 0, res.uart + res.log[-2000:]
    assert "led0: blink 3/3" in res.uart, res.uart


# The boards test_pp_renode.py's blinky test does not cover
BLINKY = ["ev80d90a", "atsaml21-xpro-b", "atsaml22-xpro-b", "dm320111",
          "ev23m25a"]


@pytest.mark.parametrize("board_id", BLINKY)
def test_blinky_on_the_bench(board_id):
    """Blinky on a RenodeSession: LED0's pad toggles, the console says so,
    SW0 (driven low) counts a press."""
    from tools.pp_renode.session import RenodeSession, available
    _renode()
    elf = BUILD / GROUP[board_id] / "blinky.elf"
    if not elf.is_file():
        pytest.skip(f"blinky.elf not built (make -C firmware/hello "
                    f"BOARD={GROUP[board_id]})")
    board = json.loads((BOARDS / board_id / "board.json")
                       .read_text(encoding="utf-8"))
    assert available(board)
    led = board["leds"][0]["pin"]
    group, bit = led[1].lower(), int(led[2:])

    async def scenario():
        seen, uart = [], []

        def emit(m):
            if m["type"] == "levels" and group in m["levels"]:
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


def test_the_images_user_row(tmp_path):
    """generate(elf=): the image's NVM row words (Harmony's #pragma config)
    are in the rows and in the fuse-loaded reset values, as pp-qemu loads
    them before the reset (here: a WDT the user row enables, PER 9)."""
    from tools.pp_renode.platform import elf_nvm_words, merge_rows
    words = {0: 0x11223344}
    merge_rows(words, {1: b"\xAA\xBB", 6: b"\xCC"}, 0xFFFFFFFF)
    assert words == {0: 0x11BBAA44, 4: 0xFFCCFFFF}
    elf = Path.home() / ".pp" / "elves" / "sam_l21_xpro" / "rstc__rstc_reset_cause.elf"
    if not elf.is_file():
        pytest.skip("the SAM L21 fleet images are not built")
    # Its two .config_* sections
    assert elf_nvm_words(elf, 0x800000, 0x10000) == {0x4000: b"w\x06\x00\x94",
                                                     0x4004: b"\xbb\x00\xff\xff"}
    generate("atsaml21-xpro-b", tmp_path, elf=elf)
    # The fuse lines' first five fields ([e5x] adds where the fuse lives)
    fuses = [" ".join(l.split()[:5])
             for l in (tmp_path / "regs" / "wdt.txt").read_text().splitlines()
             if l.startswith("fuse ")]
    assert "fuse 0 1 0x2 0x2" in fuses and "fuse 1 1 0xF 0x9" in fuses, fuses


def _elf(path: Path, segments, sections) -> Path:
    """A little-endian ELF32 with @segments [(paddr, bytes)] as PT_LOAD
    program headers and @sections [(addr, bytes)] as PROGBITS, ALLOC section
    headers (none of a kind: no table of it, as an image made from a hex)."""
    import struct
    blobs = [b for _, b in segments] + [b for _, b in sections]
    data = bytearray(52)
    offs = []
    for b in blobs:
        offs.append(len(data))
        data += b
    phoff = len(data) if segments else 0
    for (addr, b), off in zip(segments, offs):
        data += struct.pack("<8I", 1, off, addr, addr, len(b), len(b), 7, 1)
    shoff = len(data) if sections else 0
    if sections:
        data += bytes(40)                                   # SHN_UNDEF
    for (addr, b), off in zip(sections, offs[len(segments):]):
        data += struct.pack("<10I", 0, 1, 3, addr, off, len(b), 0, 0, 1, 0)
    struct.pack_into("<4sBBBB8xHHIIIIIHHHHHH", data, 0, b"\x7fELF", 1, 1, 1, 0,
                     2, 40, 1, 0, phoff, shoff, 0, 52, 32, len(segments),
                     40, len(sections) + 1 if sections else 0, 0)
    path.write_bytes(bytes(data))
    return path


def test_one_fuse_reader(tmp_path):
    """elf_nvm_words(): what a programmer writes from the image, on every
    core. With section headers, each section's bytes, so the padding a
    segment has between two of them stays erased (a Harmony image's user row
    and BOCOR); without them (an image made from a hex file), its segments'
    bytes."""
    from tools.pp_renode.platform import elf_nvm_words
    row = b"\x77\x08\x00\x00"
    both = _elf(tmp_path / "both.elf", [(0x804000, row + bytes(8) + b"\x5a\xa5\x00\x00")],
                [(0x804000, row), (0x80400C, b"\x5a\xa5\x00\x00")])
    assert elf_nvm_words(both, 0x800000, 0x10000) == {0x4000: row,
                                                     0x400C: b"\x5a\xa5\x00\x00"}
    segs = _elf(tmp_path / "segs.elf", [(0x804000, row), (0x100, b"\x01")], [])
    assert elf_nvm_words(segs, 0x800000, 0x10000) == {0x4000: row}
    secs = _elf(tmp_path / "secs.elf", [], [(0x804004, row), (0x100, b"\x01")])
    assert elf_nvm_words(secs, 0x800000, 0x10000) == {0x4004: row}


def test_shared_lines_are_ored(tmp_path):
    """A line several instances share goes through a CombinedInput, as
    pp-qemu ORs them (the JH01's TC0 shares line 20)."""
    repl = generate("ev81x90a", tmp_path).repl.read_text(encoding="utf-8")
    assert "irq20: Miscellaneous.CombinedInput @ none\n    numberOfInputs: 2\n" \
        "    -> nvic@20" in repl
    assert "    IRQ -> irq20@0" in _block(repl, "tc0")


# Rows of the group's suites that Renode plays as QEMU does because of a
# model here: the WDT from the user row at power-on, the SAM L2x backup and
# off sleeps, the JH01's shared TC line, SysTick at the CPU clock
ROWS = [("sam_l21_xpro", "rstc__rstc_reset_cause"),
        ("sam_l22_xpro", "pm__pm_wakeup_rtc"),
        ("pic32cm_jh01_curiosity_pro", "tc__tc_timer_mode"),
        ("sam_l22_xpro", "systick__systick_periodic_timeout")]


@pytest.mark.parametrize("suite, row", ROWS)
def test_acceptance_rows_on_renode(suite, row):
    from tools.pp_accept import fleet
    _renode()
    elves = Path.home() / ".pp" / "elves" / suite
    if not (elves / f"{row}.elf").is_file():
        pytest.skip(f"{suite} images not built")
    res = fleet.one(ROOT / "acceptance" / f"{suite}.yaml", row, elves, "renode")
    assert res["state"] == "pass", res

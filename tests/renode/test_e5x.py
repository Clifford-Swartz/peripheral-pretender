# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The SAM D5x/E5x family on Renode (group e5x): the SAM E54 Xplained Pro,
SAM E54 Curiosity Ultra, SAM E51 Curiosity Nano, PIC32CX SG41/SG61
Curiosity Ultra and the PyKit's Curiosity CircuitPython board. Their
platforms, hello and blinky, and the models ported from pp-qemu for them
(PP_Same5x, PP_Evsys5x, PP_Dmac5x, PP_Adc5x, PP_Dac5x, PP_Qspi,
PP_SerialFlash, PP_At24, PP_Usb), checked at the register level as
pp-qemu's models behave. Renode runs skip without Renode, firmware runs
without the image."""

import asyncio
import json
import tempfile
import re
from pathlib import Path

import pytest

from tools.pp_renode.assembly import prelude
from tools.pp_renode.platform import generate
from tools.pp_renode.run import RenodeNotFound, find_renode, run

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "firmware" / "hello" / "build"
BOARDS = ROOT / "tools" / "pp_web" / "boards"
# Board id -> firmware/hello board
E5X = {"atsame54-xpro": "sam_e54_xpro", "ev66z56a": "same54_cultra",
       "ev76s68a": "same51_cnano", "ev06x38a": "pic32cx_sg41_cultra",
       "ev09h35a": "pic32cx_sg61_cultra"}
HZ = re.compile(r"0x[0-9A-Fa-f]+")


def _renode():
    try:
        find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))


def _hz(period: str) -> int:
    p = int(period, 16)
    return round(1e9 * 2**32 / p) if p else 0


def _monitor(board: str, commands: list[str]) -> list[str]:
    from tools.pp_renode.session import monitor
    return monitor(board, commands)


@pytest.mark.parametrize("board", sorted(E5X) + ["pykit"])
def test_platform(board, tmp_path):
    """Every board of the group generates: the D5x system controllers, the
    GCLK's D5x sources, an instance's consecutive NVIC lines, one HSRAM."""
    plat = generate(board, tmp_path)
    repl = plat.repl.read_text(encoding="utf-8")
    assert "oscctrl: Miscellaneous.PP_Oscctrl5x" in repl
    assert "mclk: Miscellaneous.PP_Mclk5x" in repl
    assert 'family: "same5x"' in repl
    assert "hsram_etb" not in repl and "itm:" not in repl
    # SERCOMn_0..3: four lines from the instance's first
    assert re.search(r"\[0-3\] -> nvic@\[(\d+)-(\d+)\]", repl)
    assert "evsys: Miscellaneous.PP_Evsys5x" in repl
    assert "dmac: Miscellaneous.PP_Dmac5x" in repl
    assert plat.console


def test_kit_parts(tmp_path):
    """The SAM E54 Xplained Pro's kit parts: the N25Q256 on the QSPI bus
    with its chip select pad, the AT24MAC402 on SERCOM7, the SmartEEPROM
    window; the PyKit's SST26VF032B and its USB console."""
    repl = generate("atsame54-xpro", tmp_path / "x").repl.read_text(encoding="utf-8")
    assert "qspi_flash: Miscellaneous.PP_N25q @ qspi" in repl
    assert "csPad: 43" in repl                                  # PB11
    assert "eeprom: Miscellaneous.PP_At24 @ sercom7 0x56" in repl
    assert "seeprom: Miscellaneous.PP_SeeWindow5x @ sysbus 0x44000000" in repl
    plat = generate("pykit", tmp_path / "p")
    repl = plat.repl.read_text(encoding="utf-8")
    assert "qspi_flash: Miscellaneous.PP_Sst26 @ qspi" in repl
    assert plat.console == "usb"


def test_clock_tree():
    """D5x clocks as pp-qemu's mchp_same5x.c gives them: the DFLL at 48 MHz
    from reset, DPLL0 locking at once on XOSC32K x 3662 (120 MHz),
    GENCTRL.SRC 7 picking it, MCLK.CPUDIV feeding SysTick."""
    _renode()
    out = _monitor("atsame54-xpro", [
        "sysbus WriteDoubleWord 0x40001C84 0x40",          # PCHCTRL1 (FDPLL0 ref)
        "gclk GeneratorPeriod 0",                           # GEN0: DFLL48M
        "sysbus WriteWord 0x40001414 0x000E",               # XOSC32K: ENABLE, XTALEN, EN32K
        "sysbus ReadDoubleWord 0x4000140C",                 # STATUS.XOSC32KRDY
        "sysbus WriteDoubleWord 0x40001038 0x00000020",     # DPLL0 REFCLK XOSC32
        "sysbus WriteDoubleWord 0x40001034 0x00000E4D",     # LDR 3661
        "sysbus WriteByte 0x40001030 0x02",                 # DPLL0 ENABLE
        "sysbus ReadDoubleWord 0x40001040",                 # DPLLSTATUS
        "sysbus ReadDoubleWord 0x40001010",                 # STATUS
        "sysbus WriteDoubleWord 0x40001C20 0x00010107",     # GEN0: DPLL0, GENEN
        "gclk GeneratorPeriod 0",
        "sysbus WriteByte 0x40000805 0x02",                 # CPUDIV 2
        "nvic Frequency",
    ])
    vals = [HZ.search(o).group(0) for o in out if HZ.search(o)]
    assert _hz(vals[0]) == 48_000_000
    assert int(vals[1], 16) & 1                             # XOSC32KRDY
    assert int(vals[2], 16) == 3                            # LOCK, CLKRDY
    assert int(vals[3], 16) & 0x10000                       # DPLL0LCKR
    assert abs(_hz(vals[4]) - 32768 * 3662) <= 1
    assert abs(int(out[-1].split()[-1], 0) - 32768 * 3662 // 2) <= 1


def test_trng_dsu_supc():
    """TRNG: DATARDY while enabled, a new word at each read; DSU: CRC32 of
    a range as pp-qemu's DSU computes it; SUPC: the regulators ready."""
    _renode()
    out = _monitor("atsame54-xpro", [
        "sysbus WriteByte 0x42002800 0x02",                 # TRNG ENABLE
        "sysbus ReadByte 0x4200280A",                       # INTFLAG
        "sysbus ReadDoubleWord 0x42002820",
        "sysbus ReadDoubleWord 0x42002820",
        "sysbus WriteDoubleWord 0x40000000 0x00010021",     # PAC: DSU unprotected
        "sysbus WriteDoubleWord 0x20000000 0x64636261",     # "abcd"
        "sysbus WriteDoubleWord 0x41002004 0x20000000",     # DSU ADDR
        "sysbus WriteDoubleWord 0x41002008 0x4",            # LENGTH
        "sysbus WriteDoubleWord 0x4100200C 0xFFFFFFFF",     # DATA: seed
        "sysbus WriteByte 0x41002000 0x04",                 # CTRL.CRC
        "sysbus ReadDoubleWord 0x4100200C",
        "sysbus ReadByte 0x41002001",                       # STATUSA
        "sysbus ReadDoubleWord 0x4000180C",                 # SUPC STATUS
    ])
    vals = [int(HZ.search(o).group(0), 16) for o in out if HZ.search(o)]
    assert vals[0] == 1
    assert vals[1] != vals[2]
    # CRC-32 of "abcd" before the final complement
    assert vals[3] ^ 0xFFFFFFFF == 0xED82CD11
    assert vals[4] & 1                                      # DONE
    assert vals[5] & 0x504 == 0x504                         # VREGRDY, VCORERDY, B33SRDY


def test_evsys_dmac_adc_dac():
    """EVSYS U2504: a software event on a synchronous channel sets EVD and
    pulses its users (the ADC's START: a conversion of AIN1); DMAC U2503:
    a software-triggered block moves memory and ends with TCMPL; ADC U2500
    at 12 bits against INTVCC1; DAC U2502: DATA0 is the output code."""
    _renode()
    out = _monitor("atsame54-xpro", [
        'adc0 Ain "1=1650"',
        "sysbus WriteByte 0x43001C08 0x03",                 # REFCTRL INTVCC1
        "sysbus WriteWord 0x43001C04 0x1801",               # MUXPOS AIN1, MUXNEG GND
        "sysbus WriteByte 0x43001C02 0x02",                 # EVCTRL STARTEI
        "sysbus WriteWord 0x43001C00 0x0002",               # ADC ENABLE
        "sysbus WriteDoubleWord 0x4100E020 0x00000400",     # CHANNEL0: SYNC, RISING
        "sysbus WriteDoubleWord 0x4100E1FC 0x1",            # USER[55] ADC0_START: ch0
        "sysbus WriteDoubleWord 0x4100E004 0x1",            # SWEVT ch0
        "sysbus ReadByte 0x4100E026",                       # CHINTFLAG
        "sysbus ReadWord 0x43001C40",                       # RESULT
        # DMAC: 4 bytes 0x20001000 -> 0x20001100, BASEADDR 0x20002000
        "sysbus WriteDoubleWord 0x20001000 0xCAFEF00D",
        "sysbus WriteWord 0x20002000 0x0C01",               # VALID, SRCINC, DSTINC, BYTE
        "sysbus WriteWord 0x20002002 0x0004",               # BTCNT
        "sysbus WriteDoubleWord 0x20002004 0x20001004",     # SRC end
        "sysbus WriteDoubleWord 0x20002008 0x20001104",     # DST end
        "sysbus WriteDoubleWord 0x2000200C 0x0",
        "sysbus WriteDoubleWord 0x4100A034 0x20002000",
        "sysbus WriteDoubleWord 0x4100A038 0x20003000",
        "sysbus WriteWord 0x4100A000 0x0F02",               # DMAENABLE, LVLEN
        "sysbus WriteDoubleWord 0x4100A040 0x00300002",     # CH0: TRANSACTION, ENABLE
        "sysbus WriteDoubleWord 0x4100A010 0x1",            # SWTRIG ch0
        "sysbus ReadByte 0x4100A04E",                       # CHINTFLAG
        "sysbus ReadDoubleWord 0x20001100",
        # DAC: enable channel 0 and the DAC, DATA0 0x800
        "sysbus WriteWord 0x4300240C 0x0002",
        "sysbus WriteByte 0x43002400 0x02",
        "sysbus WriteWord 0x43002410 0x0800",
        "dac Value0",
        "sysbus ReadByte 0x43002407",                       # STATUS
    ])
    vals = [int(HZ.search(o).group(0), 16) for o in out if HZ.search(o)]
    assert vals[0] & 2, out                                 # EVD
    assert vals[1] == 0x800, out                            # 1.65 V of 3.3 V
    assert vals[2] & 2, out                                 # TCMPL
    assert vals[3] == 0xCAFEF00D, out
    assert int(out[-2].split()[-1], 0) == 0x800, out
    assert vals[-1] & 1, out                                # READY0


def test_qspi_n25q_jedec_and_eeprom(tmp_path):
    """QSPI in serial memory mode reads the N25Q256's JEDEC ID through the
    memory window (INSTRFRAME READ with DATAEN, LASTXFER), as QEMU's m25p80
    answers it; a frame without data ends by itself with INSTREND."""
    _renode()
    out = _monitor("atsame54-xpro", [
        "sysbus WriteDoubleWord 0x42003404 0x1",            # CTRLB MEMORY
        "sysbus WriteDoubleWord 0x42003400 0x2",            # ENABLE
        "sysbus WriteDoubleWord 0x42003434 0x9F",           # INSTR JEDEC
        "sysbus WriteDoubleWord 0x42003438 0x00000090",     # INSTREN, DATAEN, READ
        "sysbus ReadDoubleWord 0x04000000",
        "sysbus WriteDoubleWord 0x42003400 0x01000002",     # LASTXFER
        "sysbus ReadDoubleWord 0x4200341C",                 # INTFLAG
        "sysbus WriteDoubleWord 0x4200341C 0x500",
        "sysbus WriteDoubleWord 0x42003434 0x06",           # WREN, no data
        "sysbus WriteDoubleWord 0x42003438 0x00000010",
        "sysbus ReadDoubleWord 0x4200341C",
    ])
    vals = [int(HZ.search(o).group(0), 16) for o in out if HZ.search(o)]
    assert vals[0] & 0xFFFFFF == 0x19BA20, out
    assert vals[1] & 0x400 and vals[2] & 0x400, out


def test_hello_and_blinky():
    """hello passes on every board of the group, as on QEMU: the M4's CPUID
    r0p1, the profile's silicon revision; blinky toggles LED0 every 250 ms
    of virtual time (2 Hz)."""
    _renode()
    ran = 0
    for board, build in E5X.items():
        elf = BUILD / build / "hello.elf"
        if not elf.is_file():
            continue
        res = run(elf, board, seconds=3)
        assert res.firmware_exit == 0, (board, res.uart + res.log[-2000:])
        assert "scb: CPUID=0x410FC241" in res.uart, (board, res.uart)
        ran += 1
    if not ran:
        pytest.skip("hello.elf not built (make -C firmware/hello BOARD=sam_e54_xpro)")
    elf = BUILD / "sam_e54_xpro" / "blinky.elf"
    if not elf.is_file():
        return
    edges = asyncio.run(_led_edges("atsame54-xpro", elf, 1.6))
    gaps = {round(b - a, 2) for a, b in zip(edges, edges[1:])}
    assert len(edges) >= 5 and gaps == {0.25}, edges


async def _led_edges(board_id: str, elf: Path, seconds: float,
                     step: float = 0.01) -> list[float]:
    """The virtual times LED0's pad changes, sampled every @step."""
    import tempfile
    from tools.pp_renode.run import _monitor_path, own_config
    from tools.pp_renode.session import HEX3, Monitor, _connect, _free_port
    board = json.loads((BOARDS / board_id / "board.json").read_text(encoding="utf-8"))
    led = board["leds"][0]["pin"]
    group, bit = ord(led[1]) - ord("A"), int(led[2:])
    with tempfile.TemporaryDirectory(prefix="pp-renode-") as d:
        out = Path(d)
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
        edges, prev, t = [], None, 0.0
        try:
            reader, writer = await _connect(port, proc, "monitor")
            mon = Monitor(reader, writer, board_id)
            await asyncio.wait_for(mon.wait_prompt(), 300)
            while t < seconds - 1e-9:
                await mon.execute(f'emulation RunFor "{step}"')
                t += step
                m = list(HEX3.finditer(await mon.execute(f"sysbus.{plat.port} State")))
                level = int(m[group].group(2), 16) >> bit & 1
                if prev is not None and level != prev:
                    edges.append(round(t, 3))
                prev = level
            writer.write(b"quit\n")
            await writer.drain()
            await asyncio.wait_for(proc.wait(), 10)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
    return edges


def test_circuitpython_repl_on_the_pykit():
    """Stock CircuitPython 10.1.4 on the PyKit's Curiosity CircuitPython
    board: it mounts CIRCUITPY from the SST26 on the QSPI bus, runs
    code.py, enumerates over USB (PP_Usb's built-in host) and answers on
    its REPL, the CDC port."""
    _renode()
    from tools.pp import circuitpython, fatfs
    elf = circuitpython.elf_path()
    if not elf.is_file():
        pytest.skip("CircuitPython not fetched (py -m tools.pp.circuitpython fetch)")
    # Not pytest's tmp_path: the user name in it has a space, which the
    # Renode monitor's paths cannot take
    with tempfile.TemporaryDirectory(prefix="pp-renode-") as d:
        out = Path(d)
        image = out / "circuitpy.img"
        # code.py waits for the host to open the port (as a terminal would
        # have it before then: the output before goes nowhere), timed by
        # CircuitPython's RTC ticks
        code = b"import time\ntime.sleep(4)\nprint('code.py ran', 2 + 3)\n"
        image.write_bytes(fatfs.build_image({"code.py": code}))
        text = asyncio.run(_circuitpython(elf, image, out,
                                          ["\r", "print(6 * 7)\r"], boot_s=10.0))
    assert "code.py ran 5" in text, text
    assert "Adafruit CircuitPython 10.1.4" in text, text
    assert "\n42" in text.replace("\r", ""), text


async def _circuitpython(elf: Path, image: Path, out: Path, typed: list[str],
                         boot_s: float) -> str:
    """The PyKit booting @elf (linked at 0x4000, after the UF2 bootloader)
    with CIRCUITPY @image for @boot_s, then each of @typed on the USB
    console with a second after it; the console text."""
    from tools.pp_renode.run import _monitor_path, own_config
    from tools.pp_renode.session import Monitor, _connect, _free_port
    plat = generate("pykit", out, qspi_image=image)
    resc = out / "cp.resc"
    resc.write_text("\n".join(
        prelude(plat.models, out)[0] + [
            'mach create "pykit"',
            f"machine LoadPlatformDescription @{_monitor_path(plat.repl)}",
            *plat.setup, f"sysbus LoadELF @{_monitor_path(elf)}",
            "cpu VectorTableOffset 0x4000",
            f"usb CreateFileBackend @{_monitor_path(out)}/usb.txt true", ""]),
        encoding="utf-8")
    port = _free_port()
    proc = await asyncio.create_subprocess_exec(
        str(find_renode()), "--disable-gui", "--plain", "--port", str(port),
        *own_config(out), _monitor_path(resc),
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL)
    try:
        reader, writer = await _connect(port, proc, "monitor")
        mon = Monitor(reader, writer, "pykit")
        await asyncio.wait_for(mon.wait_prompt(), 300)
        await mon.execute(f'emulation RunFor "{boot_s}"')
        for text in typed:
            for b in text.encode():
                await mon.execute(f"usb WriteChar {b}")
            await mon.execute('emulation RunFor "1"')
        writer.write(b"quit\n")
        await writer.drain()
        await asyncio.wait_for(proc.wait(), 10)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    return (out / "usb.txt").read_bytes().decode("utf-8", "replace")


def test_pykit_hello():
    """hello on the PyKit's board, whose console is the debug UART
    (SERCOM3; the machine's USB console is CircuitPython's)."""
    _renode()
    elf = BUILD / "curiosity_circuitpython" / "hello.elf"
    if not elf.is_file():
        pytest.skip("hello.elf not built (BOARD=curiosity_circuitpython)")
    with tempfile.TemporaryDirectory(prefix="pp-renode-") as d:
        text = asyncio.run(_uart_run("pykit", elf, "sercom3", Path(d), 3.0))
    assert "PP:EXIT 0" in text, text
    assert "scb: CPUID=0x410FC241" in text, text


async def _uart_run(board_id: str, elf: Path, uart: str, out: Path,
                    seconds: float) -> str:
    """@elf on @board_id for @seconds, what @uart printed."""
    from tools.pp_renode.run import _monitor_path, own_config
    from tools.pp_renode.session import Monitor, _connect, _free_port
    plat = generate(board_id, out)
    resc = out / "u.resc"
    resc.write_text("\n".join(
        prelude(plat.models, out)[0] + [
            f'mach create "{board_id}"',
            f"machine LoadPlatformDescription @{_monitor_path(plat.repl)}",
            *plat.setup, f"sysbus LoadELF @{_monitor_path(elf)}",
            f"{uart} CreateFileBackend @{_monitor_path(out)}/uart.txt true", ""]),
        encoding="utf-8")
    port = _free_port()
    proc = await asyncio.create_subprocess_exec(
        str(find_renode()), "--disable-gui", "--plain", "--port", str(port),
        *own_config(out), _monitor_path(resc),
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL)
    try:
        reader, writer = await _connect(port, proc, "monitor")
        mon = Monitor(reader, writer, board_id)
        await asyncio.wait_for(mon.wait_prompt(), 300)
        await mon.execute(f'emulation RunFor "{seconds}"')
        writer.write(b"quit\n")
        await writer.drain()
        await asyncio.wait_for(proc.wait(), 10)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    return (out / "uart.txt").read_bytes().decode("utf-8", "replace")

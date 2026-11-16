# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Probed pads (docs/research/twin-vs-instruments.md, findings 2 and 3).

A UART on a probed twin pad must look like the wire on silicon: every
frame bit by bit at the bit time BAUD and the clock give, so that a logic
analyzer's decoder (sigrok, or the small decoder in tools/instruments/
wire.py) reads the bytes the model sent; a BAUD the receiver does not
expect must garble them; and the recorder must send a probed pad's edges
singly however fast they come, while unprobed pads keep their PAD_BUSY
summary.
"""
import pytest

from tools.instruments import wire
from tools.pp import kits
from tools.pp.ports import free_port

ROOT = __import__("pathlib").Path(__file__).resolve().parents[2]

# (machine, ELF, TX pad, the recorder's UART, baud)
KITS = {
    # AVR64EA48 Curiosity Nano: USART1 TxD on PC0 (DS40002324 PORTMUX
    # USARTROUTEA default); BAUD 116 at CLK_PER 20 MHz / 6 (avr-hello)
    "avr64ea48": ("avr64ea48-cnano", "firmware/avr-hello/build/hello.elf",
                  "PC0", "USART1", 115200),
    # PIC32CM MC00 Curiosity Pro: SERCOM0 TxD on PA06 (PAD2, TXPO 1),
    # 48 MHz, BAUD 63019 (firmware/hello/boards/pic32cm_mc00_cpro)
    "mc00": ("pic32cm-mc00-cpro",
             "firmware/hello/build/pic32cm_mc00_cpro/hello.elf",
             "PA06", "SERCOM0", 115200),
    # SAM D20 Xplained Pro: SERCOM3 (U2201 1.x) TxD on PA24 (PAD2)
    "d20": ("samd20-xpro", "firmware/hello/build/sam_d20_xpro/hello.elf",
            "PA24", "SERCOM3", 115200),
    # SAM E70 Xplained Ultra: USART1 (6089) TXD1 on PB4, CD 81 at MCK 150 MHz
    "e70": ("same70-xult", "firmware/hello/build/sam_e70_xult/hello.elf",
            "PB4", "USART1", 115200),
    # SAM G55 Xplained Pro: FLEXCOM7's USART7 TXD on PA28; CD 54, FP 2 at
    # MCK = PLLA 3052 x the 32 kHz RC slow clock (the firmware never
    # switches to the crystal)
    "g55": ("samg55-xpro", "firmware/hello/build/sam_g55_xpro/hello.elf",
            "PA28", "USART7", 115200),
    # SAM9X75 Curiosity Pro: the DBGU's DTXD on PA27 (function A); CD 144
    # at MCK 266.67 MHz (the boot chain's)
    "9x75": ("sam9x75-cpro", "firmware/hello/build/sam_9x75_cpro/hello.elf",
             "PA27", "DBGU", 115200),
    # SAMA7G54 Curiosity Pro: FLEXCOM3 IO0 on PD16, PIO function F (the
    # PIO 11264's E..G); CD 108, FP 4 at MCK1 200 MHz
    "a7g54": ("sama7g54-cpro", "firmware/hello/build/sam_a7g54_cpro/hello.elf",
              "PD16", "FLEXCOM3", 115200),
    # SAMA7D65 Curiosity Pro: FLEXCOM6 IO0 on PD18, function B; CD 54,
    # FP 2 at MCK8 100 MHz
    "a7d65": ("sama7d65-cpro", "firmware/hello/build/sam_a7d65_cpro/hello.elf",
              "PD18", "FLEXCOM6", 115200),
    # PIC16 Curiosity Nanos: EUSARTn TX by PPS (the .PIC's ppsval, as the
    # data sheets give them in firmware/pic16-hello/boards), BRG16 and
    # BRGH, SPnBRG 68 at Fosc 32 MHz
    "pic16f18446": ("pic16f18446-cnano",
                    "firmware/pic16-hello/build/pic16f18446_cnano/hello.elf",
                    "RB4", "EUSART1", 115200),
    "pic16f15376": ("pic16f15376-cnano",
                    "firmware/pic16-hello/build/pic16f15376_cnano/hello.elf",
                    "RD0", "EUSART2", 115200),
    "pic16f17146": ("pic16f17146-cnano",
                    "firmware/pic16-hello/build/pic16f17146_cnano/hello.elf",
                    "RB7", "EUSART1", 115200),
    "pic16f18076": ("pic16f18076-cnano",
                    "firmware/pic16-hello/build/pic16f18076_cnano/hello.elf",
                    "RB4", "EUSART1", 115200),
    "pic16f15276": ("pic16f15276-cnano",
                    "firmware/pic16-hello/build/pic16f15276_cnano/hello.elf",
                    "RB0", "EUSART1", 115200),
    # PIC24 and dsPIC33C kits: UART1 TX on an RPn pin by RPORx (the EDC's
    # ppsval: 3, or 1 on the dsPIC33C), BRGH, UxBRG 7 at Fcy 4 MHz:
    # firmware/pic24-hello's console asks 115200 and gets 125000 baud
    # PIC24F Curiosity: RP6R on RB6. The EDC gave RB6 no RPn; the profile
    # puts RP6 back from DS50002244B Table 1 (docs/research/microchip-data.md)
    "pic24f-cur": ("pic24f-curiosity",
                   "firmware/pic24-hello/build/dm240004/hello.elf",
                   "RB6", "uart1", 125000),
    "pic24fj256": ("pic24fj256ga7-curiosity",
                   "firmware/pic24-hello/build/dm240016/hello.elf",
                   "RB0", "uart1", 125000),
    "dspic33mp": ("dspic33ck256mp508-curiosity",
                  "firmware/pic24-hello/build/dm330030/hello.elf",
                  "RD4", "uart1", 125000),
    "pic24fj64gu": ("pic24fj64gu205-cnano",
                    "firmware/pic24-hello/build/ev10k72a/hello.elf",
                    "RC9", "uart1", 125000),
    "dspic33mc": ("dspic33ck64mc105-cnano",
                  "firmware/pic24-hello/build/ev88g73a/hello.elf",
                  "RC10", "uart1", 125000),
    # PIC18F57Q43 Curiosity Nano: UART1 TX on RF0 by PPS, BRGS at Fosc
    # 64 MHz; U1BRG 137 (firmware/pic18-hello/console.c: 64 MHz / (4 *
    # 115200) - 1 in integers; its comment says 138)
    "pic18q43": ("pic18f57q43-cnano",
                 "firmware/pic18-hello/build/pic18f57q43_cnano/hello.elf",
                 "RF0", "UART1", 115200),
    # PIC18F47Q10 Curiosity HPC: EUSART1 TX on RC6, BRG16 BRGH, SP1BRG 137
    "pic18q10": ("pic18f47q10-curiosity-hpc",
                 "firmware/pic18-hello/build/pic18f47q10_hpc/hello.elf",
                 "RC6", "EUSART1", 115200),
    # PIC32MX470 Curiosity: UART1 TX on RPF0 (PF00) by RPF0R = 3 (the
    # EDC's ppsval in group 2), BRGH, U1BRG 103 at PBCLK 48 MHz
    # (firmware/pic32m-hello/console.c rounds 48 MHz / (4 * 115200) - 1)
    "pic32mx470": ("pic32mx470-curiosity",
                   "firmware/pic32m-hello/build/pic32mx470_curiosity/"
                   "hello.elf", "PF00", "UART1", 115200),
}

# The bit time each kit's registers give, in ns (data sheet formulas)
BIT_NS = {
    # f = 64 f_per / (16 BAUD): 16 * 116 / (64 * 3333333 Hz)
    "avr64ea48": 16 * 116 * 1e9 / (64 * 3333333),
    # f = f_ref / 16 * (1 - BAUD / 65536) (DS60001632H 30.6.2.3)
    "mc00": 16 * 65536 * 1e9 / (48e6 * (65536 - 63019)),
    "d20": 16 * 65536 * 1e9 / (48e6 * (65536 - 63019)),
    # f = MCK / (16 CD) (DS60001527J 46.6.1.2)
    "e70": 16 * 81 * 1e9 / 150e6,
    # MCK / (16 (CD + FP / 8)) (DS60001527J 46.6.1.2; G55: Atmel-11289)
    "g55": 16 * 54.25 * 1e9 / (32000 * 3052),
    "9x75": 16 * 144 * 1e9 / (800e6 / 3),
    "a7g54": 16 * 108.5 * 1e9 / 200e6,
    "a7d65": 16 * 54.25 * 1e9 / 100e6,
    # Fosc / (4 (SPBRG + 1)) (DS40001985B, EUSART baud rate formulas)
    **{k: 4 * 69 * 1e9 / 32e6 for k in ("pic16f18446", "pic16f15376",
                                         "pic16f17146", "pic16f18076",
                                         "pic16f15276")},
    # Fcy / (4 (UxBRG + 1)) (DS70000582E, BRGH)
    **{k: 4 * 8 * 1e9 / 4e6 for k in ("pic24f-cur", "pic24fj256",
                                       "dspic33mp", "pic24fj64gu",
                                       "dspic33mc")},
    # Fosc / (4 (BRG + 1)) (DS40002147H 34.4, DS40002043F Table 29-3)
    "pic18q43": 4 * 138 * 1e9 / 64e6,
    "pic18q10": 4 * 138 * 1e9 / 64e6,
    # PBCLK / (4 (UxBRG + 1)) (DS60001107H Equation 21-2)
    "pic32mx470": 4 * 104 * 1e9 / 48e6,
}


# The PIC16 target takes a timer up to about 80 ns (a few 125 ns
# instructions' worth of icount) late, so its edges scatter more and their
# least-squares bit time comes within a few ns rather than one
BIT_TOL = {k: 8 for k in ("pic16f18446", "pic16f15376", "pic16f17146",
                          "pic16f18076", "pic16f15276")}

# Kits whose firmware's clock assumption the chip does not meet
SLOW = {"g55": 32768 / 32000}


def _kit(kit_qemu, name):
    machine, elf, pad, src, baud = KITS[name]
    elf = ROOT / elf
    if not elf.exists():
        pytest.skip(f"{elf.relative_to(ROOT)} not built")
    _, machines = kit_qemu(machine)
    board = kits.find(machine)
    qemu_name = board["kit"]["qemu"] if board else machine
    if qemu_name not in machines:
        pytest.skip(f"QEMU has no {qemu_name} machine")
    return machine, elf, pad, src, baud


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    """One probed run of each kit, shared by the tests (QEMU is slow)."""
    cache = {}

    def run(kit_qemu, name, probes=None, **kw):
        machine, elf, pad, src, baud = _kit(kit_qemu, name)
        probes = probes or [pad]
        key = (name, tuple(probes))
        if key not in cache:
            cache[key] = wire.run_probed(
                elf, machine, probes,
                workdir=tmp_path_factory.mktemp(f"{name}-{'-'.join(probes)}"),
                **kw)
        return cache[key]
    return run


@pytest.mark.parametrize("name", sorted(KITS))
def test_probed_uart_decodes_to_the_models_bytes(kit_qemu, runs, name):
    machine, elf, pad, src, baud = _kit(kit_qemu, name)
    run = runs(kit_qemu, name)
    model = run.uart_tx(src)
    p = run.pad(pad)
    assert len(model) > 100, f"{src} sent {len(model)} characters"
    assert not p["busy"], "a probed pad was summarised"
    decoded = wire.uart_decode(p["edges"], p["level"], baud,
                               t_end=run.store.now)
    got = bytes(c.value for c in decoded)
    assert all(c.framing_ok for c in decoded)
    # The run stops at "PP:EXIT": the last character may be on the wire yet
    assert got == model[:len(got)] and len(model) - len(got) <= 1
    # Bit time: 1/baud as BAUD and the clock round it, to the nanosecond
    measured = wire.bit_period_ns(p["edges"], 1e9 / baud)
    assert measured == pytest.approx(BIT_NS[name], abs=BIT_TOL.get(name, 1))
    # Near 1/baud, but for the G55 firmware: its CD and FP assume PLLA x3052
    # of the 32.768 kHz crystal, and it never switches SLCK from the 32 kHz
    # RC (ATDF CHIP_FREQ_SLCK_RC), so its line runs 2.4 % slow
    assert measured == pytest.approx(1e9 / baud * SLOW.get(name, 1),
                                     rel=0.01)


@pytest.mark.parametrize("name", ["avr64ea48", "mc00"])
def test_probed_uart_decodes_in_sigrok(kit_qemu, runs, tmp_path, name):
    sigrok = wire.sigrok_cli()
    if sigrok is None:
        pytest.skip("sigrok-cli not installed (or it does not run)")
    machine, elf, pad, src, baud = _kit(kit_qemu, name)
    run = runs(kit_qemu, name)
    p = run.pad(pad)
    # 100 ns samples resolve a 8.7 us bit to about 1 %
    vcd = wire.write_vcd(tmp_path / "tx.vcd", p["edges"], p["level"],
                         run.store.now, timescale_ns=100)
    got = wire.sigrok_uart(vcd, baud, sigrok)
    model = run.uart_tx(src)
    assert len(got) > 100
    assert got == model[:len(got)] and len(model) - len(got) <= 1


# AVR64EA48 USART1 (DS40002324, USART register summary): CTRLB at +6,
# BAUD at +8; the data space is at 0x800000 for the debugger
USART1 = 0x800820
TXEN = 0x40


def _avr_symbol(elf, name):
    elftools = pytest.importorskip("elftools.elf.elffile")
    with open(elf, "rb") as f:
        sym = elftools.ELFFile(f).get_section_by_name(".symtab")
        return sym.get_symbol_by_name(name)[0]["st_value"]


def test_wrong_baud_garbles_the_line(kit_qemu, tmp_path):
    """A BAUD the receiver does not expect: firmware sets 115200 baud, a
    debugger then writes BAUD for 95.9 kbaud before the first character.
    A receiver at 115200 reads garbage; one at the rate BAUD gives reads
    the model's characters."""
    machine, elf, pad, src, baud = _kit(kit_qemu, "avr64ea48")
    main = _avr_symbol(elf, "main")
    wrong = 139                 # 64 * 3333333 / (16 * 139) = 95923 baud
    sessions = []

    def poke(port):
        gdb = wire.GdbRemote(port)
        sessions.append(gdb)
        assert gdb.cmd(f"Z0,{main:x},2") == "OK"
        assert gdb.cmd("c").startswith(("T", "S"))
        assert gdb.cmd(f"z0,{main:x},2") == "OK"
        # uart_init writes BAUD, then CTRLB.TXEN: step until it has
        for _ in range(2000):
            if gdb.read(USART1 + 6, 1)[0] & TXEN:
                break
            gdb.cmd("s")
        else:
            pytest.fail("uart_init never set TXEN")
        assert gdb.read(USART1 + 8, 2) == bytes([116, 0])
        gdb.write(USART1 + 8, bytes([wrong, 0]))
        gdb.resume()

    run = wire.run_probed(elf, machine, [pad], workdir=tmp_path,
                          gdb_port=free_port(), before_run=poke)
    for gdb in sessions:
        gdb.close()
    model = run.uart_tx(src)
    p = run.pad(pad)
    actual = 64 * 3333333 / (16 * wrong)
    at_actual = bytes(c.value for c in wire.uart_decode(
        p["edges"], p["level"], actual, t_end=run.store.now))
    expected = wire.uart_decode(p["edges"], p["level"], baud,
                                t_end=run.store.now)
    at_expected = bytes(c.value for c in expected)
    assert len(model) > 100
    assert at_actual == model[:len(at_actual)] and \
        len(model) - len(at_actual) <= 1
    assert at_expected != model[:len(at_expected)]
    assert sum(c.value == m for c, m in zip(expected, model)) < len(model) / 4
    assert any(not c.framing_ok for c in expected)
    measured = wire.bit_period_ns(p["edges"], 1e9 / actual)
    assert measured == pytest.approx(16 * wrong * 1e9 / (64 * 3333333), abs=1)


def _max_edges_per_ms(edges):
    import bisect
    ts = [t for t, _ in edges]
    return max((bisect.bisect_left(ts, t + 1_000_000) - i
                for i, t in enumerate(ts)), default=0)


@pytest.mark.parametrize("name,other", [("avr64ea48", "PC4"),
                                        ("mc00", "PA04")])
def test_recorder_lifts_the_burst_limit_on_probed_pads(kit_qemu, runs, name,
                                                       other):
    """The recorder summarises a pad above 64 edges a millisecond as
    PAD_BUSY. A probed pad's edges all come singly. Probing @other, a pad
    the same UART could be routed to, makes the model draw its frames on
    its routed TX pad too, which is then not probed and is summarised."""
    machine, elf, pad, src, baud = _kit(kit_qemu, name)
    probed = runs(kit_qemu, name)
    p = probed.pad(pad)
    assert _max_edges_per_ms(p["edges"]) > 64
    assert probed.busy_records(pad) == 0 and not p["busy"]

    near = runs(kit_qemu, name, probes=[other])
    assert near.busy_records(pad) > 0
    q = near.pad(pad)
    assert q["busy"]
    assert len(q["edges"]) < len(p["edges"])


def test_probed_spi_decodes_to_the_models_bytes(kit_qemu, tmp_path):
    """The OLED C Click demo on the MC00 Curiosity Pro: SERCOM1 as SPI host
    (DOPO 1: MOSI on PA18, SCK on PA19; mode 0, MSB first; BAUD 2 at
    48 MHz: 8 MHz SCK). The bytes a device reads off the probed pads are
    the ones the model sent, and SCK runs at f_ref / (2 (BAUD + 1))."""
    from tools.pp import trace
    machine = "pic32cm-mc00-cpro"
    elf = ROOT / "firmware/hello/build/pic32cm_mc00_cpro/oledc.elf"
    if not elf.exists():
        pytest.skip(f"{elf.relative_to(ROOT)} not built")
    kit_qemu(machine)
    run = wire.run_probed(elf, machine, ["PA18", "PA19"], until=b"\0never",
                          timeout_s=2.0, workdir=tmp_path)
    sck, mosi = run.pad("PA19"), run.pad("PA18")
    assert not sck["busy"] and not mosi["busy"]
    w = run.store.window(run.store.start, run.store.now)
    model = [r[3] for r in w.of(run.store.source("SERCOM1"), (trace.SPI,))]
    got = [v for _, v in wire.spi_decode(sck["edges"], sck["level"],
                                         mosi["edges"], mosi["level"])]
    assert len(got) > 1000
    assert got == model[:len(got)] and len(model) - len(got) <= 1
    # A clock period is two half bits of (BAUD + 1) / f_ref = 62.5 ns
    rises = [t for t, v in sck["edges"] if v == 1]
    periods = [b - a for a, b in zip(rises, rises[1:]) if b - a < 200]
    assert sum(periods) / len(periods) == pytest.approx(125, abs=1)


def test_avr_la_usart_frames_follow_ctrld(kit_qemu, tmp_path):
    """The AVR LA USART (uart_autobd_avr_v5) keeps the frame in CTRLD,
    whose reset value is 0x00: CHSIZE 0, 5-bit characters (AVR32LA32 ATDF:
    initval 0x00, USART_CHSIZE 0 "5 bit"). avr-hello's console never sets
    it, so its frames carry the low 5 bits of each character: what a
    receiver at 115200 8N1 reads as garbage. The bit time is the AVR Dx/Ex
    fractional generator's, 64 f_per / (S BAUD) (DS40002684 25.3.2.2.1):
    BAUD 116 at 20 MHz / 6."""
    machine = "avr32la32-cnano"
    elf = ROOT / "firmware/avr-hello/build/avr32la32_cnano/hello.elf"
    if not elf.exists():
        pytest.skip(f"{elf.relative_to(ROOT)} not built")
    kit_qemu(machine)
    run = wire.run_probed(elf, machine, ["PC1"], workdir=tmp_path)
    model = run.uart_tx("USART0")
    p = run.pad("PC1")
    got = wire.uart_decode(p["edges"], p["level"], 115200, data_bits=5,
                           t_end=run.store.now)
    assert len(model) > 100
    assert all(c.framing_ok for c in got)
    assert bytes(c.value for c in got) == bytes(b & 0x1F
                                               for b in model[:len(got)])
    assert len(model) - len(got) <= 1
    measured = wire.bit_period_ns(p["edges"], 1e9 / 115200)
    assert measured == pytest.approx(16 * 116 * 1e9 / (64 * 3333333), abs=1)


def test_avr_probed_spi_decodes_to_the_models_bytes(kit_qemu, tmp_path):
    """The 8x8 G Click demo on the AVR64EA48 Nano (mikroBUS 1 of a Nano
    Base): SPI0 host, MOSI on PA4 and SCK on PA6 (PORTMUX default), mode 0,
    MSB first, PRESC DIV4 at CLK_PER 20 MHz / 6: a 1.2 us SCK period
    (DS40002324, SPI)."""
    from tools.pp import trace
    machine = "avr64ea48-cnano,mb1=8x8g"
    elf = ROOT / "firmware/avr-hello/build/matrix.elf"
    if not elf.exists():
        pytest.skip(f"{elf.relative_to(ROOT)} not built")
    kit_qemu(machine)
    run = wire.run_probed(elf, machine, ["PA4", "PA6"], until=b"\0never",
                          timeout_s=2.0, workdir=tmp_path)
    sck, mosi = run.pad("PA6"), run.pad("PA4")
    assert not sck["busy"] and not mosi["busy"]
    w = run.store.window(run.store.start, run.store.now)
    model = [r[3] for r in w.of(run.store.source("SPI0"), (trace.SPI,))]
    got = [v for _, v in wire.spi_decode(sck["edges"], sck["level"],
                                         mosi["edges"], mosi["level"])]
    assert len(got) > 1000
    assert got == model[:len(got)] and len(model) - len(got) <= 1
    rises = [t for t, v in sck["edges"] if v == 1]
    periods = [b - a for a, b in zip(rises, rises[1:]) if b - a < 5000]
    assert sum(periods) / len(periods) == pytest.approx(4e9 / 3333333, abs=1)


def _i2c_model(run, source):
    """The recorder's view of an I2C host: the bytes of each transaction
    (address and R/W first) and the device's ACKs of what the host sent"""
    from tools.pp import trace
    w = run.store.window(run.store.start, run.store.now)
    out = []
    for r in w.of(run.store.source(source),
                  (trace.I2C_START, trace.I2C_BYTE, trace.I2C_STOP)):
        kind, a, b = r[1], r[3], r[4]
        if kind == trace.I2C_START:
            out.append(["S", (a << 1 | (b & 1), not b & 2)])
        elif kind == trace.I2C_BYTE and out:
            out[-1].append((a, None if b & 2 else not b & 1))
        elif kind == trace.I2C_STOP and out:
            out[-1].append("P")
    return out


def _i2c_wire(events):
    """i2c_decode()'s events as transactions, as _i2c_model() has them"""
    out = []
    for e in events:
        if e[0] == "S":
            out.append(["S"])
        elif e[0] == "P":
            if out:
                out[-1].append("P")
        elif out:
            out[-1].append((e[0], e[1]))
    return out


def test_probed_i2c_decodes_to_the_models_transfers(kit_qemu, tmp_path):
    """The Thermo 8 Click (MCP9808 at 0x18) on EXT1 of the MC00 Curiosity
    Pro: SERCOM2 as I2C host, SDA on PA12 (PAD[0]), SCL on PA13 (PAD[1]),
    BAUD 235 at 48 MHz. Every START, address, byte, ACK and STOP a device
    reads off the probed pads is the transfer the model made; SCL is low
    for BAUD + 5 GCLK cycles and high for BAUD + 5 (DS60001632H, I2C Host
    Clock Generation, T_RISE 0): a 10 us period."""
    machine = "pic32cm-mc00-cpro,ext1=thermo8"
    elf = ROOT / "firmware/hello/build/pic32cm_mc00_cpro/thermo.elf"
    if not elf.exists():
        pytest.skip(f"{elf.relative_to(ROOT)} not built")
    kit_qemu(machine)
    run = wire.run_probed(elf, machine, ["PA12", "PA13"], until=b"\0never",
                          timeout_s=2.0, workdir=tmp_path)
    sda, scl = run.pad("PA12"), run.pad("PA13")
    assert not sda["busy"] and not scl["busy"]
    events = wire.i2c_decode(scl["edges"], scl["level"], sda["edges"],
                             sda["level"])
    got = _i2c_wire(events)
    model = _i2c_model(run, "SERCOM2")
    assert len(got) > 5
    # The run may stop inside a transaction: compare the complete ones
    done = [t for t in got if t[-1] == "P"]
    assert len(done) >= len(got) - 1
    for g, m in zip(done, model):
        assert [x if x in ("S", "P") else x[0] for x in g] == \
               [x if x in ("S", "P") else x[0] for x in m]
        # The device's ACKs; the host's (None in the model) as drawn
        assert all(gx[1] == mx[1] for gx, mx in zip(g, m)
                   if gx not in ("S", "P") and mx[1] is not None)
    # Within a byte SCL rises once a period; between operations the host
    # holds SCL low as long as the firmware takes. The usual interval is
    # the period, to the 16 ns an instruction takes (-icount shift=4)
    rises = [t for t, v in scl["edges"] if v == 1]
    periods = sorted(b - a for a, b in zip(rises, rises[1:]))
    assert periods[len(periods) // 2] == pytest.approx(480e9 / 48e6,
                                                       abs=16)


def test_avr_probed_twi_decodes_to_the_models_transfers(kit_qemu, tmp_path):
    """firmware/avr-hello/twi.c on the AVR64EA48 Nano with a Thermo 8 Click
    in mikroBUS 1: TWI0 as host, SDA on PA2 and SCL on PA3 (PORTMUX
    default), MBAUD 11 at CLK_PER 20 MHz / 6. The transfers off the probed
    pads are the model's; SCL is low and high MBAUD + 5 cycles each,
    f_SCL = f_CLK_PER / (10 + 2 MBAUD) (DS40002324, TWI): 9.6 us."""
    machine = "avr64ea48-cnano,mb1=thermo8"
    elf = ROOT / "firmware/avr-hello/build/twi.elf"
    if not elf.exists():
        pytest.skip(f"{elf.relative_to(ROOT)} not built")
    kit_qemu(machine)
    run = wire.run_probed(elf, machine, ["PA2", "PA3"], workdir=tmp_path)
    assert b"id=0x0054" in run.console
    sda, scl = run.pad("PA2"), run.pad("PA3")
    assert not sda["busy"] and not scl["busy"]
    got = _i2c_wire(wire.i2c_decode(scl["edges"], scl["level"],
                                    sda["edges"], sda["level"]))
    model = _i2c_model(run, "TWI0")
    assert len(got) >= 6

    def flat(ts):
        return [x if x in ("S", "P") else x[0] for t in ts for x in t]
    assert flat(got) == flat(model)[:len(flat(got))]
    rises = [t for t, v in scl["edges"] if v == 1]
    periods = sorted(b - a for a, b in zip(rises, rises[1:]))
    assert periods[len(periods) // 2] == pytest.approx(32 * 1e9 / 3333333,
                                                       abs=16)

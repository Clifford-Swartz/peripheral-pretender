# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Live multi-ISA firmware execution verification in MIT Renode 1.17.

Boots and executes real machine instructions across all 8 Microchip / Arm /
MIPS / AVR / PIC ISA families and 17 representative boards, asserting that the
CPU actually fetches, decodes, advances PC, computes register values, and
commits side effects into architectural SRAM/DDR.
"""

from __future__ import annotations

import re
import tempfile
from pathlib import Path

import pytest

from tools.pp_renode import host as renode_host
from tools.pp_renode import platform
from tools.pp_renode.host import Host
from tools.pp_renode.run import RenodeNotFound, _monitor_path, find_renode

_HEX_RE = re.compile(r"0x[0-9A-Fa-f]+")


def _parse_int(text: str) -> int:
    """Parse a Renode monitor scalar response (hex preferred, else decimal)."""
    m = _HEX_RE.search(text)
    if m:
        return int(m.group(0), 16)
    m_dec = re.search(r"-?\d+", text)
    if m_dec:
        return int(m_dec.group(0), 10)
    raise AssertionError(f"Could not parse integer from monitor output: {text!r}")


def _assert_clean(output: str, context: str) -> None:
    bad = [
        ln.strip()
        for ln in output.splitlines()
        if "There was an error executing command" in ln
        or "Exception" in ln
        or "[ERROR]" in ln
    ]
    assert not bad, f"{context} failed in Renode monitor: {bad[:5]}"


@pytest.fixture(scope="module")
def renode():
    """Reuse the shared module Renode Host from conftest (or start one)."""
    try:
        find_renode()
    except RenodeNotFound as exc:
        pytest.fail(f"MIT Renode 1.17 is required for live execution tests: {exc}")
    shared = renode_host.current()
    if shared is not None:
        if not shared.alive():
            shared.start()
        yield shared
        return
    h = Host()
    h.start()
    try:
        yield h
    finally:
        h.close()


def _load_board(h: Host, board_id: str, td: Path) -> platform.Platform:
    """Clear emulation, generate @board_id's platform, load .repl and setup."""
    plat = platform.generate(board_id, td / board_id)
    h.begin()
    out = []
    out.append(h.execute(f'mach create "{board_id}"'))
    out.append(h.execute(f"machine LoadPlatformDescription @{_monitor_path(plat.repl)}"))
    for cmd in plat.setup:
        out.append(h.execute(cmd))
    _assert_clean("\n".join(out), f"loading platform {board_id}")
    return plat


# ---------------------------------------------------------------------------
# 1-3. AVR8 (classic), AVR8_XMEGA, AVR8X (AVRxt)
# ---------------------------------------------------------------------------

def _avr_smoke_words(sram_data_addr: int) -> list[int]:
    """Assemble tiny AVR/AVRxt program computing R16=0x81, R17=0xA6 and
    storing both bytes to sram_data_addr / sram_data_addr+1, then RJMP ."""
    return [
        0xE50A,                     # 0x00: LDI R16, 0x5A
        0xE217,                     # 0x02: LDI R17, 0x27
        0x0F01,                     # 0x04: ADD R16, R17   -> R16 = 0x81
        0x2710,                     # 0x06: EOR R17, R16   -> R17 = 0xA6
        0x9300, sram_data_addr,     # 0x08: STS sram_data_addr, R16
        0x9310, sram_data_addr + 1, # 0x0C: STS sram_data_addr+1, R17
        0xCFFF,                     # 0x10: RJMP .
    ]


@pytest.mark.parametrize(
    "board_id,sram_data_addr",
    [
        pytest.param("arduino-uno-r3", 0x0100, id="avr8-atmega328p"),
        pytest.param("atxmega-a1u-xpro", 0x2000, id="avr8_xmega-atxmega128a1u"),
        pytest.param("arduino-nano-every", 0x2800, id="avr8x-atmega4809"),
    ],
)
def test_avr_families_execute_live(renode: Host, board_id: str, sram_data_addr: int):
    with tempfile.TemporaryDirectory(prefix="pp-isa-avr-") as td:
        _load_board(renode, board_id, Path(td))
        for i, word in enumerate(_avr_smoke_words(sram_data_addr)):
            _assert_clean(
                renode.execute(f"sysbus WriteWord 0x{i * 2:X} 0x{word:04X}"),
                f"{board_id} flash write",
            )
        _assert_clean(renode.execute("cpu Step 12"), f"{board_id} cpu Step")

        pc = _parse_int(renode.execute("cpu PC"))
        r16 = _parse_int(renode.execute("cpu GetRegister 16"))
        r17 = _parse_int(renode.execute("cpu GetRegister 17"))
        bus_sram = 0x800000 + sram_data_addr
        b0 = _parse_int(renode.execute(f"sysbus ReadByte 0x{bus_sram:X}"))
        b1 = _parse_int(renode.execute(f"sysbus ReadByte 0x{bus_sram + 1:X}"))

        assert pc == 0x10, f"{board_id}: expected PC=0x10 (RJMP .), got 0x{pc:X}"
        assert r16 == 0x81, f"{board_id}: expected R16=0x81, got 0x{r16:X}"
        assert r17 == 0xA6, f"{board_id}: expected R17=0xA6, got 0x{r17:X}"
        assert b0 == 0x81, f"{board_id}: expected SRAM[0x{bus_sram:X}]=0x81, got 0x{b0:X}"
        assert b1 == 0xA6, f"{board_id}: expected SRAM[0x{bus_sram + 1:X}]=0xA6, got 0x{b1:X}"


# ---------------------------------------------------------------------------
# 4. PIC24E, dsPIC33E, dsPIC30F (24-bit program words at 2 * P)
# ---------------------------------------------------------------------------

def _pic24_smoke_words(ram_data_addr: int) -> list[int]:
    """Assemble 24-bit PIC24/dsPIC instructions (verified via xc16-as):
    W0 = 0x1234 + 0x0456 = 0x168A, store W0 to [ram_data_addr], then BRA ."""
    return [
        0x212340,                              # P=0x00 (bus 0x00): MOV #0x1234, W0
        0x204561,                              # P=0x02 (bus 0x04): MOV #0x0456, W1
        0x400001,                              # P=0x04 (bus 0x08): ADD W0, W1, W0 -> 0x168A
        0x200002 | ((ram_data_addr & 0xFFFF) << 4),  # P=0x06 (bus 0x0C): MOV #ram_addr, W2
        0x780900,                              # P=0x08 (bus 0x10): MOV W0, [W2]
        0x37FFFF,                              # P=0x0A (bus 0x14): BRA .
    ]


@pytest.mark.parametrize(
    "board_id,ram_data_addr",
    [
        pytest.param("ma240020", 0x0810, id="pic24e-pic24ep512gu810"),
        pytest.param("ma330025-1", 0x1010, id="dspic33e-dspic33ep512mu810"),
        pytest.param("dm300014", 0x0810, id="dspic30f-dspic30f6014a"),
    ],
)
def test_pic24_dspic_families_execute_live(renode: Host, board_id: str, ram_data_addr: int):
    with tempfile.TemporaryDirectory(prefix="pp-isa-pic24-") as td:
        _load_board(renode, board_id, Path(td))
        for i, insn24 in enumerate(_pic24_smoke_words(ram_data_addr)):
            _assert_clean(
                renode.execute(f"sysbus WriteDoubleWord 0x{i * 4:X} 0x{insn24:08X}"),
                f"{board_id} flash write",
            )
        _assert_clean(renode.execute("cpu Step 10"), f"{board_id} cpu Step")

        pc = _parse_int(renode.execute("cpu PC"))
        w0 = _parse_int(renode.execute("cpu GetRegister 0"))
        w1 = _parse_int(renode.execute("cpu GetRegister 1"))
        w2 = _parse_int(renode.execute("cpu GetRegister 2"))
        bus_ram = 0x04000000 + ram_data_addr
        val = _parse_int(renode.execute(f"sysbus ReadWord 0x{bus_ram:X}"))

        assert pc == 0x14, f"{board_id}: expected bus PC=0x14 (BRA .), got 0x{pc:X}"
        assert w0 == 0x168A, f"{board_id}: expected W0=0x168A, got 0x{w0:X}"
        assert w1 == 0x0456, f"{board_id}: expected W1=0x0456, got 0x{w1:X}"
        assert w2 == ram_data_addr, f"{board_id}: expected W2=0x{ram_data_addr:X}, got 0x{w2:X}"
        assert val == 0x168A, f"{board_id}: expected RAM[0x{bus_ram:X}]=0x168A, got 0x{val:X}"


# ---------------------------------------------------------------------------
# 5. Arm Cortex-M33, Cortex-M23, Cortex-M4 (Thumb vector table + instructions)
# ---------------------------------------------------------------------------

def _thumb_smoke_image(vtor: int, init_sp: int, sram_target: int) -> list[tuple[int, int]]:
    """Return list of (addr, word32) holding a Cortex-M vector table + Thumb
    routine computing R0=0x000081A6, R1=0x27, storing R0 to sram_target, B ."""
    reset_vec = (vtor + 0x10) | 1
    halfwords = [
        0x205A,  # +0x10: MOVS R0, #0x5A
        0x2127,  # +0x12: MOVS R1, #0x27
        0x1840,  # +0x14: ADDS R0, R0, R1  -> 0x81
        0x0200,  # +0x16: LSLS R0, R0, #8  -> 0x8100
        0x30A6,  # +0x18: ADDS R0, #0xA6   -> 0x81A6
        0x4A01,  # +0x1A: LDR  R2, [PC, #4] (align(0x1E,4)+4 = 0x20)
        0x6010,  # +0x1C: STR  R0, [R2, #0]
        0xE7FE,  # +0x1E: B    .
    ]
    words = [
        (vtor + 0x00, init_sp),
        (vtor + 0x04, reset_vec),
        (vtor + 0x08, reset_vec),
        (vtor + 0x0C, reset_vec),
    ]
    for i in range(0, len(halfwords), 2):
        w = halfwords[i] | (halfwords[i + 1] << 16)
        words.append((vtor + 0x10 + i * 2, w))
    words.append((vtor + 0x20, sram_target))
    return words


@pytest.mark.parametrize(
    "board_id,vtor,init_sp,sram_target",
    [
        pytest.param("ev33v87a", 0x08000000, 0x20001000, 0x20000100, id="cortex-m33-pic32ck2051sg01064"),
        pytest.param("ev23z30a", 0x08000000, 0x20001000, 0x20000100, id="cortex-m23-pic32cm5112gc00048"),
        pytest.param("adafruit-feather-m4", 0x00000000, 0x20001000, 0x20000100, id="cortex-m4-atsamd51j19a"),
        pytest.param("mec172xevb-assy6906", 0x000C0000, 0x20001000, 0x20000100, id="cortex-m4-mec1723"),
    ],
)
def test_cortex_m_families_execute_live(
    renode: Host, board_id: str, vtor: int, init_sp: int, sram_target: int
):
    with tempfile.TemporaryDirectory(prefix="pp-isa-cm-") as td:
        _load_board(renode, board_id, Path(td))
        for addr, w in _thumb_smoke_image(vtor, init_sp, sram_target):
            _assert_clean(
                renode.execute(f"sysbus WriteDoubleWord 0x{addr:X} 0x{w:08X}"),
                f"{board_id} image write",
            )
        _assert_clean(renode.execute(f"cpu InitVectorTableOffset 0x{vtor:X}"), f"{board_id} InitVTOR")
        _assert_clean(renode.execute(f"cpu VectorTableOffset 0x{vtor:X}"), f"{board_id} VTOR")
        _assert_clean(renode.execute("cpu Reset"), f"{board_id} Reset")
        _assert_clean(renode.execute("cpu Step 12"), f"{board_id} cpu Step")

        pc = _parse_int(renode.execute("cpu PC"))
        sp = _parse_int(renode.execute("cpu SP"))
        r0 = _parse_int(renode.execute("cpu GetRegister 0"))
        r1 = _parse_int(renode.execute("cpu GetRegister 1"))
        r2 = _parse_int(renode.execute("cpu GetRegister 2"))
        val = _parse_int(renode.execute(f"sysbus ReadDoubleWord 0x{sram_target:X}"))

        assert sp == init_sp, f"{board_id}: expected SP=0x{init_sp:X} from vector table, got 0x{sp:X}"
        assert pc == vtor + 0x1E, f"{board_id}: expected PC=0x{vtor + 0x1E:X}, got 0x{pc:X}"
        assert r0 == 0x81A6, f"{board_id}: expected R0=0x81A6, got 0x{r0:X}"
        assert r1 == 0x27, f"{board_id}: expected R1=0x27, got 0x{r1:X}"
        assert r2 == sram_target, f"{board_id}: expected R2=0x{sram_target:X}, got 0x{r2:X}"
        assert val == 0x81A6, f"{board_id}: expected SRAM[0x{sram_target:X}]=0x81A6, got 0x{val:X}"


# ---------------------------------------------------------------------------
# 6. Arm Linux MPUs: Cortex-A7 (SAMA7G54), Cortex-A5 (SAMA5D36), ARM926EJ-S (SAM9X75)
# ---------------------------------------------------------------------------

def _arm32_smoke_words(data_target: int) -> list[int]:
    """Pure ARMv5TE-compatible ARM32 code (works on ARM926EJ-S, Cortex-A5, Cortex-A7):
    R0 = (0x5A + 0x27) | 0x4200 = 0x4281, STR R0 -> [data_target], B ."""
    return [
        0xE3A0005A,  # +0x00: MOV r0, #0x5A
        0xE3A01027,  # +0x04: MOV r1, #0x27
        0xE0800001,  # +0x08: ADD r0, r0, r1       -> 0x81
        0xE3800C42,  # +0x0C: ORR r0, r0, #0x4200  -> 0x4281
        0xE59F2004,  # +0x10: LDR r2, [pc, #4]     -> data_target at +0x1C
        0xE5820000,  # +0x14: STR r0, [r2, #0]
        0xEAFFFFFE,  # +0x18: B   .
        data_target, # +0x1C: .word data_target
    ]


@pytest.mark.parametrize(
    "board_id,code_base,data_target",
    [
        pytest.param("ev21h18a", 0x60001000, 0x60001100, id="cortex-a7-sama7g54"),
        pytest.param("atsama5d3-xpld", 0x20001000, 0x20001100, id="cortex-a5-atsama5d36"),
        pytest.param("ev31h43a", 0x20001000, 0x20001100, id="arm926ej-s-sam9x75"),
    ],
)
def test_arm_linux_mpus_execute_live(
    renode: Host, board_id: str, code_base: int, data_target: int
):
    with tempfile.TemporaryDirectory(prefix="pp-isa-mpu-") as td:
        _load_board(renode, board_id, Path(td))
        for i, w in enumerate(_arm32_smoke_words(data_target)):
            _assert_clean(
                renode.execute(f"sysbus WriteDoubleWord 0x{code_base + i * 4:X} 0x{w:08X}"),
                f"{board_id} DDR write",
            )
        _assert_clean(renode.execute(f"cpu PC 0x{code_base:X}"), f"{board_id} set PC")
        _assert_clean(renode.execute("cpu Step 12"), f"{board_id} cpu Step")

        pc = _parse_int(renode.execute("cpu PC"))
        r0 = _parse_int(renode.execute("cpu GetRegister 0"))
        r1 = _parse_int(renode.execute("cpu GetRegister 1"))
        r2 = _parse_int(renode.execute("cpu GetRegister 2"))
        val = _parse_int(renode.execute(f"sysbus ReadDoubleWord 0x{data_target:X}"))

        assert pc == code_base + 0x18, f"{board_id}: expected PC=0x{code_base + 0x18:X}, got 0x{pc:X}"
        assert r0 == 0x4281, f"{board_id}: expected R0=0x4281, got 0x{r0:X}"
        assert r1 == 0x27, f"{board_id}: expected R1=0x27, got 0x{r1:X}"
        assert r2 == data_target, f"{board_id}: expected R2=0x{data_target:X}, got 0x{r2:X}"
        assert val == 0x4281, f"{board_id}: expected DDR[0x{data_target:X}]=0x4281, got 0x{val:X}"


# ---------------------------------------------------------------------------
# 7. PIC32 MIPS32 (PIC32MZ + PIC32MX)
# ---------------------------------------------------------------------------

def _mips32_smoke_words(base_hi: int) -> list[int]:
    """MIPS32 boot-flash code computing $t0=0xCAFEBABE, $t1=0xCAFEBACE,
    storing $t1 to (base_hi<<16)+0x100, and spinning on BEQ $0,$0,-1."""
    return [
        0x40806000,            # 0xBFC00000: mtc0  $0, Status (clear ERL/BEV)
        0x00000000,            # 0xBFC00004: nop
        0x3C08CAFE,            # 0xBFC00008: lui   $t0, 0xCAFE
        0x3508BABE,            # 0xBFC0000C: ori   $t0, $t0, 0xBABE
        0x25090010,            # 0xBFC00010: addiu $t1, $t0, 0x0010 -> 0xCAFEBACE
        0x3C0A0000 | base_hi,  # 0xBFC00014: lui   $t2, base_hi
        0xAD490100,            # 0xBFC00018: sw    $t1, 0x0100($t2)
        0x1000FFFF,            # 0xBFC0001C: beq   $0, $0, -1
        0x00000000,            # 0xBFC00020: nop   (delay slot)
    ]


@pytest.mark.parametrize(
    "board_id,base_hi,phys_ram_target",
    [
        # PIC32MZ2048EFG100: ram @ physical 0x0 (KSEG1 0xA0000100 -> PA 0x00000100)
        pytest.param("digilent-chipkit-wifire", 0xA000, 0x00000100, id="mips32-pic32mz2048efg100"),
        # PIC32MX360F512L: ram @ 0xA0000000 (M4K FMT KUSEG 0x60000100 -> PA 0xA0000100)
        pytest.param("dm320001", 0x6000, 0xA0000100, id="mips32-pic32mx360f512l"),
    ],
)
def test_pic32_mips32_families_execute_live(
    renode: Host, board_id: str, base_hi: int, phys_ram_target: int
):
    with tempfile.TemporaryDirectory(prefix="pp-isa-mips-") as td:
        _load_board(renode, board_id, Path(td))
        for i, insn in enumerate(_mips32_smoke_words(base_hi)):
            _assert_clean(
                renode.execute(f"sysbus WriteDoubleWord 0x{0x1FC00000 + i * 4:X} 0x{insn:08X}"),
                f"{board_id} boot flash write",
            )
        _assert_clean(renode.execute("cpu PC 0xBFC00000"), f"{board_id} set boot PC")
        _assert_clean(renode.execute("cpu Step 12"), f"{board_id} cpu Step")

        pc = _parse_int(renode.execute("cpu PC"))
        t0 = _parse_int(renode.execute("cpu GetRegister 8"))
        t1 = _parse_int(renode.execute("cpu GetRegister 9"))
        val = _parse_int(renode.execute(f"sysbus ReadDoubleWord 0x{phys_ram_target:X}"))

        assert pc in (0xBFC0001C, 0xBFC00020), f"{board_id}: unexpected PC=0x{pc:X}"
        assert t0 == 0xCAFEBABE, f"{board_id}: expected $t0=0xCAFEBABE, got 0x{t0:X}"
        assert t1 == 0xCAFEBACE, f"{board_id}: expected $t1=0xCAFEBACE, got 0x{t1:X}"
        assert val == 0xCAFEBACE, (
            f"{board_id}: expected RAM[0x{phys_ram_target:X}]=0xCAFEBACE, got 0x{val:X}"
        )


# ---------------------------------------------------------------------------
# 8. PIC16 (14-bit enhanced mid-range) & PIC18 (16-bit PIC18v6)
# ---------------------------------------------------------------------------

def test_pic16_executes_live(renode: Host):
    """ev09z19a (PIC16F15244): 14-bit instructions (2 bytes/word at 0x0)."""
    board_id = "ev09z19a"
    program = [
        0x3035,  # 0x00: MOVLW 0x35
        0x3E24,  # 0x02: ADDLW 0x24 -> W = 0x59
        0x00F0,  # 0x04: MOVWF 0x70 (common RAM 0x70 = 0x59)
        0x3E11,  # 0x06: ADDLW 0x11 -> W = 0x6A
        0x00F1,  # 0x08: MOVWF 0x71 (common RAM 0x71 = 0x6A)
        0x33FF,  # 0x0A: BRA -1 (loop on self)
    ]
    with tempfile.TemporaryDirectory(prefix="pp-isa-pic16-") as td:
        _load_board(renode, board_id, Path(td))
        for i, word14 in enumerate(program):
            _assert_clean(
                renode.execute(f"sysbus WriteWord 0x{i * 2:X} 0x{word14:04X}"),
                f"{board_id} flash write",
            )
        _assert_clean(renode.execute("cpu Step 10"), f"{board_id} cpu Step")

        pc = _parse_int(renode.execute("cpu PC"))
        w = _parse_int(renode.execute("cpu W"))
        ram70 = _parse_int(renode.execute("sysbus ReadByte 0x10070"))
        ram71 = _parse_int(renode.execute("sysbus ReadByte 0x10071"))

        assert pc == 0x0A, f"{board_id}: expected PC=0x0A (BRA .), got 0x{pc:X}"
        assert w == 0x6A, f"{board_id}: expected W=0x6A, got 0x{w:X}"
        assert ram70 == 0x59, f"{board_id}: expected RAM[0x70]=0x59, got 0x{ram70:X}"
        assert ram71 == 0x6A, f"{board_id}: expected RAM[0x71]=0x6A, got 0x{ram71:X}"


def test_pic18_executes_live(renode: Host):
    """dm182030 (PIC18F57Q84): 16-bit instructions (2 bytes/word at 0x0),
    access bank GPRs mapped at 0x500 -> sysbus 0xC00500."""
    board_id = "dm182030"
    program = [
        0x0E35,  # 0x00: MOVLW 0x35
        0x0F24,  # 0x02: ADDLW 0x24 -> WREG = 0x59
        0x6E10,  # 0x04: MOVWF 0x10, ACCESS (0x510 -> bus 0xC00510)
        0x0AFF,  # 0x06: XORLW 0xFF -> WREG = 0xA6
        0x6E11,  # 0x08: MOVWF 0x11, ACCESS (0x511 -> bus 0xC00511)
        0xD7FF,  # 0x0A: BRA -1 (loop on self)
    ]
    with tempfile.TemporaryDirectory(prefix="pp-isa-pic18-") as td:
        _load_board(renode, board_id, Path(td))
        for i, word16 in enumerate(program):
            _assert_clean(
                renode.execute(f"sysbus WriteWord 0x{i * 2:X} 0x{word16:04X}"),
                f"{board_id} flash write",
            )
        _assert_clean(renode.execute("cpu Step 10"), f"{board_id} cpu Step")

        pc = _parse_int(renode.execute("cpu PC"))
        wreg = _parse_int(renode.execute("cpu WREG"))
        gpr10 = _parse_int(renode.execute("sysbus ReadByte 0xC00510"))
        gpr11 = _parse_int(renode.execute("sysbus ReadByte 0xC00511"))

        assert pc == 0x0A, f"{board_id}: expected PC=0x0A (BRA .), got 0x{pc:X}"
        assert wreg == 0xA6, f"{board_id}: expected WREG=0xA6, got 0x{wreg:X}"
        assert gpr10 == 0x59, f"{board_id}: expected GPR[0x510]=0x59, got 0x{gpr10:X}"
        assert gpr11 == 0xA6, f"{board_id}: expected GPR[0x511]=0xA6, got 0x{gpr11:X}"

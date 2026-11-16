# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""renode/gen: generator facts reach Renode from the descriptor, as they
reach pp-qemu from the generated headers (docs/design/renode-data.md).

- Each NVIC line of an instance with several is raised by the INTFLAG bits
  the generator gives it (irq.line_flags, pp-qemu's irq_masks, patch 0116);
  EVSYS channels by the masks over INTSTATUS (patch 0119); EVSYS 03601's
  PATH 0 is asynchronous (patch 0120), read from the field's values.
- The NVIC keeps the chip's priority bits (__NVIC_PRIO_BITS).

Platform tests run anywhere; the Renode runs skip without Renode."""

import json
import re

import pytest

from tools import store
from tools.pp_accept import renode_kits
from tools.pp_renode import sam
from tools.pp_renode.platform import generate

ISER, ISPR, IPR = 0xE000E100, 0xE000E200, 0xE000E400


def _renode():
    from tools.pp_renode.run import RenodeNotFound, find_renode
    try:
        find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))


def _device(board_id: str) -> dict:
    board = json.loads((store.board(board_id) / "board.json").read_text(encoding="utf-8"))
    return json.loads(store.path(f"devices/{board['device']}.json").read_text(encoding="utf-8"))


def _inst(dev: dict, name: str) -> dict:
    return next(i for i in dev["instances"] if i["name"] == name)


def _reg(dev: dict, inst: str, reg: str, idx: int = 0) -> int:
    """The address of register @reg (element @idx) of @inst, default view."""
    i = _inst(dev, inst)
    ip = dev["ips"][i["ip"]]
    view = next((v for v in ip["views"] if v["mode"] == ip.get("default_view")),
                ip["views"][0])
    r = next(r for r in view["registers"] if r["name"] == reg)
    return i["base"] + r["offset"] + idx * r["stride"]


def _line(dev: dict, name: str) -> int:
    return next(l["line"] for l in dev["interrupts"] if l["name"] == name)


def _enable(lines: list[int]) -> list[str]:
    words: dict[int, int] = {}
    for n in lines:
        words[n // 32] = words.get(n // 32, 0) | 1 << (n % 32)
    return [f"sysbus WriteDoubleWord {ISER + 4 * w:#x} {v:#x}" for w, v in words.items()]


def _pending(out: str, line: int) -> bool:
    return bool(int(out.strip(), 16) >> (line % 32) & 1)


def _ispr(line: int) -> str:
    return f"sysbus ReadDoubleWord {ISPR + 4 * (line // 32):#x}"


# -- platform: anywhere --------------------------------------------------------

def _tables():
    """(board, device, instance, table text, repl block) of every multi-line
    instance Renode wires through PP_RegBlock's numbered outputs."""
    for b in sorted(renode_kits.renode_boards()):
        dev = _device(b)
        if sam.is_classic_sam(dev):
            continue                    # sam.py: the classic SAM's own wiring
        yield b, dev


def test_line_masks_reach_every_table(tmp_path):
    """Every instance with several NVIC lines gets the generator's masks in
    its table and its lines in NVIC order, on every board Renode builds."""
    checked = 0
    for b, dev in _tables():
        plat = generate(b, tmp_path / b)
        repl = plat.repl.read_text(encoding="utf-8")
        for i in dev["instances"]:
            irq = i.get("irq") or {}
            if irq.get("shared") or irq.get("lines", 1) <= 1:
                continue
            table = tmp_path / b / "regs" / f"{i['name'].lower()}.txt"
            if not table.is_file():
                continue                # not on Renode (a core block)
            want = " ".join(f"0x{m:X}" for m in irq["line_flags"][:32])
            assert f"\nlines {want}\n" in table.read_text(encoding="utf-8"), (b, i["name"])
            m = re.search(rf"^{i['name'].lower()}: .*?(?=^\S|\Z)", repl, re.S | re.M)
            if "Line0 ->" in m.group(0):
                continue                # sam7's PP_Pic32c* line outputs
            n = min(irq["lines"], 32)
            assert (f"    [0-{n - 1}] -> nvic@[{irq['line']}-{irq['line'] + n - 1}]"
                    in m.group(0)), (b, i["name"], m.group(0))
            checked += 1
    assert checked > 300


@pytest.mark.parametrize("board_id, mask", [("ev15n46a", "0xC0"),        # M0+: 2
                                            ("atsame54-xpro", "0xE0"),   # M4: 3
                                            ("ev80p12a", "0xC0"),        # M23: 2
                                            ("ev96b94a", "0xE0")])       # BZ M4: 3
def test_nvic_priority_bits_in_the_platform(board_id, mask, tmp_path):
    repl = generate(board_id, tmp_path).repl.read_text(encoding="utf-8")
    assert f"    priorityMask: {mask}\n" in repl


# -- Renode runs ---------------------------------------------------------------

def test_dac_empty0_raises_dac_empty_0():
    """SAM E54 DAC: EMPTY0 raises DAC_EMPTY_0 (DS60001507 Table 10-1); the
    old rule (INTFLAG bit k on line k) put it on DAC_EMPTY_1."""
    _renode()
    dev = _device("atsame54-xpro")
    e0, e1 = _line(dev, "DAC_EMPTY_0"), _line(dev, "DAC_EMPTY_1")
    out = renode_monitor("atsame54-xpro", [
        "cpu IsHalted true", *_enable([e0, e1]),
        f"sysbus WriteByte {_reg(dev, 'DAC', 'INTENSET'):#x} 0x04",    # EMPTY0
        f"sysbus WriteWord {_reg(dev, 'DAC', 'DACCTRL'):#x} 0x0002",   # channel 0
        f"sysbus WriteByte {_reg(dev, 'DAC', 'CTRLA'):#x} 0x02",       # ENABLE
        f"sysbus ReadByte {_reg(dev, 'DAC', 'INTFLAG'):#x}",
        _ispr(e0), _ispr(e1)])
    assert int(out[-3].strip(), 16) & 0x04, out
    assert _pending(out[-2], e0) and not _pending(out[-1], e1), out


def test_tcc_mc0_raises_tccn_mc0():
    """SAM E54 TCC0: a compare match on channel 0 raises TCC0_MC0
    (DS60001507 Table 10-1); the old rule put MC0 (INTFLAG bit 16) on the
    last line, TCC0_MC5."""
    _renode()
    dev = _device("atsame54-xpro")
    tcc = _inst(dev, "TCC0")
    mc0, mc5 = _line(dev, "TCC0_MC0"), _line(dev, "TCC0_MC5")
    out = renode_monitor("atsame54-xpro", [
        "cpu IsHalted true", *_enable([mc0, mc5]),
        f"sysbus WriteDoubleWord {_reg(dev, 'GCLK', 'PCHCTRL', tcc['gclk_core']):#x} 0x40",
        f"sysbus WriteDoubleWord {_reg(dev, 'TCC0', 'PER'):#x} 1000",
        f"sysbus WriteDoubleWord {_reg(dev, 'TCC0', 'CC', 0):#x} 500",
        f"sysbus WriteDoubleWord {_reg(dev, 'TCC0', 'INTENSET'):#x} 0x10000",
        f"sysbus WriteDoubleWord {_reg(dev, 'TCC0', 'CTRLA'):#x} 0x2",
        'emulation RunFor "0.0001"',
        f"sysbus ReadDoubleWord {_reg(dev, 'TCC0', 'INTFLAG'):#x}",
        _ispr(mc0), _ispr(mc5)])
    assert int(out[-3].strip(), 16) & 0x10000, out
    assert _pending(out[-2], mc0) and not _pending(out[-1], mc5), out


@pytest.mark.parametrize("board_id, line_name, other", [
    # PIC32CM LE00: EVSYS_0..7, a line per channel (DS60001615 NVIC table)
    ("ev80p12a", "EVSYS_5", "EVSYS_4"),
    # WBZ451: EVSYS_0_3 and EVSYS_4_11 (PIC32CX-BZ2/WBZ45 data sheet)
    ("ev96b94a", "EVSYS_4_11", "EVSYS_0_3")])
def test_evsys_channel_raises_its_line(board_id, line_name, other):
    """A synchronous EVSYS channel 5's EVD raises the line the data sheet
    gives channel 5; the old hook put channels 4 and up on line 4 (and the
    BZ parts' EVSYS had one line)."""
    _renode()
    dev = _device(board_id)
    want, wrong = _line(dev, line_name), _line(dev, other)
    out = renode_monitor(board_id, [
        "cpu IsHalted true", *_enable([want, wrong]),
        f"sysbus WriteDoubleWord {_reg(dev, 'EVSYS', 'CHANNEL[5].CHANNEL'):#x} 0x400",
        f"sysbus WriteByte {_reg(dev, 'EVSYS', 'CHANNEL[5].CHINTENSET'):#x} 0x02",
        f"sysbus WriteDoubleWord {_reg(dev, 'EVSYS', 'SWEVT'):#x} 0x20",
        f"sysbus ReadByte {_reg(dev, 'EVSYS', 'CHANNEL[5].CHINTFLAG'):#x}",
        _ispr(want), _ispr(wrong)])
    assert int(out[-3].strip(), 16) & 0x02, out             # EVD
    assert _pending(out[-2], want) and not _pending(out[-1], wrong), out


def test_evsys_03601_path0_is_asynchronous():
    """PIC32CK EVSYS 03601: CHANNEL.PATH 0 is the asynchronous path, 1
    resynchronized (DS60001795; ATDF CHANNEL.PATH values); a software
    event on an asynchronous channel sets no EVD, on a resynchronized one
    it does."""
    _renode()
    dev = _device("ev33a17a")
    ch = lambda n, r: _reg(dev, "EVSYS", f"CHANNEL[{n}].{r}")    # noqa: E731
    out = renode_monitor("ev33a17a", [
        "cpu IsHalted true",
        f"sysbus WriteDoubleWord {ch(0, 'CHANNEL'):#x} 0x400",     # PATH 0, RISING
        f"sysbus WriteDoubleWord {ch(1, 'CHANNEL'):#x} 0x500",     # PATH 1
        f"sysbus WriteDoubleWord {_reg(dev, 'EVSYS', 'SWEVT'):#x} 0x3",
        f"sysbus ReadByte {ch(0, 'CHINTFLAG'):#x}",
        f"sysbus ReadByte {ch(1, 'CHINTFLAG'):#x}"])
    assert int(out[-2].strip(), 16) & 0x02 == 0, out
    assert int(out[-1].strip(), 16) & 0x02, out


@pytest.mark.parametrize("board_id, word", [("ev15n46a", 0xC0C0C0C0),
                                            ("atsame54-xpro", 0xE0E0E0E0)])
def test_nvic_keeps_the_chips_priority_bits(board_id, word):
    """NVIC_IPR keeps __NVIC_PRIO_BITS of each byte (2 on the PIC32CM MC00,
    3 on the SAM E54): what FreeRTOS's port reads back to size priorities."""
    _renode()
    out = renode_monitor(board_id, [
        "cpu IsHalted true",
        f"sysbus WriteDoubleWord {IPR:#x} 0xFFFFFFFF",
        f"sysbus ReadDoubleWord {IPR:#x}"])
    assert int(out[-1].strip(), 16) == word, out


def test_iobus_aliases_in_the_platform(tmp_path):
    """The PORT (and the JH01's DIVAS) also sit on the IOBUS, their first
    alias.size bytes at the descriptor's alias address, as pp-qemu maps
    them; the secure aliases inside a slot are not mapped (yet)."""
    repl = generate("ev81x90a", tmp_path / "jh").repl.read_text(encoding="utf-8")
    assert re.search(r"^port: GPIOPort\.PP_Port @ \{ sysbus 0x41000000; sysbus new "
                     r"Bus\.BusRangeRegistration \{ address: 0x60000000; size: 0x200; "
                     r"offset: 0x0 \} \}$", repl, re.M), repl
    assert re.search(r"^divas: Miscellaneous\.PP_Divas @ \{ sysbus 0x48000000; .*"
                     r"address: 0x60000200; size: 0x20;", repl, re.M)
    l11 = generate("dm320205", tmp_path / "l11").repl.read_text(encoding="utf-8")
    assert "BusRangeRegistration { address: 0x40002A00" not in l11


def test_port_on_the_iobus():
    """PIC32CM MC00: DIR set through the APB PORT reads back through the
    IOBUS one (PORT_IOBUS 0x60000000, as ASF4's gpio HAL drives the pads);
    a write there reaches the APB view."""
    _renode()
    out = renode_monitor("ev15n46a", [
        "cpu IsHalted true",
        "sysbus WriteDoubleWord 0x41000008 0x20",          # DIRSET PA05 (APB)
        "sysbus ReadDoubleWord 0x60000000",                # DIR (IOBUS)
        "sysbus WriteDoubleWord 0x60000018 0x20",          # OUTSET PA05 (IOBUS)
        "sysbus ReadDoubleWord 0x41000010"])               # OUT (APB)
    assert int(out[2].strip(), 16) == 0x20, out
    assert int(out[4].strip(), 16) == 0x20, out


def renode_monitor(board_id: str, commands: list[str]) -> list[str]:
    from tools.pp_renode.session import monitor
    return monitor(board_id, commands)

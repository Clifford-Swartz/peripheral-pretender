# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The kits of pp-qemu's table: each runs its board's hello image to PP:EXIT 0
under its own banner, and tools.pp.hex2elf turns a published image into one
QEMU loads."""

import json
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from tools.pp.hex2elf import make_elf, parse_hex

ROOT = Path(__file__).resolve().parents[1]
BOARDS = ROOT / "tools" / "pp_web" / "boards"
# The hand-written rows, then what tools/pp/new_board.py scaffolded
KITS = ("ev10n93a", "ev29g58a", "ev76s68a", "ev16b95a",
        *sorted(p.stem for p in (ROOT / "playbooks/kits").glob("*.yaml")))


def _run(elf, machine, qemu):
    return subprocess.run(
        [sys.executable, "-m", "tools.pp", "run", str(elf), "--machine",
         machine, "--qemu", str(qemu), "--timeout", "20"],
        cwd=ROOT, capture_output=True, text=True, timeout=40)


@pytest.mark.qemu
@pytest.mark.parametrize("board_id", KITS)
def test_hello_on_every_kit(qemu_path, qemu_machines, board_id):
    board = json.loads((BOARDS / board_id / "board.json").read_text())
    elf = (ROOT / board["demo_elf"]).with_name("hello.elf")
    if board["machine"] not in qemu_machines:
        pytest.skip(f"QEMU build has no {board['machine']} machine")
    if not elf.is_file():
        pytest.skip(f"{elf} not built")
    res = _run(elf, board["machine"], qemu_path)
    assert res.returncode == 0, res.stdout + res.stderr
    assert board_id.upper() in res.stdout


@pytest.mark.qemu
def test_rwwee_array(qemu_path, qemu_machines):
    """NVMCTRL U2207: firmware/hello/tests/rwwee.c, from the data sheet."""
    elf = ROOT / "firmware/hello/build/pic32cm_jh_vl_cnano/rwwee.elf"
    if "pic32cm-jh-vl-cnano" not in qemu_machines:
        pytest.skip("QEMU build has no pic32cm-jh-vl-cnano machine")
    if not elf.is_file():
        pytest.skip(f"{elf} not built")
    res = _run(elf, "pic32cm-jh-vl-cnano", qemu_path)
    assert res.returncode == 0, res.stdout + res.stderr


@pytest.mark.qemu
@pytest.mark.parametrize("board,machine", [
    ("sam_d21_xpro", "samd21-xpro"), ("sam_d21_cnano", "samd21-cnano"),
    ("sam_d20_xpro", "samd20-xpro"), ("sam_da1_xpro", "samda1-xpro"),
    ("sam_r21_xpro", "samr21-xpro"), ("sam_w25_xpro", "samw25-xpro"),
    ("sam_ha1_xpro", "samha1-xpro"), ("pic32cm_gv_cnano", "pic32cm-gv-cnano")])
def test_sysctrl_generation(qemu_path, qemu_machines, board, machine):
    """GCLK U2102, RTC U2202, TC U2212, EVSYS U2208, WDT U2203 and RCAUSE:
    firmware/hello/tests/gen2.c, from DS40001882H."""
    elf = ROOT / f"firmware/hello/build/{board}/gen2.elf"
    if machine not in qemu_machines:
        pytest.skip(f"QEMU build has no {machine} machine")
    if not elf.is_file():
        pytest.skip(f"{elf} not built")
    res = _run(elf, machine, qemu_path)
    assert res.returncode == 0, res.stdout + res.stderr


def _rec(kind, addr, body):
    rec = bytes([len(body), addr >> 8, addr & 0xFF, kind]) + body
    return ":" + (rec + bytes([-sum(rec) & 0xFF])).hex().upper()


HEX = "\n".join([_rec(4, 0, bytes([0, 0])),
                 _rec(0, 0, bytes.fromhex("00200020")),
                 _rec(0, 4, bytes.fromhex("01010000")),
                 _rec(4, 0, bytes([0, 0x80])),
                 _rec(0, 0x4000, bytes.fromhex("12345678")),
                 _rec(1, 0, b"")])


def test_parse_hex():
    assert parse_hex(HEX) == [
        (0, bytes.fromhex("0020002001010000")),
        (0x804000, bytes.fromhex("12345678"))]


def test_parse_hex_refuses_a_bad_checksum():
    with pytest.raises(ValueError, match="checksum"):
        parse_hex(":0400000000200020BD\n")


def test_make_elf():
    elf = make_elf(parse_hex(HEX))
    assert elf[:4] == b"\x7fELF"
    entry, phoff = struct.unpack_from("<2I", elf, 24)
    phnum = struct.unpack_from("<H", elf, 44)[0]
    assert (entry, phnum) == (0x101, 2)
    ptype, off, vaddr = struct.unpack_from("<3I", elf, phoff + 32)
    assert (ptype, vaddr) == (1, 0x804000)
    assert elf[off:off + 4] == bytes.fromhex("12345678")

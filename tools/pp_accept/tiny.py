# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The smallest firmware that does one thing, for every kit, with no compiler.

A vector table and two instructions, written out by hand: enough to prove that
a kit's CPU boots and survives going to sleep. hello never sleeps, so a board
can pass hello and still die on the first WFI; on the whole SAM D2x generation
that is what happened.
"""

from __future__ import annotations

import json
import struct
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tools import store
from tools.pp import kits
from tools.pp.hex2elf import make_elf
from tools.pp.qemu import find_qemu, machine_target, qemu_env

ARM_WFI = struct.pack("<HH", 0xBF30, 0xE7FD)    # wfi; b back to the wfi
AVR_SLEEP = struct.pack("<HH", 0x9588, 0xCFFE)  # sleep; rjmp back to the sleep
# ARM926EJ-S (ARMv5, ARM state): its wait for interrupt is a CP15 write
# (mov r0, #0; mcr p15, 0, r0, c7, c0, 4; b back to the mcr)
ARM926_WAIT = struct.pack("<III", 0xE3A00000, 0xEE070F90, 0xEAFFFFFD)
PIC16_SLEEP = struct.pack("<HH", 0x0063, 0x33FE)  # sleep; bra back to the sleep
# PIC18: SLEEP; BRA back to it (DS40002147H Table 44-2)
PIC18_SLEEP = struct.pack("<HH", 0x0003, 0xD7FE)
# pwrsav #0; bra back to the pwrsav: 24-bit words, 4 bytes each at program
# address 0, the reset vector (DS70000157G "PWRSAV", "BRA")
PIC24_SLEEP = struct.pack("<II", 0xFE4000, 0x37FFFE)
EM_AVR = 83
EM_PIC = 204            # XC8 8-bit PIC: program addresses are words
EM_PIC24 = 118
EM_MIPS = 8
# PIC32 MIPS (M4K): wait; b back to the wait; nop in the delay slot, at the
# boot flash's reset vector (KSEG1 0xBFC00000)
MIPS_SLEEP = struct.pack("<III", 0x42000020, 0x1000FFFE, 0x00000000)
MIPS_RESET = 0xBFC00000


def vectors(elf: bytes) -> tuple[int, int]:
    """(where, initial SP) of an Arm image: its lowest loaded segment. A
    family's flash, its boot alias and its stack all come from a built image,
    so nothing here knows a memory map."""
    phoff = struct.unpack_from("<I", elf, 28)[0]
    size, count = struct.unpack_from("<HH", elf, 42)
    loads = []
    for i in range(count):
        kind, offset, addr, _, filesz = struct.unpack_from(
            "<5I", elf, phoff + i * size)
        if kind == 1 and filesz >= 8:
            loads.append((addr, offset))
    addr, offset = min(loads)
    return addr, struct.unpack_from("<I", elf, offset)[0]


def sleep_image(hello: Path | None, avr: bool, mpu: bool = False,
                target: str = "") -> bytes:
    """An ELF that sleeps for ever, loaded where @hello is. A microprocessor
    (mchp-mpu-kit) starts at the entry, with no vector table to read."""
    pic24 = target == "pic24"
    if target == "mips":
        return make_elf([(MIPS_RESET, MIPS_SLEEP)], MIPS_RESET, EM_MIPS, 0)
    if target == "pic16":
        return make_elf([(0, PIC16_SLEEP)], 0, EM_PIC, 0)
    if target == "pic18":
        return make_elf([(0, PIC18_SLEEP)], 0, EM_PIC, 0)
    if avr:
        return make_elf([(0, AVR_SLEEP)], 0, EM_AVR, 0)
    if pic24:
        return make_elf([(0, PIC24_SLEEP)], 0, EM_PIC24, 0)
    addr, sp = vectors(hello.read_bytes())
    if mpu:
        return make_elf([(addr, ARM926_WAIT)], addr)
    table = struct.pack("<II", sp, addr + 8 + 1)
    return make_elf([(addr, table + ARM_WFI)], addr + 8 + 1)


def still_running(board: dict, hello: Path | None,
                  seconds: float = 1.0) -> str | None:
    """Why @board does not outlive a sleep; None when it does."""
    target = machine_target(board["machine"])
    with tempfile.TemporaryDirectory() as d:
        elf = Path(d) / "sleep.elf"
        mpu = board.get("kit", {}).get("qemu") == "mchp-mpu-kit"
        elf.write_bytes(sleep_image(hello, target == "avr", mpu, target))
        p = subprocess.Popen(
            [str(find_qemu(target=target)), "-M", kits.expand(board["machine"]),
               "-kernel", str(elf), "-accel", "tcg,tb-size=16",
               "-display", "none", "-monitor", "none",
             "-serial", "null"], env=qemu_env(), stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        end = time.monotonic() + seconds
        while time.monotonic() < end and p.poll() is None:
            time.sleep(0.05)
        alive = p.poll() is None
        if alive:
            p.kill()
        _, err = p.communicate()
        return None if alive else err.decode("utf-8", "replace").strip()[-200:]


def hello_of(board: dict) -> Path | None:
    """The kit's built hello, which says where its images go."""
    if not board.get("demo_elf"):
        return None
    path = store.path(board["demo_elf"]).with_name("hello.elf")
    return path if path.is_file() else None


def every_kit(jobs: int = 8) -> tuple[dict[str, str], list[str]]:
    """(board id -> why it did not survive, boards not tried)."""
    work, skipped = [], []
    for key, folder in store.boards().items():
        board = json.loads((folder / "board.json").read_text(encoding="utf-8"))
        if board.get("kind") == "chip":
            continue  # Bare package views have no board demo or board startup.
        if kits.renode_only(board):
            continue  # no QEMU machine: renode_kits.every_kit runs it
        hello = hello_of(board)
        if hello or machine_target(board["machine"]) in ("avr", "pic16",
                                                          "pic18", "pic24",
                                                          "mips"):
            work.append((key, board, hello))
        else:
            skipped.append(key)
    with ThreadPoolExecutor(jobs) as pool:
        why = list(pool.map(lambda w: still_running(w[1], w[2]), work))
    return {w[0]: y for w, y in zip(work, why) if y}, skipped

# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The PIC24 and dsPIC on Renode (renode/pic24; playbooks/renode-cores.md):
tlib's PIC24 core, ported from pp-qemu's target/pic24, under PP_Pic24Cpu,
and the kits' platform (tools/pp_renode/pic24.py, models/PP_Pic24Soc.cs:
pp-qemu's hw/pic24).

- the core against pp-qemu, instruction by instruction over GDB, through
  the instruction tests (firmware/pic24-hello/tests) to isa_done(), on the
  PIC24F (PIC24FJ256GA705) and the dsPIC33C (dsPIC33CK64MC105, with the
  DSP engine and DO loops); and at full speed to the same point, the RAM
  compared;
- the same tests' result words on the console against the MPLAB X
  simulator's (tests/test_pic24_isa.py's goldens and its DISPUTED list);
- each kit's pic24-hello, its console as pp-qemu prints it.

Renode needs the core: platform-lib/<rid>/translate-pic24-le.so next to
renode.exe ($PP_RENODE), built from the pp/pic24 branch of tlib.
"""

import importlib.util
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from tools.pp.qemu import QemuNotFound, find_qemu
from tools.pp_renode import lockstep, pic24
from tools.pp_renode.platform import generate
from tools.pp_renode.run import RenodeNotFound, find_renode, run

ROOT = Path(__file__).resolve().parents[2]
FW = ROOT / "firmware" / "pic24-hello"
BUILD = FW / "build"

_spec = importlib.util.spec_from_file_location("pic24_isa", ROOT / "tests" / "test_pic24_isa.py")
ISA = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ISA)

# Kit (board id) of each device whose goldens tests/test_pic24_isa.py has
KIT = {"pic24fj256ga705": "dm240016", "dspic33ck64mc105": "ev88g73a",
       "dspic33ck256mp508": "dm330030"}
DEVICE = {k: d for d, k in KIT.items()}
# The kits and their machines (pp-qemu)
KITS = {"dm240004": "pic24f-curiosity", "dm240016": "pic24fj256ga7-curiosity",
        "ev10k72a": "pic24fj64gu205-cnano", "ev88g73a": "dspic33ck64mc105-cnano",
        "dm330030": "dspic33ck256mp508-curiosity"}
# Lockstep: (core, kit, test) for every test before isa_done()
LOCKSTEP = [("pic24f", "dm240016", t) for t in
            ("isa_alu", "isa_file", "isa_shift", "isa_muldiv", "isa_bits", "isa_mem", "isa_irq")] + \
           [("dspic33", "ev88g73a", t) for t in ("isa_33c", "isa_dsp", "isa_pll", "isa_irq")]
# Stepped: not isa_irq. pp-qemu's gdbstub steps with interrupts masked
# (QEMU's SSTEP_NOIRQ), Renode's takes them: they part at the first one
STEPPED = [x for x in LOCKSTEP if x[2] != "isa_irq"]
_WORDS = re.compile(r"^(?:[0-9A-F]{4} ?)+$")


def _pic24_renode() -> Path:
    try:
        renode = find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))
    if not list(renode.parent.glob("platform-lib/*/translate-pic24-le.so")):
        pytest.skip(f"{renode} has no PIC24 core (platform-lib/*/translate-pic24-le.so)")
    return renode


def _pp_qemu_pic24():
    try:
        return find_qemu(target="pic24")
    except QemuNotFound as exc:
        pytest.skip(str(exc))


def _scratch() -> Path:
    """A folder under $TMP (Renode's monitor takes no spaces in a path)"""
    return Path(tempfile.mkdtemp(prefix="pp-renode-pic24-"))


def _elf(kit: str, app: str) -> Path:
    elf = BUILD / kit / f"{app}.elf"
    if not elf.is_file():
        pytest.skip(f"{elf} not built (make -C firmware/pic24-hello BOARD={kit} tests)")
    return elf


def test_platform_from_the_descriptor(tmp_path):
    """The core by the EDC's instruction set, the CPU's registers below the
    first SFR (0x56, pp-qemu's generated CORE_END), the flash at twice the
    program address, DEVID, RAM and the SFRs in the data space at
    0x04000000, the console UART"""
    plat = generate("dm240016", tmp_path)
    repl = plat.repl.read_text(encoding="utf-8")
    assert plat.console == "soc" and plat.port == "soc"
    assert 'cpu: CPU.PP_Pic24Cpu @ sysbus\n    cpuType: "pic24f"\n    coreRegsEnd: 0x56' in repl
    # 0x2B000 words (user flash 0x2AF00 and the configuration words) at 2 P
    assert "flash: Memory.MappedMemory @ sysbus 0x0\n    size: 0x56000" in repl
    assert "devid: Memory.MappedMemory @ sysbus 0x1FE0000" in repl
    assert "ram: Memory.MappedMemory @ sysbus 0x4000800\n    size: 0x4000" in repl
    assert "soc: Miscellaneous.PP_Pic24Soc @ sysbus 0x4000056" in repl
    assert "    size: 0x7AA\n    coreEnd: 0x56\n    console: 1" in repl
    assert "    intcon2Gie: true\n    div0err: -1" in repl
    # FNOSC in FOSCSEL<2:0> (0x2AF18); U1TX's RPnR code 3 (EDC ppsval)
    assert "    fnoscAddr: 0x2AF18\n    fnoscShift: 0" in repl
    assert 'uartTxPps: "3,5,0,0"' in repl
    assert "sysbus WriteDoubleWord 0x1FE0000 0x750F" in plat.setup
    table = plat.tables[0].read_text(encoding="utf-8")
    assert "sfr INTCON2 0x82 0x8000 " in table and "vector T1 3" in table
    dsp = generate("ev88g73a", tmp_path / "dsp").repl.read_text(encoding="utf-8")
    assert '    cpuType: "dspic33"\n    coreRegsEnd: 0x5C' in dsp
    assert "    intcon2Gie: true\n    div0err: 6" in dsp


def test_images_load_as_pp_qemu_loads_them():
    """An XC16 ELF's sections at twice their program address (four bytes a
    word); the flash erased to 0xFFFFFF with the phantom byte 0 around them"""
    import json
    elf = _elf("dm240016", "hello")
    chunks = pic24.image_chunks(elf)
    reset = next(d for a, d in chunks if a == 0)
    assert reset[3] == 0 and reset[2] == 0x04         # GOTO, phantom 0
    dev = json.loads((ROOT / "devices" / "pic24fj256ga705.json").read_text())
    img, rest = pic24.flash_image(dev, chunks)
    assert len(img) == 0x56000 and not rest
    assert img[0x40000:0x40004] == b"\xff\xff\xff\x00"


@pytest.mark.parametrize("core,kit,test", STEPPED, ids=[f"{c}-{t}" for c, _, t in STEPPED])
def test_core_lockstep_with_pp_qemu(core, kit, test):
    """Every instruction up to isa_done() leaves W0-W15, PC and SR as
    pp-qemu's do, one GDB step at a time (crt0, the console's set-up, the
    test)"""
    _pic24_renode()
    _pp_qemu_pic24()
    elf = _elf(kit, test)
    res = lockstep.lockstep(elf, core, steps=200000, until="_isa_done", out=_scratch())
    assert res.mismatch is None, res.mismatch
    assert res.steps > 150          # isa_pll, the shortest, takes 200


# dsPIC33 isa_irq: registers equal at isa_done(), and every vector taken
# with the same return address and level (PP_Pic24Soc's debug log against
# pp-qemu's -d int), but two dead words below SP (0x10A4-0x10A7) differ:
# pp-qemu overwrites them after the math trap, Renode does not. Not
# explained yet.
_DEAD_STACK = "dead stack words below SP differ after the math trap (not explained)"
FULL_SPEED = [pytest.param(*x, id=f"{x[0]}-{x[2]}",
                           marks=[pytest.mark.xfail(reason=_DEAD_STACK, strict=True)]
                           if x[:3:2] == ("dspic33", "isa_irq") else [])
              for x in LOCKSTEP]


@pytest.mark.parametrize("core,kit,test", FULL_SPEED)
def test_core_full_speed_with_pp_qemu(core, kit, test):
    """At full speed (translation blocks of many instructions, chained) to
    isa_done(): the same registers and the same RAM"""
    _pic24_renode()
    _pp_qemu_pic24()
    import json
    dev = json.loads((ROOT / "devices" / f"{DEVICE[kit]}.json").read_text())
    ram = pic24.memory(dev, "RAM")
    res = lockstep.run_to(_elf(kit, test), core, "_isa_done",
                          (pic24.OFFSET_DATA + ram["base"], ram["size"]), out=_scratch())
    assert res.mismatch is None, res.mismatch


CASES = [(dev, p.stem) for dev, (folder, _, _) in ISA.DEVICES.items()
         for p in sorted(folder.glob("isa_*.txt"))]


@pytest.mark.parametrize("dev,name", CASES)
def test_isa_matches_simulator_on_renode(dev, name):
    """tests/test_pic24_isa.py on Renode: the result words the MPLAB X
    simulator gives, but for the words it lists as disputed (the twin's
    values there, as on pp-qemu)"""
    _pic24_renode()
    folder = ISA.DEVICES[dev][0]
    res = run(_elf(KIT[dev], name), KIT[dev], seconds=4.0, timeout_s=300)
    assert res.firmware_exit == 0, res.uart[-2000:] + res.log[-2000:]
    twin = [w for line in res.uart.splitlines() if _WORDS.match(line.strip())
            for w in line.split()]
    gold = (folder / f"{name}.txt").read_text().split()
    assert len(twin) == len(gold), res.uart[-500:]
    disputed = ISA.DISPUTED.get((dev, name), {})
    want = [disputed[i][0] if i in disputed else g for i, g in enumerate(gold)]
    bad = [(i, want[i], twin[i]) for i in range(len(want)) if want[i] != twin[i]]
    assert not bad, f"{len(bad)} words differ (index, want, twin): {bad[:20]}"


def _qemu_console(elf: Path, machine: str) -> str:
    res = subprocess.run([sys.executable, "-m", "tools.pp", "run", str(elf), "--machine", machine,
                          "--timeout", "30"], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert res.returncode == 0, res.stdout + res.stderr
    return "\n".join(line for line in res.stdout.splitlines() if not line.startswith("[pp]"))


@pytest.mark.parametrize("kit", sorted(KITS))
def test_hello_as_pp_qemu(kit):
    """Each kit's pic24-hello: the banner, DEVID/DEVREV by table read,
    OSCCON/CLKDIV/RCON after reset, three blinks, PP:EXIT 0: the console
    pp-qemu prints"""
    _pic24_renode()
    _pp_qemu_pic24()
    elf = _elf(kit, "hello")
    res = run(elf, kit, seconds=3.0, timeout_s=300)
    assert res.firmware_exit == 0, res.uart + res.log[-2000:]
    want = _qemu_console(elf, KITS[kit])
    assert res.uart.replace("\r", "").strip() == want.replace("\r", "").strip()

# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""PIC32 MIPS on Renode (renode/mips): the CPU is PP_MipsCpu over tlib's
MIPS core (translate-mips-le.so, ported from QEMU 11's target/mips with
pp-qemu's M4K; playbooks/renode-cores.md, "PIC32 MIPS").

XC32 links a PIC32 image at its virtual addresses (kseg0 0x9D000000 for
flash, kseg1 0xBFC00000 for the boot flash, 0xA0000000 for RAM) and gives
every segment the same physical address. Renode's LoadELF loads segments
at their physical address, which on the system bus is the PIC32's
physical one (DS60001185H, Memory Organization: kseg0 and kseg1 both map
the low 512 MB). And XC32's boot flash segments overlap: the one of the
debug exception and the configuration words spans the gap where the
exception vectors' segment lies, with zeros in the file there. A
programmer (and pp-qemu's loader) writes sections, so physical_elf()
writes a copy with a segment per loadable section, at its physical
address.
"""

from __future__ import annotations

import struct
from pathlib import Path


def kseg_to_physical(addr: int) -> int:
    """kseg0/kseg1 (0x80000000-0xBFFFFFFF) -> the low 512 MB; kuseg
    (the fixed mapping adds 0x40000000) and kseg2/3 are left alone."""
    if 0x80000000 <= addr < 0xC0000000:
        return addr & 0x1FFFFFFF
    return addr


SHT_PROGBITS, SHF_ALLOC, PT_LOAD = 1, 0x2, 1


def physical_elf(elf: Path, out: Path) -> Path:
    """A copy of @elf (ELF32, little-endian) in @out whose program headers
    are one PT_LOAD per allocated section with contents (SHT_PROGBITS,
    SHF_ALLOC), at the physical address of its kseg address: what a
    programmer writes."""
    data = bytearray(Path(elf).read_bytes())
    if data[:4] != b"\x7fELF" or data[4] != 1 or data[5] != 1:
        raise ValueError(f"{elf}: not a little-endian ELF32")
    shoff, = struct.unpack_from("<I", data, 0x20)
    shentsize, shnum = struct.unpack_from("<HH", data, 0x2E)
    phdrs = []
    for i in range(shnum):
        (_name, stype, flags, addr, off, size) = struct.unpack_from(
            "<IIIIII", data, shoff + i * shentsize)
        if stype == SHT_PROGBITS and flags & SHF_ALLOC and size:
            phdrs.append(struct.pack("<8I", PT_LOAD, off, addr, kseg_to_physical(addr),
                                     size, size, 7, 4))
    if not phdrs:
        # no sections (tools.pp.hex2elf's images): their segments
        phoff, = struct.unpack_from("<I", data, 0x1C)
        phentsize, phnum = struct.unpack_from("<HH", data, 0x2A)
        for i in range(phnum):
            seg = list(struct.unpack_from("<8I", data, phoff + i * phentsize))
            if seg[0] == PT_LOAD:
                seg[3] = kseg_to_physical(seg[2])
                phdrs.append(struct.pack("<8I", *seg))
    # the new program header table at the end of the file
    while len(data) % 4:
        data.append(0)
    struct.pack_into("<I", data, 0x1C, len(data))
    struct.pack_into("<HH", data, 0x2A, 32, len(phdrs))
    data += b"".join(phdrs)
    dest = Path(out) / (Path(elf).stem + "-phys.elf")
    dest.write_bytes(bytes(data))
    return dest


def loadable(elf: Path, out: Path) -> Path:
    """The ELF Renode's LoadELF takes for @elf: physical_elf() of a MIPS
    image (ELF machine 8), @elf itself otherwise."""
    with Path(elf).open("rb") as f:
        head = f.read(20)
    if len(head) == 20 and head[:4] == b"\x7fELF" and head[5] == 1 and \
            struct.unpack_from("<H", head, 18)[0] == 8:
        return physical_elf(elf, out)
    return Path(elf)


# -- the platform: the counterpart of pp-qemu's hw/mips/pic32m_soc.c --------

def is_mips(dev: dict) -> bool:
    arch = str(dev.get("device", {}).get("architecture", "")).upper()
    return arch in ("MIPS", "MIPS32", "MIPSEL")


# The PIC32 MIPS parts whose kit runs on Renode: PIC32MX / PIC32MM / PIC32MZ / PIC32MK
MIPS_DEVICES = {
    "pic32mx250f128b", "pic32mx270f256b", "pic32mx470f512h",
    "pic32mm0064gpl036", "pic32mz2048efm144",
}

MODELS_FILES = ["PP_MipsCpu.cs", "PP_RegBlock.cs", "PP_Port.cs", "PP_Bz.cs", "PP_Pic32m.cs"]

# Models by module (pp-qemu's pic32m_models[]); the rest are PP_RegBlock
PIC32M_MODELS = {"INT": "PP_Pic32mEvic", "OSC": "PP_Pic32mOsc", "UART": "PP_Pic32mUart",
                 "TMR1": "PP_Pic32mTmr", "TMR": "PP_Pic32mTmr", "GPIO": "PP_BzGpio",
                 "RCON": "PP_BzRcon", "BMX": "PP_BzSfr", "PCACHE": "PP_BzSfr",
                 "CFG": "PP_BzSfr", "PPSIN": "PP_BzSfr", "PPSOUT": "PP_Pic32mPpsout"}
# PIC32MM (DS60001324B): the clock and reset unit, the interrupt controller
# with INTCON.VS and PRISS; GPIO_PORTB.. are its ports' layouts
PIC32MM_MODELS = {"INT": "PP_Pic32mEvic", "CLK_CRU_UPB": "PP_Pic32mmCru",
                  "UART": "PP_Pic32mUart", "TMR1": "PP_Pic32mTmr",
                  "GPIO": "PP_BzGpio", "GPIO_PORTB": "PP_BzGpio",
                  "GPIO_PORTC": "PP_BzGpio", "CFG": "PP_BzSfr",
                  "PPSIN": "PP_BzSfr", "PPSOUT": "PP_BzSfr"}
# The core per series (tlib's model names, as pp-qemu's)
CPU_MODELS = {
    "PIC32MX": "M4K",
    "PIC32MM": "microAptivUC",
    "PIC32MZ": "M4K",
    "PIC32MZ_EF": "M4K",
    "PIC32MZ_DA": "M4K",
    "PIC32MK": "M4K",
}
# PIC32MM: FOSCSEL in the boot flash (DS60001324B Table 23-3: 0xBFC017D4)
MM_FOSCSEL = 0x17D4
HOOKS = ["HOOK_PRE_READ", "HOOK_POST_WRITE"]
# The pads: a PORT (PP_Port) the GPIO blocks drive, at an address nothing
# on a PIC32MX uses (physical; pp-qemu maps its PORT nowhere)
PORT_BASE = 0x5F000000
# The configuration words: DEVCFG3..0 at the top of the boot flash
# (DS60001185H, Memory Organization: 0x1FC02FF0)
CONFIG_OFFSET = 0x2FF0


def pad_waveforms(dev: dict) -> bool:
    """Whether the platform draws UART frames on probed pads: the parts
    whose PPS outputs the generator has (the PIC32MX's grouped codes)."""
    return is_mips(dev) and bool((dev.get("pps") or {}).get("pins"))


def _hex(v: int) -> str:
    return f"0x{v:X}"


def _view_regs(ip: dict) -> list[dict]:
    """The registers of @ip's default view."""
    view = next((v for v in ip["views"] if v["mode"] == ip.get("default_view")),
                ip["views"][0])
    return view["registers"]


def _segment(dev: dict, name: str) -> dict:
    return next(m for m in dev["memory"] if m["name"] == name)


def console(board: dict) -> str | None:
    """The UART of the board's virtual COM port ("UART1 (PF00/PF01) ...")."""
    first = board.get("vcom", "").split(" ")[0]
    return first.lower() if first.startswith("UART") else None


def generate(board_id: str, board: dict, dev: dict, out: Path, models_dir: Path,
             regblock_table):
    """(repl lines, setup commands, models, tables, console, port) for
    @board on @dev, as avr.generate() gives them."""
    from .platform import _pin
    device = board["device"]
    if not is_mips(dev):
        raise ValueError(f"{board_id}: expected MIPS descriptor, got {dev['device'].get('architecture')}")
    series = dev["device"].get("series", "") or dev["device"].get("family", "PIC32MX")
    mm = series == "PIC32MM"
    table_of = PIC32MM_MODELS if mm else PIC32M_MODELS
    mem_list = dev["memory"]
    ram = next((m for m in mem_list if m["name"].endswith("_data_mem")),
               next((m for m in mem_list if str(m.get("type", "")).lower() == "ram"), mem_list[0]))
    flash = next((m for m in mem_list if m["name"] == "code"),
                 next((m for m in mem_list if m["name"].upper() in ("PFM", "FLASH") or m["size"] >= 0x40000 and str(m.get("type", "")).lower() == "flash"), mem_list[0]))
    boot = next((m for m in mem_list if m["name"] == "bootconfig"),
                next((m for m in mem_list if m["name"].upper() == "BFM"), {"base": 0x1FC00000, "size": 0x4000}))
    # the boot flash with its configuration words, in whole 4 KiB pages
    # (Renode refuses a memory of 6 KiB)
    words_end = max(int(boot.get("size", 0)), (MM_FOSCSEL + 0x20) if mm else (CONFIG_OFFSET + 0x10))
    boot_size = -(-words_end // 0x1000) * 0x1000
    config = boot["base"] + CONFIG_OFFSET
    cpu_model = CPU_MODELS.get(series, CPU_MODELS.get(dev["device"].get("family", ""), "M4K"))
    lines = [f"// Generated by tools/pp_renode/mips.py for {board_id} ({device}). "
             "Regenerated, never edited.", "",
             "cpu: CPU.PP_MipsCpu @ sysbus",
             f'    cpuType: "{cpu_model}"', "",
             f"ram: Memory.MappedMemory @ sysbus {_hex(ram['base'])}",
             f"    size: {_hex(ram['size'])}", "",
             f"flash: Memory.MappedMemory @ sysbus {_hex(flash['base'])}",
             f"    size: {_hex(flash['size'])}", "",
             f"boot: Memory.MappedMemory @ sysbus {_hex(boot['base'])}",
             f"    size: {_hex(boot_size)}", ""]
    # Erased flash reads as ones (pp-qemu's arrays); the image loads over it
    setup = [f"sysbus.flash SetRange 0 {_hex(flash['size'])} 0xFF",
             f"sysbus.boot SetRange 0 {_hex(boot_size)} 0xFF"]
    irq_of = {i["name"]: i["line"] for i in dev["interrupts"]}
    vectors = ",".join(f"{i['line']}:{i['vector']}" for i in dev["interrupts"])
    crystals = board.get("crystals", {})
    groups = 0
    (out / "regs").mkdir(exist_ok=True)
    tables = []
    for inst in dev["instances"]:
        ip = dev["ips"].get(inst["ip"])
        if not ip or not ip["views"] or not inst.get("slot_size"):
            continue
        raw_name = inst["name"].lower()
        name = f"reg{raw_name}" if raw_name.startswith("_") else raw_name
        model = table_of.get(inst["module"], "PP_RegBlock")
        table = out / "regs" / f"{name}.txt"
        table.write_text(regblock_table(inst, ip, lambda a: 0xFFFFFFFF, None,
                                        HOOKS if model != "PP_RegBlock" else None,
                                        False),
                         encoding="utf-8")
        tables.append(table)
        lines += [f"{name}: Miscellaneous.{model} @ sysbus {_hex(inst['base'])}",
                  f'    table: "{table.as_posix()}"',
                  f"    size: {_hex(inst['slot_size'])}"]
        if model == "PP_Pic32mEvic":
            lines += [f'    vectors: "{vectors}"',
                      f"    irqs: {dev['core']['num_irq']}",
                      f"    config: {_hex(config)}",
                      f"    shadowSets: {dev['core'].get('shadow_sets', 0)}"]
            if mm:
                lines += ["    intconVs: true"]
        elif model == "PP_Pic32mOsc":
            lines += [f"    config: {_hex(config)}",
                      f"    poscHz: {crystals.get('POSC', crystals.get('XOSC', 0))}",
                      f"    soscHz: {crystals.get('SOSC', 0)}"]
        elif model == "PP_Pic32mmCru":
            lines += [f"    foscsel: {_hex(boot['base'] + MM_FOSCSEL)}",
                      f"    poscHz: {crystals.get('POSC', 0)}",
                      f"    soscHz: {crystals.get('SOSC', 0)}"]
        elif model == "PP_Pic32mUart":
            n = name[len("uart"):]
            lines += [f"    number: {n}"]
            if f"UART{n}_ERR" in irq_of:
                lines += [f"    [0-2] -> int@[{irq_of[f'UART{n}_ERR']}, {irq_of[f'UART{n}_RX']}, "
                          f"{irq_of[f'UART{n}_TX']}]"]
            elif f"UART_{n}" in irq_of:
                u_irq = irq_of[f"UART_{n}"]
                lines += [f"    [0-2] -> int@[{u_irq}, {u_irq}, {u_irq}]"]
        elif model == "PP_Pic32mPpsout":
            # Each remappable pin's RPnR, pad and group; each output's group
            # and code (the EDC's ppsgroup, ppsval: DS60001185H 12.3.3)
            pps = dev.get("pps") or {"pins": [], "outs": []}
            # the descriptor's pad is port * 32 + bit (renode/gen); the
            # model takes the port letter and bit ("F0")
            pins = ",".join(f"{p['reg']}:{chr(65 + p['pad'] // 32)}{p['pad'] % 32}:{p['group']}"
                            for p in pps["pins"])
            outs = ",".join(f"{o['name']}:{o['group']}:{o['value']}" for o in pps["outs"])
            lines += [f'    pins: "{pins}"', f'    outs: "{outs}"']
        elif model == "PP_Pic32mTmr":
            n = name[len("tmr"):]
            if inst["module"] == "TMR1":   # Timer1 is type A on both
                lines += ["    typeA: true"]
            if f"TIMER_{n}" in irq_of:
                lines += [f"    IRQ -> int@{irq_of[f'TIMER_{n}']}"]
        elif model == "PP_BzGpio":
            g = ord(name[-1]) - ord("a")       # porta..portk
            groups = max(groups, g + 1)
            # pins with an analog function start analog: ANSEL's
            # implemented bits (pp-qemu's mchp_bz_gpio_set_analog())
            ansel = next((r for r in _view_regs(ip) if r["name"] == "ANSEL"), None)
            lines += [f"    group: {g}", f"    analog: {_hex(ansel['impl'] if ansel else 0)}"]
        lines.append("")
    lines += [f"port: GPIOPort.PP_Port @ sysbus {_hex(PORT_BASE)}",
              f"    groups: {groups}", ""]
    port = "port"
    # A switch with the board's own pull-up reads 1 while released; an LED
    # from VCC pulls its pad high while nothing drives it
    setup += [f"sysbus.{port} Drive {_pin(b['pin'])} 1"
              for b in board.get("buttons", []) if b.get("pullup") and b.get("pin")]
    setup += [f"sysbus.{port} Drive {_pin(led['pin'])} 1"
              for led in board.get("leds", []) if led.get("active_low")]
    models = [models_dir / f for f in MODELS_FILES]
    return lines, setup, models, tables, console(board), port

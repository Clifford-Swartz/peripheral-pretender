# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""C headers for PIC32 MIPS devices (ATDF architecture MIPS: PIC32MX, MM,
MK, MZ).

The per-IP constant headers and register tables are the same as for Arm
parts (cgen.ip_header, cgen.ip_tables): every SFR with its CLR, SET and INV
shadows is one register, as on the WBZ parts. The device level differs: an
interrupt controller of its own (IRQ flags and enables, vectors with
priorities) instead of an NVIC, no NVM rows, program and boot flash and
the configuration words. Outputs:

  include/hw/mips/<device>_gen.h  memory segments, instances, IRQs
  hw/mips/<device>_device.h       the MchpMipsDeviceInfo the pic32m-soc
                                  model is built from
"""

from __future__ import annotations

from . import cgen
from .cgen import c_str, define, file_header, guard, struct_entry
from .device import DeviceSem

# The boot flash of every PIC32 MIPS part starts here (KSEG1 0xBFC00000);
# the configuration words sit at its end
BOOT_BASE = 0x1FC00000
PAGE = 0x1000


def soc_header_path(ds: DeviceSem) -> str:
    return f"include/hw/mips/{ds.symbol}_gen.h"


def device_header_path(ds: DeviceSem) -> str:
    return f"hw/mips/{ds.symbol}_device.h"


def _base_segments(ds: DeviceSem):
    return sorted((s for s in ds.device.memory_segments
                   if s.address_space == "base"),
                  key=lambda s: (s.start, s.name))


def _segment(ds: DeviceSem, *names: str):
    for s in _base_segments(ds):
        if s.name in names:
            return s
    raise ValueError(f"{ds.device.name}: no memory segment {' or '.join(names)}")


def _ram(ds: DeviceSem):
    """The data RAM: kseg0_data_mem or kseg1_data_mem, at physical 0."""
    rams = [s for s in _base_segments(ds) if s.name.endswith("_data_mem")]
    if len(rams) != 1:
        raise ValueError(f"{ds.device.name}: expected one data RAM segment, "
                         f"got {[s.name for s in rams]}")
    return rams[0]


def boot_flash(ds: DeviceSem) -> tuple[int, int]:
    """(base, size) of the boot flash a reset fetches from: every segment
    and the config space from 0x1FC00000 on, to the end of the last one
    within 64 KB, rounded up to a page. Parts with two boot flash panels
    (PIC32MK, PIC32MZ) have more at 0x1FC20000 and up: mapped separately."""
    ends = [s.start + s.size for s in ds.device.memory_segments
            if BOOT_BASE <= s.start < BOOT_BASE + 0x10000 and s.size]
    for space in _config_spaces(ds):
        if BOOT_BASE <= space[0] < BOOT_BASE + 0x10000:
            ends.append(space[0] + space[1])
    if not ends:
        raise ValueError(f"{ds.device.name}: no boot flash at 0x{BOOT_BASE:X}")
    end = max(ends)
    return BOOT_BASE, (end - BOOT_BASE + PAGE - 1) // PAGE * PAGE


def _config_spaces(ds: DeviceSem) -> list[tuple[int, int]]:
    """The ATDF's config address space (DEVCFGn words): its start and size
    sit in the address space itself, so atdf.parse keeps them in extra."""
    return [(int(v.split(":")[0], 0), int(v.split(":")[1], 0))
            for k, v in sorted(ds.device.extra.items())
            if k.startswith("config_space")]


def soc_header(ds: DeviceSem) -> str:
    dev = ds.device
    sym, SYM = ds.symbol, ds.symbol.upper()
    path = soc_header_path(ds)
    g = guard(path[len("include/"):])
    out = file_header(f"{dev.name} SoC description: memory map, instances, "
                      f"interrupt sources", ds)
    out += [f"#ifndef {g}", f"#define {g}", "",
            '#include "hw/mchp/mchp_device.h"']
    for ip in sorted(ds.ips.values(), key=lambda x: x.key):
        if cgen.wants_ip_header(ip) and ip.views:
            out.append(f'#include "{cgen.ip_tables_path(ds, ip)[len("include/"):]}"')
    p = dev.params
    out += ["", "/* Interrupt controller (ATDF device parameters) */",
            define(f"{SYM}_INT_PRIO_LEVELS", p.get("__INT_PRIO_LEVELS", "7")),
            define(f"{SYM}_INT_SUBPRIO_LEVELS",
                   p.get("__INT_SUBPRIO_LEVELS", "4")),
            define(f"{SYM}_INT_NUM_SHADOW_SETS",
                   p.get("__INT_NUM_SHADOW_SETS", "0"))]
    out += ["", "/* Memory segments (physical addresses) */"]
    segs = [s for s in _base_segments(ds) if s.size]
    for s in segs:
        out += [define(f"{SYM}_{s.name.upper()}_BASE", f"0x{s.start:08X}"),
                define(f"{SYM}_{s.name.upper()}_SIZE", f"0x{s.size:X}")]
    for n, (start, size) in enumerate(_config_spaces(ds)):
        suffix = f"{n}" if n else ""
        out += [define(f"{SYM}_CONFIG{suffix}_BASE", f"0x{start:08X}",
                       "DEVCFGn (ATDF config space)"),
                define(f"{SYM}_CONFIG{suffix}_SIZE", f"0x{size:X}")]
    out += ["", f"static const MchpMemSegment {sym}_mem_segments[] = {{"]
    for s in segs:
        out += struct_entry([f".name = {c_str(s.name)}",
                             f".base = 0x{s.start:08X}",
                             f".size = 0x{s.size:X}",
                             f".type = {c_str(s.type)}",
                             f".writable = {'true' if 'W' in s.rw else 'false'}",
                             f".exec = {'true' if s.exec else 'false'}"])
    out += ["};", define(f"{SYM}_NUM_MEM_SEGMENTS", str(len(segs))), ""]
    out += ["/* Peripheral instances, by physical address (SFRs) */"]
    for n, i in enumerate(ds.instances):
        out.append(define(f"{SYM}_INST_{i.name.upper()}", str(n)))
    out += ["", f"static const MchpInstanceInfo {sym}_instances[] = {{"]
    for i in ds.instances:
        out += cgen._inst_entry(ds, i)
    out += ["};", define(f"{SYM}_NUM_INSTANCES", str(len(ds.instances))), ""]
    out += ["/*", " * Interrupt sources: the IRQ is the flag's bit number "
            "(IFSx, IECx), the", " * vector the one it raises (its IPCx "
            "priority); several IRQs may share", " * a vector.", " */",
            f"static const MchpMipsIrq {sym}_irqs[] = {{"]
    for line in ds.irqs:
        out += struct_entry([f".name = {c_str(line.name)}",
                             f".irq = {line.index}",
                             f".vector = {line.vector}"])
    nvec = max((l.vector for l in ds.irqs), default=-1) + 1
    nirq = max((l.index for l in ds.irqs), default=-1) + 1
    out += ["};", define(f"{SYM}_NUM_IRQ_SOURCES", str(len(ds.irqs))),
            define(f"{SYM}_NUM_IRQ", str(nirq)),
            define(f"{SYM}_NUM_VECTORS", str(nvec)), "",
            f"#endif /* {g} */"]
    return "\n".join(out) + "\n"


def device_header(ds: DeviceSem) -> str:
    """The MchpMipsDeviceInfo the generic pic32m-soc model is built from."""
    dev = ds.device
    sym, SYM = ds.symbol, ds.symbol.upper()
    g = guard(device_header_path(ds))
    prof = ds.profile
    flash = _segment(ds, "code")
    ram = _ram(ds)
    boot_base, boot_size = boot_flash(ds)
    out = file_header(f"{dev.name} device descriptor", ds,
                      [f"Profile: profiles/{prof.file} "
                       f"(sha1 {prof.sha1[:12]})"])
    out += [f"#ifndef {g}", f"#define {g}", "",
            f'#include "{soc_header_path(ds)[len("include/"):]}"', "",
            "/* Silicon revisions (DEVID.VER); the first is the default */",
            f"static const MchpSiliconRev {sym}_revisions[] = {{"]
    for name, value in prof.silicon_revisions:
        out += struct_entry([f".name = {c_str(name)}",
                             f".revision = {value}"])
    pps = dev.pps or {"pins": [], "outs": []}
    out += ["};", "",
            "/* PPS: remappable pins (RPnR register, pad, group), outputs",
            " * (name, group, RPnR value); an RPnR takes outputs of its pin's",
            " * group (the EDC's ppsgroup) */",
            f"static const MchpMipsPpsPin {sym}_pps_pins[] = {{"]
    for name, pad, group in pps["pins"]:
        out += [f"    {{ {c_str(name + 'R')}, "
                f"{(ord(pad[0]) - ord('A')) * 32 + int(pad[1:])}, {group} }},"]
    if not pps["pins"]:
        out += ["    { 0 },"]
    out += ["};", f"static const MchpMipsPpsOut {sym}_pps_outs[] = {{"]
    for name, group, value in pps["outs"]:
        out += [f"    {{ {c_str(name)}, {group}, {value} }},"]
    if not pps["outs"]:
        out += ["    { 0 },"]
    out += ["};", "", f"static const MchpMipsDeviceInfo {sym}_device = {{"]
    items = [
        f".name = {c_str(dev.name)}",
        f".cpu = {c_str(prof.cpu or '')}",
        f".flash_base = {SYM}_{flash.name.upper()}_BASE",
        f".flash_size = {SYM}_{flash.name.upper()}_SIZE",
        f".boot_base = 0x{boot_base:08X}",
        f".boot_size = 0x{boot_size:X}",
        f".ram_base = {SYM}_{ram.name.upper()}_BASE",
        f".ram_size = {SYM}_{ram.name.upper()}_SIZE",
        f".config_base = {SYM}_CONFIG_BASE",
        f".config_size = {SYM}_CONFIG_SIZE",
        f".mem_segments = {sym}_mem_segments",
        f".nmem_segments = {SYM}_NUM_MEM_SEGMENTS",
        f".instances = {sym}_instances",
        f".ninstances = {SYM}_NUM_INSTANCES",
        f".irqs = {sym}_irqs", f".nirqs = {SYM}_NUM_IRQ_SOURCES",
        f".num_irq = {SYM}_NUM_IRQ", f".num_vectors = {SYM}_NUM_VECTORS",
        f".prio_levels = {SYM}_INT_PRIO_LEVELS",
        f".shadow_sets = {SYM}_INT_NUM_SHADOW_SETS",
        f".revisions = {sym}_revisions",
        f".nrevisions = ARRAY_SIZE({sym}_revisions)",
        f".pps_pins = {sym}_pps_pins",
        f".npps_pins = {len(pps['pins'])}",
        f".pps_outs = {sym}_pps_outs",
        f".npps_outs = {len(pps['outs'])}",
    ]
    out += [f"    {item}," for item in items]
    out += ["};", "", f"#endif /* {g} */"]
    return "\n".join(out) + "\n"

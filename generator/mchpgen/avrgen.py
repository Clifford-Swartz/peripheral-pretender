# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""C headers for 8-bit AVR devices (ATDF architecture AVR8X).

The per-IP constant headers and register tables are the same as for Arm
parts (cgen.ip_header, cgen.ip_tables). The device level differs: no NVIC
or NVM rows, a data and a program address space, several interrupt vectors
per instance, signature bytes. Outputs:

  include/hw/avr/<device>_gen.h   memory segments, instances, vectors
  hw/avr/<device>_device.h        the MchpAvrDeviceInfo the avr8x-soc model
                                  is built from (profile: revisions, rows)
"""

from __future__ import annotations

import re

from . import cgen
from .cgen import c_str, define, file_header, guard, struct_entry, wrap_items
from .device import DeviceSem
from .semantics import Diag


def soc_header_path(ds: DeviceSem) -> str:
    return f"include/hw/avr/{ds.symbol}_gen.h"


def device_header_path(ds: DeviceSem) -> str:
    return f"hw/avr/{ds.symbol}_device.h"


def _segments(ds: DeviceSem, space: str):
    return sorted((s for s in ds.device.memory_segments
                   if s.address_space == space),
                  key=lambda s: (s.start, s.name))


def _segment(ds: DeviceSem, space: str, name: str):
    for s in _segments(ds, space):
        if s.name == name:
            return s
    raise ValueError(f"{ds.device.name}: no {space} segment {name}")


def _routes(ds: DeviceSem) -> list[tuple]:
    """(instance, WO index, PORTMUX offset, mask, value, pad number) of each
    waveform output, of each USART's TxD (index 0), of each SPI's MOSI
    (0) and SCK (1) and of each TWI's SDA (0) and SCL (1): the ATDF's
    signals name the PORTMUX field and function. Mask 0: a signal without
    a choice."""
    dev = ds.device
    mux = dev.modules.get("PORTMUX")
    regs = {r.name: r for g in mux.groups.values() for r in g.registers} \
        if mux else {}
    out = []
    for inst in dev.instances:
        for s in inst.signals:
            # "WO" index 3 or "WO3": the families spell it either way
            wo = re.fullmatch(r"WO(\d*)", s.group)
            txd = s.group == "TXD" and inst.name.startswith("USART")
            spi = s.group in ("MOSI", "SCK") and inst.name.startswith("SPI")
            twi = s.group in ("SDA", "SCL") and inst.name.startswith("TWI")
            if not (wo or txd or spi or twi) or not s.pad:
                continue
            index = (0 if txd else ("MOSI", "SCK").index(s.group) if spi
                     else ("SDA", "SCL").index(s.group) if twi
                     else int(wo[1]) if wo[1] else (s.index or 0))
            offset, mask, value = 0, 0, 0
            if s.field:
                _, reg, name = s.field.split(".")
                bf = next((b for b in regs[reg].bitfields if b.name == name),
                          None) if reg in regs else None
                if bf is None:
                    ds.diags.append(Diag("info", dev.name, f"{inst.name} "
                                         f"{s.group}: no field {s.field}"))
                    continue
                offset, mask = regs[reg].offset, bf.mask
                # A value's name ("PORTC"); or "DEFAULT", "TCA", "TCA_ALT3",
                # "TCB0_ALT": the alternate's number is the field's value
                named = {v.name: v.value for v in
                         mux.value_groups.get(bf.values, ())}
                alt = re.search(r"ALT(\d*)$", s.function)
                value = named.get(s.function, int(alt[1] or 1) if alt else 0)
            pad = (ord(s.pad[1]) - ord("A")) * 8 + int(s.pad[2:])
            out.append((inst.name, index, offset, mask, value, pad))
    return sorted(out)


def soc_header(ds: DeviceSem) -> str:
    dev = ds.device
    sym, SYM = ds.symbol, ds.symbol.upper()
    path = soc_header_path(ds)
    g = guard(path[len("include/"):])
    out = file_header(f"{dev.name} SoC description: memory map, instances, "
                      f"interrupt vectors", ds)
    out += [f"#ifndef {g}", f"#define {g}", "",
            '#include "hw/mchp/mchp_device.h"']
    for ip in sorted(ds.ips.values(), key=lambda x: x.key):
        if cgen.wants_ip_header(ip) and ip.views:
            out.append(f'#include "{cgen.ip_tables_path(ds, ip)[len("include/"):]}"')
    sig = dev.property_groups.get("SIGNATURES", {})
    out += ["", "/* Device signature (ATDF property group SIGNATURES) */"]
    for n in range(3):
        out.append(define(f"{SYM}_SIGNATURE{n}", sig[f"SIGNATURE{n}"]))
    for space in ("data", "prog"):
        segs = _segments(ds, space)
        out += ["", f"/* Memory segments, {space} address space */"]
        for s in segs:
            out += [define(f"{SYM}_{s.name}_BASE", f"0x{s.start:04X}"),
                    define(f"{SYM}_{s.name}_SIZE", f"0x{s.size:X}")]
            if s.pagesize:
                out.append(define(f"{SYM}_{s.name}_PAGE_SIZE",
                                  f"0x{s.pagesize:X}"))
        out += ["", f"static const MchpMemSegment {sym}_{space}_segments[] = {{"]
        for s in segs:
            out += struct_entry([f".name = {c_str(s.name)}",
                                 f".base = 0x{s.start:04X}",
                                 f".size = 0x{s.size:X}",
                                 f".type = {c_str(s.type)}",
                                 f".writable = {'true' if 'W' in s.rw else 'false'}",
                                 f".exec = {'true' if s.exec else 'false'}"])
        out += ["};", define(f"{SYM}_NUM_{space.upper()}_SEGMENTS",
                             str(len(segs)))]
    out += ["", "/*",
            " * Peripheral instances, by data address. CORE: the CPU's own",
            " * registers (SP, SREG; CCP is the SoC's). .irq is the lowest",
            " * vector of the instance; every vector is in the table below.",
            " */"]
    for n, i in enumerate(ds.instances):
        out.append(define(f"{SYM}_INST_{i.name.upper()}", str(n)))
    out += ["", f"static const MchpInstanceInfo {sym}_instances[] = {{"]
    for i in ds.instances:
        out += cgen._inst_entry(ds, i)
    out += ["};", define(f"{SYM}_NUM_INSTANCES", str(len(ds.instances))), ""]
    out += ["/*", " * Interrupt vectors (0 is reset). A vector with several "
            "ATDF names (TCA0", " * LUNF/OVF) is named after the first.", " */"]
    for line in ds.irqs:
        out.append(define(f"{SYM}_VECT_{line.name.upper()}", str(line.index)))
    out += ["", f"static const MchpAvrVector {sym}_vectors[] = {{"]
    for line in ds.irqs:
        inst = c_str(line.instances[0]) if line.instances else "NULL"
        out += struct_entry([f".name = {c_str(line.name)}",
                             f".instance = {inst}", f".vector = {line.index}"])
    last = max((l.index for l in ds.irqs), default=0)
    out += ["};", define(f"{SYM}_NUM_VECTORS", str(len(ds.irqs))),
            define(f"{SYM}_LAST_VECTOR", str(last)), ""]
    routes = _routes(ds)
    out += ["/* WO, USART TxD (0), SPI MOSI/SCK, TWI SDA/SCL (0/1): pads */",
            f"static const MchpAvrRoute {sym}_routes[] = {{"]
    for name, index, offset, mask, value, pad in routes:
        out += struct_entry([f".instance = {c_str(name)}",
                             f".index = {index}",
                             f".mux_offset = 0x{offset:02X}",
                             f".mux_mask = 0x{mask:02X}",
                             f".mux_value = 0x{value:02X}", f".pad = {pad}"])
    if not routes:
        out += ["    { 0 },"]
    out += ["};", define(f"{SYM}_NUM_ROUTES", str(len(routes))), "",
            f"#endif /* {g} */"]
    return "\n".join(out) + "\n"


def _ccp_regs(ds: DeviceSem) -> list[tuple[int, int, str]]:
    """(data address, protected bits, signature key) of each instance's
    register the profile puts under Configuration Change Protection."""
    dev = ds.device
    masks: dict[tuple[int, str], int] = {}
    for key, spec in ds.profile.ccp:
        module, reg, *fld = spec.split(".")
        mod = dev.modules.get(module)
        insts = [i for i in dev.instances if i.module == module]
        if mod is None or not insts:
            raise ValueError(f"{dev.name}: profile ccp {spec}: no module "
                             f"{module}")
        for inst in insts:
            hits = [(g.base + r.offset, r) for g in inst.groups
                    if g.name_in_module in mod.groups
                    for r in mod.groups[g.name_in_module].registers
                    if r.name == reg]
            if len(hits) != 1:
                raise ValueError(f"{dev.name}: profile ccp {spec}: "
                                 f"{len(hits)} registers {reg} in "
                                 f"{inst.name}")
            addr, r = hits[0]
            if r.count != 1:
                raise ValueError(f"{dev.name}: profile ccp {spec}: an "
                                 f"array register")
            mask = (1 << 8 * r.size) - 1
            if fld:
                bf = next((b for b in r.bitfields if b.name == fld[0]), None)
                if bf is None:
                    raise ValueError(f"{dev.name}: profile ccp {spec}: no "
                                     f"field {fld[0]}")
                mask = bf.mask
            # One entry per byte (little-endian) the protected bits touch
            for n in range(r.size):
                byte = (mask >> 8 * n) & 0xFF
                if byte:
                    masks[(addr + n, key)] =                         masks.get((addr + n, key), 0) | byte
    return sorted((a, m, k) for (a, k), m in masks.items())


def device_header(ds: DeviceSem) -> str:
    """The MchpAvrDeviceInfo the generic avr8x-soc model is built from."""
    dev = ds.device
    sym, SYM = ds.symbol, ds.symbol.upper()
    g = guard(device_header_path(ds))
    prof = ds.profile
    sig = dev.property_groups.get("SIGNATURES", {})
    flash = _segment(ds, "prog", "PROGMEM")
    out = file_header(f"{dev.name} device descriptor", ds,
                      [f"Profile: profiles/{prof.file} "
                       f"(sha1 {prof.sha1[:12]})"])
    out += [f"#ifndef {g}", f"#define {g}", "",
            f'#include "{soc_header_path(ds)[len("include/"):]}"', "",
            "/* Silicon revisions (SYSCFG.REVID); the first is the default */",
            f"static const MchpSiliconRev {sym}_revisions[] = {{"]
    for name, value in prof.silicon_revisions:
        out += struct_entry([f".name = {c_str(name)}",
                             f".revision = 0x{value:02X}"])
    out += ["};", ""]
    out += [f"/* Data-space bytes that are not erased (profiles/{prof.file}) */"]
    for n, (addr, data, what) in enumerate(prof.data_rows):
        out += [f"static const uint8_t {sym}_data_row{n}[] = {{"]
        out += wrap_items([f"0x{b:02X}" for b in data], "    ")
        out += ["};"]
    out += [f"static const MchpAvrDataRow {sym}_data_rows[] = {{"]
    for n, (addr, data, what) in enumerate(prof.data_rows):
        out += [f"    /* {what} */"] if what else []
        out += struct_entry([f".addr = 0x{addr:04X}",
                             f".bytes = {sym}_data_row{n}",
                             f".len = {len(data)}"])
    if not prof.data_rows:
        out += ["    { 0 },"]
    ccp = _ccp_regs(ds)
    out += ["};", "", "/*",
            " * Registers under Configuration Change Protection, from the "
            "data sheet",
            f" * (profiles/{prof.file}): protected bits and the CPU.CCP "
            "signature",
            " */",
            f"static const MchpAvrCcpReg {sym}_ccp_regs[] = {{"]
    for addr, mask, key in ccp:
        out += struct_entry([f".addr = 0x{addr:04X}", f".mask = 0x{mask:02X}",
                             f".key = MCHP_AVR_CCP_{key}"])
    if not ccp:
        out += ["    { 0 },"]
    out += ["};", "", f"static const MchpAvrDeviceInfo {sym}_device = {{"]
    items = [
        f".name = {c_str(dev.name)}",
        ".signature = { " + ", ".join(
            f"0x{int(sig[f'SIGNATURE{n}'], 0):02X}" for n in range(3)) + " }",
        f".flash_size = {SYM}_{flash.name}_SIZE",
        f".flash_page_size = {SYM}_{flash.name}_PAGE_SIZE",
        f".io_size = {SYM}_IO_SIZE",
        f".sram_base = {SYM}_INTERNAL_SRAM_BASE",
        f".sram_size = {SYM}_INTERNAL_SRAM_SIZE",
        f".eeprom_base = {SYM}_EEPROM_BASE",
        f".eeprom_size = {SYM}_EEPROM_SIZE",
        f".progmem_map_base = {SYM}_MAPPED_PROGMEM_BASE",
        f".progmem_map_size = {SYM}_MAPPED_PROGMEM_SIZE",
        f".data_segments = {sym}_data_segments",
        f".ndata_segments = {SYM}_NUM_DATA_SEGMENTS",
        f".instances = {sym}_instances",
        f".ninstances = {SYM}_NUM_INSTANCES",
        f".vectors = {sym}_vectors", f".nvectors = {SYM}_NUM_VECTORS",
        f".last_vector = {SYM}_LAST_VECTOR",
        f".routes = {sym}_routes", f".nroutes = {SYM}_NUM_ROUTES",
        f".revisions = {sym}_revisions",
        f".nrevisions = ARRAY_SIZE({sym}_revisions)",
        f".data_rows = {sym}_data_rows",
        f".ndata_rows = {len(prof.data_rows)}",
        f".ccp_regs = {sym}_ccp_regs",
        f".nccp_regs = {len(ccp)}",
    ]
    out += [f"    {item}," for item in items]
    out += ["};", "", f"#endif /* {g} */"]
    return "\n".join(out) + "\n"

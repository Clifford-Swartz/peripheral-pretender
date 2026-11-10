# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""PIC32 MIPS register maps from the pack's EDC file (edc/<device>.PIC).

The ATDFs of the PIC32 MIPS packs describe the chip (memory, interrupt
vectors, the configuration space) but not its SFRs well: one register group
holds every UART's registers, port registers repeat one bitfield name per
bit, and there are no CLR, SET and INV registers. The EDC file MPLAB X
builds its views and its simulator from has each SFR with its address, its
access and reset value bit by bit, its CLR/SET/INV portals, its fields and
the peripheral it belongs to. apply() replaces an ATDF Device's modules and
instances with the EDC's, so that the rest of the generator runs unchanged:

  instances  the SFRs of one peripheral (ltx:baseofperipheral, then
             ltx:memberofperipheral, then edc:grp; the PPS input and output
             selectors, which name none, by their module source)
  modules    instances of one module source with one register layout; a
             second layout of the same source (the DMA controller beside its
             channels) is a module of its own
  registers  named as in the data sheet's family form: the instance's
             number or port letter becomes x in the middle of a name and
             goes at its end (U1MODE -> UxMODE, TMR2 -> TMR, ANSELB ->
             ANSEL), so one model serves every instance; X, XCLR, XSET and
             XINV at +0, +4, +8, +0xC from edc:portals
  bits       impl from edc:access (not '-'), read-only from 'r', reset from
             edc:por ('x' reads 0); fields from the data sheet mode DS.0;
             DEVID's reset is the EDC's DeviceIDSector value
"""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from . import atdf

E = "{http://crownking/edc}"
L = "{http://crownking/ltx}"

# Module sources of one DOS id that are different blocks (01618 is the
# "TRAE" integration: the interrupt controller, ports, configuration, PPS)
SOURCE_NAMES = {"int_evic": "INT", "Ports": "GPIO", "Config": "CFG",
                "RPINRx": "PPSIN", "RPORx": "PPSOUT"}


@dataclass
class Sfr:
    addr: int
    name: str
    desc: str
    access: str
    por: str
    portals: list[str]
    source: str
    owner: str
    fields: list[atdf.Bitfield] = field(default_factory=list)


def edc_path(atdf_path: str, device: str) -> str | None:
    """<pack>/edc/<device>.PIC beside <pack>/atdf/<device>.atdf"""
    pack = os.path.dirname(os.path.dirname(os.path.abspath(atdf_path)))
    path = os.path.join(pack, "edc", f"{device}.PIC")
    return path if os.path.isfile(path) else None


def _int(text: str | None) -> int:
    return int(text, 0) if text else 0


def _bits(text: str, chars: str) -> int:
    """The bits of an MSB-first access/reset string whose char is in
    @chars"""
    n = len(text)
    return sum(1 << (n - 1 - i) for i, c in enumerate(text) if c in chars)


def _fields(el: ET.Element) -> list[atdf.Bitfield]:
    mode = next((m for m in el.iter(E + "SFRMode")
                 if m.get(E + "id") == "DS.0"), None)
    out: list[atdf.Bitfield] = []
    if mode is None:
        return out
    pos = 0
    for f in mode:
        tag = f.tag[len(E):]
        if tag == "AdjustPoint":
            pos += _int(f.get(E + "offset"))
        elif tag == "SFRFieldDef":
            width = _int(f.get(E + "nzwidth"))
            name = f.get(E + "cname") or f.get(E + "name")
            mask = ((1 << width) - 1) << pos
            if width < 32 and name:
                out.append(atdf.Bitfield(name=name, mask=mask,
                                         caption=f.get(E + "desc", ""),
                                         modes=(), values=None))
            pos += width
    return out


def _source(modsrc: str) -> tuple[str, str]:
    """(DOS id, block) of "DOS-00734_uart_irda_pb_v1.Module"."""
    m = re.match(r"DOS-(\d+)[a-z]?_(.*)\.Module$", modsrc or "")
    if not m:
        return "", modsrc or ""
    return m[1], m[2]


def device_id(path: str) -> int | None:
    """DEVID<27:0> from the EDC's DeviceIDSector (the revision, VER<3:0>,
    is the silicon's)."""
    root = ET.parse(path).getroot()
    sec = next(root.iter(E + "DeviceIDSector"), None)
    if sec is None or not sec.get(E + "value"):
        return None
    return _int(sec.get(E + "value")) & _int(sec.get(E + "mask") or
                                             "0x0fffffff")


def read_sfrs(path: str) -> list[Sfr]:
    root = ET.parse(path).getroot()
    out = []
    for sector in root.iter(E + "SFRDataSector"):
        for el in sector:
            if el.tag != E + "SFRDef" or el.get(E + "_addr") is None:
                continue
            owner = (el.get(L + "baseofperipheral") or
                     el.get(L + "memberofperipheral") or "").split()
            source = el.get(E + "_modsrc", "")
            name = owner[0] if owner else el.get(E + "grp") or \
                SOURCE_NAMES.get(_source(source)[1].split("_")[-1],
                                 _source(source)[1].upper())
            portals = (el.get(E + "portals") or "- - -").split()
            out.append(Sfr(addr=_int(el.get(E + "_addr")),
                           name=el.get(E + "cname"),
                           desc=el.get(E + "desc", ""),
                           access=el.get(E + "access", ""),
                           por=el.get(E + "por", ""), portals=portals,
                           source=source, owner=name, fields=_fields(el)))
    return sorted(out, key=lambda s: s.addr)


def _tag(instance: str) -> str:
    """The instance's number or port letter: "1" of UART1, "B" of PORTB."""
    m = re.search(r"(\d+)$", instance)
    if m:
        return m[1]
    m = re.fullmatch(r"PORT([A-K])", instance)
    return m[1] if m else ""


def family_name(reg: str, tag: str) -> str:
    """U1MODE -> UxMODE, TMR2 -> TMR, ANSELB -> ANSEL, I2C2CON -> I2CxCON:
    the last place @tag follows a letter and no digit follows it."""
    if not tag:
        return reg
    best = -1
    for m in re.finditer(re.escape(tag), reg):
        i, j = m.start(), m.end()
        if i > 0 and reg[i - 1].isalpha() and (j == len(reg) or
                                               not reg[j].isdigit()):
            best = i
    if best < 0:
        return reg
    j = best + len(tag)
    return reg[:best] + ("" if j == len(reg) else "x") + reg[j:]


def _module_name(dev: atdf.Device, source: str) -> str:
    dos, block = _source(source)
    for key, name in SOURCE_NAMES.items():
        if block.endswith(key):
            return name
    names = sorted({m.name for m in dev.modules.values() if m.id == dos})
    if len(names) == 1:
        return names[0]
    return re.sub(r"_pb_v\d+$|_v\d+$", "", block).upper() or "SFR"


def apply(dev: atdf.Device, path: str) -> None:
    """Replace @dev's modules and instances with the EDC's SFRs."""
    sfrs = read_sfrs(path)
    devid = device_id(path)
    by_inst: dict[str, list[Sfr]] = {}
    for s in sfrs:
        by_inst.setdefault(s.owner, []).append(s)
    # Layouts: (module source, ((name, offset, size), ...)) -> instances
    layouts: dict[tuple, list[str]] = {}
    for name, regs in by_inst.items():
        base = regs[0].addr
        tag = _tag(name)
        sig = tuple((family_name(r.name, tag), r.addr - base) for r in regs)
        layouts.setdefault((regs[0].source, sig), []).append(name)
    modules: dict[str, atdf.Module] = {}
    instances: list[atdf.Instance] = []
    used: dict[str, int] = {}
    for (source, sig), names in sorted(layouts.items(),
                                       key=lambda kv: by_inst[kv[1][0]][0].addr):
        mod_name = _module_name(dev, source)
        if mod_name in used:
            mod_name = f"{mod_name}_{names[0]}"
        used[mod_name] = 1
        first = by_inst[names[0]]
        base = first[0].addr
        tag = _tag(names[0])
        regs = []
        for s in first:
            reg_name = family_name(s.name, tag)
            impl = _bits(s.access, "nrcswC")
            ro = _bits(s.access, "r")
            rw = "R" if impl and not (impl & ~ro) else "RW"
            initval = _bits(s.por, "1")
            if reg_name == "DEVID" and devid is not None:
                initval = devid
            fields = [atdf.Bitfield(name=f.name, mask=f.mask & impl or f.mask,
                                    caption=f.caption, modes=(), values=None)
                      for f in s.fields]
            regs.append(atdf.Register(
                name=reg_name, offset=s.addr - base, size=4, count=1, rw=rw,
                initval=initval, access=None, atomic_op=None,
                access_size=None, modes=(), caption=s.desc, bitfields=fields,
                regmodes=[], impl_mask=impl or None, ro_mask=ro))
            for n, op in enumerate(s.portals):
                if op == "-" or op not in ("CLR", "SET", "INV"):
                    continue
                regs.append(atdf.Register(
                    name=reg_name + op, offset=s.addr - base + 4 * (n + 1),
                    size=4, count=1, rw="W", initval=None, access=None,
                    atomic_op=None, access_size=None, modes=(),
                    caption=f"{s.desc} ({op})", bitfields=fields,
                    regmodes=[], impl_mask=impl or None, ro_mask=ro))
        regs.sort(key=lambda r: r.offset)
        group = atdf.RegisterGroup(name=mod_name, caption="", size=None,
                                   aligned=None, modes=[], registers=regs,
                                   subgroups=[])
        dos, block = _source(source)
        modules[mod_name] = atdf.Module(name=mod_name, id=dos, version=block,
                                        name2=None, caption=block,
                                        groups={mod_name: group},
                                        value_groups={})
        for name in names:
            inst_base = by_inst[name][0].addr
            instances.append(atdf.Instance(
                name=name, module=mod_name, module_id=dos,
                module_version=block,
                groups=[atdf.InstanceGroup(name=mod_name,
                                           name_in_module=mod_name,
                                           address_space="base",
                                           base=inst_base, size=None)],
                signals=[], params={}))
    dev.modules = modules
    dev.instances = instances
    dev.extra["edc"] = os.path.basename(path)

# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Read a Microchip EDC device file (.PIC): the 8-bit PIC parts' answer to
the ATDF.

PIC10/12/16/18, PIC24, dsPIC and PIC32 MIPS packs describe their chips in
`edc/<device>.PIC`, an XML file of the MPLAB "crownking" EDC schema. What the
generator takes from it:

- ProgramSpace: the code, user ID, configuration, EEPROM, DIA, DCI and
  device ID sectors; the configuration bytes (DCRDef) and their fields;
- DataSpace: the SFR and GPR sectors, every SFRDef (address, reset values
  "por"/"mclr" as bit strings, access per bit, fields), the access bank
  (regionid "accessram" and "accesssfr");
- InterruptList: interrupt names and vector numbers (`irq`);
- ArchDef: the hardware stack depth; InstructionSet: the core
  ("cpu_pic18f_v6" for the K42/Q-series core, "egg" for the K40's);
- PinList: the names on each pin.

Bit strings list bit 7 first. Reset characters: 0/1, x (unknown), q (depends
on the condition), u (unchanged, in "mclr"), - (unimplemented). Access
characters: n (read/write), r (read only), w (write only), c (clear by
writing), s (set by writing), - (unimplemented).
"""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

NS = "{http://crownking/edc}"


def _a(el: ET.Element, name: str, default: str | None = None) -> str | None:
    return el.get(NS + name, default)


def _int(text: str | None, default: int = 0) -> int:
    if text is None or text == "":
        return default
    return int(text, 0)


@dataclass
class EdcField:
    name: str
    shift: int
    width: int


@dataclass
class EdcSfr:
    name: str
    addr: int
    width: int              # bits
    access: str
    por: str
    mclr: str
    module: str             # _modsrc without "DOS-...", or ""
    fields: list[EdcField] = field(default_factory=list)

    def mask_of(self, chars: str, s: str | None = None) -> int:
        """Bits whose character in @s (default: access) is in @chars."""
        s = self.access if s is None else s
        out = 0
        for i, ch in enumerate(reversed(s)):
            if ch in chars:
                out |= 1 << i
        return out

    @property
    def impl(self) -> int:
        return ~self.mask_of("-") & 0xff

    @property
    def wmask(self) -> int:
        return self.mask_of("nwcs")

    @property
    def por_value(self) -> int:
        return self.mask_of("1", self.por)

    @property
    def mclr_value(self) -> int:
        return self.mask_of("1", self.mclr)

    @property
    def mclr_keep(self) -> int:
        """Bits another reset leaves alone ('u' or 'q')."""
        return self.mask_of("uq", self.mclr)


@dataclass
class EdcConfig:
    name: str
    addr: int
    default: int
    impl: int
    fields: list[EdcField] = field(default_factory=list)


@dataclass
class EdcInterrupt:
    name: str
    irq: int
    desc: str


@dataclass
class EdcDevice:
    name: str
    path: str
    arch: str
    dsid: str
    instruction_set: str
    stack_depth: int
    bank_count: int
    code: tuple[int, int]
    sectors: dict[str, tuple[int, int]]     # regionid -> (begin, end)
    devid: int
    data_end: int
    access_ram: tuple[int, int]
    access_sfr: tuple[int, int]
    gpr: list[tuple[int, int]]
    sfrs: list[EdcSfr]
    config: list[EdcConfig]
    interrupts: list[EdcInterrupt]
    pins: list[list[str]]
    pack: str = ""
    pack_version: str = ""

    @property
    def symbol(self) -> str:
        return self.name.lower()

    def sfr(self, name: str) -> EdcSfr | None:
        for s in self.sfrs:
            if s.name == name:
                return s
        return None


def _fields(sfr_el: ET.Element) -> list[EdcField]:
    """The DS.0 mode's fields: consecutive from bit 0, AdjustPoint skips."""
    mode = None
    for m in sfr_el.iter(NS + "SFRMode"):
        if _a(m, "id") == "DS.0":
            mode = m
            break
    if mode is None:
        return []
    out, pos = [], 0
    for el in mode:
        if el.tag == NS + "AdjustPoint":
            pos += _int(_a(el, "offset"))
        elif el.tag == NS + "SFRFieldDef":
            width = _int(_a(el, "nzwidth"), 1)
            out.append(EdcField(_a(el, "cname") or _a(el, "name"), pos, width))
            pos += width
    return out


def _dcr_fields(dcr: ET.Element) -> list[EdcField]:
    mode = dcr.find(f"{NS}DCRModeList/{NS}DCRMode")
    if mode is None:
        return []
    out, pos = [], 0
    for el in mode:
        if el.tag == NS + "AdjustPoint":
            pos += _int(_a(el, "offset"))
        elif el.tag == NS + "DCRFieldDef":
            width = _int(_a(el, "nzwidth"), 1)
            out.append(EdcField(_a(el, "cname") or _a(el, "name"), pos, width))
            pos += width
    return out


def _module(el: ET.Element) -> str:
    src = _a(el, "_modsrc") or ""
    m = re.match(r"DOS-[0-9x]+[_-](.*?)\.Module$", src)
    return m.group(1) if m else src


def _pack_of(path: str) -> tuple[str, str]:
    """(pack name, version) from <packs>/Microchip/<pack>/<version>/edc/."""
    parts = os.path.normpath(path).split(os.sep)
    if len(parts) >= 4 and parts[-2].lower() == "edc":
        return parts[-4], parts[-3]
    return "", ""


def parse(path: str) -> EdcDevice:
    root = ET.parse(path).getroot()
    name = _a(root, "name")
    arch = _a(root, "arch") or ""
    traits = root.find(f"{NS}ArchDef/{NS}MemTraits")
    iset = root.find(f"{NS}InstructionSet")

    prog = root.find(f"{NS}ProgramSpace")
    sectors: dict[str, tuple[int, int]] = {}
    config: list[EdcConfig] = []
    devid = 0
    code = (0, 0)
    for el in prog.iter():
        rid = _a(el, "regionid")
        if el.tag == NS + "CodeSector" and rid == "page":
            code = (_int(_a(el, "beginaddr")), _int(_a(el, "endaddr")))
        elif rid and _a(el, "beginaddr") is not None:
            sectors.setdefault(rid, (_int(_a(el, "beginaddr")),
                                     _int(_a(el, "endaddr"))))
        if el.tag == NS + "DeviceIDSector":
            devid = _int(_a(el, "value"))
        if el.tag == NS + "DCRDef":
            config.append(EdcConfig(
                _a(el, "cname") or _a(el, "name"), _int(_a(el, "_addr")),
                _int(_a(el, "default"), 0xff), _int(_a(el, "impl"), 0xff),
                _dcr_fields(el)))

    data = root.find(f"{NS}DataSpace")
    data_end = _int(_a(data, "endaddr"))
    sfrs: list[EdcSfr] = []
    gpr: list[tuple[int, int]] = []
    access_ram = access_sfr = (0, 0)
    seen: set[str] = set()
    # Non-memory-mapped registers (simulator state such as TMR0_Prescale)
    nmmr = {id(e) for place in data.iter(NS + "NMMRPlace")
            for e in place.iter(NS + "SFRDef")}
    for el in data.iter():
        rid = _a(el, "regionid") or ""
        if el.tag in (NS + "GPRDataSector", NS + "SystemGPRDataSector"):
            r = (_int(_a(el, "beginaddr")), _int(_a(el, "endaddr")))
            if rid == "accessram":
                access_ram = r
            if r[0] < data_end and r not in gpr:
                gpr.append(r)
        elif el.tag == NS + "SFRDataSector" and rid == "accesssfr":
            access_sfr = (_int(_a(el, "beginaddr")), _int(_a(el, "endaddr")))
        elif el.tag == NS + "SFRDef":
            sname = _a(el, "cname") or _a(el, "name")
            addr = _int(_a(el, "_addr"))
            if sname in seen or addr >= data_end or id(el) in nmmr:
                continue
            seen.add(sname)
            sfrs.append(EdcSfr(sname, addr, _int(_a(el, "nzwidth"), 8),
                               _a(el, "access") or "", _a(el, "por") or "",
                               _a(el, "mclr") or "", _module(el), _fields(el)))
    sfrs.sort(key=lambda s: s.addr)
    gpr.sort()

    interrupts = [EdcInterrupt(_a(el, "cname"), _int(_a(el, "irq")),
                               _a(el, "desc") or "")
                  for el in root.iter(NS + "Interrupt")]
    pins = [[_a(v, "name") for v in pin.iter(NS + "VirtualPin")]
            for pin in root.iter(NS + "Pin")]
    pack, version = _pack_of(path)
    return EdcDevice(
        name=name, path=path, arch=arch, dsid=_a(root, "dsid") or "",
        instruction_set=_a(iset, "instructionsetid") if iset is not None
        else "",
        stack_depth=_int(_a(traits, "hwstackdepth"), 31) if traits is not None
        else 31,
        bank_count=_int(_a(traits, "bankcount"), 16) if traits is not None
        else 16,
        code=code, sectors=sectors, devid=devid, data_end=data_end,
        access_ram=access_ram, access_sfr=access_sfr, gpr=gpr, sfrs=sfrs,
        config=config, interrupts=interrupts, pins=pins, pack=pack,
        pack_version=version)

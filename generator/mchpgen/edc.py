# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Read a device from an EDC file (.PIC) of an 8-bit PIC device pack.

PIC10/12/16/18 (and PIC24, dsPIC, PIC32 MIPS) packs describe a chip in
edc/<device>.PIC, MPLAB's "EDC" XML, not in an ATDF. What the PIC16 models
need from it:

- program space: the code sector (program flash words), user ID, device ID,
  configuration words (DCRDef: address, default, implemented bits, fields),
  the EEPROM sector and the device information area (RegisterArray);
- data space: every SFR (SFRDef, also inside a JoinedSFRDef) with its
  address, per-bit access ("n" read/write, "r" read only, "w" write only,
  "c" clear only, "-" unimplemented, MSb first), POR and MCLR reset strings
  ("0", "1", "x" unknown, "q" depends, "u" unchanged), implemented mask and
  fields (SFRFieldDef, LSb first, AdjustPoint skips bits); the GPR sectors
  (shadows of the common RAM left out) and the linear data sector;
- the first PinList: each pin's names, the port pad (RA0) first.

Where an SFR carries edc:_modsrc ("DOS-01631_tmr_mid0_v1_8bit_rev2.Module")
that names the IP it belongs to; most core and port registers carry none.
"""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from .atdf import find_dfp

NS = {"edc": "http://crownking/edc"}
E = "{http://crownking/edc}"


def _int(text: str | None, default: int = 0) -> int:
    if text is None or text == "":
        return default
    return int(text, 0)


def _a(el: ET.Element, name: str, default: str = "") -> str:
    return el.get(E + name, default)


@dataclass
class Field:
    name: str
    shift: int
    width: int


@dataclass
class Sfr:
    name: str
    addr: int
    access: str             # 8 characters, MSb first
    por: str
    mclr: str
    impl: int
    module: str = ""        # the IP from edc:_modsrc, "" when unnamed
    joined: str = ""        # FSR0, TMR0, ... when part of a JoinedSFRDef
    fields: list[Field] = field(default_factory=list)

    def _mask(self, chars: str) -> int:
        bits = self.access.rjust(8, "-")[-8:]
        return sum(1 << (7 - i) for i, ch in enumerate(bits) if ch in chars)

    @property
    def implemented(self) -> int:
        """Implemented bits: those the access string gives a mode. The
        edc:impl attribute disagrees with it now and then, and is the one
        that is wrong where the data sheet says (PORTC: impl 0xC0 on every
        PIC16F1 part, eight RCn pads; T2CON: 0x7F, ON is bit 7)."""
        if len(self.access) == 8:
            return self._mask("nrwc")
        return self.impl

    @property
    def wmask(self) -> int:
        """Bits software can write (read/write, write only, clear only)."""
        return self._mask("nwc") & self.implemented

    @property
    def wonly(self) -> int:
        """Write-only bits: they read 0."""
        return self._mask("w") & self.implemented

    @staticmethod
    def _value(text: str, ones: str) -> int:
        bits = text.rjust(8, "-")[-8:]
        return sum(1 << (7 - i) for i, ch in enumerate(bits) if ch in ones)

    @property
    def por_value(self) -> int:
        """POR value: unknown ("x"), condition-dependent ("q") and
        unimplemented bits read 0 here."""
        return self._value(self.por, "1") & self.implemented


@dataclass
class ConfigWord:
    name: str
    addr: int
    default: int
    impl: int
    fields: list[Field] = field(default_factory=list)


@dataclass
class PicDevice:
    name: str
    path: str
    arch: str
    procid: int
    dsid: str
    psid: str
    dfp_name: str
    dfp_version: str
    flash_words: int
    devid: int
    userid: tuple[int, int]
    eeprom: tuple[int, int]             # word address range in program space
    configs: list[ConfigWord]
    dia: list[tuple[str, int, int]]     # array name, first address, words
    sfrs: list[Sfr]
    gpr: list[tuple[int, int]]          # banked GPR [begin, end), no shadows
    common: tuple[int, int]             # common RAM [begin, end)
    linear: tuple[int, int]             # FSR linear window [begin, end)
    hwstack: int
    pins: list[list[str]]
    package: str

    @property
    def symbol(self) -> str:
        return self.name.lower()

    @property
    def file(self) -> str:
        return os.path.basename(self.path)

    def sfr(self, name: str) -> Sfr | None:
        return next((s for s in self.sfrs if s.name == name), None)


def _fields(sfr_el: ET.Element) -> list[Field]:
    """The DS.0 mode's fields: listed from bit 0 up, AdjustPoint skips."""
    modes = sfr_el.findall("edc:SFRModeList/edc:SFRMode", NS)
    mode = next((m for m in modes if _a(m, "id") == "DS.0"),
                modes[0] if modes else None)
    out, pos = [], 0
    if mode is None:
        return out
    for el in mode:
        if el.tag == E + "AdjustPoint":
            pos += _int(_a(el, "offset"))
        elif el.tag == E + "SFRFieldDef":
            width = _int(_a(el, "nzwidth"), 1)
            out.append(Field(_a(el, "cname") or _a(el, "name"), pos, width))
            pos += width
    return out


def _module(el: ET.Element) -> str:
    src = _a(el, "_modsrc")
    m = re.fullmatch(r"DOS-\d+_?(.*)\.Module", src)
    if not m:
        return ""
    return m.group(1) or src.removesuffix(".Module")


def _sfr(el: ET.Element, joined: str = "") -> Sfr:
    return Sfr(name=_a(el, "cname"), addr=_int(_a(el, "_addr")),
               access=_a(el, "access"), por=_a(el, "por"),
               mclr=_a(el, "mclr"), impl=_int(_a(el, "impl"), 0xff),
               module=_module(el), joined=joined, fields=_fields(el))


def parse(path: str) -> PicDevice:
    root = ET.parse(path).getroot()
    name = _a(root, "name")
    prog = root.find("edc:ProgramSpace", NS)
    code = prog.findall("edc:CodeSector", NS)
    flash = max(_int(_a(c, "endaddr")) for c in code)
    uid = prog.find("edc:UserIDSector", NS)
    did = prog.find("edc:DeviceIDSector", NS)
    ee = prog.find("edc:EEDataSector", NS)
    configs = []
    for d in prog.findall("edc:ConfigFuseSector/edc:DCRDef", NS):
        fields, pos = [], 0
        mode = d.find("edc:DCRModeList/edc:DCRMode", NS)
        for el in (mode if mode is not None else []):
            if el.tag == E + "AdjustPoint":
                pos += _int(_a(el, "offset"))
            elif el.tag == E + "DCRFieldDef":
                width = _int(_a(el, "nzwidth"), 1)
                fields.append(Field(_a(el, "cname"), pos, width))
                pos += width
        configs.append(ConfigWord(_a(d, "cname"), _int(_a(d, "_addr")),
                                  _int(_a(d, "default")), _int(_a(d, "impl")),
                                  fields))
    dia = []
    for arr in prog.iter(E + "RegisterArray"):
        regs = arr.findall("edc:Register", NS)
        dia.append((_a(arr, "cname"), _int(_a(arr, "_addr")), len(regs)))

    data = root.find("edc:DataSpace", NS)
    sfrs, gpr, common = [], [], (0x70, 0x80)
    for sector in data.iter(E + "SFRDataSector"):
        for el in sector:
            if el.tag == E + "SFRDef":
                sfrs.append(_sfr(el))
            elif el.tag == E + "JoinedSFRDef":
                for sub in el.findall("edc:SFRDef", NS):
                    sfrs.append(_sfr(sub, _a(el, "cname")))
    for g in data.iter(E + "GPRDataSector"):
        span = (_int(_a(g, "beginaddr")), _int(_a(g, "endaddr")))
        if _a(g, "shadowidref"):
            continue
        if _a(g, "regionid") == "gprnobank":
            common = span
        else:
            gpr.append(span)
    lin = root.find("edc:IndirectSpace/edc:LinearDataSector", NS)
    linear = ((_int(_a(lin, "beginaddr")), _int(_a(lin, "endaddr")))
              if lin is not None else (0, 0))
    traits = root.find("edc:ArchDef/edc:MemTraits", NS)
    pinlist = root.find("edc:PinList", NS)
    pins = [[_a(v, "name") for v in p.findall("edc:VirtualPin", NS)]
            for p in (pinlist.findall("edc:Pin", NS)
                      if pinlist is not None else [])]
    dfp_name, dfp_version = find_dfp(path)
    return PicDevice(
        name=name, path=path, arch=_a(root, "arch"),
        procid=_int(_a(root, "procid")), dsid=_a(root, "dsid"),
        psid=_a(root, "psid"), dfp_name=dfp_name, dfp_version=dfp_version,
        flash_words=flash, devid=_int(_a(did, "value")),
        userid=(_int(_a(uid, "beginaddr")), _int(_a(uid, "endaddr"))),
        eeprom=((_int(_a(ee, "beginaddr")), _int(_a(ee, "endaddr")))
                if ee is not None else (0, 0)),
        configs=configs, dia=dia,
        sfrs=sorted(sfrs, key=lambda s: s.addr), gpr=sorted(gpr),
        common=common, linear=linear,
        hwstack=_int(_a(traits, "hwstackdepth"), 16) if traits is not None
        else 16,
        pins=pins,
        package=_a(pinlist, "desc") if pinlist is not None else "")

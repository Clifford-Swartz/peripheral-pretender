# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Microchip EDC device files (edc/<device>.PIC): one reader, every family.

PIC16, PIC18, PIC24/dsPIC and PIC32 MIPS packs describe their chips in
edc/<device>.PIC, MPLAB's "EDC" XML (namespace http://crownking/edc), the
file MPLAB X builds its views and its simulator from. PIC16, PIC18 and the
16-bit parts have no ATDF, so the EDC is all there is (pic16gen, pic18gen,
pic24gen); a PIC32 MIPS ATDF describes the chip but not its SFRs, which come
from the EDC beside it (apply(), called by atdf.parse()). parse() reads a
file into one Device whatever the family; what each generator takes from it
is in the family notes below.

What parse() reads:

  ProgramSpace  the sectors (CodeSector, UserIDSector, EEDataSector,
                DIASector, ..., with edc:regionid, beginaddr, endaddr), the
                user code sector (the largest one not reserved), the device
                ID (DeviceIDSector), the configuration words (DCRDef: address,
                default, implemented bits, fields) and the device
                information arrays (RegisterArray)
  DataSpace     the GPR sectors (shadows of the common RAM left out), the SFR
                sectors, every SFR, the data space end; PIC32 MIPS files
                have a PhysicalSpace instead, whose SFR sectors are read the
                same way
  InterruptList interrupts (edc:irq; a trailing "Interrupt" dropped from
                the name) and traps
  ArchDef       the hardware stack depth and bank count; InstructionSet: the
                core
  PinList       each pin's names, the port pad first; the peripheral outputs
                a remappable pin takes (RemappablePin, edc:ppsval)

An SFR (SFRDef) is any one inside an SFR sector: directly, inside a
JoinedSFRDef (a 16-bit pair such as TMR0 of TMR0L and TMR0H: `joined`) or
inside a MuxedSFRDef's SelectSFR (registers that share one address, chosen
by another register's bits, such as CRCOUTL/CRCSHIFTL/CRCXORL by CRCCON0:
`muxed`). Simulator state (NMMRPlace, TMR0_Prescale) is not inside an SFR
sector and is never read. Each name is taken once, and only below the data
space end when the file states one; SFRs are in address order.

Bit strings list the most significant bit first. Access characters: n
read/write, r read only, w write only, c cleared by writing, s set by
writing, - unimplemented. Reset (edc:por, edc:mclr) characters: 0, 1, x
unknown, q depends on the condition, u unchanged, - unimplemented. From
them, for every family: implemented bits are the access string's non-'-'
bits; writable its n, w, c, s bits; the POR and other-reset values its '1'
bits ('x' and 'q' read 0); fields come from the data sheet mode (DS.0, else
the first), listed from bit 0 up with AdjustPoint skipping bits.

Family special cases (kept so every generated file stays as it was):

  PIC16  (pic16gen) Implemented bits from the access string, never
         edc:impl: the attribute disagrees with it now and then and is the
         one that is wrong where the data sheet says (PORTC: impl 0xC0 on
         every PIC16F1 part, eight RCn pads; T2CON: 0x7F, ON is bit 7);
         Sfr.impl_attr keeps it for pic16gen's diagnostics. The POR value
         keeps an unimplemented bit whose POR string says 1, as in every
         family: the data sheet's "unimplemented, read as 1" (PIC16F15376
         TRISE<3>, DS40001866B Register 14-34; PIC16F15276 NVMADRH<7>).
         Multiplexed SFRs are kept, each by its own name, as on PIC18
         (PIC16F17146 CRCOUT/CRCSHFT/CRCXOR by CRCCON0 SETUP<1:0>), in
         document order, the one CRCCON0's reset value selects (SETUP = 00:
         CRCOUT) first; the pic16-soc model takes the first. The common RAM
         is the "gprnobank" sector (Device.common), the banked GPR the rest
         (Device.banked_gpr). IP names: pic16_module().
  PIC18  (pic18gen) Multiplexed SFRs are kept, each by its own name. The
         access bank: the "accessram" GPR and "accesssfr" SFR sectors. The
         interrupt vectors' PIR/PIE/IPR bits by field name; a core without
         the vectored controller (K40, Q10) lists no interrupts and its
         sources come from the PIRx/PIEx/IPRx fields: pic18_interrupts().
         IP names: pic18_module().
  PIC24  (pic24gen, dsPIC33 too) Dual-partition parts (dsPIC33CK..MP508)
         describe each flash layout in a ProgramSubspace: only the
         single-partition one (the default) is read. DEVID is the upper
         half of the DeviceIDSector's DEVID:DEVREV value (its mask). The
         RAM is the GPR sector, the SFR space the SFR sector. A profile's
         "sfr_reset" puts the data sheet's reset value over the EDC's POR
         string: override_por(). The IP name is _modsrc as written.
  PIC32  (atdf.parse() -> apply()) The SFRs replace the ATDF's modules and
         instances; each SFR X has its portals XCLR, XSET, XINV at +4, +8,
         +0xC (edc:portals); register names take the data sheet's family
         form (U1MODE -> UxMODE: family_name()); DEVID's reset is the
         DeviceIDSector value under its mask (DEVID<27:0>; the revision,
         VER<3:0>, is the silicon's).
"""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from . import atdf
from .notice import dfp_notice

E = "{http://crownking/edc}"
L = "{http://crownking/ltx}"

# The core an EDC file names (edc:arch) and its family
FAMILIES = {"16Exxx": "pic16", "18xxxx": "pic18", "24xxxx": "pic24",
            "33xxxx": "pic24", "32xxxx": "pic32"}

# Hardware stack depth when ArchDef does not state it
_STACK_DEPTH = {"pic16": 16, "pic18": 31}
# DeviceIDSector mask when the file states none: PIC32 DEVID<27:0>
_DEVID_MASK = {"pic32": 0x0FFFFFFF}


def _a(el: ET.Element | None, name: str, default: str = "") -> str:
    if el is None:
        return default
    return el.get(E + name, default)


def _int(text: str | None, default: int = 0) -> int:
    if text is None or text == "":
        return default
    return int(text, 0)


def _span(el: ET.Element) -> tuple[int, int]:
    return _int(_a(el, "beginaddr")), _int(_a(el, "endaddr"))


def bits(text: str, chars: str) -> int:
    """The bits of an MSB-first bit string whose character is in @chars."""
    out = 0
    for i, ch in enumerate(reversed(text)):
        if ch in chars:
            out |= 1 << i
    return out


@dataclass
class Field:
    name: str
    shift: int
    width: int
    desc: str = ""


@dataclass
class Sfr:
    name: str
    addr: int
    width: int              # bits
    access: str             # one character per bit, MSB first
    por: str
    mclr: str
    impl_attr: int          # edc:impl as written (PIC16: not trusted)
    desc: str = ""
    modsrc: str = ""        # edc:_modsrc as written
    module: str = ""        # the IP, in the family's form (see above)
    joined: str = ""        # the JoinedSFRDef: FSR0, TMR0, ...
    muxed: bool = False     # one of a MuxedSFRDef's SelectSFRs
    peripheral: str = ""    # ltx:baseofperipheral/memberofperipheral
    grp: str = ""           # edc:grp
    portals: list[str] = field(default_factory=list)   # PIC32: CLR SET INV
    fields: list[Field] = field(default_factory=list)

    @property
    def impl(self) -> int:
        """Implemented bits: those the access string gives a mode."""
        return bits(self.access, "-") ^ ((1 << len(self.access)) - 1)

    @property
    def wmask(self) -> int:
        """Bits software can write (read/write, write only, clear, set)."""
        return bits(self.access, "nwcs")

    @property
    def wonly(self) -> int:
        """Write-only bits: they read 0."""
        return bits(self.access, "w")

    @property
    def rmask(self) -> int:
        """Read-only bits."""
        return bits(self.access, "r")

    @property
    def por_value(self) -> int:
        """POR value: 'x', 'q' read 0; an unimplemented bit may read 1."""
        return bits(self.por, "1")

    @property
    def mclr_value(self) -> int:
        """Value after another reset (MCLR, WDT, ...)."""
        return bits(self.mclr, "1")

    @property
    def mclr_keep(self) -> int:
        """Bits another reset leaves alone ('u' or 'q')."""
        return bits(self.mclr, "uq")


@dataclass
class ConfigWord:
    name: str
    addr: int
    default: int
    impl: int
    fields: list[Field] = field(default_factory=list)


@dataclass
class Vector:
    name: str               # cname without "Interrupt"
    irq: int                # -1 for traps
    desc: str


@dataclass
class Region:
    tag: str                # CodeSector, EEDataSector, ...
    regionid: str
    begin: int
    end: int


@dataclass
class Device:
    name: str
    path: str
    arch: str
    family: str
    procid: int
    dsid: str
    psid: str
    instruction_set: str
    dfp_name: str
    dfp_version: str
    stack_depth: int
    bank_count: int
    regions: list[Region]           # program space, document order
    code: tuple[int, int]           # the user code sector
    devid_addr: int
    devid: int                      # 0: the file states none
    configs: list[ConfigWord]
    arrays: list[tuple[str, int, int]]  # RegisterArray: name, addr, words
    data_end: int                   # 0: the file states none
    gpr: list[tuple[int, int]]      # GPR sectors, no shadows, sorted
    gpr_regions: dict[str, tuple[int, int]]
    sfr_regions: list[Region]
    linear: tuple[int, int]         # PIC16: the FSR linear window
    sfrs: list[Sfr]
    vectors: list[Vector]
    traps: list[Vector]
    pins: list[list[str]]           # each package pin's names
    package: str
    pps_flavor: str
    pps_out: dict[str, int] = field(default_factory=dict)  # RPnR values
    # PIC32MX "complex-grouped" PPS: an output's group and each remappable
    # pin's ("RPF0": 2); RPnR takes an output of the pin's own group only
    pps_out_group: dict[str, int] = field(default_factory=dict)
    pps_pin_group: dict[str, int] = field(default_factory=dict)
    # The pack's copyright and licence notice for this file (notice.py)
    notice: dict = field(default_factory=dict)

    @property
    def symbol(self) -> str:
        return self.name.lower()

    @property
    def file(self) -> str:
        return os.path.basename(self.path)

    def sfr(self, name: str) -> Sfr | None:
        return next((s for s in self.sfrs if s.name == name), None)

    def span(self, tag: str) -> tuple[int, int]:
        """The first program-space sector of kind @tag, or (0, 0)."""
        r = next((r for r in self.regions if r.tag == tag), None)
        return (r.begin, r.end) if r else (0, 0)

    @property
    def sectors(self) -> dict[str, tuple[int, int]]:
        """Program-space sectors by edc:regionid, the code sector aside."""
        out: dict[str, tuple[int, int]] = {}
        for r in self.regions:
            if r.tag != "CodeSector":
                out.setdefault(r.regionid, (r.begin, r.end))
        return out

    # PIC16
    @property
    def common(self) -> tuple[int, int]:
        """PIC16: the common RAM every bank shares."""
        return self.gpr_regions.get("gprnobank", (0x70, 0x80))

    @property
    def banked_gpr(self) -> list[tuple[int, int]]:
        """PIC16: the banked GPR sectors, the common RAM aside."""
        return [g for g in self.gpr if g != self.common]

    # PIC18
    @property
    def access_ram(self) -> tuple[int, int]:
        """PIC18: the GPR half of the access bank."""
        return self.gpr_regions.get("accessram", (0, 0))

    @property
    def access_sfr(self) -> tuple[int, int]:
        """PIC18: the SFR half of the access bank."""
        r = next((r for r in self.sfr_regions if r.regionid == "accesssfr"),
                 None)
        return (r.begin, r.end) if r else (0, 0)

    # PIC24
    @property
    def ram(self) -> tuple[int, int]:
        """PIC24: data RAM, the GPR sector."""
        return self.gpr[0] if self.gpr else (0, 0)

    @property
    def sfr_space(self) -> tuple[int, int]:
        """PIC24: the SFR sector."""
        r = self.sfr_regions[0] if self.sfr_regions else None
        return (r.begin, r.end) if r else (0, 0)


def family_of(root: ET.Element, path: str = "") -> str:
    arch = _a(root, "arch")
    if arch not in FAMILIES:
        raise ValueError(f"{path}: no family for EDC core {arch}")
    return FAMILIES[arch]


def _fields(el: ET.Element, kind: str = "SFR") -> list[Field]:
    """The data sheet mode's fields (DS.0, else the first mode)."""
    modes = list(el.iter(E + kind + "Mode"))
    mode = next((m for m in modes if _a(m, "id") == "DS.0"),
                modes[0] if modes else None)
    out: list[Field] = []
    if mode is None:
        return out
    pos = 0
    for f in mode:
        if f.tag == E + "AdjustPoint":
            pos += _int(_a(f, "offset"))
        elif f.tag == E + kind + "FieldDef":
            width = _int(_a(f, "nzwidth"), 1)
            out.append(Field(_a(f, "cname") or _a(f, "name"), pos, width,
                             _a(f, "desc")))
            pos += width
    return out


def pic16_module(src: str) -> str:
    """PIC16 IP name, in pic18_module()'s form: _modsrc without its DOS
    document id and ".Module". The id may carry a revision letter and is
    followed by "_" or "-"; ".Module" may be doubled:
    "DOS-01631_tmr_mid0_v1_8bit_rev2.Module" -> "tmr_mid0_v1_8bit_rev2",
    "DOS-01444B_NCO_v1_a.Module" -> "NCO_v1_a", "DOS-04189-cla_clc_v6_RevA1
    .Module" -> "cla_clc_v6_RevA1", "DOS-02728_cmp_rr_ctrl_v1_153XX.Module
    .Module" -> "cmp_rr_ctrl_v1_153XX". A source that names no block keeps
    its id ("DOS-01499.Module" -> "DOS-01499"); no source -> ""."""
    m = re.fullmatch(r"(?:DOS-[0-9A-Za-z]+?[_-](?=.))?(.*?)(?:\.Module)+",
                     src)
    return m.group(1) if m else src


def pic18_module(src: str) -> str:
    """PIC18 IP name: _modsrc without "DOS-<id>_" (or "-") and ".Module"
    ("DOS-xxxx_pps_mid_v3_input_Q43_8bit"); as written when that does not
    fit ("DOS-01499.Module")."""
    m = re.match(r"DOS-[0-9x]+[_-](.*?)\.Module$", src)
    return m.group(1) if m else src


def _source(modsrc: str) -> tuple[str, str]:
    """PIC32: (DOS id, block) of "DOS-00734_uart_irda_pb_v1.Module"."""
    m = re.match(r"DOS-(\d+)[a-z]?_(.*)\.Module$", modsrc or "")
    if not m:
        return "", modsrc or ""
    return m[1], m[2]


_MODULE_NAME = {"pic16": pic16_module, "pic18": pic18_module,
                "pic24": lambda src: src,
                "pic32": lambda src: _source(src)[1]}


def _sfr_defs(el: ET.Element, joined: str = "", muxed: bool = False):
    """(SFRDef, joined, muxed) below @el, in document order."""
    for c in el:
        if c.tag == E + "SFRDef":
            yield c, joined, muxed
        elif c.tag == E + "JoinedSFRDef":
            yield from _sfr_defs(c, _a(c, "cname"), muxed)
        elif c.tag == E + "MuxedSFRDef":
            yield from _sfr_defs(c, joined, True)
        else:
            yield from _sfr_defs(c, joined, muxed)


def _sfr(el: ET.Element, family: str, joined: str, muxed: bool) -> Sfr:
    access = _a(el, "access")
    width = len(access) or _int(_a(el, "nzwidth"), 8)
    owner = (el.get(L + "baseofperipheral") or
             el.get(L + "memberofperipheral") or "").split()
    src = _a(el, "_modsrc")
    return Sfr(name=_a(el, "cname") or _a(el, "name"),
               addr=_int(_a(el, "_addr")), width=width, access=access,
               por=_a(el, "por"), mclr=_a(el, "mclr"),
               impl_attr=_int(_a(el, "impl"), (1 << width) - 1),
               desc=_a(el, "desc"), modsrc=src,
               module=_MODULE_NAME[family](src), joined=joined, muxed=muxed,
               peripheral=owner[0] if owner else "", grp=_a(el, "grp"),
               portals=_a(el, "portals").split(), fields=_fields(el))


def _program(root: ET.Element) -> list[ET.Element]:
    """The program space's elements in document order; of the
    ProgramSubspaces of a dual-partition part, the single-partition one."""
    prog = root.find(E + "ProgramSpace")
    if prog is None:
        return []
    subs = prog.findall(E + "ProgramSubspace")
    main = next((s for s in subs if _a(s, "partitionmode") == "single"),
                subs[0]) if subs else None
    out: list[ET.Element] = []

    def walk(el: ET.Element):
        for c in el:
            if c.tag == E + "ProgramSubspace" and c is not main:
                continue
            out.append(c)
            walk(c)
    walk(prog)
    return out


def parse(path: str) -> Device:
    root = ET.parse(path).getroot()
    family = family_of(root, path)

    regions, configs, arrays, code_sectors = [], [], [], []
    for el in _program(root):
        tag = el.tag[len(E):]
        rid = _a(el, "regionid")
        if rid and _a(el, "beginaddr", None) is not None:
            regions.append(Region(tag, rid, *_span(el)))
        if tag == "CodeSector" and _a(el, "isreserved") != "true":
            code_sectors.append(_span(el))
        elif tag == "DCRDef":
            width = _int(_a(el, "nzwidth"), 8)
            configs.append(ConfigWord(
                _a(el, "cname") or _a(el, "name"), _int(_a(el, "_addr")),
                _int(_a(el, "default"), (1 << width) - 1),
                _int(_a(el, "impl"), (1 << width) - 1), _fields(el, "DCR")))
        elif tag == "RegisterArray":
            arrays.append((_a(el, "cname"), _int(_a(el, "_addr")),
                           len(el.findall(E + "Register"))))
    code = max(code_sectors, key=lambda s: s[1], default=(0, 0))

    did = next(root.iter(E + "DeviceIDSector"), None)
    devid = 0
    if _a(did, "value"):
        mask = _int(_a(did, "mask"), _DEVID_MASK.get(family, 0))
        devid = _int(_a(did, "value"))
        if mask:
            devid = (devid & mask) >> ((mask & -mask).bit_length() - 1)

    data = root.find(E + "DataSpace")
    data_end = _int(_a(data, "endaddr"))
    gpr: list[tuple[int, int]] = []
    gpr_regions: dict[str, tuple[int, int]] = {}
    for el in (data.iter() if data is not None else ()):
        if el.tag not in (E + "GPRDataSector", E + "SystemGPRDataSector"):
            continue
        span = _span(el)
        if _a(el, "shadowidref") or (data_end and span[0] >= data_end):
            continue
        gpr_regions.setdefault(_a(el, "regionid"), span)
        if span not in gpr:
            gpr.append(span)
    lin = root.find(f"{E}IndirectSpace/{E}LinearDataSector")

    sfrs, sfr_regions, seen = [], [], set()
    for sector in root.iter(E + "SFRDataSector"):
        sfr_regions.append(Region("SFRDataSector", _a(sector, "regionid"),
                                  *_span(sector)))
        for el, joined, muxed in _sfr_defs(sector):
            if _a(el, "_addr", None) is None:
                continue
            s = _sfr(el, family, joined, muxed)
            if s.name in seen or (data_end and s.addr >= data_end):
                continue
            seen.add(s.name)
            sfrs.append(s)
    sfrs.sort(key=lambda s: s.addr)

    vectors, traps = [], []
    for il in root.findall(E + "InterruptList"):
        for el in il:
            name = re.sub(r"Interrupt$", "", _a(el, "cname"))
            if el.tag == E + "Interrupt":
                vectors.append(Vector(name, _int(_a(el, "irq")),
                                      _a(el, "desc")))
            elif el.tag == E + "Trap":
                traps.append(Vector(name, -1, _a(el, "desc")))

    pl = root.find(E + "PinList")
    pins, pps_out, pps_out_group, pps_pin_group = [], {}, {}, {}
    if pl is not None:
        pins = [[_a(v, "name") for v in p.findall(E + "VirtualPin")]
                for p in pl.findall(E + "Pin")]
        # Remappable pins' groups (PIC32MX: VirtualPin RPF0 ppsgroup 2)
        for p in pl.findall(E + "Pin"):
            for v in p.findall(E + "VirtualPin"):
                if (re.fullmatch(r"RP[A-K]\d+", _a(v, "name")) and
                        _a(v, "ppsgroup", None) is not None):
                    pps_pin_group[_a(v, "name")] = _int(_a(v, "ppsgroup"))
        # Peripheral outputs a remappable pin can take (RPORx.RPnR values)
        for rp in pl.findall(E + "RemappablePin"):
            if _a(rp, "direction") != "out":
                continue
            for v in rp.findall(E + "VirtualPin"):
                if _a(v, "ppsval", None) is not None:
                    pps_out[_a(v, "name")] = _int(_a(v, "ppsval"))
                    if _a(v, "ppsgroup", None) is not None:
                        pps_out_group[_a(v, "name")] = \
                            _int(_a(v, "ppsgroup"))

    traits = root.find(f"{E}ArchDef/{E}MemTraits")
    iset = root.find(E + "InstructionSet")
    dfp_name, dfp_version = atdf.find_dfp(path)
    return Device(
        name=_a(root, "name"), path=path, arch=_a(root, "arch"),
        family=family, procid=_int(_a(root, "procid")),
        dsid=_a(root, "dsid"), psid=_a(root, "psid"),
        instruction_set=_a(iset, "instructionsetid"),
        dfp_name=dfp_name, dfp_version=dfp_version,
        stack_depth=_int(_a(traits, "hwstackdepth"),
                         _STACK_DEPTH.get(family, 0)),
        bank_count=_int(_a(traits, "bankcount"), 16),
        regions=regions, code=code, devid_addr=_int(_a(did, "beginaddr")),
        devid=devid, configs=configs, arrays=arrays, data_end=data_end,
        gpr=sorted(gpr), gpr_regions=gpr_regions, sfr_regions=sfr_regions,
        linear=_span(lin) if lin is not None else (0, 0), sfrs=sfrs,
        vectors=vectors, traps=traps, pins=pins, package=_a(pl, "desc"),
        pps_flavor=_a(pl, "ppsflavor"), pps_out=pps_out,
        pps_out_group=pps_out_group, pps_pin_group=pps_pin_group,
        notice=dfp_notice(path))


# PIC18: interrupt sources and their PIR/PIE/IPR bits

def _field_bit(dev: Device, name: str, prefix: str):
    """(address, bit) of one-bit field @name of an SFR named @prefix..."""
    for s in dev.sfrs:
        if not s.name.startswith(prefix):
            continue
        for f in s.fields:
            if f.name == name and f.width == 1:
                return s.addr, f.shift
    return None


def pic18_interrupts(dev: Device):
    """(vector, name, flag, enable, priority), each bit (addr, bit) or None,
    and the vectors without a flag or enable bit. The bits are the PIRx,
    PIEx, IPRx fields <name>IF, <name>IE, <name>IP (SWINT: SWIF)."""
    out, missing = [], []
    if not dev.vectors:
        return _pic18_legacy_interrupts(dev), []
    for i in sorted(dev.vectors, key=lambda i: i.irq):
        base = i.name[:-3] if i.name.endswith("INT") and \
            _field_bit(dev, i.name + "IF", "PIR") is None else i.name
        flag = _field_bit(dev, base + "IF", "PIR")
        enable = _field_bit(dev, base + "IE", "PIE")
        prio = _field_bit(dev, base + "IP", "IPR")
        if flag is None or enable is None:
            missing.append(i.name)
            continue
        out.append((i.irq, i.name, flag, enable, prio))
    return out, missing


def _pic18_legacy_interrupts(dev: Device):
    """A core without the vectored controller (K40, Q10) has no vector
    numbers and its .PIC lists no interrupts: every <name>IF bit of a PIRx
    register with its <name>IE (and <name>IP) is a source, numbered in
    PIR order."""
    out = []
    pirs = sorted((s for s in dev.sfrs if re.fullmatch(r"PIR\d+", s.name)),
                  key=lambda s: s.addr)
    for s in pirs:
        for f in sorted(s.fields, key=lambda f: f.shift):
            if f.width != 1 or not f.name.endswith("IF"):
                continue
            base = f.name[:-2]
            enable = _field_bit(dev, base + "IE", "PIE")
            if enable is None:
                continue
            prio = _field_bit(dev, base + "IP", "IPR")
            out.append((len(out), base, (s.addr, f.shift), enable, prio))
    return out


# PIC24: the data sheet's reset value over the EDC's POR string

def override_por(sfr: Sfr, value: int) -> str:
    """Set @sfr's POR string to @value on its implemented bits (a profile's
    sfr_reset: {REG: {value: 0x8000, source: "..."}}); return the old one."""
    old = sfr.por
    sfr.por = "".join("1" if value >> i & 1 else ("-" if c == "-" else "0")
                      for i, c in zip(range(sfr.width - 1, -1, -1), old))
    return old


# PIC32 MIPS: the EDC's SFRs as the ATDF device's modules and instances
#
# The ATDFs of the PIC32 MIPS packs describe the chip (memory, interrupt
# vectors, the configuration space) but not its SFRs well: one register
# group holds every UART's registers, port registers repeat one bitfield
# name per bit, and there are no CLR, SET and INV registers. apply()
# replaces an ATDF Device's modules and instances with the EDC's, so that
# the rest of the generator runs unchanged:
#
#   instances  the SFRs of one peripheral (ltx:baseofperipheral, then
#              ltx:memberofperipheral, then edc:grp; the PPS input and
#              output selectors, which name none, by their module source)
#   modules    instances of one module source with one register layout; a
#              second layout of the same source (the DMA controller beside
#              its channels) is a module of its own
#   registers  named as in the data sheet's family form: the instance's
#              number or port letter becomes x in the middle of a name and
#              goes at its end (U1MODE -> UxMODE, TMR2 -> TMR, ANSELB ->
#              ANSEL), so one model serves every instance; X, XCLR, XSET
#              and XINV at +0, +4, +8, +0xC from edc:portals
#   bits       implemented and read-only from the access string, reset
#              from edc:por; fields of the data sheet mode narrower than
#              32 bits; DEVID's reset is the DeviceIDSector value

# Module sources of one DOS id that are different blocks (01618 is the
# "TRAE" integration: the interrupt controller, ports, configuration, PPS)
SOURCE_NAMES = {"int_evic": "INT", "Ports": "GPIO", "Config": "CFG",
                "RPINRx": "PPSIN", "RPORx": "PPSOUT"}


def edc_path(atdf_path: str, device: str) -> str | None:
    """<pack>/edc/<device>.PIC beside <pack>/atdf/<device>.atdf"""
    pack = os.path.dirname(os.path.dirname(os.path.abspath(atdf_path)))
    path = os.path.join(pack, "edc", f"{device}.PIC")
    return path if os.path.isfile(path) else None


# PIC32MM: the "SABA" integration (DOS 02610) is one module source for the
# interrupt controller, the PPS, the peripheral module disables and the
# configuration block, their SFRs spread over the SFR space (DS60001324B
# Table 4-2 onwards). Its SFRs go to blocks by name, as the data sheet's
# chapters have them; the ports keep their edc:grp (PORTA..)
SABA_BLOCKS = [(r"RPCON|RPINR\d+", "PPSIN"), (r"RPOR\d+", "PPSOUT"),
               (r"PMDCON|PMD\d+", "PMD"),
               (r"INTCON|PRISS|INTSTAT|IPTMR|IFS\d+|IEC\d+|IPC\d+|OFF\d+", "INT"),
               (r"ANCFG", "ANCFG"), (r"CFGCON|DEVID|SYSKEY", "CFG")]


def _saba(s: Sfr) -> str | None:
    """The block of a SABA SFR (SABA_BLOCKS), None for another source"""
    if not _source(s.modsrc)[1].startswith("SABA"):
        return None
    for pattern, block in SABA_BLOCKS:
        if re.fullmatch(pattern, s.name):
            return block
    return None


def _owner(s: Sfr) -> str:
    """The instance a PIC32 SFR belongs to."""
    block = _source(s.modsrc)[1]
    return _saba(s) or s.peripheral or s.grp or \
        SOURCE_NAMES.get(block.split("_")[-1], block.upper())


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
    pic = parse(path)
    by_inst: dict[str, list[Sfr]] = {}
    for s in pic.sfrs:
        by_inst.setdefault(_owner(s), []).append(s)
    # Layouts: (module source, ((name, offset), ...)) -> instances
    layouts: dict[tuple, list[str]] = {}
    for name, regs in by_inst.items():
        base = regs[0].addr
        tag = _tag(name)
        sig = tuple((family_name(r.name, tag), r.addr - base) for r in regs)
        layouts.setdefault((regs[0].modsrc, sig), []).append(name)
    modules: dict[str, atdf.Module] = {}
    instances: list[atdf.Instance] = []
    used: dict[str, int] = {}
    for (source, sig), names in sorted(layouts.items(),
                                       key=lambda kv: by_inst[kv[1][0]][0].addr):
        mod_name = _module_name(dev, source)
        if _source(source)[1].startswith("SABA"):
            # PIC32MM: the blocks of SABA_BLOCKS, and the ports
            mod_name = "GPIO" if names[0].startswith("PORT") else \
                _saba(by_inst[names[0]][0]) or mod_name
        if mod_name in used:
            mod_name = f"{mod_name}_{names[0]}"
        used[mod_name] = 1
        first = by_inst[names[0]]
        base = first[0].addr
        tag = _tag(names[0])
        regs = []
        for s in first:
            reg_name = family_name(s.name, tag)
            impl, ro = s.impl, s.rmask
            rw = "R" if impl and not (impl & ~ro) else "RW"
            initval = s.por_value
            if reg_name == "DEVID" and pic.devid:
                initval = pic.devid
            fields = []
            for f in s.fields:
                if f.width >= 32 or not f.name:
                    continue
                mask = ((1 << f.width) - 1) << f.shift
                fields.append(atdf.Bitfield(name=f.name, mask=mask & impl or
                                            mask, caption=f.desc, modes=(),
                                            values=None))
            regs.append(atdf.Register(
                name=reg_name, offset=s.addr - base, size=4, count=1, rw=rw,
                initval=initval, access=None, atomic_op=None,
                access_size=None, modes=(), caption=s.desc, bitfields=fields,
                regmodes=[], impl_mask=impl or None, ro_mask=ro))
            for n, op in enumerate(s.portals):
                if op not in ("CLR", "SET", "INV"):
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
    # PPS outputs (PIC32MX: grouped): each remappable pin's RPnR register,
    # pad and group; each output's group and value
    dev.pps = {
        "pins": sorted((name, name[2:], g)
                       for name, g in pic.pps_pin_group.items()),
        "outs": sorted((name, pic.pps_out_group[name], v)
                       for name, v in pic.pps_out.items()
                       if name in pic.pps_out_group),
    }

# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Microchip EDC device files (edc/<device>.PIC) -> dataclasses.

PIC24, dsPIC, PIC16/18 and PIC32MX packs describe their chips in EDC XML
(namespace http://crownking/edc), not ATDF. This reader keeps what the
generator needs for the 16-bit parts: the SFRs with their access strings,
POR values and fields, the interrupt and trap lists, the program and data
space sectors, the configuration words and the pins' functions. No
interpretation here (see pic24gen.py).

Access strings, one character per bit, MSB first: 'n' read/write, 'r'
read-only, 'w' write-only, 'c' clearable, 's' settable, '-' unimplemented.
POR strings: '0', '1', 'x' unknown, 'q' depends on configuration, '-'.
"""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

NS = "{http://crownking/edc}"


def _a(el, name: str, default=None):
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
    access: str             # MSB first, one char per bit
    por: str
    module: str             # _modsrc
    fields: list[EdcField] = field(default_factory=list)

    def _bits(self, s: str, chars: str) -> int:
        v = 0
        for i, ch in enumerate(reversed(s)):
            if ch in chars:
                v |= 1 << i
        return v

    @property
    def impl(self) -> int:
        return self._bits(self.access, "nrwcs")

    @property
    def writable(self) -> int:
        return self._bits(self.access, "nwcs")

    @property
    def reset(self) -> int:
        return self._bits(self.por, "1")


@dataclass
class EdcVector:
    name: str               # cname without "Interrupt"
    irq: int                # -1 for traps
    desc: str


@dataclass
class EdcConfigWord:
    name: str
    addr: int
    default: int
    impl: int
    fields: list[EdcField] = field(default_factory=list)


@dataclass
class EdcDevice:
    name: str
    path: str
    arch: str
    procid: int
    dsid: str
    instruction_set: str
    dfp: str
    dfp_version: str
    code_end: int           # first program address after the code sector
    ivt: tuple[int, int]
    devid_addr: int
    devid: int              # DEVID word (the upper half of the EDC value)
    gpr: tuple[int, int]    # RAM, data addresses
    sfr: tuple[int, int]
    sfrs: list[EdcSfr]
    traps: list[EdcVector]
    vectors: list[EdcVector]
    config: list[EdcConfigWord]
    pins: list[list[str]]   # each package pin's functions
    pps_flavor: str
    pps_out: dict[str, int] = field(default_factory=dict)  # RPnR values


def _fields(sfrdef, width: int, kind: str = "SFR") -> list[EdcField]:
    """The first mode's fields, laid out from bit 0 with AdjustPoints."""
    out = []
    modes = sfrdef.find(NS + f"{kind}ModeList")
    if modes is None:
        return out
    mode = modes.find(NS + f"{kind}Mode")
    if mode is None:
        return out
    pos = 0
    for el in mode:
        tag = el.tag[len(NS):]
        if tag == "AdjustPoint":
            pos += _int(_a(el, "offset"))
        elif tag in ("SFRFieldDef", "DCRFieldDef"):
            w = _int(_a(el, "nzwidth"), 1)
            out.append(EdcField(_a(el, "cname"), pos, w))
            pos += w
    return out


def _pack(path: str) -> tuple[str, str]:
    """(DFP name, version) from <pack>/<version>/edc/<device>.PIC."""
    parts = os.path.normpath(os.path.abspath(path)).split(os.sep)
    try:
        i = parts.index("edc")
        return parts[i - 2], parts[i - 1]
    except (ValueError, IndexError):
        return "", ""


def parse(path: str) -> EdcDevice:
    root = ET.parse(path).getroot()
    name = _a(root, "name")
    iset = root.find(NS + "InstructionSet")
    ps = root.find(NS + "ProgramSpace")
    # Dual-partition parts (dsPIC33CK..MP508) describe each flash layout
    # in a ProgramSubspace: take the single-partition one (the default)
    subs = ps.findall(NS + "ProgramSubspace")
    main = next((s for s in subs if _a(s, "partitionmode") == "single"),
                subs[0]) if subs else ps
    # The user code sector (some parts reserve a small one before it)
    code = max((c for c in main.findall(NS + "CodeSector")
                if _a(c, "isreserved") != "true"),
               key=lambda c: _int(_a(c, "endaddr")))
    ivt = main.find(NS + "VectorSector")
    devid = ps.find(NS + "DeviceIDSector")
    ds = root.find(NS + "DataSpace")
    gpr = ds.find(".//" + NS + "GPRDataSector")
    sfrsec = ds.find(".//" + NS + "SFRDataSector")

    sfrs = []
    for el in sfrsec.iter(NS + "SFRDef"):
        access = _a(el, "access", "")
        sfrs.append(EdcSfr(name=_a(el, "cname"), addr=_int(_a(el, "_addr")),
                           width=len(access) or _int(_a(el, "nzwidth"), 16),
                           access=access, por=_a(el, "por", ""),
                           module=_a(el, "_modsrc", ""),
                           fields=_fields(el, len(access))))
    sfrs.sort(key=lambda s: (s.addr, s.name))

    traps, vectors = [], []
    il = root.find(NS + "InterruptList")
    if il is not None:
        for el in il:
            tag = el.tag[len(NS):]
            cname = re.sub(r"Interrupt$", "", _a(el, "cname", ""))
            if tag == "Trap":
                traps.append(EdcVector(cname, -1, _a(el, "desc", "")))
            elif tag == "Interrupt":
                vectors.append(EdcVector(cname, _int(_a(el, "irq")),
                                         _a(el, "desc", "")))

    config = []
    others = [s for s in ps if s.tag != NS + "ProgramSubspace"]
    for sec in ([main] + others) if subs else others:
        for el in sec.iter(NS + "DCRDef"):
            config.append(EdcConfigWord(_a(el, "cname"),
                                        _int(_a(el, "_addr")),
                                        _int(_a(el, "default"), 0xffffff),
                                        _int(_a(el, "impl"), 0xffffff),
                                        _fields(el, 24, "DCR")))

    pins, pps_out = [], {}
    pl = root.find(NS + "PinList")
    if pl is not None:
        for pin in pl.findall(NS + "Pin"):
            pins.append([_a(v, "name") for v in pin.findall(NS + "VirtualPin")])
        # Peripheral outputs a remappable pin can take (RPORx.RPnR values)
        for rp in pl.findall(NS + "RemappablePin"):
            if _a(rp, "direction") != "out":
                continue
            for v in rp.findall(NS + "VirtualPin"):
                if _a(v, "ppsval") is not None:
                    pps_out[_a(v, "name")] = _int(_a(v, "ppsval"))

    dfp, ver = _pack(path)
    devid_value = _int(_a(devid, "value")) if devid is not None else 0
    return EdcDevice(
        name=name, path=path, arch=_a(root, "arch", ""),
        procid=_int(_a(root, "procid")), dsid=_a(root, "dsid", ""),
        instruction_set=_a(iset, "instructionsetid", "") if iset is not None
        else "",
        dfp=dfp, dfp_version=ver,
        code_end=_int(_a(code, "endaddr")),
        ivt=(_int(_a(ivt, "beginaddr")), _int(_a(ivt, "endaddr"))),
        devid_addr=_int(_a(devid, "beginaddr")) if devid is not None else 0,
        devid=(devid_value >> 16) & 0xffff,
        gpr=(_int(_a(gpr, "beginaddr")), _int(_a(gpr, "endaddr"))),
        sfr=(_int(_a(sfrsec, "beginaddr")), _int(_a(sfrsec, "endaddr"))),
        sfrs=sfrs, traps=traps, vectors=vectors, config=config, pins=pins,
        pps_flavor=_a(pl, "ppsflavor", "") if pl is not None else "",
        pps_out=pps_out)

# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""PIC24 and dsPIC devices from their EDC files (edc.py) -> pp-qemu tables.

Outputs, per device:

  include/hw/pic24/<device>_gen.h   memory map, SFR table (MchpRegInfo,
                                    absolute data addresses), interrupt
                                    vectors and traps, configuration words,
                                    port pins and their RPn numbers, and the
                                    Pic24DeviceInfo the pic24-soc model is
                                    built from
  devices/<device>.json             the same for tools (schema pp-device/1)
  generator/out/report-<device>.md  where it came from

SFR semantics: implemented bits are the access string's non-'-' bits,
writable bits its 'n', 'w', 'c' and 's' bits, reset the POR string's '1'
bits ('x' and 'q' read as 0). A profile (profiles/<device>.yaml) may add
"references" and "silicon_revisions" (DEVREV values).
"""

from __future__ import annotations

import json
import os
import re

from . import GENERATOR, notice
from .cgen import c_str, struct_entry
from . import edc as edcfile
from .edc import Device

# The cores, from the EDC instruction set id
CPU_TYPES = {
    "pic24v2": "pic24f",
    "pic24": "pic24f",
    "pic24e": "pic24e",
    "dspic33c": "dspic33",
    "dspic33e": "dspic33",
    "dspic33f": "dspic33",
    "dspic30f": "dspic33",
    # dsPIC33C: the CPU module is DOS-02551_cpu_16bit_v7
    "cpu_16bit_v7": "dspic33",
}

# Instruction set ids shared across PIC24 (24xxxx) and dsPIC (33xxxx / 30xxxx)
# EDC files, disambiguated by edc:arch:
#   - "lightning": PIC24E (24xxxx -> pic24e), dsPIC33E (33xxxx -> dspic33)
#   - "dspicv2":   PIC24H/MC (24xxxx -> pic24f), dsPIC33F (33xxxx -> dspic33),
#                  dsPIC30F (30xxxx -> dspic33)
#   - "dspic":     legacy PIC24F (24xxxx -> pic24f), dsPIC33/30F (-> dspic33)
ARCH_CPU_TYPES = {
    ("24xxxx", "lightning"): "pic24e",
    ("33xxxx", "lightning"): "dspic33",
    ("24xxxx", "dspicv2"): "pic24f",
    ("33xxxx", "dspicv2"): "dspic33",
    ("30xxxx", "dspicv2"): "dspic33",
    ("24xxxx", "dspic"): "pic24f",
    ("33xxxx", "dspic"): "dspic33",
    ("30xxxx", "dspic"): "dspic33",
}


class Pic24Device:
    """An EDC device and the profile facts the writers need."""

    def __init__(self, edc: Device, profile: dict | None = None):
        self.edc = edc
        self.profile = profile or {}
        self.symbol = edc.name.lower()
        self.diags: list[str] = []
        iset = edc.instruction_set.lower()
        self.cpu = CPU_TYPES.get(iset) or ARCH_CPU_TYPES.get((edc.arch, iset))
        if self.cpu is None:
            raise ValueError(f"{edc.name}: instruction set "
                             f"{edc.instruction_set!r} has no CPU type")
        # The data sheet over the EDC's POR string: profile "sfr_reset"
        # {REG: {value: 0x8000, source: "..."}} (edc.override_por)
        for name, fix in self.profile.get("sfr_reset", {}).items():
            sfr = edc.sfr(name)
            if sfr is None:
                raise ValueError(f"{edc.name}: sfr_reset: no SFR {name}")
            old = edcfile.override_por(sfr, fix["value"])
            self.diags.append(f"{name} resets to 0x{fix['value']:04X}, not "
                              f"the EDC's {old}: {fix['source']}")

    @property
    def core_end(self) -> int:
        """First data address past the CPU's own registers (WREGx, SR,
        TBLPAG...): the PIC24FJ128GA204 has CN registers from 0x56."""
        first = min((s.addr for s in self.edc.sfrs
                     if "CPU" not in s.modsrc.upper()), default=0x10000)
        # The dsPIC33C's CPU module also has registers high up (APPS,
        # STROUTL at 0xFD6): only the block below the first other SFR
        cpu = [s.addr + s.width // 8 for s in self.edc.sfrs
               if "CPU" in s.modsrc.upper() and s.addr < first]
        return (max(cpu) + 1) & ~1 if cpu else 0x80

    def config_field(self, name: str) -> tuple[int, int]:
        """(program address, shift) of configuration field @name, or
        (0, 0): FNOSC is in FOSCSEL on one part, CONFIG2 on another."""
        for c in self.edc.configs:
            for f in c.fields:
                if f.name == name:
                    return c.addr, f.shift
        return 0, 0

    def field_shift(self, reg: str, field: str) -> int:
        """Bit of SFR @reg's field @field, or -1."""
        for s in self.edc.sfrs:
            if s.name == reg:
                for f in s.fields:
                    if f.name == field:
                        return f.shift
        return -1

    def has_field(self, reg: str, field: str) -> bool:
        return any(s.name == reg and any(f.name == field for f in s.fields)
                   for s in self.edc.sfrs)

    @property
    def sfrs(self):
        return [s for s in self.edc.sfrs if s.addr >= self.core_end]

    def port_pins(self) -> list[tuple[str, int, int]]:
        """(pad "RA0", package pin number, RPn or -1), by pad."""
        out = []
        for n, funcs in enumerate(self.edc.pins, 1):
            pad = next((f for f in funcs if re.fullmatch(r"R[A-K]\d+", f)),
                       None)
            if pad is None:
                continue
            rp = next((int(f[2:]) for f in funcs
                       if re.fullmatch(r"RP\d+", f)), -1)
            # The data sheet over the EDC's pin list: profile "pin_rp"
            # {RB6: {rp: 6, source: "..."}}
            fix = self.profile.get("pin_rp", {}).get(pad)
            if fix is not None and fix["rp"] != rp:
                note = (f"{pad} is RP{fix['rp']}, not the EDC's "
                        f"{'RP%d' % rp if rp >= 0 else 'no RPn'}: "
                        f"{fix['source']}")
                if note not in self.diags:
                    self.diags.append(note)
                rp = fix["rp"]
            out.append((pad, n, rp))
        return sorted(out, key=lambda p: (p[0][1], int(p[0][2:])))


def build(pic_path: str, profile_dir: str | None = None) -> Pic24Device:
    edc = edcfile.parse(pic_path)
    prof = {}
    if profile_dir:
        p = os.path.join(profile_dir, f"{edc.name.lower()}.yaml")
        if os.path.isfile(p):
            import yaml
            with open(p, encoding="utf-8") as f:
                prof = yaml.safe_load(f) or {}
    return Pic24Device(edc, prof)


def header_path(d: Pic24Device) -> str:
    return f"include/hw/pic24/{d.symbol}_gen.h"


def _header_top(d: Pic24Device, title: str) -> list[str]:
    e = d.edc
    return ["/*", f" * {title}", " *",
            " * Peripheral Pretender: a personal project. AI-assisted code;",
            " * not for submission to upstream QEMU.", " *",
            f" * GENERATED by {GENERATOR} from {os.path.basename(e.path)}",
            f" * ({e.dfp_name} {e.dfp_version}). Do not edit.", " *",
            *notice.c_lines([(os.path.basename(e.path), e.dfp_name,
                              e.dfp_version, e.notice)]), " *",
            " * SPDX-License-Identifier: GPL-2.0-or-later", " */", ""]


def _hex(v: int, digits: int = 4) -> str:
    return f"0x{v:0{digits}X}"


def header(d: Pic24Device) -> str:
    e, sym, SYM = d.edc, d.symbol, d.symbol.upper()
    g = f"HW_PIC24_{SYM}_GEN_H"
    out = _header_top(d, f"{e.name}: memory map, SFRs, vectors, pins")
    out += [f"#ifndef {g}", f"#define {g}", "",
            '#include "hw/pic24/pic24_device.h"', ""]
    out += ["/* Program space (program addresses) */",
            f"#define {SYM}_CODE_END {_hex(e.code[1], 6)}",
            f"#define {SYM}_IVT_BASE {_hex(e.span('VectorSector')[0], 6)}",
            f"#define {SYM}_DEVID_ADDR {_hex(e.devid_addr, 6)}",
            f"#define {SYM}_DEVID {_hex(e.devid)}", "",
            "/* Data space */",
            f"#define {SYM}_RAM_BASE {_hex(e.ram[0])}",
            f"#define {SYM}_RAM_END {_hex(e.ram[1])}",
            f"#define {SYM}_SFR_END {_hex(e.sfr_space[1])}",
            f"#define {SYM}_CORE_END {_hex(d.core_end)}", ""]

    out += ["/*", " * SFRs above the CPU's own registers, by data address.",
            " * Implemented bits: the EDC access string; writable: its 'n',",
            " * 'w', 'c', 's' bits; reset: the POR string's '1' bits.", " */",
            f"static const MchpRegInfo {sym}_sfrs[] = {{"]
    for s in d.sfrs:
        out += struct_entry([f".name = {c_str(s.name)}",
                             f".offset = {_hex(s.addr)}",
                             f".size = {max(1, s.width // 8)}",
                             ".count = 1", f".stride = {max(1, s.width // 8)}",
                             ".alias_of = -1",
                             f".reset = {_hex(s.por_value)}",
                             f".impl = {_hex(s.impl)}",
                             f".wmask = {_hex(s.wmask)}",
                             ".flags = MCHP_F_HOOK_PRE_READ | "
                             "MCHP_F_HOOK_POST_WRITE"])
    out += ["};", f"#define {SYM}_NUM_SFRS {len(d.sfrs)}", ""]

    out += ["/* Interrupt sources: IRQ n is IVT entry 8 + n */",
            f"static const Pic24Vector {sym}_vectors[] = {{"]
    for v in e.vectors:
        out += struct_entry([f".name = {c_str(v.name)}", f".irq = {v.irq}"])
    out += ["};", f"#define {SYM}_NUM_VECTORS {len(e.vectors)}", ""]
    for v in e.vectors:
        out.append(f"#define {SYM}_IRQ_{v.name.upper()} {v.irq}")
    out.append("")

    out += ["/* Traps, IVT entries 0-7 */",
            f"static const char *const {sym}_traps[] = {{"]
    out += [f"    {c_str(t.name)}," for t in e.traps]
    out += ["};", ""]

    out += ["/* Configuration words: program address, erased value */",
            f"static const Pic24ConfigWord {sym}_config[] = {{"]
    for c in e.configs:
        out += struct_entry([f".name = {c_str(c.name)}",
                             f".addr = {_hex(c.addr, 6)}",
                             f".value = {_hex(c.default, 6)}"])
    out += ["};", f"#define {SYM}_NUM_CONFIG {len(e.configs)}", ""]
    for c in e.configs:
        out.append(f"#define {SYM}_{c.name.upper()} {_hex(c.addr, 6)}")
    out.append("")

    pins = d.port_pins()
    out += ["/* Port pins: pad, package pin, remappable pin RPn (-1: none) */",
            f"static const Pic24Pin {sym}_pins[] = {{"]
    for pad, n, rp in pins:
        out += struct_entry([f".port = '{pad[1]}'", f".bit = {pad[2:]}",
                             f".pin = {n}", f".rp = {rp}"])
    out += ["};", f"#define {SYM}_NUM_PINS {len(pins)}", ""]

    out += [f"static const Pic24DeviceInfo {sym}_device = {{",
            f"    .name = {c_str(e.name)},",
            f"    .cpu_type = {c_str(d.cpu)},",
            f"    .code_end = {SYM}_CODE_END,",
            f"    .ivt_base = {SYM}_IVT_BASE,",
            f"    .devid_addr = {SYM}_DEVID_ADDR,",
            f"    .devid = {SYM}_DEVID,",
            f"    .ram_base = {SYM}_RAM_BASE,",
            f"    .ram_end = {SYM}_RAM_END,",
            f"    .sfr_end = {SYM}_SFR_END,",
            f"    .core_end = {SYM}_CORE_END,",
            f"    .intcon2_gie = {'true' if d.has_field('INTCON2', 'GIE') else 'false'},",
            f"    .intcon1_div0err = {d.field_shift('INTCON1', 'DIV0ERR')},",
            f"    .fnosc_addr = {_hex(d.config_field('FNOSC')[0], 6)},",
            f"    .fnosc_shift = {d.config_field('FNOSC')[1]},",
            f"    .sfrs = {sym}_sfrs,",
            f"    .nsfrs = {SYM}_NUM_SFRS,",
            f"    .vectors = {sym}_vectors,",
            f"    .nvectors = {SYM}_NUM_VECTORS,",
            f"    .traps = {sym}_traps,",
            f"    .ntraps = {len(e.traps)},",
            f"    .config = {sym}_config,",
            f"    .nconfig = {SYM}_NUM_CONFIG,",
            f"    .pins = {sym}_pins,",
            f"    .npins = {SYM}_NUM_PINS,",
            # RPnR output codes of the UARTs' TX (the EDC's ppsval)
            "    .uart_tx_pps = { " + ", ".join(
                f"{e.pps_out.get(f'U{n}TX', 0)}" for n in (1, 2, 3, 4)) +
            " },",
            "};", "", f"#endif /* {g} */", ""]
    return "\n".join(out)


def device_json(d: Pic24Device) -> str:
    e = d.edc
    doc = {
        "schema": "pp-device/1",
        "generated_by": GENERATOR,
        "source": {"edc": os.path.basename(e.path), "dfp": e.dfp_name,
                   "dfp_version": e.dfp_version,
                   "notice": notice.json_field(e.notice)},
        "device": {"name": e.name, "architecture": "PIC24",
                   "family": e.arch, "series": e.dsid,
                   "variants": []},
        "core": {"type": d.cpu, "instruction_set": e.instruction_set,
                 "num_vectors": len(e.vectors),
                 "devid": e.devid, "procid": e.procid,
                 "revisions": d.profile.get("silicon_revisions", {})},
        "memory": [
            {"name": "FLASH", "base": 0, "size": e.code[1], "type": "flash",
             "rw": "R", "exec": True, "address_space": "prog"},
            {"name": "SFR", "base": e.sfr_space[0],
             "size": e.sfr_space[1] - e.sfr_space[0],
             "type": "io", "rw": "RW", "exec": False,
             "address_space": "data"},
            {"name": "RAM", "base": e.ram[0], "size": e.ram[1] - e.ram[0],
             "type": "ram", "rw": "RW", "exec": False,
             "address_space": "data"},
        ],
        "interrupts": [{"line": v.irq, "name": v.name, "caption": v.desc,
                        "instances": []} for v in e.vectors],
        "exceptions": [{"number": n, "name": t.name, "caption": t.desc}
                       for n, t in enumerate(e.traps)],
        "instances": [],
        "ips": {},
        "registers": [{"name": s.name, "addr": s.addr, "size": s.width // 8,
                       "reset": s.por_value, "impl": s.impl,
                       "wmask": s.wmask, "module": s.modsrc,
                       "fields": [{"name": f.name, "shift": f.shift,
                                   "width": f.width} for f in s.fields]}
                      for s in d.sfrs],
        "config": [{"name": c.name, "addr": c.addr, "default": c.default,
                    "fields": [{"name": f.name, "shift": f.shift,
                                "width": f.width} for f in c.fields]}
                   for c in e.configs],
        "signals": [{"pad": pad, "pin": n, "function": f"RP{rp}" if rp >= 0
                     else "", "pmux": -1, "instance": "", "group": "",
                     "index": -1}
                    for pad, n, rp in d.port_pins()],
        "pins": [{"pin": n, "functions": funcs}
                 for n, funcs in enumerate(e.pins, 1)],
        "pps_out": dict(sorted(e.pps_out.items(), key=lambda kv: kv[1])),
        "gclk_channels": [], "dmac_triggers": [],
        "events": {"generators": [], "users": []},
        # The facts of the header's Pic24DeviceInfo that the rest of the
        # file does not carry (tools/pp_renode/pic24.py builds the Renode
        # platform from them)
        "pic24": {"code_end": e.code[1],
                  "ivt_base": e.span("VectorSector")[0],
                  "devid_addr": e.devid_addr,
                  "core_end": d.core_end,
                  "intcon2_gie": d.has_field("INTCON2", "GIE"),
                  "intcon1_div0err": d.field_shift("INTCON1", "DIV0ERR"),
                  "fnosc": list(d.config_field("FNOSC"))},
    }
    return json.dumps(doc, indent=1) + "\n"


def report(d: Pic24Device) -> str:
    e = d.edc
    ivt = e.span("VectorSector")
    lines = [f"# {e.name}", "",
             f"Generated by `{GENERATOR}` from `{os.path.basename(e.path)}` "
             f"({e.dfp_name} {e.dfp_version}), an EDC file (no ATDF exists "
             "for "
             "16-bit parts).", "",
             f"- CPU: `{d.cpu}` (EDC instruction set `{e.instruction_set}`)",
             f"- Program space: code to 0x{e.code[1]:06X}, IVT "
             f"0x{ivt[0]:06X}-0x{ivt[1]:06X}, DEVID 0x{e.devid:04X} at "
             f"0x{e.devid_addr:06X}",
             f"- Data space: SFRs 0x{e.sfr_space[0]:04X}-"
             f"0x{e.sfr_space[1]:04X} (the CPU's own below "
             f"0x{d.core_end:04X}), RAM 0x{e.ram[0]:04X}-0x{e.ram[1]:04X}",
             f"- {len(d.sfrs)} SFRs, {len(e.vectors)} interrupt sources, "
             f"{len(e.traps)} traps, {len(e.configs)} configuration words, "
             f"{len(d.port_pins())} port pins", "",
             "SFR semantics come from the EDC access and POR strings alone "
             "(heuristic: 'x' and 'q' reset bits read 0); behaviour comes "
             "from the pp-qemu models, which take their facts from the data "
             "sheet.", ""]
    for r in d.profile.get("references", []):
        lines.append(f"- {r}")
    if d.diags:
        lines += ["", "Corrections:", ""] + [f"- {x}" for x in d.diags]
    return "\n".join(lines) + "\n"


def outputs(d: Pic24Device, qemu_out: str | None, json_out: str | None,
            report_path: str | None) -> dict[str, str]:
    files = {}
    if qemu_out:
        files[os.path.join(qemu_out, header_path(d))] = header(d)
    if json_out:
        files[os.path.join(json_out, f"{d.symbol}.json")] = device_json(d)
    if report_path:
        files[report_path.replace("{device}", d.symbol)] = report(d)
    return {os.path.abspath(p): c for p, c in files.items()}

# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Device-level view: instances with slots, aliases, IRQ sharing and ids.

Everything the SoC needs beyond register tables: where each instance lives,
how big its MMIO slot is, which NVIC line (and which OR-gate input) it drives,
its PAC/GCLK/DMAC ids, and the pad/signal table.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field

from . import atdf, irqlines, semantics
from . import profile as profile_mod
from .overlay import pick
from .profile import Profile
from .semantics import Diag, IpSem

APB_SLOT = 0x400
PAD = re.compile(r"^P([A-Z])(\d+)$")

INST_FLAGS = ("CORE", "FUSES", "NO_REGS", "SHARED_IRQ")


@dataclass
class InstanceSem:
    name: str
    module: str
    ip_id: str
    ip_version: str
    base: int
    slot_size: int
    bus: str
    alias_name: str | None
    alias_base: int
    alias_size: int
    irq: int
    irq_name: str | None
    irq_input: int
    vectors: list[int]              # AVR: every vector of the instance
    pac_id: int
    gclk_core: int
    gclk_slow: int
    dmac_rx: int
    dmac_tx: int
    flags: list[str]
    ip: IpSem
    params: dict[str, str]
    notes: list[str] = field(default_factory=list)
    # NVIC lines of the instance, consecutive from irq (SAM D5x/E5x: SERCOM
    # has four, DMAC five, EIC sixteen); 1 on parts with one line each
    nirqs: int = 1
    # Per line (nirqs > 1): the INTFLAG bits driving it, and how they were
    # found ("names", "overlay" or "default", the old rule; irqlines.py)
    irq_masks: list[int] = field(default_factory=list)
    irq_masks_from: str = ""


@dataclass
class IrqLine:
    index: int
    name: str
    caption: str
    instances: list[str]
    # PIC32 MIPS: the vector of this IRQ (several IRQs may share one)
    vector: int = -1


@dataclass
class SignalSem:
    instance: str
    group: str
    index: int
    function: str
    pmux: int
    pad: str
    pin: int


@dataclass
class PeriphRef:
    id: int
    instance: str
    param: str


@dataclass
class DeviceSem:
    device: atdf.Device
    ips: dict[str, IpSem]               # by module name
    instances: list[InstanceSem]
    irqs: list[IrqLine]                 # NVIC lines (index >= 0)
    exceptions: list[IrqLine]           # core exceptions (index < 0)
    signals: list[SignalSem]
    gclk_users: list[PeriphRef]
    dmac_triggers: list[PeriphRef]
    diags: list[Diag]
    profile: Profile | None = None

    @property
    def symbol(self) -> str:
        return self.device.name.lower()

    def instance(self, name: str) -> InstanceSem:
        return next(i for i in self.instances if i.name == name)

    def ip(self, module: str) -> IpSem:
        return self.ips[module]


def _pow2_at_least(n: int) -> int:
    p = 1
    while p < n:
        p <<= 1
    return p


def _segment_of(device: atdf.Device, addr: int) -> atdf.MemorySegment | None:
    for s in device.memory_segments:
        if (s.address_space in atdf.MMIO_SPACES and
                s.start <= addr < s.start + s.size):
            return s
    return None


def _pin(pad: str) -> int:
    m = PAD.match(pad)
    return (ord(m.group(1)) - ord("A")) * 32 + int(m.group(2)) if m else -1


def _pmux(function: str) -> int:
    if function and len(function) == 1 and "A" <= function <= "Z":
        return ord(function) - ord("A")
    return -1


def _slot(device: atdf.Device, ip: IpSem, base: int, notes: list[str]) -> int:
    if device.is_avr or device.is_sam_classic or device.is_mips:
        # AVR I/O modules sit back to back, and so do the system controllers
        # of a classic SAM (RSTC, SUPC, RTT, WDT, RTC, GPBR) and the SFR
        # blocks of a PIC32 MIPS part: just their registers
        return ip.size
    size = APB_SLOT
    if device.has_cru and base >> 24 == 0x44:
        # WBZ PB bus (PB_PIC): blocks sit closer than the SAM APB slots
        return ip.size
    if ip.size > APB_SLOT:
        size = _pow2_at_least(ip.size)
        notes.append(f"slot 0x{size:X}: registers extend to 0x{ip.size:X}")
    seg = _segment_of(device, base)
    if seg and seg.type == "io" and seg.start + seg.size - base < size:
        size = seg.start + seg.size - base
        notes.append(f"slot 0x{size:X}: limited by memory segment {seg.name}")
    return size


def _alias(inst: atdf.Instance, main: atdf.InstanceGroup, ip: IpSem,
           slot: int) -> tuple[str | None, int, int]:
    """Second register-group of the same layout (IOBUS, DSU_EXT)."""
    others = [g for g in inst.groups if g is not main
              and g.name_in_module == main.name_in_module]
    if not others:
        return None, 0, 0
    g = others[0]
    size = g.size if g.size else min(_pow2_at_least(max(ip.size, 4)), slot)
    return g.name, g.base, size


def _param(inst: atdf.Instance, *names: str) -> int:
    for n in names:
        v = inst.param_int(n)
        if v is not None:
            return v
    return -1


def _sanitize_inst_name(device: atdf.Device, name: str) -> str:
    """PIC32 MIPS EDC packs name some module wrappers with hyphens/dots
    (e.g. 'DOS-EIP-00136_SSX_V1.MODULE'); make them valid identifiers."""
    if device.is_mips and name and not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name):
        clean = re.sub(r"[^A-Za-z0-9_]", "_", name)
        return f"M_{clean}" if clean[0].isdigit() else clean
    return name


def _build_instance(device: atdf.Device, inst: atdf.Instance, ip: IpSem,
                    irq_of: dict[str, tuple[IrqLine, int]]) -> InstanceSem:
    notes: list[str] = []
    flags = []
    inst_name = _sanitize_inst_name(device, inst.name)
    # PIC32CX-BZ3 and BZ6 put FUSES in the "base" space: still NVM, not a
    # register block over the image's fuses
    mmio = [g for g in inst.groups if g.address_space in atdf.MMIO_SPACES
            and inst.module != "FUSES"]
    if ip.core or (device.is_avr and inst.module == "CPU"):
        # AVR: SP and SREG belong to the CPU model, CCP to the SoC
        flags.append("CORE")
    if not mmio:
        flags.append("FUSES")
    if not ip.views and mmio:
        flags.append("NO_REGS")
    main = mmio[0] if mmio else inst.groups[0]
    slot = 0 if ("CORE" in flags or "FUSES" in flags) else _slot(device, ip,
                                                               main.base, notes)
    alias_name, alias_base, alias_size = _alias(inst, main, ip, slot)
    seg = _segment_of(device, main.base)
    irq, irq_input, irq_name = -1, 0, None
    vectors = []
    if inst.name in irq_of:
        line, irq_input = irq_of[inst.name]
        irq, irq_name = line.index, line.name
        if len(line.instances) > 1:
            flags.append("SHARED_IRQ")
    if device.is_avr:
        vectors = sorted({it.index for it in device.interrupts
                          if inst.name in it.instances})
    if inst.module_version != ip.module.version:
        notes.append(f"instance version {inst.module_version} differs from "
                     f"module version {ip.module.version}")
    inst_module = "INT" if (device.is_mips and inst.name == "INT") else inst.module
    return InstanceSem(
        name=inst_name, module=inst_module,
        ip_id=(inst.module_id or "") + (
            f"_{ip.overlay.variant}"
            if ip.overlay and ip.overlay.variant else ""),
        ip_version=inst.module_version, base=main.base, slot_size=slot,
        bus=seg.name if seg else main.address_space, alias_name=alias_name,
        alias_base=alias_base, alias_size=alias_size, irq=irq,
        irq_name=irq_name, irq_input=irq_input, vectors=vectors,
        pac_id=_param(inst, "INSTANCE_ID"),
        # PIC32CM SG00/GC00: TCC0 and TCC1 share GCLK_ID_TCC01
        gclk_core=_param(inst, "GCLK_ID_CORE", "GCLK_ID", "GCLK_ID_TCC01"),
        gclk_slow=_param(inst, "GCLK_ID_SLOW"),
        dmac_rx=_param(inst, "DMAC_ID_RX"), dmac_tx=_param(inst, "DMAC_ID_TX"),
        flags=[f for f in INST_FLAGS if f in flags], ip=ip,
        params=dict(inst.params), notes=notes)


def _trim_avr_slots(instances: list[InstanceSem]):
    """A register extent is rounded up to 4 bytes, but AVR blocks sit back to
    back on odd addresses (tinyAVR FUSE 0x1280 + 0xA, then LOCKBIT 0x128A)."""
    mapped = sorted((i for i in instances if i.slot_size),
                    key=lambda i: i.base)
    for a, b in zip(mapped, mapped[1:]):
        over = a.base + a.slot_size - b.base
        if 0 < over < 4:
            a.slot_size -= over


def _trim_slots(instances: list[InstanceSem],
                device: atdf.Device | None = None):
    """Trim overlapping slots so each instance ends where the next one (or a
    RAM/flash memory segment) starts (Classic SAM SUPC/SYSC_WPMR, PIC32 MIPS
    CRU/DMAC/ADCHS/NVM/PORTC, AVR8X USB0/SYSCFG, CEC17xx TIMER/GCR). RCON
    fills a hole of CRU on BZ parts and is kept separate."""
    mapped = sorted((i for i in instances
                     if i.slot_size and i.module != "RCON"),
                    key=lambda i: (i.base, i.name))
    for a, b in zip(mapped, mapped[1:]):
        if a.base + a.slot_size > b.base:
            a.slot_size = b.base - a.base
            if a.slot_size == 0 and "NO_REGS" not in a.flags:
                a.flags.append("NO_REGS")
            a.notes.append(f"slot 0x{a.slot_size:X}: limited by {b.name}; the "
                           "registers above it are not mapped")
    if device is not None and not device.is_avr and not device.is_mips:
        mem_segs = [s for s in device.memory_segments
                    if s.address_space in atdf.MMIO_SPACES and s.size > 0
                    and s.type.lower() in ("ram", "sram", "flash", "rom")]
        for a in mapped:
            if not a.slot_size:
                continue
            for s in mem_segs:
                if a.base < s.start < a.base + a.slot_size:
                    a.slot_size = s.start - a.base
                    a.notes.append(f"slot 0x{a.slot_size:X}: limited by "
                                   f"memory segment {s.name}")
                elif s.start <= a.base < s.start + s.size:
                    a.slot_size = 0
                    if "NO_REGS" not in a.flags:
                        a.flags.append("NO_REGS")
                    a.notes.append(f"unmapped: inside memory segment {s.name}")
                    break


def _check_overlaps(instances: list[InstanceSem]):
    # RCON's registers fill a hole of the CRU at the same base
    mapped = sorted((i for i in instances
                     if i.slot_size and i.module != "RCON"),
                    key=lambda i: i.base)
    for a, b in zip(mapped, mapped[1:]):
        if a.base + a.slot_size > b.base:
            raise ValueError(f"slot of {a.name} (0x{a.base:X}+0x{a.slot_size:X}) "
                             f"overlaps {b.name} at 0x{b.base:X}")


def _irq_map(device: atdf.Device, is_auto: bool = False
             ) -> tuple[list[IrqLine], list[IrqLine],
                        dict[str, tuple[IrqLine, int]],
                        dict[str, int]]:
    lines, exceptions, irq_of = [], [], {}
    if device.is_avr:
        return _avr_vectors(device) + ({},)
    if device.is_mips:
        return _mips_irqs(device), [], {}, {}
    nirqs: dict[str, int] = {}
    # In line order, so that an instance's first line is its irq
    for it in sorted(device.interrupts, key=lambda i: i.index):
        line = IrqLine(it.index, it.name, it.caption, list(it.instances))
        (lines if it.index >= 0 else exceptions).append(line)
        if it.index < 0:
            continue
        for pos, name in enumerate(it.instances):
            if name in irq_of:
                first, _ = irq_of[name]
                more = nirqs.get(name, 1)
                # SAM D5x/E5x: an instance with several lines of its own,
                # consecutive (SERCOMn_0..3); a shared line among them is
                # not supported. Classic SAM: GMAC's queues 3-5 come after
                # the others' lines; GMAC has no model, so they stay open
                if device.is_sam_classic and it.index != first.index + more:
                    continue
                if (len(it.instances) > 1 or len(first.instances) > 1 or
                        it.index != first.index + more):
                    # WBZ: ADCHS (23, 34-36) and the radio's lines, and
                    # unprofiled parts with non-consecutive IRQ lines (e.g.
                    # CEC17xx GPIO/ECIA): only the first is wired
                    if device.has_cru or is_auto:
                        continue
                    raise ValueError(f"{name} drives IRQ {first.index} and "
                                     f"{it.index}: several lines per instance "
                                     "must be its own and consecutive")
                nirqs[name] = more + 1
                continue
            irq_of[name] = (line, pos)
    lines.sort(key=lambda l: l.index)
    exceptions.sort(key=lambda l: l.index)
    return lines, exceptions, irq_of, nirqs


def _mips_irqs(device: atdf.Device) -> list[IrqLine]:
    """PIC32 MIPS interrupt sources: each IRQ (a flag bit IFSx<n>, with
    its enable bit) and the vector it raises; the ATDF names no instance.
    PIC32MX5xx/6xx/7xx share serial IRQ flags across UART/SPI/I2C on one
    vector; keep the first entry and merge captions."""
    by_irq: dict[int, IrqLine] = {}
    for it in device.interrupts:
        if it.irq is None:
            continue
        name = it.irq_name or it.name
        existing = by_irq.get(it.irq)
        if existing is None:
            by_irq[it.irq] = IrqLine(it.irq, name, it.caption, [],
                                     vector=it.index)
        elif name and name not in existing.caption:
            existing.caption = (f"{existing.caption}, {name}"
                                if existing.caption else name)
    return sorted(by_irq.values(), key=lambda l: l.index)


def _avr_vectors(device: atdf.Device) -> tuple[list[IrqLine], list[IrqLine],
                                                dict[str, tuple[IrqLine, int]]]:
    """AVR interrupt vectors: an instance has several (USART RXC, DRE,
    TXC) and a vector may have several names (TCA0 LUNF/OVF, one per timer
    mode); each vector becomes one line named after its first entry. The
    instance's IRQ is its lowest vector."""
    by_index: dict[int, IrqLine] = {}
    for it in device.interrupts:
        name = "_".join(it.instances + [it.name]) if it.instances else it.name
        line = by_index.get(it.index)
        if line is None:
            by_index[it.index] = IrqLine(it.index, name,
                                         it.caption or name, list(it.instances))
        else:
            line.caption += f", {name}"
            line.instances += [i for i in it.instances
                               if i not in line.instances]
    lines = sorted(by_index.values(), key=lambda l: l.index)
    irq_of: dict[str, tuple[IrqLine, int]] = {}
    for line in lines:
        for name in line.instances:
            irq_of.setdefault(name, (line, 0))
    return lines, [], irq_of


def _refs(device: atdf.Device, prefix: str) -> list[PeriphRef]:
    out = []
    for inst in device.instances:
        for name, value in inst.params.items():
            if name.startswith(prefix):
                out.append(PeriphRef(int(value, 0), inst.name, name))
    return sorted(out, key=lambda r: (r.id, r.instance, r.param))


def _overlay_id(overlays, mod: atdf.Module) -> str:
    """The id a module's overlay is filed under: its IP id, or a variant's."""
    ov = pick(overlays, mod.name, mod.id or "", mod.version)
    return f"{ov.id}_{ov.variant}" if ov and ov.variant else mod.id or ""


def _sanitize_atdf_modules(device: atdf.Device):
    """Repair known ATDF authoring bugs before semantic table generation:
    - FLEXCOM 11268 (SAMA5D2x, SAMRH7x) carries atomic-op targets like
      'set:SPI_IMR' when the register in the group is 'FLEX_SPI_IMR'.
    - CEC17xx UART carries mode qualifier 'UART.LINE_CR.DLAB' when the
      register is 'LCR' (with bitfield 'DLAB' at bit 7, value=128)."""
    for mod in device.modules.values():
        for grp in mod.groups.values():
            rnames = {r.name for r in grp.registers}
            for r in grp.registers:
                # Clamp EDC/ATDF masks to register width (e.g. PIC32MZ-DA
                # CFGCON2 EDC access string is 33 bits wide for a 32-bit reg)
                sm = r.size_mask
                if r.impl_mask is not None:
                    r.impl_mask &= sm
                r.ro_mask &= sm
                if r.initval is not None:
                    r.initval &= sm
                for b in r.bitfields:
                    b.mask &= sm
                if r.atomic_op and ":" in r.atomic_op:
                    op, target = r.atomic_op.split(":", 1)
                    if target != r.name and target not in rnames:
                        cand = next(
                            (n for n in rnames
                             if n.endswith("_" + target)
                             and r.name.startswith(n[:-len(target)])),
                            None)
                        if cand and (cand == r.name or
                                     op in ("set", "clear", "toggle")):
                            r.atomic_op = f"{op}:{cand}"
                        else:
                            r.atomic_op = None
            if grp.modes:
                by_name = {r.name: r for r in grp.registers}
                for m in grp.modes:
                    if not m.qualifier or "." not in m.qualifier:
                        continue
                    parts = m.qualifier.split(".")
                    reg_part, field_part = parts[-2], parts[-1]
                    if reg_part in by_name:
                        continue
                    if "_" in reg_part and reg_part.rsplit("_", 1)[1] in by_name:
                        continue
                    matches = [r for r in grp.registers
                               if any(b.name == field_part for b in r.bitfields)]
                    if len(matches) == 1:
                        reg = matches[0]
                        parts[-2] = reg.name
                        m.qualifier = ".".join(parts)
                        bf = next(b for b in reg.bitfields
                                  if b.name == field_part)
                        shift = (bf.mask & -bf.mask).bit_length() - 1
                        width = bin(bf.mask).count("1")
                        if m.value >= (1 << width) and (m.value & bf.mask) == m.value:
                            m.value = (m.value & bf.mask) >> shift


def _adapt_auto_overlays(device: atdf.Device, overlays):
    """For unprofiled (<atdf-auto>) builds, adapt shared IP overlays gently:
    - Mark overlay registers absent from this ATDF revision optional (e.g.
      SAM L21 rev A EIC U2254 1.0.0 lacks ASYNCH).
    - Relocate or drop reset_from fuse fields that live in another USER_WORD
      on unprofiled family variants (e.g. SAM D5x/E5x WDT in USER_WORD_1)."""
    out = dict(overlays)
    fuses_mod = device.modules.get("FUSES")
    for mod in device.modules.values():
        ov = pick(out, mod.name, mod.id or "", mod.version)
        if ov is None or mod.version not in ov.versions:
            continue
        present = {r.name for g in mod.groups.values() for r in g.registers}
        ov_copy = None

        def ensure_copy():
            nonlocal ov_copy
            if ov_copy is None:
                ov_copy = copy.deepcopy(ov)
            return ov_copy

        for vname, view in ov.views.items():
            for rname, rules in view.registers.items():
                if not rules.optional and rname not in present:
                    ensure_copy().views[vname].registers[rname].optional = True
            for key, spec in list(view.reset_from.items()):
                parts = spec["fuse"].split(".")
                if len(parts) != 3:
                    continue
                gname, rname, fname = parts
                fg = fuses_mod.groups.get(gname) if fuses_mod else None
                has_exact = bool(fg and any(
                    r.name == rname and any(b.name == fname for b in r.bitfields)
                    for r in fg.registers))
                if not has_exact:
                    reloc = (next(
                        (r.name for r in fg.registers
                         if any(b.name == fname for b in r.bitfields)),
                        None) if fg else None)
                    cview = ensure_copy().views[vname]
                    if reloc:
                        cview.reset_from[key]["fuse"] = f"{gname}.{reloc}.{fname}"
                    else:
                        cview.reset_from.pop(key, None)
        if ov_copy is not None:
            for k, v in list(out.items()):
                if v is ov:
                    out[k] = ov_copy
    return out


def build(device: atdf.Device, overlays, prof: Profile | None = None
          ) -> DeviceSem:
    is_auto = prof is not None and prof.path == "<atdf-auto>"
    if not device.is_avr and not device.is_mips:
        device.params.setdefault(
            "__VTOR_PRESENT", "0" if device.architecture == "CORTEX-M0" else "1")
        device.params.setdefault("__MPU_PRESENT", "0")
        device.params.setdefault("__NVIC_PRIO_BITS", "3")
        if "NUM_IRQ" not in device.params:
            device.params["NUM_IRQ"] = str(
                max((i.index for i in device.interrupts), default=31) + 1)
    if prof is not None:
        none = device.is_avr or device.is_sam_classic
        if none and prof.nvm_rows is not None:
            raise ValueError(f"profile {prof.file}: nvm_rows is not for this "
                             "architecture")
        if (prof.nvm_rows is None and not none and not device.has_cru and
                not device.is_mips and not is_auto):
            raise ValueError(f"profile {prof.file}: nvm_rows is required")
        if not device.is_avr and any(v > 15 for _, v in
                                     prof.silicon_revisions):
            raise ValueError(f"profile {prof.file}: DSU.DID.REVISION values "
                             "are 0-15")
        if prof.device != device.name:
            raise ValueError(f"profile {prof.file} is for {prof.device}, not "
                             f"{device.name}")
        for module, (ip_id, version) in prof.ip_as.items():
            if module not in device.modules:
                raise ValueError(f"profile {prof.file}: ip_as names {module}, "
                                 "which the device does not have")
            device.modules[module].id = ip_id
            device.modules[module].version = version
            for inst in device.instances:
                if inst.module == module:
                    inst.module_id, inst.module_version = ip_id, version
        overlays = profile_mod.apply(
            overlays, prof, {n: _overlay_id(overlays, m)
                             for n, m in device.modules.items()})
    _sanitize_atdf_modules(device)
    if is_auto:
        overlays = _adapt_auto_overlays(device, overlays)
    ips = {name: semantics.build_ip(device, mod, overlays)
           for name, mod in sorted(device.modules.items())}
    diags = [d for ip in ips.values() for d in ip.diags]
    for (ip_name, ip_id), ov in sorted(overlays.items()):
        mod = device.modules.get(ip_name)
        if mod is None or mod.id != ov.id:
            diags.append(Diag("info", ov.file,
                              f"no {ip_name} {ip_id} module in this ATDF"))
    lines, exceptions, irq_of, nirqs = _irq_map(device, is_auto=is_auto)
    # An instance with no register group at all (SAM E51 PUKCC: a ROM
    # library's coprocessor) or an empty container name (PIC32MZW SFR) has
    # nothing to map
    bare = {i.name for i in device.instances
            if not i.groups or not (i.name and i.name.strip())}
    for name in sorted(bare):
        diags.append(Diag("info", device.name, f"{name or '<unnamed>'}: no "
                          "mappable register group in the ATDF, not mapped"))
    instances = [_build_instance(device, inst, ips[inst.module], irq_of)
                 for inst in device.instances if inst.name not in bare]
    by_index = {l.index: l for l in lines}
    for i in instances:
        i.nirqs = nirqs.get(i.name, 1)
        if i.nirqs > 1 and i.irq >= 0:
            names = [by_index[i.irq + k].name if i.irq + k in by_index else ""
                     for k in range(i.nirqs)]
            i.irq_masks, i.irq_masks_from, more = irqlines.line_masks(
                i.ip, i.name, i.module, names)
            diags += more
    known = {i.name for i in instances} | bare
    for line in lines:
        for name in line.instances:
            # PIC32CZ: the Cortex-M7 itself raises line 220 (CM7H)
            if name.startswith("CM7"):
                diags.append(Diag("info", device.name, f"IRQ {line.index} "
                                  f"comes from the core ({name})"))
            # PIC32CZ: the ADC's common lines name the module, not ADC0-3
            elif name in device.modules:
                diags.append(Diag("info", device.name, f"IRQ {line.index} "
                                  f"names module {name}, not wired"))
            elif name not in known:
                if is_auto:
                    diags.append(Diag("info", device.name, f"IRQ {line.index} "
                                      f"names unknown instance {name}, not wired"))
                else:
                    raise ValueError(f"IRQ {line.index} names unknown instance {name}")
    instances.sort(key=lambda i: ("FUSES" in i.flags, "CORE" in i.flags,
                                  i.base, i.name))
    if device.is_avr:
        _trim_avr_slots(instances)
    if device.is_sam_classic or device.is_mips or device.is_avr or is_auto:
        _trim_slots(instances, device if is_auto else None)
    if is_auto:
        instances = [i for i in instances
                     if i.slot_size or "CORE" in i.flags or "FUSES" in i.flags]
    # PIC32CZ: ADC0-3 are one register block with four cores. The first
    # instance maps it; the others keep their IRQ lines and signals
    mapped: dict[tuple[str, int], InstanceSem] = {}
    for inst in instances:
        if not inst.slot_size:
            continue
        first = mapped.setdefault((inst.module, inst.base), inst)
        if first is not inst:
            inst.slot_size = 0
            inst.flags.append("NO_REGS")
            inst.notes.append(f"shares the register block of {first.name}")
    _check_overlaps(instances)
    signals = sorted((SignalSem(inst.name, s.group,
                                s.index if s.index is not None else -1,
                                s.function, _pmux(s.function), s.pad, _pin(s.pad))
                      for inst in device.instances for s in inst.signals),
                     key=lambda s: (s.pin, s.pad, s.pmux, s.function, s.instance,
                                    s.group, s.index))
    return DeviceSem(device=device, ips=ips, instances=instances, irqs=lines,
                     exceptions=exceptions, signals=signals,
                     gclk_users=_refs(device, "GCLK_ID"),
                     dmac_triggers=_refs(device, "DMAC_ID_"), diags=diags,
                     profile=prof)

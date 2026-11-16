# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""devices/<device>.json: the same device description for tools and harness.

Numbers are plain integers. Absolute register address of element i:
instance.base + register.offset + i * register.stride.
"""

from __future__ import annotations

import json

from . import GENERATOR, notice, nvmrows
from .cgen import MPU_CORES, arm_core, sau_regions
from .device import DeviceSem, InstanceSem
from .semantics import IpSem, RegSem, ViewSem

SCHEMA = "pp-device/1"


def _field(f) -> dict:
    return {"name": f.name, "mask": f.mask, "shift": f.shift, "width": f.width,
            "caption": f.caption,
            "values": [{"name": v.name, "value": v.value, "caption": v.caption}
                       for v in f.values]}


def _reg(r: RegSem) -> dict:
    return {
        "name": r.name, "offset": r.offset, "size": r.size, "count": r.count,
        "stride": r.stride, "reset": r.reset, "access": r.rw,
        "access_size": r.access_size, "impl": r.impl, "wmask": r.wmask,
        "w1c": r.w1c, "ro": r.ro, "rdz": r.rdz, "enprot": r.enprot,
        "syncbusy": r.syncbusy, "sync_register": r.sync_reg,
        "sync_per_element": r.sync_per_element, "flags": list(r.flags),
        "alias_of": r.alias_of,
        "read_side_effect": "HOOK_PRE_READ" in r.flags,
        "caption": r.caption, "note": r.note,
        "fields": [_field(f) for f in r.fields],
        "provenance": [[p.aspect, p.source, p.detail] for p in r.provenance],
    }


def _view(v: ViewSem) -> dict:
    return {
        "mode": v.mode or None, "value": v.value, "caption": v.caption,
        "irq": ({"flag": v.irq.flag, "enable": v.irq.enable, "source": v.irq.source}
                if v.irq else None),
        "registers": [_reg(r) for r in v.regs],
        "reset_overrides": [{"key": o.key, "offset": o.offset, "size": o.size,
                             "value": o.value} for o in v.overrides],
        "reset_from": [{"register_field": f.key, "fuse": f.fuse,
                        "fuse_addr": f.fuse_addr, "fuse_mask": f.fuse_mask,
                        "reg_offset": f.reg_offset, "reg_size": f.reg_size,
                        "reg_mask": f.reg_mask, "invert": f.invert}
                       for f in v.reset_from],
    }


def _ip(ip: IpSem) -> dict:
    mod = ip.module
    ov = None
    if ip.overlay:
        ov = {"file": f"overlays/{ip.overlay.file}", "sha1": ip.overlay.sha1,
              "status": ip.overlay_status, "versions": ip.overlay.versions}
    sel = None
    if ip.selector:
        s = ip.selector
        sel = {"register": s.register, "field": s.field, "offset": s.offset,
               "shift": s.shift, "width": s.width, "qualifier": s.qualifier}
    return {"module": mod.name, "id": mod.id, "version": mod.version,
            "caption": mod.caption, "core": ip.core, "overlay": ov,
            "size": ip.size, "selector": sel, "default_view": ip.default_view,
            "views": [_view(v) for v in ip.views]}


def _instance(i: InstanceSem) -> dict:
    avr = {"vectors": list(i.vectors)} if i.vectors else {}
    return avr | {
        "name": i.name, "module": i.module, "ip": i.ip.key, "ip_id": i.ip_id,
        "ip_version": i.ip_version, "base": i.base, "slot_size": i.slot_size,
        "bus": i.bus,
        "alias": ({"name": i.alias_name, "base": i.alias_base,
                   "size": i.alias_size} if i.alias_name else None),
        "irq": ({"line": i.irq, "name": i.irq_name, "input": i.irq_input,
                 "shared": "SHARED_IRQ" in i.flags}
                | ({"lines": i.nirqs, "line_flags": list(i.irq_masks),
                    "line_flags_from": i.irq_masks_from}
                   if i.nirqs > 1 else {})
                if i.irq >= 0 else None),
        "pac_id": i.pac_id, "gclk_core": i.gclk_core, "gclk_slow": i.gclk_slow,
        "dmac_rx": i.dmac_rx, "dmac_tx": i.dmac_tx, "flags": list(i.flags),
        "params": dict(i.params), "notes": list(i.notes),
    }


def _avr_core(ds: DeviceSem) -> dict:
    """AVR: the core type and the signature instead of NVIC facts."""
    sig = ds.device.property_groups.get("SIGNATURES", {})
    cpu = next((i for i in ds.device.instances if i.module == "CPU"), None)
    return {"type": "avrxt",
            "core_version": cpu.params.get("CORE_VERSION") if cpu else None,
            "num_vectors": max((l.index for l in ds.irqs), default=0) + 1,
            "signature": [int(sig[f"SIGNATURE{n}"], 0) for n in range(3)],
            "revisions": {n: v for n, v in ds.profile.silicon_revisions}}


def _mips_core(ds: DeviceSem) -> dict:
    """PIC32 MIPS: the interrupt controller's size and the core's shadow
    sets (ATDF device parameters), instead of NVIC facts."""
    p = ds.device.params
    return {"type": "mips32",
            "num_irq": max((l.index for l in ds.irqs), default=-1) + 1,
            "num_vectors": max((l.vector for l in ds.irqs), default=-1) + 1,
            "prio_levels": int(p.get("__INT_PRIO_LEVELS", "7")),
            "subprio_levels": int(p.get("__INT_SUBPRIO_LEVELS", "4")),
            "shadow_sets": int(p.get("__INT_NUM_SHADOW_SETS", "0")),
            "revisions": {n: v for n, v in ds.profile.silicon_revisions}}


def _core_rev(dev, core_revision: int | None) -> dict:
    """The core's revision: cm0p_rev, or cm4_rev, cm7_rev, cm33_rev with
    fpu_present, or a Cortex-M23's cm23_rev from the profile. Armv8-M (M33,
    M23) adds secure (the Security Extension) and sau_regions; a Cortex-M23
    its MPU regions per security state (MchpDeviceInfo's
    m23_mpu_ns_regions, m23_mpu_s_regions). Every one: cpuid, SCB->CPUID as
    MchpDeviceInfo has it."""
    return _core_rev_items(dev, core_revision) | {
        "cpuid": arm_core(dev, core_revision)[2]}


def _arm_revisions(ds: DeviceSem) -> dict:
    """MchpDeviceInfo.revisions: DSU.DID.REVISION (classic SAM: CHIPID's
    VERSION) by silicon revision, the profile's; the first is the default"""
    return {"revisions": {n: v for n, v in ds.profile.silicon_revisions}}


def _core_rev_items(dev, core_revision: int | None) -> dict:
    p = dev.params
    v8m = {"secure": p.get("__SEC_ENABLED") == "1",
           "sau_regions": sau_regions(dev)} if "__CM33_REV" in p or \
        "__ARMv8MBL_REV" in p or "__CM23_REV" in p else {}
    if "__ARMv8MBL_REV" in p or "__CM23_REV" in p:
        v8m |= {"mpu_ns_regions": int(p.get("__MPU_NS_REGIONS",
                                            p.get("__MPU_REGIONS", "0")), 0),
                "mpu_s_regions": int(p.get("__MPU_S_REGIONS", "0"), 0)}
    if "__CM0P_REV" in p:
        return {"cm0p_rev": int(p["__CM0P_REV"], 0)}
    for core in ("CM4", "CM7", "CM33"):
        if f"__{core}_REV" in p:
            return {f"{core.lower()}_rev": int(p[f"__{core}_REV"], 0),
                    "fpu_present": p.get("__FPU_PRESENT") == "1", **v8m}
    if "__ARMv8MBL_REV" in p or "__CM23_REV" in p:
        return {"cm23_rev": core_revision or 0, **v8m}
    raise ValueError("no supported Arm core revision in the ATDF")


def device_json(ds: DeviceSem) -> str:
    dev = ds.device
    p = dev.params
    doc = {
        "schema": SCHEMA,
        "generated_by": GENERATOR,
        "source": {"atdf": dev.atdf_file, "atdf_timestamp": dev.timestamp,
                   "dfp": dev.dfp_name, "dfp_version": dev.dfp_version,
                   "notice": notice.json_field(dev.notice)},
        "device": {"name": dev.name, "architecture": dev.architecture,
                   "family": dev.family, "series": dev.series,
                   "variants": dev.variants},
        "core": _avr_core(ds) if dev.is_avr else _mips_core(ds)
        if dev.is_mips else {"num_irq": int(p["NUM_IRQ"]),
                 "nvic_prio_bits": int(p["__NVIC_PRIO_BITS"]),
                 **({"core": MPU_CORES[dev.architecture][1],
                     "midr": MPU_CORES[dev.architecture][0]} if dev.is_mpu
                    else _core_rev(dev, ds.profile.core_revision)),
                 **_arm_revisions(ds),
                 "mpu_present": p["__MPU_PRESENT"] == "1",
                 "vtor_present": p["__VTOR_PRESENT"] == "1",
                 "dsu_did_signature": int(dev.property_groups.get(
                     "SIGNATURES", {}).get("DSU_DID", "0"), 0),
                 "dsu_did_mask": 0xFFFFF0FF},
        "memory": [{"name": s.name, "base": s.start, "size": s.size,
                    "type": s.type, "rw": s.rw, "exec": s.exec,
                    "address_space": s.address_space}
                   for s in sorted(dev.memory_segments,
                                   key=lambda s: (s.address_space, s.start))],
        "nvm_rows": None if not ds.profile.nvm_rows else {
            "base": nvmrows.base(dev), "size": nvmrows.SIZE, "fill": nvmrows.FILL,
            "words": [{"addr": w.addr, "value": w.value, "what": w.what}
                      for w in nvmrows.default_words(dev, ds.profile.nvm_rows)],
            "serial_addrs": list(ds.profile.nvm_rows.serial_addrs),
            "serial_default": list(ds.profile.nvm_rows.serial_default),
        },
        "interrupts": [{"line": l.index, "name": l.name, "caption": l.caption,
                        "instances": l.instances}
                       | ({"vector": l.vector} if l.vector >= 0 else {})
                       for l in ds.irqs],
        "exceptions": [{"index": l.index, "name": l.name, "caption": l.caption}
                       for l in ds.exceptions],
        "instances": [_instance(i) for i in ds.instances],
        "ips": {ip.key: _ip(ip) for ip in sorted(ds.ips.values(),
                                                 key=lambda x: x.key)},
        "signals": [{"pad": s.pad, "pin": s.pin, "function": s.function,
                     "pmux": s.pmux, "instance": s.instance, "group": s.group,
                     "index": s.index} for s in ds.signals],
        "gclk_channels": [{"id": r.id, "instance": r.instance, "param": r.param}
                          for r in ds.gclk_users],
        "dmac_triggers": [{"id": r.id, "instance": r.instance, "param": r.param}
                          for r in ds.dmac_triggers],
        "events": {
            "generators": [{"index": e.index, "name": e.name,
                            "instance": e.instance}
                           for e in sorted(dev.event_generators,
                                           key=lambda e: e.index)],
            "users": [{"index": e.index, "name": e.name, "instance": e.instance}
                      for e in sorted(dev.event_users, key=lambda e: e.index)],
        },
    }
    if dev.is_sam_classic or dev.is_mips:
        del doc["nvm_rows"]
    if dev.is_avr:
        del doc["nvm_rows"]
        doc["data_rows"] = [{"addr": a, "bytes": list(b), "what": w}
                            for a, b, w in ds.profile.data_rows]
        doc |= _avr_tables(ds)
    if dev.is_mips and dev.pps.get("pins"):
        # PIC32 MIPS PPS outputs (the EDC's ppsgroup, ppsval; DS60001185H
        # 12.3.3: an RPnR takes an output of its pin's group)
        doc["pps"] = _mips_pps(ds)
    return json.dumps(doc, indent=1) + "\n"


def _avr_tables(ds: DeviceSem) -> dict:
    """What MchpAvrDeviceInfo has beyond the instances: the routes of the
    waveform outputs, USART TxD, SPI MOSI/SCK and TWI SDA/SCL (pad 8 *
    group + pin while PORTMUX & mux_mask reads mux_value), and the
    registers under Configuration Change Protection (key "IOREG" 0xD8 or
    "SPM" 0x9D), the same tables avrgen.py writes for pp-qemu."""
    from . import avrgen
    n = len(ds.diags)       # avrgen's diagnostics: once, from its header
    routes = avrgen._routes(ds)
    del ds.diags[n:]
    return {"routes": [{"instance": i, "index": k, "mux_offset": o,
                        "mux_mask": m, "mux_value": v, "pad": p}
                       for i, k, o, m, v, p in routes],
            "ccp_regs": [{"addr": a, "mask": m, "key": k}
                         for a, m, k in avrgen._ccp_regs(ds)]}


def _mips_pps(ds: DeviceSem) -> dict:
    """PIC32 MIPS PPS as mipsgen.py writes MchpMipsDeviceInfo's: each
    remappable pin's RPnR register, pad (port * 32 + bit) and group; each
    output's group and RPnR value."""
    pps = ds.device.pps or {"pins": [], "outs": []}
    return {"pins": [{"reg": name + "R",
                      "pad": (ord(pad[0]) - ord("A")) * 32 + int(pad[1:]),
                      "group": group} for name, pad, group in pps["pins"]],
            "outs": [{"name": name, "group": group, "value": value}
                     for name, group, value in pps["outs"]]}

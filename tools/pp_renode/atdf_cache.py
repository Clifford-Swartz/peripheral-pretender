# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""On-demand ATDF -> device descriptor JSON compiler and local disk cache.

Allows tools/pp_renode/platform.py to generate and run Renode 1.17 platforms for
ANY of the 1,000+ Microchip silicon parts whose ATDF is installed under
~/.mchp_packs/Microchip/ without bloating the git repository with gigabytes of
pre-generated devices/*.json files.

Lookup order for `load_or_compile_device(device_id)`:
  1. Checked-in `devices/<device>.json` (via `tools.store`) — highest fidelity,
     silicon-checked / profiled devices.
  2. Local cache `~/.pp/cache/devices/<device>.json` (keyed by ATDF mtime+size).
  3. In-process compilation from the latest installed `.atdf` via
     `generator/mchpgen` (falling back to a minimal synthetic `Profile` when no
     `profiles/<device>.yaml` exists, or to a direct ATDF XML descriptor when an
     unusual pack has a structure `mchpgen` rejects).
"""

from __future__ import annotations

import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from functools import lru_cache
from pathlib import Path
from typing import Any

from tools import store
from . import dfp_autofetch

ROOT = Path(__file__).resolve().parents[2]
PACKS_DIR = Path.home() / ".mchp_packs" / "Microchip"
CACHE_DIR = Path.home() / ".pp" / "cache" / "devices"
CACHE_SCHEMA_VER = 3


def _packs_dir() -> Path:
    return dfp_autofetch.mchp_vendor_dir()


def _cache_dir() -> Path:
    return dfp_autofetch.device_cache_dir()

_DEFAULT_CPUID = {
    "CORTEX-M0": 0x410CC200,
    "CORTEX-M0PLUS": 0x410CC601,
    "CORTEX-M3": 0x412FC231,
    "CORTEX-M4": 0x410FC241,
    "CORTEX-M7": 0x411FC271,
    "CORTEX-M23": 0x411FD200,
    "CORTEX-M33": 0x410FD210,
}


def _ver_key(p: Path) -> tuple[int, ...]:
    """Extract numeric version tuple from pack path so latest DFP always wins."""
    nums = [int(x) for x in re.findall(r"\d+", str(p.parent))]
    return tuple(nums)


@lru_cache(maxsize=8)
def _atdf_index_for(pdir_str: str) -> dict[str, Path]:
    pdir = Path(pdir_str)
    out: dict[str, Path] = {}
    if not pdir.is_dir():
        return out
    best_ver: dict[str, tuple[int, ...]] = {}
    for p in pdir.rglob("*.atdf"):
        k = p.stem.lower()
        vk = _ver_key(p)
        if k not in out or vk > best_ver[k]:
            out[k] = p
            best_ver[k] = vk
    return out


def atdf_index() -> dict[str, Path]:
    """Map lower-case ATDF stem -> newest installed .atdf Path under Microchip packs dir."""
    return _atdf_index_for(str(_packs_dir()))


def find_atdf(device_id: str) -> Path | None:
    dev_l = device_id.strip().lower()
    hit = atdf_index().get(dev_l)
    if hit is not None:
        return hit
    if dfp_autofetch.ensure_device_pack(dev_l, kind="atdf") is not None:
        _atdf_index_for.cache_clear()
        return atdf_index().get(dev_l)
    return None


def _ensure_mchpgen():
    gen_dir = str(ROOT / "generator")
    if gen_dir not in sys.path:
        sys.path.insert(0, gen_dir)
    from mchpgen import atdf, device, jsongen, overlay, profile  # type: ignore
    return atdf, device, jsongen, overlay, profile


@lru_cache(maxsize=1)
def _cached_overlays():
    _, _, _, overlay, _ = _ensure_mchpgen()
    return overlay.load_dir(str(ROOT / "overlays"))


def _xml_fallback_descriptor(atdf_path: Path) -> dict[str, Any]:
    """Minimal XML-derived descriptor when mchpgen cannot parse an unusual pack."""
    root = ET.parse(atdf_path).getroot()
    dev_el = root.find(".//device")
    exact_name = dev_el.attrib.get("name", atdf_path.stem.upper()) if dev_el is not None else atdf_path.stem.upper()
    arch = dev_el.attrib.get("architecture", "CORTEX-M4") if dev_el is not None else "CORTEX-M4"
    family = dev_el.attrib.get("family", "") if dev_el is not None else ""
    series = dev_el.attrib.get("series", "") if dev_el is not None else ""

    mem = []
    for seg in root.findall(".//address-space//memory-segment"):
        sname = seg.attrib.get("name", "MEM")
        mtype = seg.attrib.get("type", "ram").lower()
        as_el = None
        base = int(seg.attrib.get("start", "0"), 0)
        size = int(seg.attrib.get("size", "0"), 0)
        if size <= 0:
            continue
        if mtype in ("flash", "rom", "code"):
            nt = "flash"
        elif mtype in ("ram", "sram"):
            nt = "ram"
        elif mtype in ("eeprom",):
            nt = "eeprom"
        else:
            nt = mtype
        mem.append({
            "name": sname,
            "type": nt,
            "base": base,
            "size": size,
            "address_space": seg.attrib.get("address-space", "base"),
        })

    # Re-tag address_space accurately from parent <address-space>
    mem_by_as = []
    for as_el in root.findall(".//address-space"):
        as_id = as_el.attrib.get("id", "base")
        for seg in as_el.findall("./memory-segment"):
            sname = seg.attrib.get("name", "MEM")
            mtype = seg.attrib.get("type", "ram").lower()
            try:
                base = int(seg.attrib.get("start", "0"), 0)
                size = int(seg.attrib.get("size", "0"), 0)
            except ValueError:
                continue
            if size <= 0:
                continue
            nt = "flash" if mtype in ("flash", "rom", "code") else ("ram" if mtype in ("ram", "sram") else mtype)
            mem_by_as.append({
                "name": sname,
                "type": nt,
                "base": base,
                "size": size,
                "address_space": as_id,
            })
    if mem_by_as:
        mem = mem_by_as

    irqs = []
    seen_irq = set()
    for irq in root.findall(".//interrupts/interrupt"):
        iname = irq.attrib.get("name", "")
        try:
            idx = int(irq.attrib.get("index", "0"), 0)
        except ValueError:
            continue
        if idx >= 0 and (iname, idx) not in seen_irq:
            seen_irq.add((iname, idx))
            irqs.append({"name": iname, "line": idx, "vector": idx})

    nvic_prio = 3
    params: dict[str, str] = {}
    for prop in root.findall(".//property-group/property"):
        if prop.attrib.get("name") == "__NVIC_PRIO_BITS":
            try:
                nvic_prio = int(prop.attrib.get("value", "3"), 0)
            except ValueError:
                pass
    for par in root.findall(".//parameters/param"):
        pname = par.attrib.get("name")
        if pname:
            params[pname] = par.attrib.get("value", "")
    if "__NVIC_PRIO_BITS" in params:
        try:
            nvic_prio = int(params["__NVIC_PRIO_BITS"], 0)
        except ValueError:
            pass

    core: dict[str, Any] = {
        "cpu": arch,
        "num_irq": max((i["line"] for i in irqs), default=32) + 1,
        "nvic_prio_bits": nvic_prio,
        "revisions": {"atdf": 0},
        "signature": [0x1E, 0x95, 0x0F],
    }
    arch_u = arch.upper()
    if arch_u.startswith("CORTEX-M"):
        core["cpuid"] = _DEFAULT_CPUID.get(arch_u, 0x410FC241)
        if arch_u in ("CORTEX-M23", "CORTEX-M33"):
            core["secure"] = params.get("__SEC_ENABLED") == "1"
            core["sau_regions"] = 0
            if "__MPU_NS_REGIONS" in params or "__MPU_REGIONS" in params:
                try:
                    core["mpu_ns_regions"] = int(
                        params.get("__MPU_NS_REGIONS", params.get("__MPU_REGIONS", "8")), 0
                    )
                except ValueError:
                    pass

    return {
        "schema_version": 2,
        "generated_by": "atdf_cache_xml_fallback",
        "sources": {"atdf": atdf_path.name, "profile": "auto"},
        "device": {
            "name": exact_name,
            "architecture": arch,
            "family": family,
            "series": series,
        },
        "core": core,
        "memory": mem,
        "nvm_rows": {"base": 0, "size": 0, "fill": 255, "serial_addrs": [], "serial_default": [], "words": []},
        "interrupts": irqs,
        "gclk_channels": [],
        "signals": [],
        "instances": [],
        "ips": {},
    }


def compile_atdf_to_dict(atdf_path: Path) -> tuple[dict[str, Any], str]:
    """Compile @atdf_path into a device descriptor dict. Returns (dict, mode)."""
    atdf_mod, device_mod, jsongen_mod, _, profile_mod = _ensure_mchpgen()
    try:
        parsed = atdf_mod.parse(str(atdf_path))
        prof_dir = str(ROOT / "profiles")
        try:
            prof = profile_mod.find(prof_dir, parsed.name)
        except Exception:
            prof = None
        if prof is None:
            prof = profile_mod.Profile(
                path="<atdf-auto>",
                device=parsed.name,
                references=[f"ATDF {atdf_path.name}"],
                reset_overrides={},
                nvm_rows=None,
                silicon_revisions=[("atdf", 0)],
            )
        ds = device_mod.build(parsed, _cached_overlays(), prof)
        if parsed.architecture == "CORTEX-A5":
            parsed.params.setdefault("__CM4_REV", parsed.params.get("__CA_REV", "0x0001"))
            data = json.loads(jsongen_mod.device_json(ds))
            data["core"] = {
                "num_irq": int(parsed.params.get("NUM_IRQ", "0")),
                "nvic_prio_bits": int(parsed.params.get("__NVIC_PRIO_BITS", "3")),
                "core": "Cortex-A5",
                "midr": 0x410FC051,
                "revisions": {n: v for n, v in prof.silicon_revisions},
                "mpu_present": False,
                "vtor_present": False,
                "dsu_did_signature": 0,
                "dsu_did_mask": 0xFFFFF0FF,
            }
        else:
            data = json.loads(jsongen_mod.device_json(ds))
        if parsed.is_sam_classic:
            # Dual-core SRAM-only cores (e.g. PIC32CX-MT Core 1) have IRAM1 at
            # 0x0 and IRAM2 at 0x20080000 with no flash; tag the base-0 exec RAM
            # as flash so sam.py maps 0x0 and 0x20080000 without colliding.
            mem = data.get("memory", [])
            has_flash = any(
                str(m.get("type", "")).lower() in ("flash", "rom")
                or "FLASH" in str(m.get("name", "")).upper()
                for m in mem if m.get("size", 0) > 0
            )
            if not has_flash:
                ram0 = next((m for m in mem if m.get("type") == "ram"
                             and m.get("base") == 0 and m.get("size", 0) > 0), None)
                ram_hi = next((m for m in mem if m.get("type") == "ram"
                               and m.get("base", 0) > 0 and m.get("size", 0) > 0), None)
                if ram0 and ram_hi:
                    ram0["type"] = "flash"
        return data, "mchpgen"
    except Exception as exc:
        data = _xml_fallback_descriptor(atdf_path)
        data["_mchpgen_fallback_reason"] = str(exc)[:240]
        return data, "xml_fallback"


def load_or_compile_device(device_id: str, *, use_cache: bool = True) -> dict[str, Any]:
    """Load device JSON from checked-in `devices/`, local cache, or on-demand ATDF compilation."""
    dev_l = device_id.strip().lower()
    checked_in = store.find(f"devices/{dev_l}.json")
    if checked_in is not None and checked_in.is_file():
        return json.loads(checked_in.read_text(encoding="utf-8"))

    atdf_path = find_atdf(dev_l)
    if atdf_path is None:
        from . import edc_cache
        if edc_cache.find_edc(dev_l) is not None:
            return edc_cache.load_or_compile_edc_device(dev_l, use_cache=use_cache)
        raise FileNotFoundError(
            f"Device {device_id!r} not found in devices/ or installed Microchip packs ({_packs_dir()})"
        )

    st = atdf_path.stat()
    sig = f"v{CACHE_SCHEMA_VER}:{atdf_path.name}:{st.st_size}:{int(st.st_mtime)}"
    cdir = _cache_dir()
    cache_path = cdir / f"{dev_l}.json"
    if use_cache and cache_path.is_file():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if cached.get("_cache_sig") == sig:
                return cached
        except Exception:
            pass

    data, mode = compile_atdf_to_dict(atdf_path)
    data["_cache_sig"] = sig
    data["_compile_mode"] = mode
    if use_cache:
        cdir.mkdir(parents=True, exist_ok=True)
        tmp = cache_path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, cache_path)
    return data

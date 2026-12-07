# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""On-demand EDC (.PIC) -> device descriptor JSON compiler and local disk cache.

Allows tools/pp_renode/platform.py and verification sweeps to generate and run
Renode 1.17 platforms for ANY of the enhanced mid-range PIC16 (16Exxx), PIC18
(18xxxx), PIC24 (24xxxx), dsPIC30F (30xxxx), and dsPIC33 (33xxxx) parts whose
EDC .PIC file is installed under ~/.mchp_packs/Microchip/ without bloating the
git repository with hundreds of pre-generated devices/*.json files.

Lookup order for `load_or_compile_edc_device(device_id)`:
  1. Checked-in `devices/<device>.json` (via `tools.store`) — highest fidelity,
     silicon-checked / profiled devices.
  2. Local cache `~/.pp/cache/devices/<device>.json` (keyed by .PIC mtime+size).
  3. In-process compilation from the latest installed `.PIC` via
     `generator/mchpgen` (`pic16gen`, `pic18gen`, `pic24gen`), synthesizing a
     minimal profile when no `profiles/<device>.yaml` exists.
"""

from __future__ import annotations

import json
import os
import re
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

from tools import store
from . import dfp_autofetch

ROOT = Path(__file__).resolve().parents[2]
PACKS_DIR = Path.home() / ".mchp_packs" / "Microchip"
CACHE_DIR = Path.home() / ".pp" / "cache" / "devices"
CACHE_SCHEMA_VER = 2


def _packs_dir() -> Path:
    return dfp_autofetch.mchp_vendor_dir()


def _cache_dir() -> Path:
    return dfp_autofetch.device_cache_dir()

# Normalized family bucket for every edc:arch found in Microchip DFPs
ARCH_TO_FAMILY: dict[str, str] = {
    "16Exxx": "pic16",
    "18xxxx": "pic18",
    "24xxxx": "pic24",
    "30xxxx": "pic24",       # dsPIC30F shares 16-bit dsPIC core (pic24gen & pic24.py)
    "33xxxx": "pic24",       # dsPIC33C/E/F share pic24gen & pic24.py
    "10xxxx": "baseline_pic12",
    "12xxxx": "baseline_pic12",
    "16xxxx": "midrange_pic16",
    "32xxxx": "mips_pic32",
    "33Axxx": "dspic33a",
    "arm32bit": "arm",
    "avr8": "avr8",
}

# Families compiled from EDC .PIC alone and backed by Renode tlib PIC cores
SUPPORTED_EDC_FAMILIES = frozenset({"pic16", "pic18", "pic24"})
SUPPORTED_EDC_ARCHS = frozenset({"16Exxx", "18xxxx", "24xxxx", "30xxxx", "33xxxx"})
ATDF_COVERED_ARCHS = frozenset({"32xxxx", "arm32bit", "avr8"})


def classify_arch(arch: str) -> str:
    """Map raw edc:arch (e.g. '16Exxx', '30xxxx', '33xxxx', '33Axxx') to a family key."""
    if arch in ARCH_TO_FAMILY:
        return ARCH_TO_FAMILY[arch]
    if arch.startswith("16E"):
        return "pic16"
    if arch.startswith("12") or arch.startswith("10"):
        return "baseline_pic12"
    if arch.startswith("16"):
        return "midrange_pic16"
    if arch.startswith("18"):
        return "pic18"
    if arch.startswith("24") or arch.startswith("30") or (arch.startswith("33") and not arch.startswith("33A")):
        return "pic24"
    if arch.startswith("33A"):
        return "dspic33a"
    if arch.startswith("32"):
        return "mips_pic32"
    return "unknown"


def _ver_key(p: Path) -> tuple[int, ...]:
    """Extract numeric version tuple from pack path so latest DFP always wins."""
    nums = [int(x) for x in re.findall(r"\d+", str(p.parent))]
    return tuple(nums)


def peek_edc_meta(pic_path: Path) -> tuple[str, str, str]:
    """Fast header peek of a .PIC file -> (edc_arch, instruction_set, family)."""
    head = pic_path.read_text(encoding="utf-8", errors="ignore")[:8192]
    m_arch = re.search(r'edc:arch="([^"]+)"', head)
    m_iset = re.search(r'edc:instructionsetid="([^"]+)"', head)
    arch = m_arch.group(1) if m_arch else "UNKNOWN"
    iset = m_iset.group(1) if m_iset else ""
    return arch, iset, classify_arch(arch)


@lru_cache(maxsize=8)
def _raw_edc_index_for(pdir_str: str) -> dict[str, Path]:
    pdir = Path(pdir_str)
    out: dict[str, Path] = {}
    if not pdir.is_dir():
        return out
    best_ver: dict[str, tuple[int, ...]] = {}
    patterns = ("*.PIC",) if os.name == "nt" else ("*.PIC", "*.pic")
    for pat in patterns:
        for p in pdir.rglob(pat):
            k = p.stem.lower()
            vk = _ver_key(p)
            if k not in out or vk > best_ver[k]:
                out[k] = p
                best_ver[k] = vk
    return out


def _raw_edc_index() -> dict[str, Path]:
    """Map lower-case .PIC stem -> newest installed .PIC Path under Microchip packs dir."""
    return _raw_edc_index_for(str(_packs_dir()))


@lru_cache(maxsize=8)
def _edc_catalog_for(pdir_str: str) -> dict[str, tuple[Path, str, str, str]]:
    out: dict[str, tuple[Path, str, str, str]] = {}
    for k, p in _raw_edc_index_for(pdir_str).items():
        arch, iset, fam = peek_edc_meta(p)
        out[k] = (p, arch, iset, fam)
    return out


def edc_catalog() -> dict[str, tuple[Path, str, str, str]]:
    """Map lower-case stem -> (pic_path, edc_arch, instruction_set, family) for all unique .PIC files."""
    return _edc_catalog_for(str(_packs_dir()))


def edc_index(
    families: str | set[str] | frozenset[str] | tuple[str, ...] | None = None,
    *,
    supported_only: bool = False,
) -> dict[str, Path]:
    """Map lower-case stem -> newest installed .PIC Path under ~/.mchp_packs/Microchip.

    Parameters
    ----------
    families:
        Optional family name or collection of family names to filter by
        (e.g. ``"pic16"``, ``{"pic16", "pic18", "pic24"}``, ``"mips_pic32"``,
        ``"dspic33a"``, ``"baseline_pic12"``). Also accepts raw ``edc:arch``
        values like ``"16Exxx"``, ``"18xxxx"``, ``"24xxxx"``, ``"33xxxx"``.
    supported_only:
        If True and ``families`` is None, restrict to ``SUPPORTED_EDC_FAMILIES``
        (``pic16``, ``pic18``, ``pic24``/dsPIC33).
    """
    if families is None and not supported_only:
        return dict(_raw_edc_index())
    if families is None:
        want = SUPPORTED_EDC_FAMILIES
    elif isinstance(families, str):
        want = frozenset({families})
    else:
        want = frozenset(families)
    return {
        k: p
        for k, (p, arch, _iset, fam) in edc_catalog().items()
        if fam in want or arch in want
    }


def edc_index_by_family() -> dict[str, dict[str, Path]]:
    """Group all unique .PIC stems by classified family -> {stem: Path}."""
    grouped: dict[str, dict[str, Path]] = {}
    for k, (p, _arch, _iset, fam) in edc_catalog().items():
        grouped.setdefault(fam, {})[k] = p
    return grouped


def find_edc(device_id: str, *, supported_only: bool = True) -> Path | None:
    """Locate the newest .PIC Path for @device_id (case-insensitive), auto-fetching DFP on demand."""
    dev_l = device_id.strip().lower()
    if dev_l not in _raw_edc_index():
        if dfp_autofetch.ensure_device_pack(dev_l, kind="edc") is not None:
            _raw_edc_index_for.cache_clear()
            _edc_catalog_for.cache_clear()
    if supported_only:
        entry = edc_catalog().get(dev_l)
        if entry is None or entry[3] not in SUPPORTED_EDC_FAMILIES:
            return None
        return entry[0]
    return _raw_edc_index().get(dev_l)


def _ensure_mchpgen():
    gen_dir = str(ROOT / "generator")
    if gen_dir not in sys.path:
        sys.path.insert(0, gen_dir)
    from mchpgen import edc, pic16gen, pic18gen, pic24gen  # type: ignore
    # dsPIC30F (30xxxx) uses the same 16-bit dsPIC EDC schema and pic24gen pipeline
    edc.FAMILIES.setdefault("30xxxx", "pic24")
    return edc, pic16gen, pic18gen, pic24gen


def compile_edc_to_dict(pic_path: Path) -> tuple[dict[str, Any], str]:
    """Compile a PIC16 / PIC18 / PIC24 / dsPIC30F / dsPIC33 .PIC file into a pp-device/1 dict.

    Returns ``(descriptor_dict, compile_mode)``.
    Synthesizes minimal defaults when no ``profiles/<dev>.yaml`` exists.
    """
    edc_mod, pic16gen, pic18gen, pic24gen = _ensure_mchpgen()
    dev = edc_mod.parse(str(pic_path))
    prof_dir = str(ROOT / "profiles")

    if dev.family == "pic16":
        if not dev.arch.startswith("16E"):
            raise ValueError(f"{dev.name}: architecture {dev.arch} is not enhanced mid-range PIC16")
        prof_path = ROOT / "profiles" / f"{dev.name.lower()}.yaml"
        if prof_path.is_file():
            prof = pic16gen.load_profile(prof_dir, dev.name)
            mode = "pic16gen"
        else:
            prof = {"device": dev.name}
            mode = "pic16gen_auto"
        sem = pic16gen.PicSem(dev, prof)
        data = json.loads(pic16gen.device_json(sem))
        return data, mode

    if dev.family == "pic18":
        data = json.loads(pic18gen.device_json(dev))
        return data, "pic18gen"

    if dev.family == "pic24":
        prof_path = ROOT / "profiles" / f"{dev.name.lower()}.yaml"
        prof: dict[str, Any] = {}
        mode = "pic24gen_auto"
        if prof_path.is_file():
            import yaml
            prof = yaml.safe_load(prof_path.read_text(encoding="utf-8")) or {}
            mode = "pic24gen"
        orig_iset = dev.instruction_set
        iset_l = orig_iset.lower()
        # Tag compile_mode when resolved via (edc:arch, instruction_set) mapping
        # (e.g. lightning, dspicv2, legacy dspic, dsPIC30F)
        if iset_l not in pic24gen.CPU_TYPES:
            if (dev.arch, iset_l) in pic24gen.ARCH_CPU_TYPES:
                mode = f"{mode}_{iset_l}"
        pd = pic24gen.Pic24Device(dev, prof)
        data = json.loads(pic24gen.device_json(pd))
        # Preserve original EDC instruction_set string for provenance
        if orig_iset and data.get("core", {}).get("instruction_set") != orig_iset:
            data["core"]["instruction_set"] = orig_iset
        return data, mode

    raise ValueError(
        f"{pic_path.name}: unsupported EDC family {dev.family!r} (edc:arch={dev.arch!r})"
    )


def load_or_compile_edc_device(
    device_id: str,
    *,
    use_cache: bool = True,
    pic_path: Path | None = None,
) -> dict[str, Any]:
    """Load EDC device JSON from checked-in `devices/`, local cache, or on-demand .PIC compile."""
    dev_l = device_id.strip().lower()
    checked_in = store.find(f"devices/{dev_l}.json")
    if checked_in is not None and checked_in.is_file():
        return json.loads(checked_in.read_text(encoding="utf-8"))

    resolved_pic = pic_path if pic_path is not None else find_edc(dev_l, supported_only=True)
    if resolved_pic is None:
        raise FileNotFoundError(
            f"EDC device {device_id!r} not found in devices/ or supported .PIC packs ({_packs_dir()})"
        )

    st = resolved_pic.stat()
    sig = f"edc-v{CACHE_SCHEMA_VER}:{resolved_pic.name}:{st.st_size}:{int(st.st_mtime)}"
    cdir = _cache_dir()
    cache_path = cdir / f"{dev_l}.json"
    if use_cache and cache_path.is_file():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if cached.get("_cache_sig") == sig:
                return cached
        except Exception:
            pass

    data, mode = compile_edc_to_dict(resolved_pic)
    data["_cache_sig"] = sig
    data["_compile_mode"] = mode
    if use_cache:
        cdir.mkdir(parents=True, exist_ok=True)
        tmp = cache_path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, cache_path)
    return data

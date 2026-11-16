# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""devices/<device>.json carries the core facts pp-qemu's MchpDeviceInfo
has (SCB->CPUID, a Cortex-M23's MPU regions per security state), so the
Renode platform reads them from the descriptor instead of computing its
own (docs/design/renode-data.md). Checked against the generated device
headers in a pp-qemu tree (PP_QEMU_SRC); skips without one."""

import json
import re

import pytest

from gen_support import QEMU, ROOT


def _arm_devices():
    for f in sorted((ROOT / "devices").glob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        core = d.get("core") if isinstance(d.get("core"), dict) else {}
        if "cpuid" in core:
            yield f.stem, core


def test_every_cortex_m_descriptor_has_its_cpuid():
    archs = set()
    for f in sorted((ROOT / "devices").glob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        arch = (d.get("device") or {}).get("architecture", "") \
            if isinstance(d.get("device"), dict) else ""
        if arch.startswith("CORTEX-M"):
            archs.add(arch)
            assert "cpuid" in d["core"], f.stem
    assert {"CORTEX-M0PLUS", "CORTEX-M4", "CORTEX-M7", "CORTEX-M23",
            "CORTEX-M33"} <= archs


def test_avr_and_mips_tables_match_the_generated_headers():
    """AVR routes and CCP registers, PIC32 MIPS PPS pins and outputs: the
    descriptor has the tables pp-qemu's headers have, entry for entry."""
    if not (QEMU / "hw" / "avr").is_dir():
        pytest.skip(f"no pp-qemu tree at {QEMU} (PP_QEMU_SRC)")
    seen = set()
    for f in sorted((ROOT / "devices").glob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        if "routes" in d:
            gen = (QEMU / "include" / "hw" / "avr" / f"{f.stem}_gen.h").read_text(
                encoding="utf-8")
            dh = (QEMU / "hw" / "avr" / f"{f.stem}_device.h").read_text(encoding="utf-8")
            n = int(re.search(r"#define \w+_NUM_ROUTES (\d+)", gen).group(1))
            routes = re.findall(r'\.instance = "(\w+)", \.index = (\d+), '
                                r'\.mux_offset = 0x([0-9A-F]+), \.mux_mask = '
                                r'0x([0-9A-F]+),\s*\.mux_value = 0x([0-9A-F]+), '
                                r'\.pad = (\d+)', gen)
            assert len(d["routes"]) == n == len(routes), f.stem
            assert [(r["instance"], r["index"], r["mux_offset"], r["mux_mask"],
                     r["mux_value"], r["pad"]) for r in d["routes"]] == \
                [(i, int(k), int(o, 16), int(m, 16), int(v, 16), int(p))
                 for i, k, o, m, v, p in routes], f.stem
            ccp = re.findall(r"\.addr = 0x([0-9A-F]+),\s*\.mask = 0x([0-9A-F]+),\s*"
                             r"\.key = MCHP_AVR_CCP_(\w+)", dh)
            assert [(int(a, 16), int(m, 16), k) for a, m, k in ccp] == \
                [(c["addr"], c["mask"], c["key"]) for c in d["ccp_regs"]], f.stem
            seen.add("avr")
        if "pps" in d:
            dh = (QEMU / "hw" / "mips" / f"{f.stem}_device.h").read_text(encoding="utf-8")
            pins = re.findall(r'\{ "(RP\w+)", (\d+), (\d+) \}', dh)
            assert [(p["reg"], p["pad"], p["group"]) for p in d["pps"]["pins"]] == \
                [(r, int(a), int(g)) for r, a, g in pins], f.stem
            assert f".npps_outs = {len(d['pps']['outs'])}," in dh, f.stem
            seen.add("mips")
    assert seen == {"avr", "mips"}


def test_core_facts_match_the_generated_headers():
    if not (QEMU / "hw" / "arm").is_dir():
        pytest.skip(f"no pp-qemu tree at {QEMU} (PP_QEMU_SRC)")
    checked = 0
    for name, core in _arm_devices():
        h = QEMU / "hw" / "arm" / f"{name}_device.h"
        if not h.is_file():
            continue
        text = h.read_text(encoding="utf-8")
        m = re.search(r"#define \w+_CPUID (0x[0-9A-F]+)", text)
        assert m and int(m.group(1), 16) == core["cpuid"], name
        revs = re.findall(r'\{ \.name = "(\w+)", \.revision = (\d+) \}', text)
        assert [(n, int(v)) for n, v in revs] == list(core["revisions"].items()), name
        if "mpu_ns_regions" in core:
            ns = re.search(r"\.m23_mpu_ns_regions = (\d+)", text)
            s = re.search(r"\.m23_mpu_s_regions = (\d+)", text)
            assert int(ns.group(1)) == core["mpu_ns_regions"], name
            assert int(s.group(1)) == core["mpu_s_regions"], name
        checked += 1
    assert checked >= 40

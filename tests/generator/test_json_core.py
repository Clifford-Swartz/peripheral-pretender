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
        if "mpu_ns_regions" in core:
            ns = re.search(r"\.m23_mpu_ns_regions = (\d+)", text)
            s = re.search(r"\.m23_mpu_s_regions = (\d+)", text)
            assert int(ns.group(1)) == core["mpu_ns_regions"], name
            assert int(s.group(1)) == core["mpu_s_regions"], name
        checked += 1
    assert checked >= 40

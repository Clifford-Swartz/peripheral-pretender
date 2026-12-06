# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Unit tests for Wave 0/1 unified engine registry and Microchip dev-tools catalog."""

from __future__ import annotations

from pathlib import Path

import yaml

from tools.pp import board_gap
from tools.pp.engines import (
    CORE_TO_WAVE,
    EngineRunRequest,
    SimEngine,
    default_registry,
)

ROOT = Path(__file__).resolve().parents[1]


def test_default_registry_resolves_every_microchip_core_family():
    reg = default_registry()
    for core, expected_engine in [
        ("Cortex-M0+", "pp-qemu"),
        ("Cortex-M4F", "pp-qemu"),
        ("Cortex-M7", "pp-qemu"),
        ("Cortex-M23", "pp-qemu"),
        ("Cortex-M33", "pp-qemu"),
        ("AVR8X", "pp-qemu"),
        ("RISC-V", "pp-renode"),
        ("RV64GC", "pp-renode"),
        ("32xxxx", "pp-renode"),
        ("18xxxx", "pp-pic8"),
        ("33xxxx", "pp-pic16"),
        ("Cortex-A7", "pp-qemu-arm-mpu"),
    ]:
        eng = reg.resolve_for_core(core)
        assert eng is not None, f"No engine resolved for {core}"
        assert isinstance(eng, SimEngine)
        assert eng.capabilities.name == expected_engine


def test_qemu_riscv_engine_builds_safe_localhost_gdb_command():
    reg = default_registry()
    rv = reg.resolve_for_core("RISC-V", prefer="pp-qemu-riscv")
    assert rv is not None and rv.capabilities.name == "pp-qemu-riscv"
    cmd = rv.build_command(EngineRunRequest(
        firmware=Path("zephyr.elf"),
        kit="PIC64GX-CURIOSITY",
        device="PIC64GX1000",
        core="RISC-V",
        gdb_port=3333,
    ))
    assert "-M" in cmd and "microchip-icicle-kit" in cmd
    assert "-gdb" in cmd and "tcp:127.0.0.1:3333" in cmd
    assert "-s" not in cmd


def test_devtools_catalog_has_clean_dfp_packs_and_board_gap_compatibility():
    cat_path = ROOT / "catalog" / "devtools.yaml"
    assert cat_path.is_file()
    data = yaml.safe_load(cat_path.read_text(encoding="utf-8"))
    kits = data["kits"]
    assert len(kits) >= 150
    # Ensure no Tool Pack (*_TP) leaked into any kit's DFP pack field
    tp_leaks = [k["kit"] for k in kits if str(k.get("pack", "")).endswith("_TP")]
    assert tp_leaks == [], f"Tool packs leaked into DFP field: {tp_leaks[:5]}"

    # Ensure EV17V75A / EV53V42A / EV59J33A resolved to true *_DFP packs
    by_id = {k["kit"]: k for k in kits}
    assert by_id["EV17V75A"]["pack"] == "PIC32CM-GC00_DFP"
    assert by_id["EV53V42A"]["pack"] == "PIC32CM-SG00_DFP"
    assert by_id["EV59J33A"]["pack"] == "PIC32CZ-CA91_DFP"

    # board_gap.load_kits must load catalog/devtools.yaml cleanly
    loaded = board_gap.load_kits(cat_path)
    assert len(loaded) >= 100
    assert all(k.device for k in loaded)
    assert set(CORE_TO_WAVE.keys()) >= {"Cortex-M0+", "AVR8X", "RISC-V", "32xxxx", "18xxxx", "33xxxx", "Cortex-A7"}

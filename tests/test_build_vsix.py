# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The VSIX build bundles every ELF the engine starts on its own."""

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _build_vsix():
    spec = importlib.util.spec_from_file_location(
        "build_vsix", ROOT / "scripts" / "build_vsix.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_bundled_firmware_covers_boards_and_templates():
    """A template whose firmware is not in the VSIX runs the board's demo
    instead (the Rotary/OLED C template showed a blank OLED in 0.6.2)."""
    firmware = set(_build_vsix().bundled_firmware())
    web = ROOT / "tools" / "pp_web"
    for t in json.loads((web / "templates.json").read_text(encoding="utf-8")):
        if t.get("firmware"):
            assert t["firmware"] in firmware, t["id"]
    for b in (web / "boards").glob("*/board.json"):
        demo = json.loads(b.read_text(encoding="utf-8")).get("demo_elf")
        if demo:
            assert demo in firmware, b.parent.name


def test_renode_cores_staged(tmp_path, monkeypatch):
    """--renode-cores: every tlib core of ours (renode/setup.sh's cores/
    folder) goes into the Renode pack's platform-lib, next to Renode's own
    cores (renode/cores)."""
    mod = _build_vsix()
    renode = tmp_path / "renode_1.17.0-portable"
    lib = renode / "platform-lib" / "win-x64"
    lib.mkdir(parents=True)
    (renode / "renode.exe").write_bytes(b"")
    (lib / "translate-arm-m-le.so").write_bytes(b"arm")
    cores = tmp_path / "cores"
    cores.mkdir()
    ours = [f"translate-{c}-le.so" for c in ("avr", "pic16", "pic18", "pic24", "mips")]
    for name in ours:
        (cores / name).write_bytes(name.encode())
    monkeypatch.setattr(mod, "PACK_STAGE", tmp_path / "stage")
    # The stand-in renode.exe cannot compile: the models DLL the staged
    # Renode builds (renode/speed, tools/pp_renode/assembly.py) is a fake
    # here, and the build is asked of the staged Renode, after its cores
    from tools.pp_renode import assembly
    built = []

    def build(exe, out):
        built.append((Path(exe), Path(out),
                      sorted(p.name for p in Path(exe).parent.glob(
                          "platform-lib/*/translate-*.so"))))
        Path(out).mkdir(parents=True, exist_ok=True)
        (Path(out) / "k.dll").write_bytes(b"dll")
        return Path(out) / "k.dll"
    monkeypatch.setattr(assembly, "build", build)
    mod.stage_renode(renode, cores)
    staged = tmp_path / "stage" / "renode" / "renode" / "platform-lib" / "win-x64"
    assert sorted(p.name for p in staged.glob("translate-*.so")) == \
        sorted(ours + ["translate-arm-m-le.so"])
    for name in ours:
        assert (staged / name).read_bytes() == name.encode()
    assert built == [(tmp_path / "stage" / "renode" / "renode" / "renode.exe",
                      tmp_path / "stage" / "renode" / assembly.PACKED,
                      sorted(ours + ["translate-arm-m-le.so"]))]

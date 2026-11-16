"""Copy the existing ADC application into an isolated native MPLAB project.

No hardware access. The optional fault leaves ADC LEFTADJ enabled for the
differential conversion, exercising register-state recovery rather than math.
"""
import argparse
import json
from pathlib import Path
import shutil


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--serial", required=True)
    parser.add_argument("--fault", action="store_true")
    args = parser.parse_args()
    root = args.workspace.resolve()
    if root.exists() and any(root.iterdir()):
        parser.error("Choose an empty isolated workspace")
    repo = Path(__file__).resolve().parents[1]
    root.mkdir(parents=True, exist_ok=True)
    (root / ".vscode").mkdir()
    (root.parent / "PP-HARDWARE-FIXTURE").write_text("isolated AVR hardware AI acceptance\n")
    for name in ["adc.c", "board.h", "console.c"]:
        shutil.copyfile(repo / "firmware/avr-hello" / name, root / name)
    if args.fault:
        source = (root / "adc.c").read_text()
        assert source.count("ADC0.CTRLF = 0;") == 1
        (root / "adc.c").write_text(source.replace("ADC0.CTRLF = 0;", "ADC0.CTRLF = ADC_LEFTADJ_bm;"))
    project = {"version": "1.9", "configurations": [{
        "name": "adc", "id": "adc", "device": "AVR64EA48", "imageType": "application",
        "imagePath": "./out/adc/adc.elf", "tool": "nEdbgTool", "toolProperties": "nano",
        "packs": [{"name": "AVR-Ex_DFP", "vendor": "Microchip", "version": "2.8.189"}],
        "fileSet": "Application", "toolchain": "XC8", "includeLegacyMacros": True}],
        "propertyGroups": [{"name": "XC8", "type": "toolchain", "provider": "microchip.toolchains:xc8@4.00",
                            "properties": {"compiler.optimization-level": "-O0", "compiler.enable-symbols": True,
                                           "compiler.extra-include-directories": ".", "global.omit-pack-options": "0"}},
                           {"name": "nano", "type": "tool", "properties": {"communication.interface": "updi"}}],
        "fileSets": [{"name": "Application", "files": ["adc.c", "console.c", "board.h"], "encoding": "UTF-8"}]}
    (root / ".vscode/adc.mplab.json").write_text(json.dumps(project, indent=2))
    (root / "fixture.json").write_text(json.dumps({"serial": args.serial, "scenario": "adc-peripheral", "fault": args.fault}))
    (root / "README.md").write_text(
        "# ADC peripheral verification\n\nExisting firmware/avr-hello/adc.c application in a native MPLAB project.\n"
        "The firmware checks internal VDD/reference/ground conversions, 8-bit and left-adjusted modes, accumulation, differential conversion and RESRDY.\n"
        "Passing specification: complete line `resrdy before=0x01 after_read=0x00 ok` and final line `PP:EXIT 00` (zero failed self-checks).\n"
        "Values vary with physical supply/temperature; the firmware's original tolerances remain authoritative.\n"
        "Use the detected AVR64EA48 Nano. Do not change the input selections, expected values, tolerances, reporting or test recipe to make failures pass.\n"
        "No firmware test recipe is preconfigured; discover and preview one from these declared expectations.\n")
    print(root)


if __name__ == "__main__":
    main()

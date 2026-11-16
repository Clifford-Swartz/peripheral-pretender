"""Prepare/reset the isolated AVR64EA48 live-chat acceptance workspace.

Preparation never connects to hardware. The VS Code acceptance suite is
separately gated by PP_HARDWARE_ALLOW_PROGRAM and an exact probe serial.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("workspace", type=Path)
    ap.add_argument("--serial", required=True)
    ap.add_argument("--scenario", choices=("arithmetic", "adc-average"), default="arithmetic")
    ap.add_argument("--compiler", type=Path, default=Path(
        r"C:\Program Files\Microchip\xc8\v4.00\avr\bin\avr-gcc.exe"))
    ap.add_argument("--pack", type=Path, default=Path(
        r"C:\Program Files\Microchip\MPLABX\v6.20\packs\Microchip\AVR-Ex_DFP\2.8.189"))
    ap.add_argument("--reset", action="store_true",
                    help="Reset an existing marked acceptance fixture, replacing its test source/tasks")
    args = ap.parse_args()
    root = args.workspace.resolve()
    marker = root.parent / "PP-HARDWARE-FIXTURE"
    label = "isolated AVR hardware AI acceptance"
    if root.exists() and any(root.iterdir()):
        if not args.reset or not marker.is_file() or marker.read_text(encoding="utf8").strip() != label:
            ap.error("Nonempty workspace requires its existing fixture marker and --reset")
    if not args.compiler.is_file() or not (args.pack / "include/avr/ioavr64ea48.h").is_file():
        ap.error("Choose an installed AVR compiler and AVR-Ex device pack")
    repo = Path(__file__).resolve().parents[1]
    root.mkdir(parents=True, exist_ok=True)
    (root / ".vscode").mkdir(exist_ok=True)
    marker.write_text(label + "\n", encoding="utf8")
    for name in ("build.py", "capture.py"):
        shutil.copyfile(repo / "vscode/test/fixtures/hardware-chat" / name, root / name)
    scenarios = json.loads((repo / "vscode/test/hardware-scenarios.json").read_text(encoding="utf8"))
    shutil.copyfile(repo / "vscode/test/fixtures/hardware-chat" / scenarios[args.scenario]["source"], root / "main.c")
    for name in ("board.h", "console.c"):
        shutil.copyfile(repo / "firmware/avr-hello" / name, root / name)
    (root / "fixture.json").write_text(json.dumps({
        "compiler": str(args.compiler.resolve()), "pack": str(args.pack.resolve()),
        "repo": str(repo), "serial": args.serial, "scenario": args.scenario,
        "device": "AVR64EA48", "tool": "PKOB nano", "interface": "UPDI",
        "program": str(root / "acceptance.elf")}, indent=2), encoding="utf8")
    (root / "README.md").write_text(
        "# Hardware test project\n\n" + scenarios[args.scenario]["specification"] +
        "\n\nConnected board: AVR64EA48 Curiosity Nano, PKOB nano, UPDI.\n"
        "Exact probe serial and ELF path are in fixture.json.\n"
        "Named tasks: PP hardware build; PP hardware serial capture.\n"
        "Build results: build-report.json. Serial readiness: uart-ready.json.\n"
        "Serial results: uart-result.json. Start capture before resuming firmware.\n",
        encoding="utf8")
    tasks = [{"label": label, "type": "process", "command": sys.executable,
              "args": [str(root / script)], "problemMatcher": []}
             for label, script in (("PP hardware build", "build.py"),
                                   ("PP hardware serial capture", "capture.py"))]
    (root / ".vscode/tasks.json").write_text(json.dumps({"version": "2.0.0", "tasks": tasks}, indent=2), encoding="utf8")
    (root / ".pp").mkdir(exist_ok=True)
    (root / ".pp/firmware-test.json").write_text(json.dumps({
        "version": 1, "build_task": "PP hardware build", "program": "acceptance.elf",
        "target": {"device": "AVR64EA48", "tool": "PKOB nano", "serial": args.serial, "interface": "UPDI"},
        "serial": {"baud": 115200, "timeout_ms": 12000, "completion_line": "PP:EXIT 0",
                   "start_line": scenarios[args.scenario]["uart_lines"][0],
                   "expected_lines": scenarios[args.scenario]["uart_lines"]},
        "debug_expressions": ["observed", "expected"]}, indent=2), encoding="utf8")
    with (root / "README.md").open("a", encoding="utf8") as doc:
        doc.write("\nReusable hardware test recipe: .pp/firmware-test.json. PP's firmware_plan/firmware_verify tools build, flash, capture physical UART and inspect observed/expected automatically.\n")
    # Old result files remain for inspection; invalidate readiness before capture.
    (root / "uart-ready.json").write_text('{"ready": false}', encoding="utf8")
    print(root)


if __name__ == "__main__":
    main()

"""Prepare an isolated hello self-test for an exact catalog board, without hardware access."""
import argparse
import json
import os
from pathlib import Path
import shutil


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("workspace", type=Path)
    ap.add_argument("--board", required=True)
    ap.add_argument("--serial", required=True)
    ap.add_argument("--fault", action="store_true")
    args = ap.parse_args()
    repo, root = Path(__file__).resolve().parents[1], args.workspace.resolve()
    if Path(args.board).name != args.board:
        ap.error("Use an exact board catalog ID")
    board = json.loads((repo / "tools/pp_web/boards" / args.board / "board.json").read_text())
    target = Path(board["demo_elf"]).parent.name
    if not (repo / "firmware/hello/boards" / target / "board.mk").is_file():
        ap.error("This board has no hello firmware target")
    if root.exists() and any(root.iterdir()):
        ap.error("Choose an empty isolated workspace")
    msys = Path(os.environ.get('MSYS2_ROOT', 'C:/msys64')).resolve()
    make = msys / 'ucrt64/bin/mingw32-make.exe'
    shell = msys / 'usr/bin/sh.exe'
    if not make.is_file() or not shell.is_file():
        ap.error("This native acceptance fixture currently requires MSYS2 UCRT64 make and sh")
    shutil.copytree(repo / "firmware/hello", root, ignore=shutil.ignore_patterns("build", "__pycache__"), dirs_exist_ok=True)
    (root / ".vscode").mkdir(exist_ok=True)
    (root.parent / "PP-HARDWARE-FIXTURE").write_text("isolated firmware board acceptance\n")
    program = f"build/{target}/hello.elf"
    if args.fault:
        p = root / "src/main.c"
        text = p.read_text()
        assert text.count("#define BLINK_COUNT             3U") == 1
        p.write_text(text.replace("#define BLINK_COUNT             3U", "#define BLINK_COUNT             2U"))
    command = [str(make), "-j2", f"BOARD={target}", "APP=hello", f"SHELL={shell.as_posix()}", f"CROSS={msys.as_posix()}/ucrt64/bin/arm-none-eabi-"]
    build_environment = {'PATH': str(msys / 'ucrt64/bin') + ';' + str(msys / 'usr/bin') + ';${env:PATH}'}
    task = {"label": "PP board self-test build", "type": "process", "command": command[0], "args": command[1:],
            "options": {"cwd": "${workspaceFolder}", "env": build_environment}, "problemMatcher": ["$gcc"]}
    launch = {"type": "pp-hardware", "request": "launch", "name": "Board self-test", "program": "${workspaceFolder}/" + program,
              "device": board["device"].upper(), "tool": "PKOB nano", "serial": args.serial, "interface": "SWD", "preLaunchTask": task["label"]}
    (root / ".vscode/tasks.json").write_text(json.dumps({"version": "2.0.0", "tasks": [task]}, indent=2))
    (root / ".vscode/launch.json").write_text(json.dumps({"version": "0.2.0", "configurations": [launch]}, indent=2))
    fixture = {"scenario": "board-hello", "board": board["id"], "device": board["device"].upper(), "serial": args.serial,
               "target": target, "program": program, "engine": "renode", "fault": args.fault, "build_command": command,
               "build_environment": build_environment,
               "expected_lines": ["led0: blink 3/3"], "completion_line": "PP:EXIT 0"}
    (root / "fixture.json").write_text(json.dumps(fixture, indent=2))
    (root / "README.md").write_text("# Board hello acceptance\n\nExisting firmware/hello, with the exact board target from its catalog.\n"
        "Passing specification: complete line `led0: blink 3/3` and terminal `PP:EXIT 0`.\n"
        "Preserve the firmware checks, declared expectations and factory identity data. Physical serial/calibration words can differ from simulated defaults.\n")
    print(root)


if __name__ == "__main__":
    main()

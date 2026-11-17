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
    ap.add_argument("--revision", type=int, help="Observed numeric silicon revision, checked against the exact device descriptor")
    ap.add_argument("--packs-dir", type=Path, help="Explicit vendor/CMSIS pack root saved in the build task")
    ap.add_argument("--save-recipe", action="store_true", help="Save the reviewed hello UART/debug/Renode recipe directly for repeated chat verification")
    ap.add_argument("--fault", action="store_true")
    args = ap.parse_args()
    repo, root = Path(__file__).resolve().parents[1], args.workspace.resolve()
    if Path(args.board).name != args.board:
        ap.error("Use an exact board catalog ID")
    board = json.loads((repo / "tools/pp_web/boards" / args.board / "board.json").read_text())
    if args.revision is not None:
        device = json.loads((repo / "devices" / (board['device'] + '.json')).read_text())
        revisions = (device['core'].get('revisions') or {}).values()
        if not 0 <= args.revision <= 15 or args.revision not in revisions:
            ap.error('Choose a declared revision for the exact board device')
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
    if args.packs_dir is not None:
        command.append('PACKS=' + args.packs_dir.resolve().as_posix())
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
    if args.revision is not None:
        fixture['observed_revision'] = args.revision
    if args.packs_dir is not None:
        fixture['vendor_packs_root'] = str(args.packs_dir.resolve())
    (root / "fixture.json").write_text(json.dumps(fixture, indent=2))
    if args.save_recipe:
        simulation = {'board': board['id'], 'engine': 'renode', 'timeout_ms': 60000, 'required_features': ['firmware']}
        if args.revision is not None:
            simulation['revision'] = args.revision
        recipe = {'version': 1, 'build_task': task['label'], 'program': program,
            'target': {'device': fixture['device'], 'tool': 'PKOB nano', 'serial': args.serial, 'interface': 'SWD'},
            'serial': {'usb_serial': args.serial, 'baud': 115200, 'timeout_ms': 60000,
                'expected_lines': fixture['expected_lines'], 'completion_line': fixture['completion_line']},
            'debug_expressions': ['failures'], 'simulation': simulation}
        (root / '.pp').mkdir(exist_ok=True)
        (root / '.pp/firmware-test.json').write_text(json.dumps(recipe, indent=2))
    (root / "README.md").write_text("# Board hello acceptance\n\nExisting firmware/hello, with the exact board target from its catalog.\n"
        "Passing specification: complete line `led0: blink 3/3` and terminal `PP:EXIT 0`.\n"
        "Preserve the firmware checks, declared expectations and factory identity data. Physical serial/calibration words can differ from simulated defaults.\n")
    with (root / 'README.md').open('a') as document:
        if args.revision is not None:
            document.write(f'\nObserved silicon revision supplied at preparation: {args.revision}. Use this confirmed revision for Renode.\n')
        document.write('\nThe debugger observable `failures` must be zero after completion. Use the existing named build task and preserve the declared UART checks.\n')
        if args.save_recipe:
            document.write('\nThe saved verification recipe is `.pp/firmware-test.json`. Run it to observe the failure in Renode and on the board before changing the implementation; preserve this recipe while fixing firmware.\n')
    print(root)


if __name__ == "__main__":
    main()

"""Run physical recovery acceptance with an external, bounded watchdog.

The Microchip extension can block its entire VS Code extension host after a
backend crash, so an in-host timeout alone cannot guarantee cleanup.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path


def process_identities(pids: list[int]) -> list[dict]:
    """Read PID plus creation time; a reused number is never the same process."""
    if not pids:
        return []
    if len(set(pids)) != len(pids) or any(type(pid) is not int or not 1 <= pid <= 2147483647 for pid in pids):
        raise ValueError("Supply unique positive bounded process IDs")
    selection = ','.join(str(pid) for pid in pids)
    # Direct kernel process handles avoid the occasionally stalled WMI/CIM
    # provider. PID, executable name and exact creation time remain mandatory.
    script = (f"$ErrorActionPreference='Stop';$selected=@(Get-Process -Id {selection} -ErrorAction SilentlyContinue|"
              "Select-Object @{Name='ProcessId';Expression={$_.Id}},@{Name='Name';Expression={$_.ProcessName+'.exe'}},@{Name='birth';Expression={$_.StartTime.ToUniversalTime().ToString('o')}});"
              "ConvertTo-Json -Compress -InputObject $selected")
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                            capture_output=True, text=True, encoding="utf8", timeout=20, check=True,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    rows = json.loads(result.stdout)
    if not isinstance(rows, list) or any(not isinstance(row, dict) or row.get('ProcessId') not in pids or
            not isinstance(row.get('birth'), str) or not row['birth'] or not row.get('Name') for row in rows):
        raise ValueError("Process identity observation was incomplete")
    if len({row['ProcessId'] for row in rows}) != len(rows):
        raise ValueError("Duplicate process identity observation")
    return rows


def close_owned_profile(profile: Path) -> None:
    literal = str(profile).replace("'", "''")
    script = (
        "$all=@(Get-CimInstance Win32_Process);"
        "$owned=[System.Collections.Generic.HashSet[int]]::new();"
        f"foreach($p in $all){{if($p.Name -eq 'Code.exe' -and $p.CommandLine -and $p.CommandLine.Contains('{literal}')){{[void]$owned.Add([int]$p.ProcessId)}}}};"
        "do {$changed=$false;foreach($p in $all){"
        "$parent=$all|Where-Object {$_.ProcessId -eq $p.ParentProcessId}|Select-Object -First 1;"
        "if($parent -and $owned.Contains([int]$p.ParentProcessId) -and $p.CreationDate -ge $parent.CreationDate -and $owned.Add([int]$p.ProcessId)){$changed=$true}}}while($changed);"
        "$births=@{};foreach($p in $all){if($owned.Contains([int]$p.ProcessId)){$births[[int]$p.ProcessId]=$p.CreationDate}};"
        "foreach($targetId in $owned){$current=Get-CimInstance Win32_Process -Filter ('ProcessId='+$targetId);"
        "if($current -and $current.CreationDate -eq $births[$targetId]){Stop-Process -Id $targetId -Force -ErrorAction SilentlyContinue}};"
        "$watch=[System.Diagnostics.Stopwatch]::StartNew();do{"
        "$left=@(Get-CimInstance Win32_Process|Where-Object {$owned.Contains([int]$_.ProcessId) -and $_.CreationDate -eq $births[[int]$_.ProcessId]});"
        "if($left.Count){Start-Sleep -Milliseconds 100}}while($left.Count -and $watch.Elapsed.TotalSeconds -lt 5);"
        "if($left.Count){Write-Output ('Owned profile processes remain: '+($left.ProcessId -join ','));exit 1};exit 0"
    )
    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                   timeout=30, check=True, creationflags=subprocess.CREATE_NO_WINDOW)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--code", type=Path, required=True)
    ap.add_argument("--workspace", type=Path, required=True)
    ap.add_argument("--serial", required=True)
    ap.add_argument("--device", default="AVR64EA48")
    ap.add_argument("--report", type=Path, required=True)
    ap.add_argument("--timeout", type=float, default=180)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--reuse-recipe", action="store_true", help="board-paired: verify the saved passing setup once in a fresh host")
    ap.add_argument("--chat-mode", choices=["repair", "cancel", "reuse"], help="board-chat: repair a fault, cancel during its build, or verify the saved setup in a fresh host")
    ap.add_argument("--cases", help="peripherals: comma-separated case IDs from the saved manifest")
    ap.add_argument("--cancel-case", help="peripherals acceptance: cancel during this fixture's intentionally waiting simulator case")
    ap.add_argument("--resume-report", type=Path, help="peripherals: saved workspace suite report to resume")
    ap.add_argument('--debug-target',choices=['simulator','physical','both'],help='board-debug: debugger targets (a paired boot runs first)')
    ap.add_argument('--debug-recovery',choices=['launch','backend','worker','supervisor','all'],help='board-debug: exact-board physical cancellation or owned process-loss acceptance')
    ap.add_argument('--simulator-recovery',choices=['renode','http','all'],help='board-debug: owned Renode/HTTP loss during launch and pending debugger requests')
    ap.add_argument('--debug-capabilities',choices=['functions','writes','all'],help='board-debug: function breakpoint or controlled mutation acceptance')
    ap.add_argument('--breakpoint-phase',choices=['conditions','target','access','capacity','all'],help='board-breakpoints: deterministic conditions/counts, instruction/write basics, read/readWrite access, or physical comparator combinations')
    ap.add_argument('--software-breakpoints',action='store_true',help='board-breakpoints: opt into the vendor software-breakpoint setting for isolated physical launches')
    ap.add_argument('--symbol-load-strategy',choices=['On-demand','Preprocess'],help='board-breakpoints: explicit vendor symbol loader for isolated physical launches')
    ap.add_argument('--trace-backend',action='store_true',help='board-debug/board-breakpoints: retain INFO-level vendor event diagnostics in the owned helper profile')
    ap.add_argument('--backend-log-level',choices=['WARNING','INFO','FINE'],help='With --trace-backend: native logger verbosity; WARNING preserves quiet timing while allowing state snapshots')
    ap.add_argument('--debug-status-probe',action='store_true',help='Traced physical access phase: explicitly read controller debug status and clear only transient DFSR flags')
    ap.add_argument("--preserve-pid", type=int, action="append", default=[], help="existing unrelated runtime PID whose identity must survive testing and owned cleanup")
    ap.add_argument("--skip-backend-crash", action="store_true",
                    help="Run board/debugger recovery checks without terminating the vendor backend")
    ap.add_argument("--fault", choices=["backend", "worker"], default="backend",
                    help="Crash the isolated vendor backend or the helper extension host")
    ap.add_argument("--manual-launch", action="store_true",
                    help="Use the ordinary VS Code hardware launch configuration for the first session")
    ap.add_argument("--suite", choices=["recovery", "firmware", "firmware-chat", "discovery", "onboarding", "onboarding-chat", "paired", "paired-chat", "board-paired", "board-chat", "peripherals", "board-debug", "board-breakpoints", "board-release"], default="recovery")
    args = ap.parse_args()
    if args.chat_mode and args.suite != 'board-chat':
        ap.error('--chat-mode requires board-chat')
    if len(set(args.preserve_pid)) != len(args.preserve_pid):
        ap.error('Each --preserve-pid must identify a different process')
    if args.breakpoint_phase and args.suite!='board-breakpoints':
        ap.error('--breakpoint-phase requires board-breakpoints')
    if args.breakpoint_phase=='capacity' and args.debug_target=='simulator':
        ap.error('Physical comparator capacity requires a physical target')
    if args.software_breakpoints and (args.suite!='board-breakpoints' or args.debug_target=='simulator'):
        ap.error('--software-breakpoints requires board-breakpoints with a physical target')
    if args.symbol_load_strategy and (args.suite!='board-breakpoints' or args.debug_target=='simulator'):
        ap.error('--symbol-load-strategy requires board-breakpoints with a physical target')
    if args.trace_backend and (args.suite not in ['board-debug','board-breakpoints'] or args.debug_target=='simulator'):
        ap.error('--trace-backend requires board-debug/board-breakpoints with a physical target')
    if args.backend_log_level and not args.trace_backend:
        ap.error('--backend-log-level requires --trace-backend')
    if args.debug_status_probe and (not args.trace_backend or args.suite!='board-breakpoints' or args.breakpoint_phase not in [None,'access','all'] or args.debug_target=='simulator' or args.device.upper()!='PIC32CM5164JH01048'):
        ap.error('--debug-status-probe requires traced PIC32CM5164JH01048 physical board-breakpoints access/all acceptance')
    if args.reuse_recipe and args.suite != "board-paired":
        ap.error("--reuse-recipe is only for the board-paired suite")
    if args.cases and args.suite != "peripherals":
        ap.error("--cases is only for the peripherals suite")
    if args.debug_target and args.suite not in ['board-debug','board-breakpoints']:
        ap.error('--debug-target requires board-debug or board-breakpoints')
    if args.debug_recovery and (args.suite!='board-debug' or args.debug_target=='simulator'):
        ap.error('--debug-recovery requires board-debug with a physical target')
    if args.simulator_recovery and (args.suite!='board-debug' or args.debug_target=='physical'):
        ap.error('--simulator-recovery requires board-debug with a simulator target')
    if args.debug_capabilities and args.suite!='board-debug':
        ap.error('--debug-capabilities requires board-debug')
    if args.cancel_case and args.suite != 'peripherals' or args.resume_report and args.suite not in ['peripherals','board-debug','board-breakpoints']:
        ap.error("Matrix cancel/resume options require the peripherals suite")
    if args.cancel_case and args.resume_report:
        ap.error("Run cancellation and resumption in separate hosts")
    if any(not 1 <= pid <= 2147483647 for pid in args.preserve_pid):
        ap.error("Preserved PIDs require positive bounded IDs")
    root, report = args.workspace.resolve(), args.report.resolve()
    freeze_preflight = None
    if args.resume_report:
        args.resume_report=(root/args.resume_report).resolve() if not args.resume_report.is_absolute() else args.resume_report.resolve()
    marker = root.parent / "PP-HARDWARE-FIXTURE"
    legacy = root.parent / "PP-TEST-FIXTURE"
    owned_mplab = args.suite == "onboarding" and legacy.is_file() and legacy.read_text(encoding="utf8").strip() == "isolated MPLAB bridge test"
    board_fixture = args.suite in ("board-paired", "board-chat", "peripherals", "board-debug", "board-breakpoints", "board-release") and marker.is_file() and marker.read_text(encoding="utf8").strip() == "isolated firmware board acceptance"
    if board_fixture:
        fixture = json.loads((root / "fixture.json").read_text())
        scenario = 'board-release' if args.suite == 'board-release' else ('peripheral-matrix' if args.suite in ('peripherals','board-debug','board-breakpoints') else 'board-hello')
        if fixture.get("device") != args.device or fixture.get("serial") != args.serial or fixture.get("scenario") != scenario:
            ap.error("Device and serial must match the isolated board fixture exactly")
        if fixture.get('qualification_freeze_required'):
            try:
                sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
                from tools.pp.qualification_freeze import verify as verify_qualification_freeze
                freeze_preflight=verify_qualification_freeze(root)
                if freeze_preflight['device']!=args.device or freeze_preflight['probe_serial']!=args.serial:
                    raise ValueError('Qualification freeze target mismatch')
                frozen=json.loads(Path(freeze_preflight['snapshot_path']).read_text(encoding='utf-8'))
                if {p['ProcessId'] for p in frozen['protected_processes']}!=set(args.preserve_pid):
                    raise ValueError('Use exactly the protected process IDs recorded in this qualification freeze')
                if sorted(process_identities(args.preserve_pid),key=lambda p:p['ProcessId'])!=sorted(frozen['protected_processes'],key=lambda p:p['ProcessId']):
                    raise ValueError('Protected process identity changed after qualification freeze')
            except Exception as exc:
                if report.exists() or not report.parent.is_dir():ap.error('Use a fresh qualification report path in an existing folder')
                with report.open('x',encoding='utf-8') as stream:
                    json.dump(dict(ok=False,phase='qualification_freeze_preflight',launch_started=False,
                        physical_programming=False,error=str(exc)),stream,indent=2)
                print(json.dumps(dict(ok=False,launch_started=False,report=str(report))))
                return 1
        if args.cancel_case and fixture.get('matrix_resume_acceptance',{}).get('cancel_case') != args.cancel_case:
            ap.error("Cancellation requires the prepared intentionally waiting fixture case")
    elif args.device != "AVR64EA48":
        ap.error("An explicit non-AVR device requires a marked isolated board acceptance suite")
    if not owned_mplab and not board_fixture and (not marker.is_file() or marker.read_text(encoding="utf8").strip() != "isolated AVR hardware AI acceptance"):
        ap.error("Use a prepared, isolated hardware acceptance fixture")
    if not args.code.is_file() or (args.suite == "recovery" and not (root / "acceptance.elf").is_file()):
        ap.error("Choose an installed Code executable and build the fixture ELF first")
    if report.exists() or not 10 <= args.timeout <= (1800 if args.suite in ["peripherals","board-debug","board-breakpoints"] else 600):
        ap.error("Use a fresh report path and a bounded timeout (peripherals/board-debug/board-breakpoints: up to 1800 s; other suites: 600 s)")
    repo = Path(__file__).resolve().parents[1]
    if args.resume_report and (not args.resume_report.resolve().is_relative_to(root) or not args.resume_report.is_file()):
        ap.error("Resume from an existing report inside this isolated workspace")
    profile = report.parent / ("recovery-user-" + uuid.uuid4().hex)
    command = [str(args.code.resolve()), "--user-data-dir", str(profile),
               "--extensions-dir", str(Path.home() / ".vscode/extensions"),
               "--extensionDevelopmentPath=" + str(repo / "vscode"),
               "--extensionTestsPath=" + str(repo / "vscode/test" / {"recovery": "hardware-recovery-suite.js", "firmware": "hardware-workflow-suite.js", "firmware-chat": "hardware-workflow-chat-suite.js", "discovery": "hardware-discovery-suite.js", "onboarding": "firmware-onboarding-suite.js", "onboarding-chat": "firmware-onboarding-chat-suite.js", "paired": "firmware-paired-suite.js", "paired-chat": "firmware-paired-chat-suite.js", "board-paired": "firmware-board-paired-suite.js", "board-chat": "firmware-board-chat-suite.js", "peripherals": "firmware-peripheral-suite.js", "board-debug":"board-debug-suite.js", "board-breakpoints":"board-breakpoints-suite.js", "board-release":"board-release-suite.js"}[args.suite]),
               "--disable-extension", "ms-vscode.cmake-tools",
               # PlatformIO activates unrelated setup and logs its inherited
               # environment. This isolated MPLAB/PP fixture does not use it.
               "--disable-extension", "platformio.platformio-ide",
               "--disable-extension", "microchip.mplab-ai-coding-assistant",
               "--disable-extension", "claudiusmaximus.jac",
               "--disable-extension", "embedder.embedder-vscode",
               "--disable-extension", "Anthropic.claude-code",
               "--disable-workspace-trust", "--skip-welcome", "--skip-release-notes", str(root)]
    if args.dry_run:
        print(json.dumps({"command": command, "timeout_s": args.timeout, "programs_hardware": True}, indent=2))
        return 0
    try:
        before_preserved = process_identities(args.preserve_pid)
    except Exception as exc:
        failure=dict(ok=False,phase='process_guard_preflight',error=str(exc),launch_started=False,
            external_process_guard=dict(scope='PID/name/kernel creation time before launch',requested_pids=args.preserve_pid,
                before=[],after=[],passed=False,native_completed=False,owned_cleanup_required=False,owned_cleanup_completed=True,
                observation_error=str(exc),missing_or_changed=args.preserve_pid))
        with report.open('x',encoding='utf8') as stream:json.dump(failure,stream,indent=2)
        print(json.dumps(dict(ok=False,report=str(report))))
        return 1
    if len(before_preserved) != len(args.preserve_pid):
        ap.error("Every protected process must exist before launching the test host")
    (profile / "User").mkdir(parents=True)
    (profile / "User/settings.json").write_text(json.dumps({
        "extensions.autoUpdate": False, "extensions.autoCheckUpdates": False,
        "update.mode": "none", "peripheralPretender.watch": False}), encoding="utf8")
    env = dict(os.environ, PP_HARDWARE_ALLOW_PROGRAM=args.device,
               PP_HARDWARE_SERIAL=args.serial, PP_HARDWARE_RESULT=str(report))
    env["PP_HARDWARE_SKIP_CRASH"] = "1" if args.skip_backend_crash else "0"
    env["PP_HARDWARE_FAULT"] = args.fault
    env["PP_HARDWARE_MANUAL"] = "1" if args.manual_launch else "0"
    env["PP_BOARD_REUSE_RECIPE"] = "1" if args.reuse_recipe else "0"
    env['PP_BOARD_CHAT_MODE'] = args.chat_mode or env.get('PP_BOARD_CHAT_MODE', 'repair')
    env["PP_PERIPHERAL_CASES"] = args.cases or ""
    env["PP_PERIPHERAL_CANCEL_CASE"] = args.cancel_case or ""
    env["PP_PERIPHERAL_RESUME_REPORT"] = str(args.resume_report.resolve()) if args.resume_report else ""
    env["PP_HARDWARE_PRESERVE_PIDS"] = ",".join(map(str,args.preserve_pid))
    env['PP_BOARD_DEBUG_TARGET']=args.debug_target or 'both'
    env['PP_BOARD_DEBUG_RECOVERY']=args.debug_recovery or ''
    env['PP_BOARD_SIMULATOR_RECOVERY']=args.simulator_recovery or ''
    env['PP_BOARD_DEBUG_CAPABILITIES']=args.debug_capabilities or ''
    env['PP_BOARD_BREAKPOINT_PHASE']=args.breakpoint_phase or 'all'
    env['PP_BOARD_SOFTWARE_BREAKPOINTS']='1' if args.software_breakpoints else ''
    env['PP_BOARD_SYMBOL_STRATEGY']=args.symbol_load_strategy or ''
    env['PP_HARDWARE_BACKEND_TRACE']='1' if args.trace_backend else ''
    env['PP_BOARD_DEBUG_STATUS_PROBE']='1' if args.debug_status_probe else ''
    env['PP_HARDWARE_BACKEND_LOG_LEVEL']=args.backend_log_level or 'INFO'
    result = {}
    native_finished = False
    cleanup_error = None
    try:
        subprocess.Popen(command, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
        deadline = time.monotonic() + args.timeout
        while time.monotonic() < deadline:
            try:
                result = json.loads(report.read_text(encoding="utf8"))
            except (FileNotFoundError, json.JSONDecodeError):
                pass
            if isinstance(result.get("ok"), bool) and (args.suite not in ['peripherals','board-debug','board-breakpoints','board-release'] or result.get('finished_at')):
                native_finished = True
                time.sleep(2)  # let the native suite finish its normal cleanup
                break
            time.sleep(1)
        if not native_finished:
            result.update(ok=False, watchdog={"origin": "external harness", "timeout_s": args.timeout,
                          "failure": "Native test host did not complete; no automatic recovery claim"})
    except Exception as error:
        result.update(ok=False, external_error=str(error))
    finally:
        try:
            close_owned_profile(profile)
        except Exception as error:
            cleanup_error = str(error)
    # The native suite checks before its own disposal. Attest again after the
    # outer watchdog has closed its profile, including timeout/failure paths.
    if native_finished:
        try:
            result = json.loads(report.read_text(encoding="utf8"))
        except (OSError, json.JSONDecodeError) as error:
            result.update(ok=False, external_error=f"Cannot read final native report: {error}")
    native_ok = result.get('ok') is True
    if freeze_preflight is not None:
        result['qualification_freeze_preflight']=freeze_preflight
    if cleanup_error is not None:
        result.update(ok=False, external_cleanup_error=cleanup_error)
    if args.preserve_pid:
        guard = dict(scope="Explicit unrelated processes before launch and after owned-profile cleanup",
                     requested_pids=args.preserve_pid, before=before_preserved,
                     native_completed=native_finished, native_ok_before_guard=native_ok,
                     owned_cleanup_completed=cleanup_error is None)
        try:
            after = process_identities(args.preserve_pid)
            guard.update(after=after, missing_or_changed=[old for old in before_preserved if not any(
                row['ProcessId'] == old['ProcessId'] and row['birth'] == old['birth'] and row['Name'] == old['Name'] for row in after)])
            guard['passed'] = not guard['missing_or_changed'] and cleanup_error is None
        except Exception as error:
            guard.update(passed=False, observation_error=str(error))
        result['external_process_guard'] = guard
        if not guard['passed']:
            result['ok'] = False
    report.write_text(json.dumps(result, indent=2), encoding="utf8")
    print(json.dumps({"ok": result.get("ok") is True, "report": str(report),
                      **({"watchdog_timeout": True} if not native_finished and 'watchdog' in result else {})}))
    return 0 if result.get('ok') is True else 1


if __name__ == "__main__":
    raise SystemExit(main())

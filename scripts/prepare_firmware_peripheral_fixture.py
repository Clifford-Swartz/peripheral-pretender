"""Prepare reusable per-peripheral recipes from a board's reviewed self-test manifest."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("workspace", type=Path)
    ap.add_argument("--board", required=True)
    ap.add_argument('--packs-dir',type=Path,help='Explicit vendor/CMSIS pack root for every saved build task')
    ap.add_argument("--serial", required=True)
    ap.add_argument("--revision", type=int, help="observed Renode silicon revision; validated against the exact descriptor")
    ap.add_argument('--nvm-timing-profile', choices=['observed-nominal','published-max'], help='opt-in exact-C0 Renode timing scenario; published-max results retain a simulation-scenario gap')
    ap.add_argument("--mips", type=int, help="explicit verification CPU rate; requires --max-block-size")
    ap.add_argument("--max-block-size", type=int, help="explicit verification translation-block limit; requires --mips")
    ap.add_argument("--include-characterization", action="store_true",
                    help="also prepare optional measurement recipes; their success does not establish model agreement")
    ap.add_argument("--include-workflows", action="store_true",
                    help="also prepare reviewed board workflow cases (not full peripheral qualification)")
    ap.add_argument('--gpio-test-pad',help='Reviewed unloaded function-A EIC stimulus pin (for example PA10)')
    ap.add_argument('--cases',help='Prepare only these comma-separated reviewed case IDs')
    ap.add_argument('--freeze-ready',action='store_true',help='Build the explicit case subset and require an immutable qualification freeze')
    args = ap.parse_args()
    if args.freeze_ready and (not args.cases or args.revision is None):ap.error('Freeze preparation requires an explicit --cases subset and --revision')
    repo, root = Path(__file__).resolve().parents[1], args.workspace.resolve()
    execution = None
    if args.mips is not None or args.max_block_size is not None:
        sys.path.insert(0, str(repo))
        from tools.pp_renode.execution import profile
        try:
            execution = profile(dict(mips=args.mips, max_block_size=args.max_block_size))
        except ValueError as exc:
            ap.error(str(exc))
    if not re.fullmatch(r"[a-z0-9_-]+", args.board):
        ap.error("Use an exact board catalog ID")
    spec = json.loads((repo / "acceptance/selftests" / (args.board + ".json")).read_text())
    if spec["version"] != 1 or spec["board"] != args.board or spec["engine"] != "renode":
        ap.error("Unsupported self-test manifest")
    board = json.loads((repo / "tools/pp_web/boards" / args.board / "board.json").read_text())
    device = json.loads((repo / "devices" / (board["device"] + ".json")).read_text())
    declared_revisions = (device["core"].get("revisions") or {}).values()
    if args.nvm_timing_profile is not None:
        sys.path.insert(0,str(repo))
        from tools.pp_renode.nvm_timing import profile as nvm_profile
        try:nvm_profile(args.nvm_timing_profile,board['device'],args.revision)
        except ValueError as exc:ap.error(str(exc))
    if args.revision is not None:
        if not 0 <= args.revision <= 15 or args.revision not in declared_revisions:
            ap.error("Choose a declared revision for the exact board device")
    selected, gaps = [], list(spec["gaps"])
    requested = list(spec["cases"])
    if args.include_characterization:
        requested += spec.get("characterization_cases", [])
    if args.include_workflows:
        requested += spec.get("workflow_cases", [])
    if args.cases:
        names=args.cases.split(',')
        if len(set(names))!=len(names) or any(n not in {c['id'] for c in requested} for n in names):ap.error('Choose unique reviewed case IDs')
        requested=[c for c in requested if c['id'] in names]
    for case in requested:
        revisions = case.get("revisions", [])
        if not isinstance(revisions, list) or len(set(revisions)) != len(revisions) or any(type(r) is not int or r not in declared_revisions for r in revisions):
            ap.error("Self-test revisions must be declared exact-device revisions")
        if revisions and args.revision not in revisions:
            gaps.append({"peripheral":case["peripheral"], "kind":"revision_requirement",
                "detail":f"{case['id']} is reviewed for revisions {revisions}; requested revision is {args.revision}. Read the physical DID and prepare with the matching --revision before testing."})
        else:
            if 'serial_max_bytes' in case:
                limit=case['serial_max_bytes']
                if type(limit) is not int or not 1024 <= limit <= 262144:
                    ap.error('Self-test serial_max_bytes must be an integer from 1024 to 262144')
            if 'uart_comparison' in case and case['uart_comparison'] != 'normalized-bytes':
                ap.error('Self-test uart_comparison must be normalized-bytes')
            selected.append({k:v for k,v in case.items() if k != "revisions"})
    if not selected:
        ap.error("No reviewed self-tests match the selected revision")
    gpio_plan=None
    if any(c['id'] in ['eic','evsys'] or c.get('fixture_generator') in ['adc-sequence','ccl-extended'] for c in selected):
        sys.path.insert(0,str(repo))
        from tools.pp.gpio_fixture import eic_pull_plan,select_eic_pull_pin
        target=Path(board['demo_elf']).parent.name
        header_path=repo/'firmware/hello/boards'/target/'board.h'
        try:
            gpio_plan=(select_eic_pull_pin(args.board,header_path,repo,args.gpio_test_pad) if args.gpio_test_pad else
                       eic_pull_plan(args.board,header_path,repo))
        except ValueError as exc: ap.error(str(exc))
    elif args.gpio_test_pad:ap.error('The selected suite has no EIC stimulus fixture')
    generated_spi = None
    generated_adc = None
    generated_identity = None
    generated_frequency = None
    generated_ram = None
    generated_ram_masters = None
    generated_analog = None
    generated_ccl_ac = None
    generated_ac_pins = None
    generated_ccl = None
    generated_ccl_logic = None
    generated_ccl_link = None
    generated_ccl_tcc = None
    generated_ccl_serial = None
    generated_ccl_register = None
    generated_ccl_control = None
    generated_core = None
    generated_icm = None
    for case in selected:
        generator=case.get('fixture_generator')
        if generator is None: continue
        sys.path.insert(0,str(repo))
        try:
            if generator=='sercom-spi-loopback':
                from tools.pp.serial_fixture import spi_loopback_plan
                generated_spi=spi_loopback_plan(args.board,args.revision,repo)
            elif generator=='adc-sequence':
                from tools.pp.adc_fixture import adc_sequence_plan
                generated_adc=adc_sequence_plan(args.board,args.revision,repo,header_path,
                    prepared_text=gpio_plan.get('prepared_header') if gpio_plan else None)
            elif generator=='dsu-identity':
                from tools.pp.identity_fixture import dsu_identity_plan
                generated_identity=dsu_identity_plan(args.board,args.revision,repo)
            elif generator=='internal-frequency':
                from tools.pp.clock_fixture import internal_freqm_plan
                generated_frequency=internal_freqm_plan(args.board,args.revision,repo)
                generated_identity=generated_frequency['identity']
            elif generator=='sram-ecc':
                from tools.pp.ram_fixture import sram_ecc_plan
                generated_ram=sram_ecc_plan(args.board,args.revision,repo)
                generated_identity=generated_ram['identity']
            elif generator=='sram-masters':
                from tools.pp.ram_fixture import sram_master_plan
                generated_ram_masters=sram_master_plan(args.board,args.revision,repo)
                generated_ram=generated_ram_masters['sram']
                generated_identity=generated_ram['identity']
            elif generator=='analog-logic':
                from tools.pp.analog_fixture import analog_logic_plan
                generated_analog=analog_logic_plan(args.board,args.revision,repo)
                generated_identity=generated_analog['identity']
            elif generator=='ccl-ac':
                from tools.pp.analog_fixture import ccl_ac_plan
                generated_ccl_ac=ccl_ac_plan(args.board,args.revision,repo)
                generated_identity=generated_ccl_ac['identity']
            elif generator=='ac-pins':
                from tools.pp.analog_fixture import ac_pin_plan
                generated_ac_pins=ac_pin_plan(args.board,args.revision,repo)
                generated_identity=generated_ac_pins['identity']
            elif generator=='ccl-extended':
                from tools.pp.ccl_fixture import ccl_extended_plan
                generated_ccl=ccl_extended_plan(args.board,args.revision,repo,header_path,
                    prepared_text=gpio_plan.get('prepared_header') if gpio_plan else None,
                    require_timer_observer=any(c['id']=='cclx' for c in selected))
                generated_identity=generated_ccl['identity']
            elif generator=='ccl-logic':
                from tools.pp.ccl_fixture import ccl_logic_plan
                generated_ccl_logic=ccl_logic_plan(args.board,args.revision,repo)
                generated_identity=generated_ccl_logic['identity']
            elif generator=='ccl-link':
                from tools.pp.ccl_fixture import ccl_link_plan
                generated_ccl_link=ccl_link_plan(args.board,args.revision,repo)
                generated_identity=generated_ccl_link['identity']
            elif generator=='ccl-tcc':
                from tools.pp.ccl_tcc_fixture import ccl_tcc_plan
                generated_ccl_tcc=ccl_tcc_plan(args.board,args.revision,repo)
                generated_identity=generated_ccl_tcc['identity']
            elif generator=='ccl-serial':
                from tools.pp.ccl_serial_fixture import ccl_serial_plan
                generated_ccl_serial=ccl_serial_plan(args.board,args.revision,repo)
                generated_identity=generated_ccl_serial['identity']
            elif generator=='ccl-register':
                from tools.pp.ccl_register_fixture import register_plan
                generated_ccl_register=register_plan(args.board,args.revision,repo)
                generated_identity=generated_ccl_register['identity']
            elif generator=='ccl-control':
                from tools.pp.ccl_register_fixture import control_plan
                generated_ccl_control=control_plan(args.board,args.revision,repo)
                generated_identity=generated_ccl_control['identity']
            elif generator=='core-mpu':
                from tools.pp.core_fixture import core_mpu_plan
                generated_core=core_mpu_plan(args.board,args.revision,repo)
                generated_identity=generated_core['identity']
            elif generator=='icm-hash':
                from tools.pp.icm_fixture import icm_hash_plan
                generated_icm=icm_hash_plan(args.board,args.revision,repo)
                generated_identity=generated_icm['identity']
            else: ap.error('Unknown fixture generator')
        except ValueError as exc: ap.error(str(exc))
    subprocess.run([sys.executable, str(repo / "scripts/prepare_firmware_board_fixture.py"), str(root), "--board", args.board, "--serial", args.serial], check=True)
    fixture = json.loads((root / "fixture.json").read_text())
    if args.packs_dir is not None:
        packs_dir=args.packs_dir.resolve()
        fixture['vendor_packs_root']=str(packs_dir)
        fixture['build_command'].append('PACKS='+packs_dir.as_posix())
    header = (root / "boards" / fixture["target"] / "board.h").read_text()
    banner = re.search(r'^#define\s+BOARD_BANNER\s+"([^"]+)"', header, re.M)[1]
    tasks, cases = [], []
    (root / ".pp").mkdir()
    if gpio_plan:
        if gpio_plan.get('prepared_header'):
            (root/'boards'/fixture['target']/'board.h').write_bytes(gpio_plan['prepared_header'].encode('utf8'))
        (root/'.pp/gpio-test-route.json').write_text(json.dumps(gpio_plan,indent=2)+'\n')
    if generated_spi:
        from tools.pp.serial_fixture import write_spi_loopback_header
        write_spi_loopback_header(generated_spi,root/'src/pp_spi_plan.h')
        (root/'.pp/spi-loopback-plan.json').write_text(json.dumps(generated_spi,indent=2)+'\n')
    if generated_adc:
        from tools.pp.adc_fixture import write_adc_sequence_header
        write_adc_sequence_header(generated_adc,root/'src/pp_adcseq_plan.h')
        (root/'.pp/adcseq-plan.json').write_text(json.dumps(generated_adc,indent=2)+'\n')
    if generated_identity:
        from tools.pp.identity_fixture import write_dsu_identity_header
        write_dsu_identity_header(generated_identity,root/'src/pp_device_plan.h')
        (root/'.pp/device-identity-plan.json').write_text(json.dumps(generated_identity,indent=2)+'\n')
    if generated_core:
        from tools.pp.core_fixture import write_core_mpu_header
        write_core_mpu_header(generated_core,root/'src/pp_core_plan.h')
        (root/'.pp/core-mpu-plan.json').write_text(json.dumps(generated_core,indent=2)+'\n')
    if generated_frequency:
        from tools.pp.clock_fixture import write_internal_freqm_header
        write_internal_freqm_header(generated_frequency,root/'src/pp_freqm_plan.h')
        (root/'.pp/internal-frequency-plan.json').write_text(json.dumps(generated_frequency,indent=2)+'\n')
    if generated_ram:
        from tools.pp.ram_fixture import write_sram_ecc_header
        write_sram_ecc_header(generated_ram,root/'src/pp_mcram_plan.h')
        (root/'.pp/sram-ecc-plan.json').write_text(json.dumps(generated_ram,indent=2)+'\n')
    if generated_ram_masters:
        from tools.pp.ram_fixture import write_sram_master_header
        write_sram_master_header(generated_ram_masters,root/'src/pp_ram_master_plan.h')
        (root/'.pp/sram-master-plan.json').write_text(json.dumps(generated_ram_masters,indent=2)+'\n')
    if generated_analog:
        from tools.pp.analog_fixture import write_analog_logic_header
        write_analog_logic_header(generated_analog,root/'src/pp_analog_logic_plan.h')
        (root/'.pp/analog-logic-plan.json').write_text(json.dumps(generated_analog,indent=2)+'\n')
    if generated_ac_pins:
        from tools.pp.analog_fixture import write_ac_pin_header
        write_ac_pin_header(generated_ac_pins,root/'src/pp_ac_pin_plan.h')
        (root/'.pp/ac-pin-plan.json').write_text(json.dumps(generated_ac_pins,indent=2)+'\n')
    if generated_ccl_ac:
        from tools.pp.analog_fixture import write_ccl_ac_header
        write_ccl_ac_header(generated_ccl_ac,root/'src/pp_ccl_ac_plan.h')
        (root/'.pp/ccl-ac-plan.json').write_text(json.dumps(generated_ccl_ac,indent=2)+'\n')
    if generated_ccl:
        from tools.pp.ccl_fixture import write_ccl_extended_header
        write_ccl_extended_header(generated_ccl,root/'src/pp_ccl_extended_plan.h')
        (root/'.pp/ccl-extended-plan.json').write_text(json.dumps(generated_ccl,indent=2)+'\n')
    if generated_ccl_logic:
        from tools.pp.ccl_fixture import write_ccl_logic_header
        write_ccl_logic_header(generated_ccl_logic,root/'src/pp_ccl_logic_plan.h')
        (root/'.pp/ccl-logic-plan.json').write_text(json.dumps(generated_ccl_logic,indent=2)+'\n')
    if generated_ccl_register:
        from tools.pp.ccl_register_fixture import write_header
        write_header(generated_ccl_register,root/'src/pp_ccl_register_plan.h')
        (root/'.pp/ccl-register-plan.json').write_text(json.dumps(generated_ccl_register,indent=2)+'\n')
    if generated_ccl_link:
        from tools.pp.ccl_fixture import write_ccl_link_header
        write_ccl_link_header(generated_ccl_link,root/'src/pp_ccl_link_plan.h')
        (root/'.pp/ccl-link-plan.json').write_text(json.dumps(generated_ccl_link,indent=2)+'\n')
    if generated_ccl_control:
        from tools.pp.ccl_register_fixture import write_header
        write_header(generated_ccl_control,root/'src/pp_ccl_control_plan.h')
        (root/'.pp/ccl-control-plan.json').write_text(json.dumps(generated_ccl_control,indent=2)+'\n')
    if generated_ccl_tcc:
        from tools.pp.ccl_tcc_fixture import write_ccl_tcc_header
        write_ccl_tcc_header(generated_ccl_tcc,root/'src/pp_ccl_tcc_plan.h')
        (root/'.pp/ccl-tcc-plan.json').write_text(json.dumps(generated_ccl_tcc,indent=2)+'\n')
    if generated_ccl_serial:
        from tools.pp.ccl_serial_fixture import write_header
        write_header(generated_ccl_serial,root/'src/pp_ccl_serial_plan.h')
        (root/'.pp/ccl-serial-plan.json').write_text(json.dumps(generated_ccl_serial,indent=2)+'\n')
    if generated_icm:
        from tools.pp.icm_fixture import write_icm_hash_header
        write_icm_hash_header(generated_icm,root/'src/pp_icm_plan.h')
        (root/'.pp/icm-hash-plan.json').write_text(json.dumps(generated_icm,indent=2)+'\n')
    for case in selected:
        app = case["id"]
        if not re.fullmatch(r"[a-z0-9_-]+", app) or not (root / "tests" / (app + ".c")).is_file():
            ap.error("Unknown peripheral self-test")
        label = "PP peripheral " + app + " build"
        extra_lines = case.get("expected_lines", [])
        if gpio_plan and app in ['eic','evsys'] and isinstance(extra_lines,list):
            extra_lines=[*extra_lines,gpio_plan['expected_line']]
        if generated_adc and case.get('fixture_generator')=='adc-sequence' and isinstance(extra_lines,list):
            extra_lines=[*extra_lines,generated_adc['expected_line']]
        if generated_identity and case.get('fixture_generator')=='dsu-identity' and isinstance(extra_lines,list):
            extra_lines=[*extra_lines,generated_identity['expected_line']]
        if generated_frequency and case.get('fixture_generator')=='internal-frequency' and isinstance(extra_lines,list):
            extra_lines=[*extra_lines,generated_identity['expected_line'],generated_frequency['expected_line']]
        if generated_ram and case.get('fixture_generator')=='sram-ecc' and isinstance(extra_lines,list):
            extra_lines=[*extra_lines,generated_identity['expected_line'],generated_ram['expected_line']]
        if generated_ram_masters and case.get('fixture_generator')=='sram-masters' and isinstance(extra_lines,list):
            extra_lines=[*extra_lines,generated_identity['expected_line'],generated_ram['expected_line'],generated_ram_masters['expected_line']]
        if generated_analog and case.get('fixture_generator')=='analog-logic' and isinstance(extra_lines,list):
            extra_lines=[*extra_lines,generated_identity['expected_line'],generated_analog['expected_line']]
        if generated_ccl_ac and case.get('fixture_generator')=='ccl-ac' and isinstance(extra_lines,list):
            extra_lines=[*extra_lines,generated_identity['expected_line'],generated_ccl_ac['expected_line'],generated_ccl_ac['summary']]
        if generated_ac_pins and case.get('fixture_generator')=='ac-pins' and isinstance(extra_lines,list):
            extra_lines=[*extra_lines,generated_identity['expected_line'],generated_ac_pins['expected_line']]
        if generated_ccl and case.get('fixture_generator')=='ccl-extended' and isinstance(extra_lines,list):
            extra_lines=[*extra_lines,generated_identity['expected_line'],generated_ccl['expected_line']]
        if generated_ccl_logic and case.get('fixture_generator')=='ccl-logic' and isinstance(extra_lines,list):
            extra_lines=[*extra_lines,generated_identity['expected_line'],generated_ccl_logic['expected_line']]
        if generated_ccl_link and case.get('fixture_generator')=='ccl-link' and isinstance(extra_lines,list):
            extra_lines=[*extra_lines,generated_identity['expected_line'],generated_ccl_link['expected_line'],generated_ccl_link['summary']]
        if generated_ccl_tcc and case.get('fixture_generator')=='ccl-tcc' and isinstance(extra_lines,list):
            extra_lines=[*extra_lines,generated_identity['expected_line'],generated_ccl_tcc['expected_line'],generated_ccl_tcc['summary']]
        if generated_ccl_serial and case.get('fixture_generator')=='ccl-serial' and isinstance(extra_lines,list):
            extra_lines=[*extra_lines,generated_identity['expected_line'],generated_ccl_serial['expected_line'],generated_ccl_serial['summary']]
        if generated_ccl_register and case.get('fixture_generator')=='ccl-register' and isinstance(extra_lines,list):
            extra_lines=[*extra_lines,generated_identity['expected_line'],generated_ccl_register['expected_line'],generated_ccl_register['summary']]
        if generated_ccl_control and case.get('fixture_generator')=='ccl-control' and isinstance(extra_lines,list):
            extra_lines=[*extra_lines,generated_identity['expected_line'],generated_ccl_control['expected_line'],generated_ccl_control['summary']]
        if generated_core and case.get('fixture_generator')=='core-mpu' and isinstance(extra_lines,list):
            extra_lines=[*extra_lines,generated_identity['expected_line'],generated_core['expected_line']]
        if generated_icm and case.get('fixture_generator')=='icm-hash' and isinstance(extra_lines,list):
            extra_lines=[*extra_lines,generated_identity['expected_line'],generated_icm['expected_line']]
        if (not isinstance(extra_lines, list) or len(extra_lines) > 63 or
            any(not isinstance(line, str) or not line.strip() or len(line) > 512 or '\r' in line or '\n' in line for line in extra_lines) or
            len(set(extra_lines)) != len(extra_lines)):
            ap.error("Self-test expected_lines must be unique bounded complete lines")
        command = ["APP=" + app if arg == "APP=hello" else arg for arg in fixture["build_command"]]
        tasks.append({"label": label, "type": "process", "command": command[0], "args": command[1:],
                      "options": {"cwd": "${workspaceFolder}", "env": fixture['build_environment']}, "problemMatcher": ["$gcc"]})
        recipe = {"version": 1, "build_task": label, "program": f"build/{fixture['target']}/{app}.elf",
                  "target": {"device": fixture["device"], "tool": "PKOB nano", "serial": args.serial, "interface": "SWD"},
                  "serial": {"usb_serial": args.serial, "baud": 115200, "timeout_ms": spec["timeout_ms"],
                             "expected_lines": [f"PP {app}: {banner}", *extra_lines], "completion_line": spec["completion_line"]},
                  "simulation": {"board": args.board, "engine": "renode", "timeout_ms": spec["timeout_ms"], "required_features": ["firmware"]}}
        if 'serial_max_bytes' in case:
            recipe['serial']['max_bytes']=case['serial_max_bytes']
        if 'uart_comparison' in case:
            recipe['comparison']={'uart':case['uart_comparison']}
        if args.revision is not None:
            recipe["simulation"]["revision"] = args.revision
        if execution is not None:
            recipe["simulation"]["execution"] = execution
        if args.nvm_timing_profile is not None:
            recipe['simulation']['nvm_timing_profile'] = args.nvm_timing_profile
        config = ".pp/" + app + ".firmware-test.json"
        if args.freeze_ready:recipe['qualification_freeze']='.pp/qualification-freeze.json'
        (root / config).write_text(json.dumps(recipe, indent=2) + "\n")
        cases.append({**{k:v for k,v in case.items() if k not in {"expected_lines","fixture_generator","serial_max_bytes","uart_comparison"}}, "config_path": config})
    (root / ".vscode/tasks.json").write_text(json.dumps({"version": "2.0.0", "tasks": tasks}, indent=2))
    suite = {"version": 1, "board": args.board, "device": fixture["device"], "serial": args.serial, "engine": "renode", "cases": cases, "gaps": gaps}
    (root / ".pp/peripheral-suite.json").write_text(json.dumps(suite, indent=2))
    fixture.update(scenario="peripheral-matrix", matrix=".pp/peripheral-suite.json")
    if args.revision is not None:
        fixture["silicon_revision"] = args.revision
    fixture["characterization_included"] = args.include_characterization
    if args.nvm_timing_profile is not None:
        fixture['simulation_nvm_timing_profile'] = args.nvm_timing_profile
    fixture["workflows_included"] = args.include_workflows
    if args.freeze_ready:
        env=os.environ.copy()
        for k,v in fixture['build_environment'].items():env[k]=v.replace('${env:PATH}',env.get('PATH',''))
        programs={}
        for case in selected:
            app=case['id'];command=['APP='+app if arg=='APP=hello' else arg for arg in fixture['build_command']]
            result=subprocess.run(command,cwd=root,env=env,capture_output=True,timeout=180)
            (root/(app+'-prepare.log')).write_bytes(result.stdout+result.stderr)
            if result.returncode:raise RuntimeError('Qualification build failed: '+app)
            program=f"build/{fixture['target']}/{app}.elf";programs[program]=hashlib.sha256((root/program).read_bytes()).hexdigest()
        fixture.update(qualification_freeze_profile='peripheral-suite/1',qualification_freeze_required=True,
            prepared_program_sha256=programs,program=next(iter(programs)),prepared_firmware_sha256=next(iter(programs.values())))
    if execution is not None:
        fixture["simulation_execution"] = execution
    (root / "fixture.json").write_text(json.dumps(fixture, indent=2))
    (root / "README.md").write_text("# Peripheral comparison suite\n\nEach saved recipe builds the existing self-test once and runs the identical ELF on Renode and the approved physical board.\n"
        "A matching banner and terminal PP:EXIT 0 are required. The source self-checks, expected values and tolerances remain authoritative.\n"
        "Coverage is limited to the manifest's case scopes; explicit unavailable fixtures/peripherals remain gaps.\n"
        "--include-workflows also selects reviewed workflow cases; these do not qualify complete peripheral instances.\n"
        "Optional characterization recipes collect measurements and check declared maximum/data/status limits. Their successful exit does not establish simulator timing agreement.\n")
    print(root / ".pp/peripheral-suite.json")


if __name__ == "__main__":
    main()

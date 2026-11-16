"""Create an evidence-scoped work queue for an exact board; never program hardware.

python scripts/prepare_board_goal.py --board ev29g58a --serial PROBE --output PATH
python scripts/prepare_board_goal.py --check PATH
python scripts/prepare_board_goal.py --next PATH
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.pp.board_facts import load as load_board_facts
from tools.pp.board_modes import load as load_board_modes
SCHEMA = "pp-board-goal/1"
STATES = {"todo", "in_progress", "passed", "blocked", "not_applicable"}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def task(ident, title, priority, criteria, **extra):
    extra.setdefault('next_action', criteria[0])
    return dict(id=ident, title=title, priority=priority, status="todo",
                acceptance=criteria, evidence=[], **extra)


def prepare(board, serial, root=ROOT, revision=None):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,127}", board):
        raise ValueError("Use an exact board catalog ID")
    if not isinstance(serial, str) or not serial.strip() or len(serial) > 128 or any(ord(c) < 32 for c in serial):
        raise ValueError("Supply the exact physical probe serial")
    if revision is not None and (type(revision) is not int or not 0 <= revision <= 255):
        raise ValueError("Supply the observed silicon revision as an integer")
    board_file = root / "tools/pp_web/boards" / board / "board.json"
    b = read(board_file)
    device = b["device"]
    if b["id"] != board or not re.fullmatch(r"[a-z0-9_-]+", device):
        raise ValueError("Board catalog identity mismatch")
    device_file = root / "devices" / (device + ".json")
    d = read(device_file)
    if d["device"]["name"].lower() != device:
        raise ValueError("Exact device descriptor mismatch")
    suite_file = root / "acceptance/selftests" / (board + ".json")
    suite = read(suite_file) if suite_file.exists() else {"cases": [], "gaps": []}
    inputs = [board_file, device_file] + ([suite_file] if suite_file.exists() else [])
    facts = load_board_facts(board, root)
    if facts:
        inputs.append(board_file.parent/'qualification.json')
    reviewed_modes = load_board_modes(board, revision, root)
    if reviewed_modes:
        inputs.append(reviewed_modes['path'])
    baseline_by_case = {}
    comparisons = b.get("fidelity", {}).get("comparisons", {})
    record_paths = ([comparisons["evidence"]] if comparisons.get("evidence") else []) + comparisons.get("additional_evidence", [])
    if len(record_paths) > 32:
        raise ValueError("Board evidence list exceeds 32 records")
    for record_path in dict.fromkeys(record_paths):
        relative = Path(record_path)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("Board evidence must be repository relative")
        record_file = root / relative
        record = read(record_file)
        if record.get("board") != board or record.get("device", "").lower() != device:
            raise ValueError("Cannot inherit evidence from another board/device")
        inputs.append(record_file)
        for row in record.get("results", []):
            # The primary aggregate is authoritative; retained supporting
            # history may add cases but must not replace its newer results.
            baseline_by_case.setdefault(row["case"], dict(case=row["case"], status=row["status"], scope=row["scope"],
                         evidence=record_path, firmware_sha256=row.get("firmware_sha256")))
    baseline = list(baseline_by_case.values())

    work = [task("board.facts", "Review exact device, package, revision and board wiring", 0, [
        "Record authoritative datasheet, DFP and schematic versions/hashes.",
        "Review bonded pins, board loads/pull-ups, transceivers, crystals, supplies and probe/UART identity.",
        "Expand each instance into a reviewed mode/check plan before claiming it covered."]),
        task("workflow.saved-matrix", "Keep the saved matrix runnable and resumable", 15, [
            "Generate saved recipes from board data and retain declared fixture gaps.",
            "Run one approved PP matrix action with immutable ELF identity, exact probe selection and persistent case reports.",
            "Retain partial results on cancellation; confirm owned runtime/probe cleanup."]),
        task("workflow.boot-build", "Build, program, reset and observe the exact board", 15, [
            "Fresh builds and repeat boots pass with UART/LED checks in Renode and on silicon.",
            "Record compiler, firmware, simulator and board hashes; leave a known passing image and idle probe."]),
        task("workflow.debug", "Exercise the debugger against Renode and silicon", 25, [
            "Test breakpoints, step, pause/resume, reset, registers, memory, disassembly, watch expressions and snapshots.",
            "Test cancellation, disconnect/reconnect, error recovery and session identity protection."]),
        task("workflow.board-ui", "Verify board signals and simulator controls", 30, [
            "Check board/component views, connected signals, supported stimulus controls and pin/pad inspection.",
            "Show unsupported signals explicitly; verify existing board/demo sessions still work."]),
        task("workflow.integrations", "Verify representative peripheral combinations", 40, [
            "Exercise DMA/event/interrupt paths and serial/analog/timer interactions supported by this board.",
            "Use deterministic internal stimuli or reviewed fixtures; preserve pin-path tests separately."]),
        task("workflow.chat-acceptance", "Complete the board workflow through PP chat", 50, [
            "A real configured model selects the exact board/probe, builds, simulates, programs and explains evidence.",
            "A failing check is repaired and retested; cancellation and a fresh-host rerun preserve saved state."]),
        task("workflow.repeatability", "Validate the procedure for the next supported board", 60, [
            "Generate another exact-board inventory without copying target-specific evidence.",
            "Keep device/board/revision rules scoped; run relevant existing-board regressions.",
            "Document one entry point, resume behavior, evidence requirements and concrete fixture blockers."])]
    if facts:
        work[0]['catalog_facts'] = dict(path=(board_file.parent/'qualification.json').relative_to(root).as_posix(),
            sha256=fingerprint(board_file.parent/'qualification.json'), package=facts['package']['name'],
            connections=facts['connections'], unloaded_edge_gpio_candidates=facts['unloaded_edge_gpio_candidates'],
            documentation_conflicts=facts['documentation_conflicts'], physical_qualification_complete=False)
    for row in baseline:
        if row["status"] != "passed":
            work.append(task("issue." + row["case"], "Close recorded " + row["case"] + " failure", 10,
                ["Reduce the failure; distinguish model, firmware, test and physical-fixture causes.",
                 "Implement feasible fixes, keep expectations justified and add regression evidence.",
                 "Re-run the same-ELF pair and refresh the saved report."], baseline=row))

    instances = []
    for inst in d["instances"]:
        name = inst["name"]
        criteria = ["Review the datasheet/DFP modes and create explicit per-mode checks.",
                    "Verify implemented register/reset/write-protection rules and relevant clock/reset/synchronization behavior.",
                    "Test the reviewed behavior in Renode and on the exact board where physically accessible.",
                    "Cover declared limits/negative cases and interactions; retain firmware/runtime hashes and raw evidence."]
        if inst.get("irq") or inst.get("irqs"):
            criteria.append("Exercise interrupt flags, masks, delivery, clearing and any shared-vector routing.")
        if any(t["instance"] == name for t in d.get("dmac_triggers", [])):
            criteria.append("Exercise the exposed DMA triggers and transfer/error behavior.")
        if any(e["instance"] == name for rows in d.get("events", {}).values() for e in rows):
            criteria.append("Exercise supported event generator/user paths.")
        instances.append(dict(name=name, ip=inst["ip"], ip_version=inst.get("ip_version"),
                              base=inst["base"], params=inst.get("params", {})))
        mode_fields = reviewed_modes['plans'].get(name) if reviewed_modes and reviewed_modes['applicable'] else None
        work.append(task("instance." + name, "Qualify " + name, 30, criteria,
                         **(mode_fields or dict(mode_plan_reviewed=False, modes=[])), instance=name,
                         gap=dict(kind='unverified_modes' if mode_fields else 'unreviewed_modes',
                                  detail='Source-reviewed modes still need scoped implementation/test evidence.' if mode_fields else
                                  f'No reviewed per-mode inventory for {name} ({inst["ip"]} {inst.get("ip_version", "")}). This is pending source-review/software work.'),
                         next_action=f'{name}: '+(mode_fields['modes'][0]['next_action'] if mode_fields else
                             'Review the exact datasheet/DFP instance modes and board loads, save explicit checks and fixtures, then implement the first missing bounded probe.')))
        if name=='FUSES' or 'FUSES' in inst.get('flags',[]):
            work[-1]['gap']['detail']=('Source-reviewed fuse/security inventory still needs read-only/offline checks. ' if mode_fields else 'Fuse/security inventory is unreviewed. Read-only/offline checks remain feasible; ')+'Persistent security/lock/fuse writes are outside this goal authority.'
            work[-1]['next_action']='Review exact fuse/security source definitions using read-only identity/configuration queries and offline model/negative checks. Never program security, persistent locks or fuses.'
    ids = [w["id"] for w in work]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate work item ID")
    return dict(schema=SCHEMA, board=board, device=device, probe_serial=serial, silicon_revision=revision, engine="renode",
        objective="Complete all feasible reviewed board/device workflows with reproducible simulator/silicon evidence.",
        completion_rules=[
            "Do not stop at a fixed number of passing smoke tests: audit every descriptor instance and reviewed mode plan.",
            "A missing software implementation is pending work, not an external blocker or a completion reason.",
            "Passed items require scoped evidence; historical group tests do not qualify every instance or mode.",
            "Blocked items require attempted alternatives, concrete physical/external dependencies and an unlocking action.",
            "Continue other feasible work while a fixture is unavailable; report the remaining qualification boundary.",
            "Do not alter expectations merely to pass a model or count untested items as passing."],
        iteration_policy=["Read the queue and current evidence; choose the highest-priority feasible item.",
            "Research/reproduce, implement, test the same ELF in Renode and on silicon, then run relevant regressions.",
            "Save evidence and the next experiment; continue without requiring another next-step prompt."],
        constraints=["Never set security or persistent lock bits.", "Preserve user demo/debug sessions; clean up only owned processes.",
            "Keep Renode primary and explicit alternative-engine selections intact.",
            "Do not resume parked physical AVR re-verification."],
        input_sha256={p.relative_to(root).as_posix(): fingerprint(p) for p in inputs},
        instances=instances, recorded_baseline=baseline, reported_fixture_gaps=suite.get("gaps", []), tasks=work)


def validate_evidence(evidence, goal, root):
    if not isinstance(evidence, dict) or evidence.get("kind") not in {"paired-run", "check"}:
        raise ValueError("Supply structured, hashed evidence references")
    file = Path(evidence.get("path", ""))
    file = file if file.is_absolute() else root / file
    if not file.is_file() or fingerprint(file) != evidence.get("sha256"):
        raise ValueError("Passing evidence is missing or changed")
    report = read(file)
    if evidence["kind"] == "paired-run":
        target = report.get("plan", {}).get("target", {})
        if (report.get("status") != "passed" or report.get("hardware_status") != "passed" or
            report.get("simulation", {}).get("status") != "passed" or
            not report.get("comparison", {}).get("same_elf") or
            (goal.get('silicon_revision') is not None and (type(report.get('plan',{}).get('simulation',{}).get('revision')) is not int or report['plan']['simulation']['revision'] != goal['silicon_revision'])) or
            target.get("device", "").lower() != goal["device"] or target.get("serial") != goal["probe_serial"] or
            report.get("plan", {}).get("simulation", {}).get("board") != goal["board"]):
            raise ValueError("Passing requires a same-ELF pair on this exact board/device/probe")
    elif report.get("ok") is not True:
        raise ValueError("Check evidence must report ok: true")
    return report


def validate_mode(mode, goal, root):
    status=mode.get('status','todo')
    if status not in STATES:raise ValueError('Every mode needs a supported status')
    if status!='passed':return
    references=mode.get('evidence',[])
    if not references:raise ValueError('Passing mode requires its own paired-run evidence')
    matched=False
    for evidence in references:
        report=validate_evidence(evidence,goal,root)
        if evidence['kind']!='paired-run':continue
        if mode['id'] not in evidence.get('covered_modes',[]):
            raise ValueError('Passing mode must be named in its paired-run coverage')
        artifact=Path(report.get('programmed_file',''))
        simulation=report['simulation']
        if (not artifact.is_file() or fingerprint(artifact)!=report.get('firmware_sha256') or
                report.get('firmware_sha256')!=simulation.get('firmware_sha256') or
                type(simulation.get('runner',{}).get('exit_code')) is not int or simulation['runner']['exit_code']!=0):
            raise ValueError('Passing mode requires an unchanged same-ELF snapshot and clean simulator exit')
        for serial in [report.get('serial',{}),simulation.get('serial',{})]:
            checks=serial.get('checks',{})
            if checks.get('passed') is not True or type(checks.get('firmware_exit_code')) is not int or checks['firmware_exit_code']!=0:
                raise ValueError('Passing mode requires both completed firmware self-checks')
        matched=True
    if not matched:raise ValueError('Passing mode requires paired-run evidence, not only a check')


def validate(goal, root=ROOT):
    if goal.get("schema") != SCHEMA:
        raise ValueError("Unsupported board goal schema")
    current = prepare(goal["board"], goal["probe_serial"], root, revision=goal.get("silicon_revision"))
    if goal["input_sha256"] != current["input_sha256"]:
        raise ValueError("Board, descriptor, suite or recorded evidence changed: review and reconcile the saved work queue")
    expected = {t["id"] for t in current["tasks"]}
    current_tasks = {t['id']:t for t in current['tasks']}
    ids = [t["id"] for t in goal["tasks"]]
    extras = set(ids) - expected
    resolved = set(goal.get("resolved_issues", []))
    if len(set(ids)) != len(ids) or not expected <= set(ids) or not extras <= resolved or any(not ident.startswith("issue.") for ident in resolved):
        raise ValueError("Work queue must retain every required instance and workflow")
    for row in goal["tasks"]:
        reviewed = current_tasks.get(row['id'], {})
        if row.get('mode_plan_ref') and not reviewed.get('mode_plan_reviewed'):
            raise ValueError('Source-reviewed mode plan does not apply to this exact revision')
        if reviewed.get('mode_plan_reviewed'):
            saved_modes = row.get('modes', [])
            by_id = {m['id']:m for m in saved_modes}
            if (not row.get('mode_plan_reviewed') or len(by_id) != len(saved_modes) or
                row.get('mode_plan_ref') != reviewed['mode_plan_ref'] or
                row.get('peripheral_binding') != reviewed['peripheral_binding'] or
                row.get('fixture_policy') != reviewed['fixture_policy'] or
                row.get('mode_sources') != reviewed['mode_sources'] or
                any(any(by_id.get(m['id'],{}).get(k) != m.get(k) for k in
                        ['scope','acceptance','sources','source_sections','requires_params','applicability']) for m in reviewed['modes'])):
                raise ValueError('Retain every source-reviewed mode, acceptance, binding and fixture constraint')
        for mode in row.get('modes',[]):validate_mode(mode,goal,root)
        if row["id"] in extras and row["status"] != "passed":
            raise ValueError("Retained resolved issues need passing evidence")
        if row["status"] not in STATES or not row.get("acceptance"):
            raise ValueError("Every task needs a supported status and acceptance criteria")
        if row['status'] in {'todo','in_progress'} and not row.get('next_action'):
            raise ValueError('Pending work requires a concrete next action')
        if row["status"] == "passed" and (not row.get("evidence") or
            (row["id"].startswith("instance.") and (not row.get("mode_plan_reviewed") or not row.get("modes")))):
            raise ValueError("Passing requires evidence and a reviewed per-mode plan for instance tasks")
        if row["status"] == "passed":
            for evidence in row["evidence"]:
                validate_evidence(evidence,goal,root)
            if row["id"].startswith("instance."):
                modes = {mode["id"] for mode in row["modes"]}
                covered = {mode for e in row["evidence"] if e["kind"] == "paired-run" for mode in e.get("covered_modes", [])}
                if not modes <= covered:
                    raise ValueError("Every reviewed mode needs paired-run evidence")
        if row["status"] in {"blocked", "not_applicable"} and not all(row.get(k) for k in ["reason", "attempted_alternatives", "next_action"]):
            raise ValueError("Blocked/inapplicable work needs a reason, attempted alternatives and next action")
        if row["status"] == "blocked" and row.get("blocker_kind") not in {"external_fixture", "physical_access", "external_service", "missing_source", "unsafe_irreversible"}:
            raise ValueError("Missing software is pending work, not an external blocker")
    return goal


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--board")
    parser.add_argument("--serial")
    parser.add_argument("--revision", type=int)
    parser.add_argument("--output", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", type=Path)
    mode.add_argument("--next", type=Path)
    args = parser.parse_args()
    if args.check or args.next:
        goal = validate(read(args.check or args.next))
        pending = sorted((t for t in goal["tasks"] if t["status"] in {"todo", "in_progress"}), key=lambda t:t["priority"])
        result = dict(board=goal["board"], instances=len(goal["instances"]), tasks=len(goal["tasks"]),
                      remaining=len(pending), next=pending[0] if pending else None)
        print(json.dumps(result, indent=2))
    else:
        if not args.board or not args.serial or not args.output:
            parser.error("Supply --board, --serial and --output")
        goal = prepare(args.board, args.serial, revision=args.revision)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(goal, indent=2) + "\n")
        print(json.dumps(dict(path=str(args.output), board=goal["board"], instances=len(goal["instances"]), tasks=len(goal["tasks"]))))


if __name__ == "__main__":
    main()

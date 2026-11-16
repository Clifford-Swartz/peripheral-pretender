from copy import deepcopy
import hashlib
import json
from pathlib import Path

import pytest
from scripts.prepare_board_goal import prepare, validate, ROOT


def test_inventory_covers_every_instance_without_promoting_smoke_tests():
    goal = prepare("ev29g58a", "dedicated", revision=2)
    assert len(goal["instances"]) == 53
    assert goal["silicon_revision"] == 2
    expected = {"instance." + i["name"] for i in json.loads((ROOT / "devices/pic32cm5164jh01048.json").read_text())["instances"]}
    assert {t["id"] for t in goal["tasks"] if t["id"].startswith("instance.")} == expected
    assert all(t["status"] == "todo" for t in goal["tasks"])
    basic = {"tc","rtc","dmac","adc","dac","eic","evsys","ac","tcc"}
    assert {r["case"] for r in goal["recorded_baseline"] if r["status"]=="passed"} >= basic
    assert next(t for t in goal["tasks"] if t["id"]=="instance.NVMCTRL")["status"] == "todo"
    assert 'read-only' in next(t for t in goal['tasks'] if t['id']=='instance.FUSES')['next_action']
    validate(goal)


def test_recorded_regressions_create_open_work_without_promoting_instances(monkeypatch):
    import scripts.prepare_board_goal as module
    original_read=module.read
    board=original_read(ROOT/'tools/pp_web/boards/ev29g58a/board.json')
    comparisons=board['fidelity']['comparisons']
    primary=ROOT/comparisons['evidence']
    records={ROOT/p for p in [comparisons['evidence'],*comparisons['additional_evidence']]}
    outcomes=[dict(case='healthy',status='passed',scope='Synthetic passing smoke check'),
              dict(case='regressed',status='diverged',scope='Synthetic retained hardware/simulator divergence')]
    def controlled_read(path):
        if path in records:
            return dict(board='ev29g58a',device=board['device'],results=outcomes if path==primary else [])
        return original_read(path)
    monkeypatch.setattr(module,'read',controlled_read)
    goal=prepare('ev29g58a','dedicated',revision=2)
    issues={t['id']:t for t in goal['tasks'] if t['id'].startswith('issue.')}
    assert set(issues)=={'issue.regressed'}
    assert issues['issue.regressed']['status']=='todo'
    assert issues['issue.regressed']['baseline']['status']=='diverged'
    assert issues['issue.regressed']['next_action']
    assert all(t['status']=='todo' for t in goal['tasks'] if t['id'].startswith('instance.'))
    validate(goal)
    outcomes[1]['status']='passed'
    assert not any(t['id'].startswith('issue.') for t in prepare('ev29g58a','dedicated',revision=2)['tasks'])


def test_other_board_does_not_inherit_jh01_evidence():
    goal = prepare("ev15n46a", "another-probe")
    assert goal["device"] == "pic32cm1216mc00048"
    assert not any("jh01" in r["evidence"] for r in goal["recorded_baseline"])
    validate(goal)


def test_untracked_instances_input_drift_and_fake_completion_are_rejected():
    original = prepare("ev29g58a", "dedicated")
    goal = deepcopy(original); goal["tasks"].pop()
    with pytest.raises(ValueError, match="every required"): validate(goal)
    goal = deepcopy(original); goal["input_sha256"] = {}
    with pytest.raises(ValueError, match="changed"): validate(goal)
    goal = deepcopy(original); goal["tasks"][0]["status"] = "passed"
    with pytest.raises(ValueError, match="evidence"): validate(goal)
    goal = deepcopy(original); goal["tasks"][0].update(status="blocked", reason="model missing", attempted_alternatives=["none"], next_action="write model")
    with pytest.raises(ValueError, match="pending work"): validate(goal)
    goal = deepcopy(original);goal['tasks'][0].pop('next_action')
    with pytest.raises(ValueError,match='next action'):validate(goal)


def test_hashed_evidence_target_and_mode_coverage(tmp_path):
    goal = prepare("ev29g58a", "dedicated")
    item = next(t for t in goal["tasks"] if t["id"] == "instance.TCC0")
    item.update(status="passed", mode_plan_reviewed=True, modes=[dict(id="npwm", scope="counter/compare")])
    report = dict(status="passed", hardware_status="passed", simulation=dict(status="passed"), comparison=dict(same_elf=True),
                  plan=dict(target=dict(device=goal["device"], serial="dedicated"), simulation=dict(board=goal["board"])))
    file = tmp_path / "report.json"
    def save():
        file.write_text(json.dumps(report)); item["evidence"] = [dict(kind="paired-run", path=str(file), sha256=hashlib.sha256(file.read_bytes()).hexdigest(), covered_modes=["npwm"])]
    save(); validate(goal)
    historical=dict(id="issue.previous-failure",title="Resolved historical failure",priority=10,status="passed",acceptance=["Reproduce and retest"],evidence=deepcopy(item["evidence"]))
    goal["tasks"].append(historical)
    with pytest.raises(ValueError,match="every required"):validate(goal)
    goal["resolved_issues"]=[historical["id"]];validate(goal)
    item["evidence"][0]["covered_modes"] = []
    with pytest.raises(ValueError, match="Every reviewed mode"): validate(goal)
    report["plan"]["target"]["serial"] = "different-probe"; save()
    with pytest.raises(ValueError, match="exact board/device/probe"): validate(goal)
    report["plan"]["target"]["serial"] = "dedicated"; save(); file.write_text("changed")
    with pytest.raises(ValueError, match="missing or changed"): validate(goal)


@pytest.mark.parametrize("board,serial", [("../ev29g58a", "probe"), ("ev29g58a", ""), ("ev29g58a", "probe\nwrong")])
def test_invalid_target_inputs(board, serial):
    with pytest.raises(ValueError): prepare(board, serial)


@pytest.mark.parametrize('defect',['missing-evidence','unnamed-mode','hash','serial','revision','snapshot','sim-hash','hardware-check','sim-check','sim-exit','check-only','status'])
def test_individual_mode_cannot_bypass_the_qualification_guard(tmp_path,defect):
    goal=prepare('ev29g58a','dedicated',revision=2)
    task=next(t for t in goal['tasks'] if t['id']=='instance.ICM')
    mode=next(m for m in task['modes'] if m['id']=='sha256');mode['status']='passed'
    elf=tmp_path/'fixture.elf';elf.write_bytes(b'independent immutable test fixture');firmware=hashlib.sha256(elf.read_bytes()).hexdigest()
    serial=dict(checks=dict(passed=True,firmware_exit_code=0))
    report=dict(status='passed',hardware_status='passed',programmed_file=str(elf),firmware_sha256=firmware,
        serial=deepcopy(serial),simulation=dict(status='passed',firmware_sha256=firmware,serial=deepcopy(serial),runner=dict(exit_code=0)),
        comparison=dict(same_elf=True),plan=dict(target=dict(device=goal['device'],serial='dedicated'),simulation=dict(board=goal['board'],revision=2)))
    p=tmp_path/'pair.json'
    def save():
        p.write_text(json.dumps(report));mode['evidence']=[dict(kind='paired-run',path=str(p),sha256=hashlib.sha256(p.read_bytes()).hexdigest(),covered_modes=['sha256'])]
    save();validate(goal)
    if defect=='missing-evidence':mode.pop('evidence')
    if defect=='unnamed-mode':mode['evidence'][0]['covered_modes']=[]
    if defect=='hash':p.write_text('changed')
    if defect=='serial':report['plan']['target']['serial']='different';save()
    if defect=='revision':report['plan']['simulation']['revision']=1;save()
    if defect=='snapshot':elf.write_bytes(b'changed')
    if defect=='sim-hash':report['simulation']['firmware_sha256']='0'*64;save()
    if defect=='hardware-check':report['serial']['checks']['passed']=False;save()
    if defect=='sim-check':report['simulation']['serial']['checks']['firmware_exit_code']=1;save()
    if defect=='sim-exit':report['simulation']['runner']['exit_code']=1;save()
    if defect=='check-only':
        report.clear();report['ok']=True;save();mode['evidence'][0]['kind']='check'
    if defect=='status':mode['status']='looks-done'
    with pytest.raises(ValueError):validate(goal)

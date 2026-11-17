"""The watchdog reports incomplete work and owns only its generated profile."""
import json
import sys
from pathlib import Path

import pytest

from scripts import run_hardware_recovery_test as runner


def test_external_watchdog_bounds_a_frozen_host(tmp_path, monkeypatch):
    root = tmp_path / "fixture" / "p"
    root.mkdir(parents=True)
    (root.parent / "PP-HARDWARE-FIXTURE").write_text("isolated AVR hardware AI acceptance", encoding="utf8")
    (root / "acceptance.elf").write_bytes(b"fixture; never executed")
    code = tmp_path / "Code.exe"
    code.touch()
    report = tmp_path / "result.json"
    monkeypatch.setattr(sys, "argv", ["runner", "--code", str(code), "--workspace", str(root),
                                     "--serial", "TEST", "--report", str(report), "--timeout", "10"])
    spawned, closed = [], []
    clock = iter([0, 1, 11])
    monkeypatch.setattr(runner.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(runner.time, "sleep", lambda _: None)
    monkeypatch.setattr(runner.subprocess, "Popen", lambda *a, **k: spawned.append((a, k)))
    monkeypatch.setattr(runner, "close_owned_profile", lambda p: closed.append(p))
    assert runner.main() == 1
    result = json.loads(report.read_text(encoding="utf8"))
    assert result["ok"] is False and result["watchdog"]["origin"] == "external harness"
    assert len(closed) == 1 and closed[0].parent == tmp_path
    assert closed[0].name.startswith("recovery-user-")
    assert spawned[0][1]["env"]["PP_HARDWARE_SERIAL"] == "TEST"
    assert json.loads((closed[0] / "User/settings.json").read_text())["extensions.autoUpdate"] is False


def test_unmarked_workspace_is_refused_before_launch(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["runner", "--code", str(tmp_path / "Code.exe"),
                                     "--workspace", str(tmp_path), "--serial", "TEST",
                                     "--report", str(tmp_path / "result.json")])
    def forbidden(*a, **kw):
        raise AssertionError("Must not launch a host")
    monkeypatch.setattr(runner.subprocess, "Popen", forbidden)
    with pytest.raises(SystemExit):
        runner.main()


@pytest.mark.parametrize("suite", ["board-paired", "board-chat"])
@pytest.mark.parametrize("device,serial", [("AVR64EA48", "JH-PROBE"), ("PIC32CM5164JH01048", "OTHER-PROBE")])
def test_board_fixture_requires_exact_device_and_probe_before_launch(tmp_path, monkeypatch, device, serial, suite):
    root = tmp_path / "fixture/p"
    root.mkdir(parents=True)
    (root.parent / "PP-HARDWARE-FIXTURE").write_text("isolated firmware board acceptance")
    (root / "fixture.json").write_text(json.dumps({"scenario": "board-hello", "device": "PIC32CM5164JH01048", "serial": "JH-PROBE"}))
    monkeypatch.setattr(sys, "argv", ["runner", "--code", str(tmp_path / "Code.exe"), "--workspace", str(root),
                                    "--report", str(tmp_path / "result.json"), "--suite", suite, "--device", device, "--serial", serial])
    monkeypatch.setattr(runner.subprocess, "Popen", lambda *a, **kw: pytest.fail("Identity mismatch must not launch a host"))
    with pytest.raises(SystemExit):
        runner.main()


@pytest.mark.parametrize('options',[
    ['--suite','board-paired','--chat-mode','repair'],
    ['--suite','recovery','--cancel-case','matrixwait'],
    ['--suite','peripherals','--cancel-case','matrixwait','--resume-report','prior.json'],
    ['--suite','peripherals','--preserve-pid','-1'],
    ['--suite','board-paired','--preserve-pid','2147483648'],
    ['--suite','peripherals','--cancel-case','matrixwait','--preserve-pid','0'],
    ['--suite','peripherals','--cancel-case','unreviewed'],
    ['--suite','peripherals','--resume-report','../outside.json'],
    ['--suite','recovery','--debug-recovery','all'],
    ['--suite','board-debug','--debug-target','simulator','--debug-recovery','all'],
    ['--suite','recovery','--simulator-recovery','all'],
    ['--suite','board-debug','--debug-target','physical','--simulator-recovery','all'],
    ['--suite','recovery','--debug-capabilities','all'],
    ['--suite','board-breakpoints','--preserve-pid','123','--preserve-pid','123'],
    ['--suite','board-debug','--breakpoint-phase','all'],
    ['--suite','board-debug','--software-breakpoints'],
    ['--suite','board-breakpoints','--debug-target','simulator','--software-breakpoints'],
    ['--suite','board-debug','--symbol-load-strategy','On-demand'],
    ['--suite','board-breakpoints','--debug-target','simulator','--symbol-load-strategy','Preprocess'],
    ['--suite','peripherals','--trace-backend'],
    ['--suite','board-breakpoints','--debug-target','simulator','--trace-backend'],
    ['--suite','board-breakpoints','--backend-log-level','WARNING'],
    ['--suite','board-breakpoints','--debug-target','simulator','--trace-backend','--backend-log-level','INFO'],
    ['--suite','board-breakpoints','--breakpoint-phase','access','--debug-status-probe'],
    ['--suite','board-debug','--trace-backend','--debug-status-probe'],
    ['--suite','board-breakpoints','--breakpoint-phase','capacity','--trace-backend','--debug-status-probe'],
])
def test_invalid_matrix_acceptance_is_refused_before_launch(tmp_path,monkeypatch,options):
    root=tmp_path/'fixture/p';root.mkdir(parents=True)
    (root.parent/'PP-HARDWARE-FIXTURE').write_text('isolated firmware board acceptance')
    (root/'fixture.json').write_text(json.dumps(dict(scenario='peripheral-matrix',device='PIC32CM5164JH01048',serial='TEST',matrix_resume_acceptance=dict(cancel_case='matrixwait'))))
    (root.parent/'outside.json').write_text('{}')
    code=tmp_path/'Code.exe';code.touch()
    monkeypatch.setattr(sys,'argv',['runner','--code',str(code),'--workspace',str(root),'--device','PIC32CM5164JH01048','--serial','TEST','--report',str(tmp_path/'result.json'),*options])
    monkeypatch.setattr(runner.subprocess,'Popen',lambda *a,**kw:pytest.fail('Invalid matrix acceptance must not launch a host'))
    with pytest.raises(SystemExit):runner.main()


def guarded_fixture(tmp_path, monkeypatch, suite='peripherals'):
    root=tmp_path/'fixture/p';root.mkdir(parents=True)
    (root.parent/'PP-HARDWARE-FIXTURE').write_text('isolated firmware board acceptance')
    (root/'fixture.json').write_text(json.dumps(dict(scenario='board-hello' if suite=='board-paired' else 'peripheral-matrix',device='PIC32CM5164JH01048',serial='TEST')))
    code=tmp_path/'Code.exe';code.touch();report=tmp_path/'result.json'
    monkeypatch.setattr(sys,'argv',['runner','--code',str(code),'--workspace',str(root),'--device','PIC32CM5164JH01048','--serial','TEST','--report',str(report),'--suite',suite,'--preserve-pid','123'])
    monkeypatch.setattr(runner.time,'sleep',lambda _:None)
    return report


@pytest.mark.parametrize('suite',['peripherals','board-paired'])
@pytest.mark.parametrize('outcome',['preserved','missing','reused','observation_error','cleanup_error'])
def test_guard_covers_outer_cleanup_and_cannot_promote_native_pass(tmp_path,monkeypatch,suite,outcome):
    report=guarded_fixture(tmp_path,monkeypatch,suite);events=[]
    original=dict(ProcessId=123,ParentProcessId=99,Name='unrelated.exe',birth='original-birth')
    def identities(pids):
        assert pids==[123]
        if not events:events.append('before');return [original]
        events.append('after')
        if outcome=='observation_error':raise RuntimeError('Observation failed')
        if outcome=='missing':return []
        return [{**original,'birth':'reused-number'}] if outcome=='reused' else [original]
    def launch(*args,**kwargs):
        events.append('launch');report.write_text(json.dumps(dict(ok=True,finished_at='native-finished',checks=dict(paired=True))))
    def close(profile):
        events.append('cleanup')
        if outcome=='cleanup_error':raise RuntimeError('Owned cleanup failed')
    monkeypatch.setattr(runner,'process_identities',identities)
    monkeypatch.setattr(runner.subprocess,'Popen',launch)
    monkeypatch.setattr(runner,'close_owned_profile',close)
    assert runner.main()==(0 if outcome=='preserved' else 1)
    result=json.loads(report.read_text());guard=result['external_process_guard']
    assert events==['before','launch','cleanup','after']
    assert guard['native_completed'] and guard['native_ok_before_guard'] and result['checks']['paired']
    assert result['ok'] is guard['passed'] is (outcome=='preserved')
    if outcome=='reused':assert guard['missing_or_changed']==[original]
    if outcome=='cleanup_error':assert result['external_cleanup_error']=='Owned cleanup failed'


def test_missing_protected_process_refuses_hardware_launch(tmp_path,monkeypatch):
    report=guarded_fixture(tmp_path,monkeypatch)
    monkeypatch.setattr(runner,'process_identities',lambda ids:[])
    monkeypatch.setattr(runner.subprocess,'Popen',lambda *a,**kw:pytest.fail('Missing guard must not launch'))
    with pytest.raises(SystemExit):runner.main()
    assert not report.exists()

def test_identity_observation_error_retains_failed_preflight_without_launch(tmp_path,monkeypatch):
    report=guarded_fixture(tmp_path,monkeypatch)
    def unavailable(ids):raise TimeoutError('kernel identity query unavailable')
    monkeypatch.setattr(runner,'process_identities',unavailable)
    monkeypatch.setattr(runner.subprocess,'Popen',lambda *a,**kw:pytest.fail('Unverified guard must not launch'))
    assert runner.main()==1
    saved=json.loads(report.read_text());assert not saved['ok'] and not saved['launch_started']
    assert saved['phase']=='process_guard_preflight' and saved['external_process_guard']['passed'] is False


def test_watchdog_keeps_failure_when_protected_process_survives_cleanup(tmp_path,monkeypatch):
    report=guarded_fixture(tmp_path,monkeypatch)
    original=dict(ProcessId=123,Name='unrelated.exe',birth='original-birth')
    monkeypatch.setattr(runner,'process_identities',lambda ids:[original])
    monkeypatch.setattr(runner.subprocess,'Popen',lambda *a,**kw:None)
    monkeypatch.setattr(runner,'close_owned_profile',lambda p:None)
    clock=iter([0,1,181]);monkeypatch.setattr(runner.time,'monotonic',lambda:next(clock))
    assert runner.main()==1
    result=json.loads(report.read_text());assert not result['ok'] and result['watchdog']['origin']=='external harness'
    guard=result['external_process_guard'];assert guard['passed'] and not guard['native_completed'] and not guard['native_ok_before_guard']


@pytest.mark.parametrize('pids',[[0],[-1],[2147483648],[123,123],[True]])
def test_identity_query_rejects_unbounded_or_duplicate_ids_before_shell(monkeypatch,pids):
    monkeypatch.setattr(runner.subprocess,'run',lambda *a,**kw:pytest.fail('Invalid IDs must not execute a shell'))
    with pytest.raises(ValueError):runner.process_identities(pids)


@pytest.mark.parametrize('scenario,device,serial',[
    ('board-release','OTHER','JH-PROBE'),('board-release','PIC32CM5164JH01048','OTHER'),
    ('board-hello','PIC32CM5164JH01048','JH-PROBE'),
])
def test_release_suite_requires_its_exact_fixture_before_launch(tmp_path,monkeypatch,scenario,device,serial):
    root=tmp_path/'fixture/p';root.mkdir(parents=True)
    (root.parent/'PP-HARDWARE-FIXTURE').write_text('isolated firmware board acceptance')
    (root/'fixture.json').write_text(json.dumps(dict(scenario=scenario,device='PIC32CM5164JH01048',serial='JH-PROBE')))
    monkeypatch.setattr(sys,'argv',['runner','--suite','board-release','--code',str(tmp_path/'Code.exe'),
        '--workspace',str(root),'--serial',serial,'--device',device,'--report',str(tmp_path/'result.json')])
    monkeypatch.setattr(runner.subprocess,'Popen',lambda *a,**kw:pytest.fail('Wrong fixture must not launch'))
    with pytest.raises(SystemExit):runner.main()

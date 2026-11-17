"""Synthetic artifact tests only: no ELF execution, probe or physical claim."""
import hashlib,json,zipfile
from pathlib import Path
import pytest
from tools.pp.ccl_register_fixture import control_plan
from scripts.analyze_ccl_registers import analyze
from tests.test_ccl_control_fixture import text_capture
from tests.test_ccl_logic_analysis import capture
ROOT=Path(__file__).resolve().parents[1]

def fixture(tmp_path):
    sha=lambda b:hashlib.sha256(b).hexdigest()
    def write(name,value):
        p=tmp_path/name;p.write_text(json.dumps(value));return p
    plan=control_plan('ev29g58a',2,ROOT);good=capture(text_capture(plan))
    text=text_capture(plan).replace('words=00000000','words=00000001',1).replace('errors=0x0000','errors=0x0001(expected 0x0000)',1).replace('PP:EXIT 0','PP:EXIT 1')
    bad=capture(text);bad['reason']='firmware_exit';bad['checks'].update(passed=False,firmware_exit_code=1)
    elf=tmp_path/'synthetic-never-run.elf';elf.write_bytes(b'synthetic test container; never firmware')
    digest=sha(elf.read_bytes());identity=[dict(ProcessId=12345,Name='synthetic.exe',birth='2000-01-01T00:00:00Z')]
    recipe=dict(program='build/cclctrl.elf');cases=dict(cases=[dict(id='cclctrl',config_path='.pp/cclctrl.firmware-test.json')])
    inputs={'.pp/peripheral-suite.json':cases,'.pp/cclctrl.firmware-test.json':recipe,'.pp/ccl-control-plan.json':plan}
    payload={p:json.dumps(v).encode() for p,v in inputs.items()}
    archive=tmp_path/'synthetic.zip'
    with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
        z.writestr('source/synthetic.py',b'never executed')
        for p,b in payload.items():z.writestr('workspace/'+p,b)
        z.writestr('workspace/build/cclctrl.elf',elf.read_bytes())
    frozen=dict(board='ev29g58a',device='PIC32CM5164JH01048',revision=2,probe_serial='SYNTHETIC-NO-HARDWARE',
        model_version='synthetic-never-run',created_utc='2000-01-01T00:00:00Z',protected_processes=identity,
        source_sha256={'synthetic.py':sha(b'never executed')},workspace_sha256={p:sha(b) for p,b in payload.items()},
        program_sha256={'build/cclctrl.elf':digest},archive=dict(path=str(archive),sha256=sha(archive.read_bytes())))
    child=dict(status='diverged',hardware_status='passed',comparison=dict(same_elf=True),firmware_sha256=digest,programmed_file=str(elf),
        phases=[dict(phase='program',at='2000-01-01T00:00:01Z')],serial=good,debugger_disconnected=True,
        plan=dict(target=dict(device=frozen['device'],serial=frozen['probe_serial']),simulation=dict(board='ev29g58a',revision=2,engine='renode',coverage=dict(model_version=frozen['model_version']))),
        simulation=dict(status='failed',firmware_sha256=digest,serial=bad,runner=dict(exit_code=1,diagnostics=dict(available=True,summary=dict(total=0)))),
        recovery_state=dict(state='idle',process_guard=dict(stopped=True,observed_processes=0,cleanup_verified_by='empty-kernel-job')))
    cp=write('child.json',child)
    native=dict(ok=False,completed=True,finished_at='2000-01-01T00:00:02Z',observed_builds=1,observed_programs=1,
        results=[dict(id='cclctrl',status='diverged',report_path=str(cp))],
        external_process_guard=dict(passed=True,owned_cleanup_completed=True,native_completed=True,before=identity,after=identity))
    return write('native.json',native),write('frozen.json',frozen),cp

def test_failed_pair_has_operation_diagnostics_and_cannot_be_accepted(tmp_path):
    n,f,c=fixture(tmp_path);result=analyze(n,f,'cclctrl',True)
    assert result['analysis_integrity_verified'] is True and result['diagnostic_only'] is True and result['ok'] is False
    assert result['streams']['hardware']['passed'] is True and result['streams']['renode']['passed'] is False
    assert result['streams']['renode']['mismatches'][0]['scenario']=='ctrl-mask-00'
    with pytest.raises(ValueError):analyze(n,f,'cclctrl')

def test_green_capture_cannot_hide_a_failed_runner_or_native_status(tmp_path):
    n,f,c=fixture(tmp_path);native=json.loads(n.read_text());child=json.loads(c.read_text())
    native['ok']=True;child['simulation']['serial']=child['serial']
    n.write_text(json.dumps(native));c.write_text(json.dumps(child))
    result=analyze(n,f,'cclctrl',True)
    assert all(s['passed'] for s in result['streams'].values()) and result['ok'] is False

@pytest.mark.parametrize('mutation',['same_elf','cleanup','diagnostics','guard','build_count','timestamp'])
def test_diagnostic_mode_keeps_identity_image_cleanup_and_order_gates(tmp_path,mutation):
    n,f,c=fixture(tmp_path);native=json.loads(n.read_text());child=json.loads(c.read_text());frozen=json.loads(f.read_text())
    if mutation=='same_elf':child['comparison']['same_elf']=False
    if mutation=='cleanup':child['recovery_state']['process_guard']['observed_processes']=1
    if mutation=='diagnostics':child['simulation']['runner']['diagnostics']['available']=False
    if mutation=='guard':native['external_process_guard']['after'][0]['birth']='CHANGED'
    if mutation=='build_count':native['observed_builds']=0
    if mutation=='timestamp':frozen['created_utc']='2000-01-01T00:00:03Z'
    n.write_text(json.dumps(native));c.write_text(json.dumps(child));f.write_text(json.dumps(frozen))
    with pytest.raises(ValueError):analyze(n,f,'cclctrl',True)

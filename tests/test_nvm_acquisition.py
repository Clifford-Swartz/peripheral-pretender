import base64,copy,hashlib,json,zipfile
from pathlib import Path
import pytest
from scripts.analyze_nvm_acquisition import stream,READY,CONTROL,PREFIX
from scripts.analyze_nvm_history import stream as original_stream
from tests.test_nvm_history import capture

NONCE='0123456789abcdef0123456789abcdef'
def gated(text=None):
    lines=(text or capture()['text']).splitlines()
    return capture('\n'.join(lines[:3]+[READY,CONTROL,PREFIX+NONCE]+lines[3:])+'\n')

def test_startup_protocol_is_removed_explicitly_without_changing_any_measurement():
    old=original_stream(capture());new=stream(gated(),NONCE)
    assert new['samples']==old['samples'] and new['groups']==old['groups']
    assert new['parser_input_sha256']==hashlib.sha256(capture()['text'].encode()).hexdigest()
    assert new['raw_sha256']!=old['raw_sha256'] and new['removed_startup_lines']==[READY,CONTROL,PREFIX+NONCE]

@pytest.mark.parametrize('old,new',[
    (READY,'missing ready'),(CONTROL,CONTROL.replace('restored=0x1','restored=0x0')),
    (PREFIX+NONCE,PREFIX+'0'*32),(' did=0x11060202',' did=0x11060201'),
    ('row=0x0007FF00','row=0x0007FE00'),('PP:EXIT 0','PP:EXIT 1'),
])
def test_gate_identity_restore_and_existing_guards_are_all_required(old,new):
    serial=gated();serial=capture(serial['text'].replace(old,new,1))
    with pytest.raises(ValueError):stream(serial,NONCE)

def test_extra_uart_and_inconsistent_original_bytes_are_not_filtered():
    serial=gated();lines=serial['text'].splitlines();lines.insert(20,'extra UART during sequence')
    with pytest.raises(ValueError):stream(capture('\n'.join(lines)+'\n'),NONCE)
    serial['raw_sha256']='0'*64
    with pytest.raises(ValueError,match='integrity'):stream(serial,NONCE)

def test_long_physical_intervals_remain_visible_under_startup_protocol():
    text=(Path(__file__).parent/'fixtures/nvmhist-c0-hardware.txt').read_text()
    old=original_stream(capture(text));new=stream(gated(text),NONCE)
    assert new['samples']==old['samples']
    assert new['nominal_outliers']==old['nominal_outliers'] and new['prep_nominal_outliers']==old['prep_nominal_outliers']
    assert new['independently_long_intervals']==old['independently_long_intervals']

def test_released_board_trace_keeps_every_original_nominal_outlier():
    # Accepted frozen-image nvmrelease-released trace, 2026-11-16 local date.
    text=(Path(__file__).parent/'fixtures/nvmrelease-c0-hardware.txt').read_text()
    nonce=next(line[len(PREFIX):] for line in text.splitlines() if line.startswith(PREFIX))
    result=stream(capture(text),nonce)
    assert len(result['samples'])==96
    assert result['nominal_outliers']==result['independently_long_intervals']==96
    assert result['prep_nominal_outliers']==result['prep_independently_long_intervals']==96
    assert not any(result[key] for key in ['counter_disagreements','prep_counter_disagreements','reference_disagreements','prep_reference_disagreements'])

def test_frozen_probe_selection_can_move_to_another_computer_without_changing_device_scope(tmp_path):
    from tests.test_nvm_read_control import pair
    from scripts.analyze_nvm_read_control import analyze
    report,path,frozen_path=pair(tmp_path);frozen=json.loads(frozen_path.read_text())
    frozen['probe_serial']='ANOTHER-EXACT-LOCAL-PROBE';report['plan']['target']['serial']=frozen['probe_serial']
    path.write_text(json.dumps(report));frozen_path.write_text(json.dumps(frozen))
    assert analyze([path],frozen_path)['probe_serial']==frozen['probe_serial']
    report['plan']['target']['serial']='WRONG-PROBE';path.write_text(json.dumps(report))
    with pytest.raises(ValueError,match='exact-target'):analyze([path],frozen_path)

def acquisition_pair(tmp_path):
    from tests.test_nvm_history import pair
    frozen,template,fp,_=pair(tmp_path)
    frozen['created_utc']='2026-01-01T00:00:00Z';identity=dict(ProcessId=123,Name='unit.exe',birth='unit identity, not a live process')
    frozen['protected_processes']=[identity];frozen['source_sha256']={'unit.txt':hashlib.sha256(b'unit source container').hexdigest()}
    cases=[];recipes={};paths=[]
    for i,mode in enumerate(['attached','released']):
        nonce=f'{i+1:032x}';policy=dict(debugger=mode,echo_prefix=PREFIX,delay_ms=200,simulation_delay_ms=10)
        child=copy.deepcopy(template);child['run_id']='unit-'+mode;child['plan']['acquisition']=policy
        child['serial']=capture(gated()['text'].replace(NONCE,nonce));child['simulation']['serial']=copy.deepcopy(child['serial'])
        stimulus=dict(bytes=33,sha256=hashlib.sha256((nonce+'\n').encode()).hexdigest())
        child['serial']['start_transmission']=stimulus.copy();child['simulation']['runner']['uart_stimulus']={**stimulus,'delay_s':.01,'transport':'Renode console WriteChar queue'}
        child['serial_identity']=dict(usb_serial=frozen['probe_serial']);child['hardware_host']=dict(generation=i+1)
        child['phases']=[dict(phase='program',at='2026-01-01T00:01:00Z')]
        child['acquisition']=dict(policy=policy,nonce=nonce,stimulus=stimulus,target_execution='verified_by_fresh_uart_challenge',
            resumed_at='2026-01-01T00:02:00Z',capture_started_at='2026-01-01T00:05:00Z',completed_at='2026-01-01T00:06:00Z')
        if mode=='released':
            state=dict(hardware_host=dict(state='idle',generation=i+1,process_guard=dict(stopped=True,observed_processes=0)))
            child['acquisition'].update(detach_result=dict(**state,requested='detach',target_execution='not_verified'),release_status=state,
                release_requested_at='2026-01-01T00:03:00Z',release_confirmed_at='2026-01-01T00:04:00Z')
        path=tmp_path/(mode+'.json');path.write_text(json.dumps(child));paths.append(path)
        config='.pp/'+mode+'.json';cases.append(dict(id=mode,config_path=config));recipes[config]=dict(acquisition=policy)
    archive=Path(frozen['archive']['path'])
    with zipfile.ZipFile(archive,'w') as z:
        z.writestr('workspace/.pp/peripheral-suite.json',json.dumps(dict(cases=cases)));z.writestr('source/unit.txt',b'unit source container')
        for file,recipe in recipes.items():z.writestr('workspace/'+file,json.dumps(recipe))
    frozen['archive']['sha256']=hashlib.sha256(archive.read_bytes()).hexdigest();fp.write_text(json.dumps(frozen))
    native=dict(ok=True,completed=True,finished_at='2026-01-01T00:07:00Z',observed_builds=2,observed_programs=2,
        results=[dict(id=mode,status='passed',report_path=str(path)) for mode,path in zip(['attached','released'],paths)],
        external_process_guard=dict(passed=True,native_completed=True,owned_cleanup_completed=True,before=[identity],after=[identity]))
    np=tmp_path/'native.json';np.write_text(json.dumps(native));return np,fp,paths

def test_complete_frozen_pairs_require_early_snapshot_and_retain_both_modes(tmp_path):
    from scripts.analyze_nvm_acquisition import analyze
    n,f,_=acquisition_pair(tmp_path);result=analyze(n,f)
    assert result['ok'] and result['nominal_agreement']
    assert all(result['by_acquisition'][mode]['hardware']['target_erases']==96 for mode in ['attached','released'])
    frozen=json.loads(f.read_text());frozen['created_utc']='2026-01-01T00:01:01Z';f.write_text(json.dumps(frozen))
    with pytest.raises(ValueError,match='must precede physical programming'):analyze(n,f)

@pytest.mark.parametrize('keys,value',[
    (('acquisition','release_confirmed_at'),'2026-01-01T00:05:01Z'),
    (('acquisition','release_status','hardware_host','process_guard','observed_processes'),1),
    (('acquisition','detach_result','target_execution'),'running'),
    (('serial','start_transmission','sha256'),'0'*64),
    (('simulation','runner','uart_stimulus','delay_s'),.02),
    (('acquisition','nonce'),'00000000000000000000000000000001'),
])
def test_missing_release_order_identity_receipts_or_nonce_freshness_cannot_pass(tmp_path,keys,value):
    from scripts.analyze_nvm_acquisition import analyze
    n,f,paths=acquisition_pair(tmp_path);child=json.loads(paths[1].read_text());item=child
    for key in keys[:-1]:item=item[key]
    item[keys[-1]]=value;paths[1].write_text(json.dumps(child))
    with pytest.raises(ValueError):analyze(n,f)

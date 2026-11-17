import base64
import copy
import hashlib
import json
from pathlib import Path

import pytest
from scripts.analyze_nvm_history import analyze, schedule, stream


def capture(text=None):
    if text is None:text=(Path(__file__).parent/'fixtures/nvmhist-c0.txt').read_text()
    raw=text.replace('\n','\r\n').encode()
    return dict(text=text,raw_base64=base64.b64encode(raw).decode(),raw_sha256=hashlib.sha256(raw).hexdigest(),
        bytes=len(raw),startup_text='',synchronized=True,reason='complete',checks=dict(passed=True,firmware_exit_code=0))


def change_row(**values):
    lines=capture()['text'].splitlines();parts=lines[10].split()
    lines[10]=' '.join(k+'='+str(values[k]) if '=' in p and (k:=p.split('=')[0]) in values else p for p in parts)
    return '\n'.join(lines)+'\n'


def test_complete_stream_keeps_every_preparation_and_measurement():
    r=stream(capture())
    assert len(r['samples'])==96 and len(r['groups'])==24
    assert all(g['count']==4 for g in r['groups'])
    assert len({s[2:] for s in schedule()})==24
    assert not any(r[k] for k in ['counter_disagreements','prep_counter_disagreements','reference_disagreements','prep_reference_disagreements'])


@pytest.mark.parametrize('old,new',[
    ('DID=0x11060202','DID=0x11060201'),('row=0x0007FF00','row=0x0007FE00'),
    ('ecc-disabled=0x0','ecc-disabled=0x1'),('fault-injection-disabled=0x00000000','fault-injection-disabled=0x00000001'),
    ('gclk0=0x00010106','gclk0=0x00010103'),('ref-route=0x00000041','ref-route=0x00000040'),
    ('ram-handler=0x1','ram-handler=0x0'),('ref-disabled=1','ref-disabled=0'),
    ('observations=0x0060','observations=0x005F'),('PP:EXIT 0','PP:EXIT 1'),
])
def test_changed_target_and_control_evidence_is_rejected(old,new):
    text=capture()['text'];assert old in text
    with pytest.raises(ValueError):stream(capture(text.replace(old,new,1)))


@pytest.mark.parametrize('values',[
    {'id':1},{'state':'ffpage'},{'words':1},{'zero-bits':32},{'last-cmd':4},
    {'gap':240000},{'gap-measured':1000},{'busy':0},{'method':'irq'},{'outside-nominal':1},
])
def test_forged_schedule_row_state_and_timing_classification_cannot_pass(values):
    with pytest.raises(ValueError):stream(capture(change_row(**values)))


@pytest.mark.parametrize('field,value',[
    ('raw_sha256','0'*64),('bytes',1),('startup_text','boot\n'),('synchronized',False),('reason','timeout'),
    ('checks',dict(passed=True,firmware_exit_code=False)),
])
def test_raw_capture_integrity_is_required(field,value):
    s=capture();s[field]=value
    with pytest.raises(ValueError):stream(s)


def test_missing_and_duplicated_samples_cannot_pass():
    lines=capture()['text'].splitlines();lines[11]=lines[10]
    with pytest.raises(ValueError):stream(capture('\n'.join(lines)+'\n'))
    with pytest.raises(ValueError):stream(capture('\n'.join(lines[:-1])+'\n'))


def test_measurement_and_preparation_disagreement_remain_visible():
    r=stream(capture(change_row(**{'tc':1,'prep-ref':1})))
    assert r['counter_disagreements']==1 and r['prep_reference_disagreements']==1
    assert len(r['samples'])==96


def test_long_preparation_is_kept_separately_from_target_erase():
    r=stream(capture(change_row(**{'prep-sys':40000,'prep-tc':40001,'prep-ref':36})))
    assert r['prep_nominal_outliers']==1 and r['nominal_outliers']==0
    assert len(r['samples'])==96


def pair(tmp_path,text=None):
    elf=tmp_path/'saved.elf';elf.write_bytes(b'unit-test ELF container, never physical firmware')
    archive=tmp_path/'saved.zip';archive.write_bytes(b'unit-test source container')
    digest=hashlib.sha256(elf.read_bytes()).hexdigest()
    f=dict(board='ev29g58a',device='PIC32CM5164JH01048',revision=2,probe_serial='MC020093005RYN000804',
        scratch_row=0x7FF00,model_version='test-model',elf=dict(path=str(elf),sha256=digest),
        archive=dict(path=str(archive),sha256=hashlib.sha256(archive.read_bytes()).hexdigest()),
        guards=dict(uart_deferred_until_collection_complete=True,timers_disabled_and_synchronized_before_reset=True),
        reference=dict(calibration_cycles=2400000),matrix=dict(observations=96))
    report=dict(run_id='unit-test-pair',plan=dict(target=dict(device=f['device'],serial=f['probe_serial']),
        simulation=dict(board=f['board'],engine='renode',revision=2,coverage=dict(model_version=f['model_version']))),
        status='passed',hardware_status='passed',programmed_file=str(elf),firmware_sha256=digest,
        comparison=dict(same_elf=True,coverage_gaps=[]),debugger_disconnected=True,
        recovery_state=dict(state='idle',process_guard=dict(cleanup_verified_by='empty-kernel-job',active=False,stopped=True,observed_processes=0)),
        serial=capture(text),simulation=dict(status='passed',firmware_sha256=digest,serial=capture(text),coverage=dict(gaps=[]),
            runner=dict(exit_code=0,diagnostics=dict(available=True,summary=dict(total=0)))))
    fp=tmp_path/'frozen.json';rp=tmp_path/'report.json';fp.write_text(json.dumps(f));rp.write_text(json.dumps(report))
    return f,report,fp,rp


def test_pair_binding_retains_preparation_outliers_and_rejects_duplicate_runs(tmp_path):
    _,_,f,r=pair(tmp_path,change_row(**{'prep-sys':40000,'prep-tc':40001,'prep-ref':36}))
    result=analyze([r],f)
    assert result['analysis_integrity_verified'] and not result['nominal_agreement']
    with pytest.raises(ValueError,match='distinct'):analyze([r,r],f)


@pytest.mark.parametrize('keys,value',[
    (('plan','target','serial'),'other-probe'),(('firmware_sha256',),'0'*64),
    (('simulation','runner','diagnostics','available'),False),(('recovery_state','process_guard','observed_processes'),1),
])
def test_wrong_image_probe_or_incomplete_runtime_evidence_cannot_pass(tmp_path,keys,value):
    _,report,f,r=pair(tmp_path);changed=copy.deepcopy(report);item=changed
    for key in keys[:-1]:item=item[key]
    item[keys[-1]]=value;r.write_text(json.dumps(changed))
    with pytest.raises(ValueError):analyze([r],f)


def test_uart_inside_measurement_sequence_requires_a_new_reviewed_fixture(tmp_path):
    frozen,_,f,r=pair(tmp_path);frozen['guards']['uart_deferred_until_collection_complete']=False
    f.write_text(json.dumps(frozen))
    with pytest.raises(ValueError,match='reviewed'):analyze([r],f)


def test_physical_history_trace_retains_all_189_long_erase_intervals():
    text=(Path(__file__).parent/'fixtures/nvmhist-c0-hardware.txt').read_text()
    r=stream(capture(text))
    assert len(r['samples'])==96 and len(r['groups'])==24
    assert r['nominal_outliers']==r['independently_long_intervals']==94
    assert r['prep_nominal_outliers']==r['prep_independently_long_intervals']==95
    assert all(not r[k] for k in ['counter_disagreements','prep_counter_disagreements','reference_disagreements','prep_reference_disagreements'])
    assert {g['state'] for g in r['groups'] if g['nominal_outliers']}=={'blank','ffpage','sparse','zeroword','zeropage','zerorow'}

import base64,copy,hashlib,json,zipfile
from pathlib import Path
import pytest
from scripts.analyze_debug_release import analyze


def fixture(tmp_path):
    data=json.loads((Path(__file__).parent/'fixtures/release-c0-public.json').read_text())
    elf=tmp_path/'unit.elf';elf.write_bytes(b'unit-test container, never physical firmware');digest=hashlib.sha256(elf.read_bytes()).hexdigest()
    data['program']=str(elf);data['firmware_sha256']=digest;data['reference']['firmware_sha256']=digest
    reference=tmp_path/'reference.json';reference.write_text(json.dumps(data['reference']))
    archive=tmp_path/'frozen.zip'
    with zipfile.ZipFile(archive,'w') as z:z.writestr('unit.txt','unit container')
    frozen=dict(board='ev29g58a',device='PIC32CM5164JH01048',revision=2,probe_serial=data['phases'][0]['serial_identity']['usb_serial'],
        elf=dict(path=str(elf),sha256=digest),archive=dict(path=str(archive),sha256=hashlib.sha256(archive.read_bytes()).hexdigest()),
        reference=dict(path=str(reference),sha256=hashlib.sha256(reference.read_bytes()).hexdigest()),protected_processes=data['external_process_guard']['before'])
    fp=tmp_path/'frozen.json';fp.write_text(json.dumps(frozen))
    execution=dict(firmware_sha256=digest,firmware_frozen=dict(path=str(fp),sha256=hashlib.sha256(fp.read_bytes()).hexdigest()),
        source_archive=frozen['archive'],source_sha256={'unit.txt':hashlib.sha256(b'unit container').hexdigest()})
    ep=tmp_path/'execution.json';ep.write_text(json.dumps(execution));rp=tmp_path/'report.json';rp.write_text(json.dumps(data))
    return data,rp,fp,ep


def test_public_workflow_retains_both_controls_and_nonterminating_client_followup(tmp_path):
    _,r,f,e=fixture(tmp_path);a=analyze([r],f,e)
    assert a['ok'] and len(a['runs'][0]['phases'])==2
    assert a['runs'][0]['phases'][1]['nonterminating_disconnect_requests']==2
    assert all(v>0 for p in a['runs'][0]['phases'] for v in p['progress'])
    with pytest.raises(ValueError,match='fresh|distinct'):analyze([r,r],f,e)


@pytest.mark.parametrize('keys,value',[
    (('ok',),False),(('cleanup_completed',),False),(('firmware_sha256',),'0'*64),
    (('external_process_guard','passed'),False),(('external_process_guard','after'),[]),
    (('phases',1,'release_status','hardware_host','process_guard','observed_processes'),1),
    (('phases',1,'detach_result','target_execution'),'running'),
    (('phases',1,'capabilities','supportTerminateDebuggee'),False),
    (('phases',1,'nonce'),'0'*32),(('phases',1,'serial','raw_sha256'),'0'*64),
    (('phases',1,'serial','start_transmission','bytes'),32),
    (('phases',1,'release_confirmed_at'),'2099-01-01T00:00:00Z'),
])
def test_changed_identity_raw_evidence_release_barrier_or_target_claim_cannot_pass(tmp_path,keys,value):
    data,r,f,e=fixture(tmp_path);item=data
    for key in keys[:-1]:item=item[key]
    item[keys[-1]]=value;r.write_text(json.dumps(data))
    with pytest.raises(ValueError):analyze([r],f,e)


@pytest.mark.parametrize('change',['terminate','missing_argument','early_followup','no_ack'])
def test_termination_or_unexplained_client_sequence_cannot_pass(tmp_path,change):
    data,r,f,e=fixture(tmp_path);sid=data['phases'][1]['session_id'];events=data['events']
    requests=[v for v in events if v.get('session')==sid and v.get('direction')=='request' and v.get('command')=='disconnect']
    if change=='terminate':requests[0]['arguments']['terminateDebuggee']=True
    elif change=='missing_argument':del requests[-1]['arguments']['terminateDebuggee']
    elif change=='early_followup':events.remove(requests[-1]);events.insert(events.index(requests[0])+1,requests[-1])
    else:data['events']=[v for v in events if not(v.get('session')==sid and v.get('type')=='response' and v.get('command')=='disconnect' and v.get('success') is True)]
    r.write_text(json.dumps(data))
    with pytest.raises(ValueError):analyze([r],f,e)

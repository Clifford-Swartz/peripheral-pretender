import copy,hashlib,json,zipfile
from pathlib import Path
import pytest
from scripts.analyze_firmware_acquisition import analyze

def fixture(tmp_path):
    data=json.loads((Path(__file__).parent/'fixtures/acquisition-c0-public.json').read_text())
    elf=tmp_path/'unit.elf';elf.write_bytes(b'nonexecutable unit container');digest=hashlib.sha256(elf.read_bytes()).hexdigest()
    native=data['native'];paths=[]
    for i,child in enumerate(data['children']):
        p=tmp_path/f'child-{i}.json';child['programmed_file']=str(elf);child['firmware_sha256']=digest;child['simulation']['firmware_sha256']=digest
        p.write_text(json.dumps(child));native['results'][i]['report_path']=str(p);paths.append(p)
    archive=tmp_path/'frozen.zip';source=b'unit source container'
    with zipfile.ZipFile(archive,'w') as z:
        z.writestr('workspace/fixture.json',json.dumps(data['fixture']));z.writestr('workspace/.pp/peripheral-suite.json',json.dumps(data['suite']))
        for path,recipe in data['recipes'].items():z.writestr('workspace/'+path,json.dumps(recipe))
        z.writestr('source/unit.txt',source)
    frozen=dict(board='ev29g58a',device='PIC32CM5164JH01048',revision=2,probe_serial=data['fixture']['serial'],
        elf=dict(path=str(elf),sha256=digest),archive=dict(path=str(archive),sha256=hashlib.sha256(archive.read_bytes()).hexdigest()),
        source_sha256={'unit.txt':hashlib.sha256(source).hexdigest()},protected_processes=native['external_process_guard']['before'])
    fp=tmp_path/'frozen.json';fp.write_text(json.dumps(frozen));np=tmp_path/'native.json';np.write_text(json.dumps(native))
    resume=copy.deepcopy(native);resume['observed_programs']=0;resume['matrix']={'uniform_fresh_run':False}
    for row,path in zip(resume['results'],paths):
        row.update(status='reused',fresh_hardware_run=False,reused_from=dict(report_path=str(path),report_sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    rp=tmp_path/'resume.json';rp.write_text(json.dumps(resume))
    return np,fp,rp,paths

def test_real_protocol_trace_and_fresh_host_retention_are_separate_from_physical_runs(tmp_path):
    n,f,r,_=fixture(tmp_path);out=analyze(n,f,r)
    assert out['ok'] and [x['mode'] for x in out['runs']]==['attached','released']
    assert out['fresh_host_resume']['cases_reused']==2 and out['fresh_host_resume']['physical_executions']==0

@pytest.mark.parametrize('keys,value',[
    (('status',),'failed'),(('firmware_sha256',),'0'*64),
    (('serial','raw_sha256'),'0'*64),(('serial_identity','usb_serial'),'wrong-probe'),
    (('plan','target','device'),'wrong-device'),(('plan','simulation','revision'),1),
    (('acquisition','nonce'),'0'*32),(('acquisition','target_execution'),'running'),
    (('acquisition','release_confirmed_at'),'2099-01-01T00:00:00Z'),
    (('acquisition','release_status','hardware_host','process_guard','observed_processes'),1),
    (('acquisition','detach_result','target_execution'),'running'),
    (('simulation','runner','uart_stimulus','sha256'),'0'*64),
    (('simulation','runner','diagnostics','available'),False),
    (('recovery_state','process_guard','stopped'),False),
])
def test_incomplete_or_changed_identity_protocol_release_and_cleanup_cannot_pass(tmp_path,keys,value):
    n,f,_,paths=fixture(tmp_path);p=paths[1];child=json.loads(p.read_text());item=child
    for key in keys[:-1]:item=item[key]
    item[keys[-1]]=value;p.write_text(json.dumps(child))
    with pytest.raises(ValueError):analyze(n,f)

@pytest.mark.parametrize('mutate',[
    lambda d:d.update(observed_programs=1),
    lambda d:d.update(completed=False),
    lambda d:d['external_process_guard'].update(after=[]),
    lambda d:d['external_process_guard'].update(owned_cleanup_completed=False),
])
def test_native_counts_and_protected_kernel_identities_are_required(tmp_path,mutate):
    n,f,_,_=fixture(tmp_path);d=json.loads(n.read_text());mutate(d);n.write_text(json.dumps(d))
    with pytest.raises(ValueError):analyze(n,f)

def test_retained_evidence_cannot_be_counted_fresh_or_substituted(tmp_path):
    n,f,r,_=fixture(tmp_path);saved=json.loads(r.read_text());saved['results'][1]['fresh_hardware_run']=True;r.write_text(json.dumps(saved))
    with pytest.raises(ValueError,match='not count as fresh'):analyze(n,f,r)
    saved['results'][1]['fresh_hardware_run']=False;saved['results'][1]['reused_from']['report_sha256']='0'*64;r.write_text(json.dumps(saved))
    with pytest.raises(ValueError,match='source evidence changed'):analyze(n,f,r)

def qualified_fixture(tmp_path):
    n,f,r,paths=fixture(tmp_path);frozen=json.loads(f.read_text());archive=Path(frozen['archive']['path'])
    with zipfile.ZipFile(archive) as z:entries={name:z.read(name) for name in z.namelist()}
    for name,content in list(entries.items()):
        if name.startswith('workspace/.pp/') and name!='workspace/.pp/peripheral-suite.json':
            recipe=json.loads(content);recipe['qualification_freeze']='.pp/qualification-freeze.json';entries[name]=json.dumps(recipe).encode()
    with zipfile.ZipFile(archive,'w') as z:
        for name,data in entries.items():z.writestr(name,data)
    frozen.update(schema='pp-qualification-freeze/1',created_utc='2026-01-01T00:00:00Z');frozen['archive']['sha256']=hashlib.sha256(archive.read_bytes()).hexdigest();f.write_text(json.dumps(frozen))
    digest=hashlib.sha256(f.read_bytes()).hexdigest();native=json.loads(n.read_text());native['qualification_freeze_preflight']=dict(snapshot_path=str(f),snapshot_sha256=digest);n.write_text(json.dumps(native))
    for p in paths:
        child=json.loads(p.read_text());receipt=dict(snapshot_sha256=digest,firmware_sha256=frozen['elf']['sha256'])
        child['plan']['qualification_freeze']=receipt;child['qualification_freeze']=dict(**receipt,validated_at='2026-11-16T00:00:00Z')
        child['phases']=[dict(phase='program',at='2026-11-16T00:00:01Z')];p.write_text(json.dumps(child))
    return n,f,paths

def test_repository_freeze_requires_both_native_and_pp_preprogram_proofs(tmp_path):
    n,f,_=qualified_fixture(tmp_path);assert analyze(n,f)['ok']
    native=json.loads(n.read_text());native.pop('qualification_freeze_preflight');n.write_text(json.dumps(native))
    with pytest.raises(ValueError,match='Native qualification'):analyze(n,f)

@pytest.mark.parametrize('keys,value',[
    (('qualification_freeze','snapshot_sha256'),'0'*64),
    (('qualification_freeze','validated_at'),'2999-01-01T00:00:00Z'),
    (('plan','qualification_freeze','firmware_sha256'),'0'*64),
])
def test_gate_receipts_cannot_be_missing_changed_or_late(tmp_path,keys,value):
    n,f,paths=qualified_fixture(tmp_path);child=json.loads(paths[1].read_text());item=child
    for key in keys[:-1]:item=item[key]
    item[keys[-1]]=value;paths[1].write_text(json.dumps(child))
    with pytest.raises(ValueError):analyze(n,f)

import hashlib,json,sys,zipfile
from pathlib import Path
import pytest
from tools.pp import qualification_freeze as freeze

def fixture(tmp_path,monkeypatch):
    root=tmp_path/'repo';root.mkdir();(root/'implementation.py').write_text('reviewed implementation')
    runtime=root/'renode.exe';runtime.write_bytes(b'unit executable container; never executed')
    work=tmp_path/'fixture/p';(work/'.pp').mkdir(parents=True);(work/'build').mkdir()
    (work.parent/'PP-HARDWARE-FIXTURE').write_text('isolated firmware board acceptance')
    elf=work/'build/probe.elf';elf.write_bytes(b'unit ELF container, never physical firmware')
    (work/'source.c').write_text('reviewed firmware source')
    f=dict(board='ev29g58a',device='PIC32CM5164JH01048',serial='EXACT-UNIT-PROBE',silicon_revision=2,
        program='build/probe.elf',prepared_firmware_sha256=freeze.sha(elf),scenario='peripheral-matrix',
        acquisition_acceptance=True,acquisition_app='releaseprobe',matrix='.pp/suite.json')
    freeze.write(work/'fixture.json',f)
    recipe=dict(program=f['program'],target=dict(device=f['device'],serial=f['serial']),qualification_freeze=freeze.POINTER,
        simulation=dict(board=f['board'],engine='renode',revision=2),acquisition=dict(debugger='released'))
    freeze.write(work/'.pp/recipe.json',recipe);freeze.write(work/'.pp/suite.json',dict(cases=[dict(id='released',config_path='.pp/recipe.json')]))
    monkeypatch.setattr(freeze,'source_files',lambda _:['implementation.py'])
    def planner(config,_):return dict(runtime=dict(binary=str(runtime),sha256=freeze.sha(runtime)),coverage=dict(model_version='unit-model'))
    result=freeze.create(work,root=root,planner=planner)
    return root,work,result,planner

def test_freeze_is_immutable_refreshable_and_excludes_its_pointer_and_run_outputs(tmp_path,monkeypatch):
    root,work,first,planner=fixture(tmp_path,monkeypatch);before=Path(first['snapshot_path']).read_bytes()
    (work/'.pp/runs').mkdir();(work/'.pp/runs/new-report.json').write_text('new runtime output')
    assert freeze.verify(work,root=root)==first
    second=freeze.create(work,root=root,planner=planner)
    assert first['snapshot_sha256']!=second['snapshot_sha256'] and Path(first['snapshot_path']).read_bytes()==before
    record=freeze.read(second['snapshot_path']);assert freeze.POINTER not in record['workspace_sha256']
    assert not any(p.startswith(('.pp/runs/',freeze.FOLDER+'/')) for p in record['workspace_sha256'])
    with zipfile.ZipFile(record['archive']['path']) as z:assert 'workspace/build/probe.elf' in z.namelist()


def test_generic_peripheral_profile_binds_every_image_without_acquisition_policy(tmp_path,monkeypatch):
    root,work,_,planner=fixture(tmp_path,monkeypatch)
    f=freeze.read(work/'fixture.json');f.pop('acquisition_acceptance');f.pop('acquisition_app')
    f.update(qualification_freeze_profile='peripheral-suite/1',prepared_program_sha256={f['program']:f['prepared_firmware_sha256']})
    recipe=freeze.read(work/'.pp/recipe.json');recipe.pop('acquisition');freeze.write(work/'.pp/recipe.json',recipe,'w')
    second=work/'build/other.elf';second.write_bytes(b'second unit image; never executed')
    f['prepared_program_sha256']['build/other.elf']=freeze.sha(second)
    freeze.write(work/'fixture.json',f,'w')
    freeze.write(work/'.pp/other.json',{**recipe,'program':'build/other.elf'})
    freeze.write(work/'.pp/suite.json',dict(cases=[dict(id='one',config_path='.pp/recipe.json'),dict(id='two',config_path='.pp/other.json')]),'w')
    result=freeze.create(work,root=root,planner=planner);record=freeze.read(result['snapshot_path'])
    assert record['program_sha256']==f['prepared_program_sha256'] and record['acquisition_order']==['paired-default','paired-default']
    f['prepared_program_sha256'].pop('build/other.elf');freeze.write(work/'fixture.json',f,'w')
    with pytest.raises(ValueError,match='peripheral images'):freeze.create(work,root=root,planner=planner)


def test_generic_peripheral_profile_refuses_mismatched_revision(tmp_path,monkeypatch):
    root,work,_,planner=fixture(tmp_path,monkeypatch)
    f=freeze.read(work/'fixture.json');f.update(qualification_freeze_profile='peripheral-suite/1',prepared_program_sha256={f['program']:f['prepared_firmware_sha256']});freeze.write(work/'fixture.json',f,'w')
    recipe=freeze.read(work/'.pp/recipe.json');recipe['simulation']['revision']=1;freeze.write(work/'.pp/recipe.json',recipe,'w')
    with pytest.raises(ValueError,match='board/revision'):freeze.create(work,root=root,planner=planner)

@pytest.mark.parametrize('where',[
    'source.c','.pp/recipe.json','fixture.json','build/probe.elf','implementation','runtime','archive','pointer',
])
def test_source_recipe_target_image_runtime_archive_and_pointer_changes_are_refused(tmp_path,monkeypatch,where):
    root,work,result,_=fixture(tmp_path,monkeypatch)
    paths={'implementation':root/'implementation.py','runtime':root/'renode.exe',
        'archive':Path(freeze.read(result['snapshot_path'])['archive']['path']),'pointer':work/freeze.POINTER}
    p=paths.get(where,work/where);p.write_bytes(b'changed')
    with pytest.raises((ValueError,KeyError)):freeze.verify(work,root=root)

def test_inputs_changing_during_snapshot_do_not_publish_a_pointer(tmp_path,monkeypatch):
    root,work,first,planner=fixture(tmp_path,monkeypatch);old_pointer=(work/freeze.POINTER).read_bytes()
    original=zipfile.ZipFile.write
    def altered(self,filename,*args,**kwargs):
        result=original(self,filename,*args,**kwargs)
        if Path(filename)==root/'implementation.py':Path(filename).write_text('changed during snapshot')
        return result
    monkeypatch.setattr(zipfile.ZipFile,'write',altered)
    with pytest.raises(ValueError,match='changed during freeze'):freeze.create(work,root=root,planner=planner)
    assert (work/freeze.POINTER).read_bytes()==old_pointer

@pytest.mark.parametrize('field,value',[
    ('created_utc','2999-01-01T00:00:00+00:00'),('schema','future-version'),
    ('workspace','C:/wrong-workspace'),('workspace_sha256',{'../outside':'0'*64}),
])
def test_changed_scope_time_or_escaping_inputs_cannot_pass_even_with_updated_pointer_hash(tmp_path,monkeypatch,field,value):
    root,work,result,_=fixture(tmp_path,monkeypatch);p=Path(result['snapshot_path']);record=freeze.read(p);record[field]=value
    freeze.write(p,record,'w');pointer=freeze.read(work/freeze.POINTER);pointer['snapshot_sha256']=freeze.sha(p);freeze.write(work/freeze.POINTER,pointer,'w')
    with pytest.raises(ValueError):freeze.verify(work,root=root)

def test_native_gate_rejects_a_missing_freeze_before_starting_any_host(tmp_path,monkeypatch):
    from scripts import run_hardware_recovery_test as runner
    root=tmp_path/'fixture/p';root.mkdir(parents=True);(root.parent/'PP-HARDWARE-FIXTURE').write_text('isolated firmware board acceptance')
    freeze.write(root/'fixture.json',dict(device='PIC32CM5164JH01048',serial='EXACT',scenario='peripheral-matrix',qualification_freeze_required=True))
    monkeypatch.setattr(sys,'argv',['runner','--code',str(tmp_path/'Code.exe'),'--workspace',str(root),'--device','PIC32CM5164JH01048','--serial','EXACT','--suite','peripherals','--report',str(tmp_path/'out.json')])
    monkeypatch.setattr(runner.subprocess,'Popen',lambda *a,**k:pytest.fail('Missing freeze must not open a host'))
    assert runner.main()==1
    result=freeze.read(tmp_path/'out.json')
    assert result['phase']=='qualification_freeze_preflight' and result['launch_started'] is False and result['physical_programming'] is False
    assert not list(tmp_path.glob('recovery-user-*'))

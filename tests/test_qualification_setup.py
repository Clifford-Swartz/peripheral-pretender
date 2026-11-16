import json
from pathlib import Path
import pytest
from scripts import check_qualification_setup as setup

def environment(tmp_path,monkeypatch):
    root=tmp_path/'repo';home=tmp_path/'user'
    def file(name,text=''):
        p=root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(text);return p
    for name in setup.SOURCE_FILES:file(name)
    file('devices/pic32cm5164jh01048.json','{}')
    file('tools/pp_web/boards/ev29g58a/board.json',json.dumps(dict(device='pic32cm5164jh01048',
        demo_elf='firmware/hello/build/test/hello.elf',qualification_facts='facts.json',qualification_mode_plan='modes.json')))
    for name in ('facts.json','modes.json'):file('tools/pp_web/boards/ev29g58a/'+name,'{}')
    file('acceptance/selftests/ev29g58a.json','{}')
    file('firmware/hello/boards/test/board.mk','DFP_DIR := TEST_DFP/1.0\n')
    for name in ('Microchip/TEST_DFP/1.0/include','ARM/CMSIS/6.1.0/CMSIS/Core/Include'):(home/'.mchp_packs'/name).mkdir(parents=True)
    for name in ('microchip.mplab-test','ms-vscode.cpptools-test'):(home/'.vscode/extensions'/name).mkdir(parents=True)
    for name in ('vscode/out/extension.js','vscode/out/agent/firmware.js','vscode/hardware-worker/firmware_simulation.py'):file(name)
    file('vscode/engine/python/python.exe')
    code=file('Code.exe')
    msys=tmp_path/'msys2';monkeypatch.setenv('MSYS2_ROOT',str(msys))
    for name in ('sh','mkdir','grep'):
        p=msys/'usr/bin'/(name+'.exe');p.parent.mkdir(parents=True,exist_ok=True);p.write_text('')
    monkeypatch.setattr(setup,'executable',lambda name,extra=():str(root/'bin'/name))
    monkeypatch.setattr(setup.importlib.util,'find_spec',lambda name:object())
    from tools.pp_renode import run,assembly,native_contract
    monkeypatch.setattr(run,'find_renode',lambda:root/'Renode.exe')
    monkeypatch.setattr(assembly,'find',lambda _:root/'models.dll')
    monkeypatch.setattr(native_contract,'artifact',lambda *args:dict(contract=2,path=str(root/'native.so')))
    return root,home,code

def test_complete_prerequisites_never_claim_hardware_or_credentials_verified(tmp_path,monkeypatch):
    root,home,code=environment(tmp_path,monkeypatch)
    r=setup.check('ev29g58a',2,code,root=root,home=home)
    assert r['software_prerequisites_available'] and all(r['groups'].values())
    assert r['hardware_tested'] is False and r['credentials_checked'] is False
    assert r['development_settings']['peripheralPretender.engineRoot']==str(root.resolve())

@pytest.mark.parametrize('missing',['scripts/prepare_board_goal.py','acceptance/selftests/ev29g58a.json',
    'vscode/out/extension.js','vscode/hardware-worker/firmware_simulation.py','vscode/engine/python/python.exe'])
def test_incomplete_checkout_or_build_has_actionable_failure(tmp_path,monkeypatch,missing):
    root,home,code=environment(tmp_path,monkeypatch);(root/missing).unlink()
    r=setup.check('ev29g58a',2,code,root=root,home=home)
    assert not r['software_prerequisites_available']
    assert all(c['next_action'] for c in r['checks'] if not c['ok'])

def test_missing_renode_is_reported_without_trying_hardware(tmp_path,monkeypatch):
    root,home,code=environment(tmp_path,monkeypatch)
    from tools.pp_renode import run
    def missing():raise run.RenodeNotFound('runtime missing')
    monkeypatch.setattr(run,'find_renode',missing)
    r=setup.check('ev29g58a',2,code,root=root,home=home)
    assert not r['groups']['simulation'] and r['runtime_error']=='runtime missing' and not r['hardware_tested']

def test_missing_native_c0_contract_is_a_real_gap(tmp_path,monkeypatch):
    root,home,code=environment(tmp_path,monkeypatch)
    from tools.pp_renode import native_contract
    def missing(*_):raise FileNotFoundError('contract missing')
    monkeypatch.setattr(native_contract,'artifact',missing)
    r=setup.check('ev29g58a',2,code,root=root,home=home)
    assert not r['groups']['simulation'] and r['native_contract'] is None

def test_missing_python_dependencies_do_not_pass_setup(tmp_path,monkeypatch):
    root,home,code=environment(tmp_path,monkeypatch);monkeypatch.setattr(setup.importlib.util,'find_spec',lambda _:None)
    assert not setup.check('ev29g58a',2,code,root=root,home=home)['groups']['python']

@pytest.mark.parametrize('name',['sh','mkdir','grep'])
def test_missing_msys_shell_utilities_do_not_pass_setup(tmp_path,monkeypatch,name):
    root,home,code=environment(tmp_path,monkeypatch)
    (tmp_path/'msys2/usr/bin'/(name+'.exe')).unlink()
    r=setup.check('ev29g58a',2,code,root=root,home=home)
    assert not r['groups']['build']
    assert [c['name'] for c in r['checks'] if not c['ok']]==['MSYS2 '+name]

def test_explicit_vendor_pack_root_cannot_borrow_home_headers(tmp_path,monkeypatch):
    root,home,code=environment(tmp_path,monkeypatch);empty=tmp_path/'isolated-packs'
    r=setup.check('ev29g58a',2,code,root=root,home=home,packs_dir=empty)
    assert not r['groups']['build']
    assert {c['name'] for c in r['checks'] if not c['ok']}=={'pinned DFP headers','pinned CMSIS headers'}

@pytest.mark.parametrize('board,revision',[('../ev29g58a',2),('ev29g58a',True),('ev29g58a',16),('ev29g58a',-1)])
def test_invalid_board_or_revision_cannot_resolve_paths(tmp_path,board,revision):
    with pytest.raises(ValueError):setup.check(board,revision,root=tmp_path)

import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_board_chat_factory_saves_confirmed_revision_and_pack_root(tmp_path, monkeypatch):
    from scripts.prepare_firmware_board_fixture import main
    msys=tmp_path/'msys'
    for name in ['ucrt64/bin/mingw32-make.exe','usr/bin/sh.exe']:
        path=msys/name;path.parent.mkdir(parents=True,exist_ok=True);path.touch()
    monkeypatch.setenv('MSYS2_ROOT',str(msys))
    workspace=tmp_path/'board/p';packs=tmp_path/'vendor packs'
    monkeypatch.setattr(sys,'argv',['prepare',str(workspace),'--board','ev29g58a','--serial','no-hardware',
        '--revision','2','--packs-dir',str(packs),'--fault','--save-recipe'])
    main()
    fixture=json.loads((workspace/'fixture.json').read_text())
    tasks=json.loads((workspace/'.vscode/tasks.json').read_text())['tasks']
    assert fixture['observed_revision']==2 and fixture['vendor_packs_root']==str(packs.resolve())
    assert tasks[0]['args'].count('PACKS='+packs.resolve().as_posix())==1
    assert 'BLINK_COUNT             2U' in (workspace/'src/main.c').read_text()
    assert fixture['expected_lines']==['led0: blink 3/3']
    recipe=json.loads((workspace/'.pp/firmware-test.json').read_text())
    assert recipe['simulation']['revision']==2 and recipe['simulation']['engine']=='renode'
    assert recipe['serial']['expected_lines']==fixture['expected_lines']
    assert recipe['target']['serial']=='no-hardware' and recipe['debug_expressions']==['failures']
    assert 'revision supplied at preparation: 2' in (workspace/'README.md').read_text()


def test_board_chat_factory_refuses_unknown_revision_before_copy(tmp_path,monkeypatch):
    from scripts.prepare_firmware_board_fixture import main
    workspace=tmp_path/'invalid'
    monkeypatch.setattr(sys,'argv',['prepare',str(workspace),'--board','ev29g58a','--serial','no-hardware','--revision','15'])
    with pytest.raises(SystemExit):main()
    assert not workspace.exists()


def test_explicit_vendor_pack_root_is_saved_in_all_build_tasks(tmp_path):
    workspace=tmp_path/'workspace';packs=tmp_path/'vendor packs'
    result=subprocess.run([sys.executable,str(ROOT/'scripts/prepare_firmware_peripheral_fixture.py'),str(workspace),
        '--board','ev29g58a','--serial','no-hardware','--revision','2','--packs-dir',str(packs)],cwd=ROOT,capture_output=True,text=True,timeout=60)
    assert result.returncode==0,result.stderr
    fixture=json.loads((workspace/'fixture.json').read_text())
    assert fixture['vendor_packs_root']==str(packs.resolve())
    expected='PACKS='+packs.resolve().as_posix()
    assert fixture['build_command'].count(expected)==1
    tasks=json.loads((workspace/'.vscode/tasks.json').read_text())['tasks']
    assert len(tasks)==37 and all(t['args'].count(expected)==1 for t in tasks)
    assert all(t['options']['env']==fixture['build_environment'] for t in tasks)
    import os
    msys=Path(os.environ.get('MSYS2_ROOT','C:/msys64')).resolve()
    assert fixture['build_environment']['PATH'].split(';')[:2]==[str(msys/'ucrt64/bin'),str(msys/'usr/bin')]


@pytest.mark.parametrize('field,value',[('serial_max_bytes',None),('serial_max_bytes',True),('serial_max_bytes',1023),('serial_max_bytes',262145),('uart_comparison',None),('uart_comparison','exact')])
def test_invalid_observation_policy_is_rejected_before_workspace_creation(tmp_path,monkeypatch,field,value):
    from scripts.prepare_firmware_peripheral_fixture import main
    manifest=ROOT/'acceptance/selftests/ev29g58a.json'
    spec=json.loads(manifest.read_text())
    next(c for c in spec['characterization_cases'] if c['id']=='nvmwidth')[field]=value
    original=Path.read_text
    def read(path,*args,**kwargs):
        return json.dumps(spec) if path==manifest else original(path,*args,**kwargs)
    monkeypatch.setattr(Path,'read_text',read)
    workspace=tmp_path/'invalid'
    monkeypatch.setattr(sys,'argv',['prepare',str(workspace),'--board','ev29g58a','--serial','test-only','--revision','2','--include-characterization'])
    with pytest.raises(SystemExit) as error:main()
    assert error.value.code==2 and not workspace.exists()


@pytest.mark.parametrize('profile',['observed-nominal','published-max'])
def test_nvm_timing_profile_is_saved_in_every_recipe_and_requires_exact_c0(tmp_path,profile):
    workspace=tmp_path/'scenario'
    command=[sys.executable,str(ROOT/'scripts/prepare_firmware_peripheral_fixture.py'),str(workspace),
        '--board','ev29g58a','--serial','no-hardware','--revision','2','--nvm-timing-profile',profile]
    result=subprocess.run(command,cwd=ROOT,capture_output=True,text=True,timeout=60)
    assert result.returncode==0,result.stderr
    suite=json.loads((workspace/'.pp/peripheral-suite.json').read_text())
    for case in suite['cases']:
        recipe=json.loads((workspace/case['config_path']).read_text())
        assert recipe['simulation']['nvm_timing_profile']==profile
    assert json.loads((workspace/'fixture.json').read_text())['simulation_nvm_timing_profile']==profile
    for revision in ['1','0']:
        changed=command.copy();changed[2]=str(tmp_path/('invalid'+revision));changed[changed.index('--revision')+1]=revision
        rejected=subprocess.run(changed,cwd=ROOT,capture_output=True,text=True,timeout=60)
        assert rejected.returncode!=0 and 'exact PIC32CM5164JH01048 revision 2' in rejected.stderr
        assert not Path(changed[2]).exists()


@pytest.mark.parametrize("revision,characterization,count", [(None,False,7),(1,False,7),(2,False,37),(2,True,56)])
def test_factory_records_revision_and_only_selects_reviewed_cases(tmp_path,revision,characterization,count):
    workspace=tmp_path/"workspace"
    command=[sys.executable,str(ROOT/"scripts/prepare_firmware_peripheral_fixture.py"),str(workspace),
             "--board","ev29g58a","--serial","test-only-no-hardware"]
    if revision is not None:command += ["--revision",str(revision)]
    if characterization:command += ["--include-characterization"]
    result=subprocess.run(command,cwd=ROOT,capture_output=True,text=True,timeout=60)
    assert result.returncode==0,result.stderr
    suite=json.loads((workspace/".pp/peripheral-suite.json").read_text())
    assert len(suite["cases"])==count
    assert ("nvmecc" in {c["id"] for c in suite["cases"]}) == (revision==2)
    assert ("canloop" in {c["id"] for c in suite["cases"]}) == (revision==2)
    assert ("spiloop" in {c["id"] for c in suite["cases"]}) == (revision==2)
    assert ("icmhash" in {c["id"] for c in suite["cases"]}) == (revision==2)
    assert ("icmctrl" in {c["id"] for c in suite["cases"]}) == (revision==2)
    assert ("nvmscan" in {c["id"] for c in suite["cases"]}) == characterization
    assert ("nvmmain" in {c["id"] for c in suite["cases"]}) == characterization
    assert ("tcrst" in {c["id"] for c in suite["cases"]}) == characterization
    assert ("nvmref" in {c["id"] for c in suite["cases"]}) == characterization
    assert ("nvmhist" in {c["id"] for c in suite["cases"]}) == characterization
    assert ("nvmread" in {c["id"] for c in suite["cases"]}) == characterization
    assert ("nvmready" in {c["id"] for c in suite["cases"]}) == characterization
    assert ("nvmrobust" in {c["id"] for c in suite["cases"]}) == characterization
    assert ("nvmempty" in {c["id"] for c in suite["cases"]}) == characterization
    assert ("nvmwidth" in {c["id"] for c in suite["cases"]}) == characterization
    assert ("corealign" in {c["id"] for c in suite["cases"]}) == characterization
    assert ("nvmbusy" in {c["id"] for c in suite["cases"]}) == characterization
    assert ("nvmirq" in {c["id"] for c in suite["cases"]}) == characterization
    assert ("nvmeccirq" in {c["id"] for c in suite["cases"]}) == characterization
    assert ("nvmmainirq" in {c["id"] for c in suite["cases"]}) == characterization
    if characterization:
        width=json.loads((workspace/'.pp/nvmwidth.firmware-test.json').read_text())
        assert width['serial']['max_bytes']==262144
        assert width['comparison']=={'uart':'normalized-bytes'}
        assert 'serial_max_bytes' not in next(c for c in suite['cases'] if c['id']=='nvmwidth')
        assert 'uart_comparison' not in next(c for c in suite['cases'] if c['id']=='nvmwidth')
        recipe=json.loads((workspace/'.pp/nvmmain.firmware-test.json').read_text())
        assert "nvmmain: observations complete; nominal agreement not checked" in recipe['serial']['expected_lines']
        assert (workspace/'tests/nvmmain.c').is_file()
        recipe=json.loads((workspace/'.pp/nvmready.firmware-test.json').read_text())
        assert "nvmready: observations complete; nominal agreement not checked" in recipe['serial']['expected_lines']
        assert (workspace/'tests/nvmready.c').is_file()
        recipe=json.loads((workspace/'.pp/nvmrobust.firmware-test.json').read_text())
        assert 'nvmrobust: observations complete; nominal agreement not checked' in recipe['serial']['expected_lines']
        assert (workspace/'tests/nvmrobust.c').is_file()
    assert json.loads((workspace/"fixture.json").read_text())["characterization_included"] == characterization
    gpio=json.loads((workspace/'.pp/gpio-test-route.json').read_text())
    assert gpio['pad']=='PA04' and gpio['extint']==4 and not gpio['board_connections']
    if revision==2:
        plan=json.loads((workspace/'.pp/spi-loopback-plan.json').read_text())
        assert len(plan['routes'])==6 and (workspace/'src/pp_spi_plan.h').is_file()
        assert not plan['routes'][1]['clock_muxed'] and plan['routes'][1]['vcom_repurpose']
        assert all('fixture_generator' not in c for c in suite['cases'])
        assert (workspace/'src/pp_adcseq_plan.h').exists()
        icm=json.loads((workspace/'.pp/icm-hash-plan.json').read_text())
        icm_recipe=json.loads((workspace/'.pp/icmhash.firmware-test.json').read_text())
        assert icm['binding']['pac_id']==89 and len(icm['vectors'])==9
        assert (workspace/'src/pp_icm_plan.h').is_file() and icm['expected_line'] in icm_recipe['serial']['expected_lines']
        ctrl=json.loads((workspace/'.pp/icmctrl.firmware-test.json').read_text())
        assert icm['expected_line'] in ctrl['serial']['expected_lines']
        assert 'icmctrl: 45 digest policies, 12 mixed lists, 48 flag and six IRQ controls checked' in ctrl['serial']['expected_lines']
        if revision==2:
            adc=json.loads((workspace/'.pp/adcseq-plan.json').read_text())
            recipe=json.loads((workspace/'.pp/adcseq.firmware-test.json').read_text())
            assert adc['events']['adc0_resrdy']==68 and adc['dma_triggers']['ADC0']==42
            assert adc['expected_line'] in recipe['serial']['expected_lines']
        if revision==2:
            identity=json.loads((workspace/'.pp/device-identity-plan.json').read_text())
            recipe=json.loads((workspace/'.pp/wdt.firmware-test.json').read_text())
            assert (workspace/'src/pp_device_plan.h').is_file()
            assert identity['did_expected']==0x11060202
            assert identity['expected_line'] in recipe['serial']['expected_lines']
        if revision==2:
            clock=json.loads((workspace/'.pp/internal-frequency-plan.json').read_text())
            recipe=json.loads((workspace/'.pp/freqmint.firmware-test.json').read_text())
            assert (workspace/'src/pp_freqm_plan.h').is_file()
            assert clock['clocks']['measurement']==3 and clock['clocks']['reference']==4
            assert clock['expected_line'] in recipe['serial']['expected_lines']
        if revision==2:
            ram=json.loads((workspace/'.pp/sram-ecc-plan.json').read_text())
            recipe=json.loads((workspace/'.pp/ramecc.firmware-test.json').read_text())
            assert ram['memory']['base']==0x20000000 and ram['memory']['size']==65536
            assert ram['expected_line'] in recipe['serial']['expected_lines']
        if revision==2:
            masters=json.loads((workspace/'.pp/sram-master-plan.json').read_text())
            recipe=json.loads((workspace/'.pp/rammasters.firmware-test.json').read_text())
            assert masters['bindings']['DMAC']['params']['CH_NUM']=='12'
            assert masters['expected_line'] in recipe['serial']['expected_lines']
        if revision==2:
            analog=json.loads((workspace/'.pp/analog-logic-plan.json').read_text())
            recipe=json.loads((workspace/'.pp/aclogic.firmware-test.json').read_text())
            assert [p['pad'] for p in analog['outputs']]==['PA07','PA11','PA25']
            assert analog['expected_line'] in recipe['serial']['expected_lines']
            assert analog['named_dac_start']['index']==36
            pins=json.loads((workspace/'.pp/ac-pin-plan.json').read_text())
            recipe=json.loads((workspace/'.pp/ac.firmware-test.json').read_text())
            assert pins['cmp0']['pad']=='PA12' and pins['event_output']['pad']=='PA10'
            assert pins['expected_line'] in recipe['serial']['expected_lines']
        if revision==2:
            ccl=json.loads((workspace/'.pp/ccl-extended-plan.json').read_text())
            recipe=json.loads((workspace/'.pp/cclevent.firmware-test.json').read_text())
            assert ccl['bus_gates']['TC7']['register']=='APBDMASK'
            assert ccl['source_monitor']['pad']=='PA02'
            assert ccl['expected_line'] in recipe['serial']['expected_lines']
    else:
        assert not (workspace/'src/pp_spi_plan.h').exists()
    for case in suite["cases"]:
        recipe=json.loads((workspace/case["config_path"]).read_text())
        assert ('max_bytes' in recipe['serial']) == (case['id'] in {'nvmwidth','nvmeccirq','nvmmainirq','nvmhist','cclserial'})
        if case['id'] in {'nvmeccirq','nvmmainirq'}:
            assert recipe['serial']['max_bytes']==262144 and recipe['comparison']=={'uart':'normalized-bytes'}
        assert recipe["simulation"].get("revision")==revision
        assert "execution" not in recipe["simulation"]
        assert "revisions" not in case
        if case['id'] in ['eic','evsys']:
            assert gpio['expected_line'] in recipe['serial']['expected_lines']
    assert any(g["kind"]=="revision_requirement" for g in suite["gaps"]) == (revision!=2)


def test_unknown_revision_is_refused_before_creating_workspace(tmp_path):
    workspace=tmp_path/"workspace"
    result=subprocess.run([sys.executable,str(ROOT/"scripts/prepare_firmware_peripheral_fixture.py"),str(workspace),
        "--board","ev29g58a","--serial","test-only-no-hardware","--revision","0"],cwd=ROOT,capture_output=True,text=True,timeout=30)
    assert result.returncode!=0
    assert not workspace.exists()


def test_explicit_execution_is_saved_in_every_recipe(tmp_path):
    workspace=tmp_path/'workspace'
    result=subprocess.run([sys.executable,str(ROOT/'scripts/prepare_firmware_peripheral_fixture.py'),str(workspace),
        '--board','ev29g58a','--serial','test-only-no-hardware','--revision','2','--mips','48','--max-block-size','1'],cwd=ROOT,capture_output=True,text=True,timeout=60)
    assert result.returncode==0,result.stderr
    expected=dict(mips=48,max_block_size=1)
    assert json.loads((workspace/'fixture.json').read_text())['simulation_execution']==expected
    suite=json.loads((workspace/'.pp/peripheral-suite.json').read_text())
    for case in suite['cases']:
        assert json.loads((workspace/case['config_path']).read_text())['simulation']['execution']==expected


@pytest.mark.parametrize('options', [['--mips','48'],['--max-block-size','1'],['--mips','0','--max-block-size','1'],['--mips','48','--max-block-size','2048']])
def test_invalid_execution_is_refused_before_creating_workspace(tmp_path,options):
    workspace=tmp_path/'workspace'
    result=subprocess.run([sys.executable,str(ROOT/'scripts/prepare_firmware_peripheral_fixture.py'),str(workspace),
        '--board','ev29g58a','--serial','test-only-no-hardware',*options],cwd=ROOT,capture_output=True,text=True,timeout=60)
    assert result.returncode!=0
    assert not workspace.exists()


def test_resume_fixture_preserves_exact_target_and_execution(tmp_path):
    workspace=tmp_path/'workspace'
    result=subprocess.run([sys.executable,str(ROOT/'scripts/prepare_firmware_resume_fixture.py'),str(workspace),
        '--board','ev29g58a','--serial','test-only-no-hardware','--revision','2','--mips','48','--max-block-size','1'],cwd=ROOT,capture_output=True,text=True,timeout=60)
    assert result.returncode==0,result.stderr
    fixture=json.loads((workspace/'fixture.json').read_text())
    suite=json.loads((workspace/'.pp/peripheral-suite.json').read_text())
    assert [c['id'] for c in suite['cases']]==['tc','matrixwait']
    assert fixture['matrix_resume_acceptance']['cancel_case']=='matrixwait'
    assert '#define PP_CANCEL_WAIT 1' in (workspace/'tests/matrixwait.c').read_text()
    recipes=[json.loads((workspace/c['config_path']).read_text()) for c in suite['cases']]
    assert recipes[0]['target']==recipes[1]['target']
    assert recipes[0]['simulation']==recipes[1]['simulation']
    assert recipes[0]['simulation']['execution']==dict(mips=48,max_block_size=1)
    assert 'workflow control'==suite['cases'][1]['peripheral']


def test_opt_in_board_workflows_keep_phase_expectations_in_recipe(tmp_path):
    workspace=tmp_path/'workspace'
    result=subprocess.run([sys.executable,str(ROOT/'scripts/prepare_firmware_peripheral_fixture.py'),str(workspace),
        '--board','ev29g58a','--serial','test-only-no-hardware','--revision','2','--include-workflows'],cwd=ROOT,capture_output=True,text=True,timeout=60)
    assert result.returncode==0,result.stderr
    fixture=json.loads((workspace/'fixture.json').read_text())
    suite=json.loads((workspace/'.pp/peripheral-suite.json').read_text())
    assert fixture['workflows_included'] is True
    assert len(suite['cases'])==39
    probe=next(c for c in suite['cases'] if c['id']=='debugprobe')
    probe_recipe=json.loads((workspace/probe['config_path']).read_text())
    assert probe_recipe['serial']['expected_lines'][1:]==['debugprobe: six deterministic visits','debugprobe: visits and writes complete']
    assert 'expected_lines' not in probe
    case=next(c for c in suite['cases'] if c['id']=='boardboot')
    assert 'expected_lines' not in case
    recipe=json.loads((workspace/case['config_path']).read_text())
    assert recipe['serial']['expected_lines'][1:]==['boardboot: initial boot','boardboot: after system reset','boardboot: reset and LED readback complete']
    assert recipe['target']['serial']=='test-only-no-hardware'
    assert recipe['simulation']['revision']==2


@pytest.mark.parametrize('revision',[None,1])
def test_workflow_case_requires_its_explicit_reviewed_revision(tmp_path,revision):
    workspace=tmp_path/'workspace'
    options=[] if revision is None else ['--revision',str(revision)]
    result=subprocess.run([sys.executable,str(ROOT/'scripts/prepare_firmware_peripheral_fixture.py'),str(workspace),
        '--board','ev29g58a','--serial','test-only-no-hardware','--include-workflows',*options],cwd=ROOT,capture_output=True,text=True,timeout=60)
    assert result.returncode==0,result.stderr
    suite=json.loads((workspace/'.pp/peripheral-suite.json').read_text())
    for name in ['boardboot','debugprobe']:
        assert not any(c['id']==name for c in suite['cases'])
        assert any(g['kind']=='revision_requirement' and name in g['detail'] for g in suite['gaps'])

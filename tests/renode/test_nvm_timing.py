"""NVM stress scenarios must stay explicit, scoped and distinct from silicon parity."""
import importlib
from types import SimpleNamespace

import pytest

from tools.pp_renode.nvm_timing import profile, NOMINAL_NS, MAXIMUM_NS
from tools.pp_renode.platform import generate


@pytest.mark.parametrize('name', [None, '', True, 2, {}, 'custom', 'published-max\n'])
def test_unknown_profiles_are_refused(name):
    with pytest.raises(ValueError): profile(name, 'pic32cm5164jh01048', 2)


@pytest.mark.parametrize('device,revision', [('pic32cm5164jh01048',None),('pic32cm5164jh01048',1),
    ('pic32cm5164jh01048',True),('pic32cm5164jh01100',2),('pic32cm1216mc00048',2),('avr64ea48',2)])
def test_scenarios_never_bleed_into_other_parts_or_revisions(device,revision):
    with pytest.raises(ValueError,match='exact'): profile('published-max', device, revision)


def test_profiles_retain_source_conditions_and_do_not_share_mutable_values():
    nominal=profile('observed-nominal','PIC32CM5164JH01048',2)
    stress=profile('published-max','pic32cm5164jh01048',2)
    assert nominal['commands_ns']==NOMINAL_NS and not nominal['is_stress_scenario']
    assert stress['commands_ns']==MAXIMUM_NS and stress['is_stress_scenario']
    assert stress['commands_ns']['eraseTimeNs']==10500000 and stress['commands_ns']['writeTimeNs']==2500000
    assert 'simulation' in stress['source']['qualification'] and '3.3 V' in stress['source']['conditions']
    stress['commands_ns']['writeTimeNs']=1
    assert profile('published-max','pic32cm5164jh01048',2)['commands_ns']['writeTimeNs']==2500000


def test_old_contract_remains_available_for_historical_analysis_only():
    old=profile('observed-nominal','pic32cm5164jh01048',2,contract='pp-nvm-timing-v1')
    current=profile('observed-nominal','pic32cm5164jh01048',2)
    assert old['contract']=='pp-nvm-timing-v1' and 'mainEmptyWriteTimeNs' not in old['commands_ns']
    assert current['contract']=='pp-nvm-timing-v2' and current['commands_ns']['mainEmptyWriteTimeNs']==23750
    assert profile('published-max','pic32cm5164jh01048',2)['commands_ns']['mainEmptyWriteTimeNs']==2500000
    with pytest.raises(ValueError,match='contract'):profile('published-max','pic32cm5164jh01048',2,contract='unknown')


def test_default_platform_is_identical_to_explicit_nominal_and_stress_is_opt_in(tmp_path):
    default=generate('ev29g58a',tmp_path,revision=2);before=default.repl.read_bytes()
    assert default.nvm_timing is None
    nominal=generate('ev29g58a',tmp_path,revision=2,nvm_timing_profile='observed-nominal')
    assert nominal.repl.read_bytes()==before
    stress=generate('ev29g58a',tmp_path,revision=2,nvm_timing_profile='published-max')
    assert stress.repl.read_bytes()!=before
    for key,value in MAXIMUM_NS.items():assert f'    {key}: {value}' in stress.repl.read_text()
    # Resetting the option regenerates the original platform; there is no global toggle.
    assert generate('ev29g58a',tmp_path,revision=2).repl.read_bytes()==before


@pytest.mark.parametrize('board,revision',[('ev29g58a',None),('ev29g58a',1),('ev81x90a',2),('ev15n46a',None),('ev66e56a',None)])
def test_invalid_target_is_rejected_before_creating_a_platform(tmp_path,board,revision):
    folder=tmp_path/'not-created'
    with pytest.raises(ValueError,match='exact'):generate(board,folder,revision=revision,nvm_timing_profile='published-max')
    assert not folder.exists()


def test_invalid_run_is_rejected_before_starting_renode(tmp_path,monkeypatch):
    module=importlib.import_module('tools.pp_renode.run')
    import tools.pp_renode.host as hosts
    def forbidden():raise AssertionError('No host may start for an invalid scenario')
    monkeypatch.setattr(hosts,'Host',forbidden)
    with pytest.raises(ValueError,match='exact'):
        module.run(tmp_path/'never-opened.elf','ev15n46a',nvm_timing_profile='published-max')


@pytest.mark.parametrize('failure',[None,'changed','load'])
def test_receipt_requires_successful_load_and_unchanged_platform(tmp_path,monkeypatch,failure):
    module=importlib.import_module('tools.pp_renode.run');repl=tmp_path/'board.repl';repl.write_text('fixed constructor timings')
    selected=profile('published-max','pic32cm5164jh01048',2)
    monkeypatch.setattr(module,'generate',lambda *a,**k:SimpleNamespace(console='uart0',port='port',repl=repl,setup=[],load=lambda elf:[],nvm_timing=selected))
    class Host:
        ended=False
        def begin(self,path):path.write_text('')
        def end(self):self.ended=True
        def execute(self,command,*args):
            if command.startswith('machine LoadPlatformDescription') and failure=='load':return 'There was an error executing command'
            if command.startswith('emulation RunFor') and failure=='changed':repl.write_text('changed')
            return ''
    host=Host()
    if failure:
        with pytest.raises(ValueError,match='configuration changed' if failure=='changed' else 'not loaded'):module._run_shared(host,tmp_path/'fw.elf','test',.001,2,mips=None)
    else:
        receipt=module._run_shared(host,tmp_path/'fw.elf','test',.001,2,mips=None).nvm_timing
        assert receipt['configuration_verified'] and receipt['profile']==selected
        assert len(receipt['platform_sha256'])==64
    assert host.ended

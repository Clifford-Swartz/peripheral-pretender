from pathlib import Path
import json
import pytest
from tools.pp.ccl_fixture import ccl_logic_plan,write_ccl_logic_header
ROOT=Path(__file__).resolve().parents[1]


def test_independent_internal_inputs_and_only_unloaded_outputs(tmp_path):
    p=ccl_logic_plan('ev29g58a',2,ROOT)
    assert [s['tc'] for s in p['stimuli']]==[0,1,2,3]
    assert [s['alttc'] for s in p['stimuli']]==[1,2,3,4]
    assert [s['tcc'] for s in p['stimuli']]==[0,1,2,0]
    assert [s['tcc_cc'] for s in p['stimuli']]==[2,0,0,2]
    assert {o['pad'] for o in p['outputs']}=={'PA07','PA11','PA25'}
    assert p['lut_observers']==[0,1,2,2]
    assert not any(n in p['bindings'] for n in ['TC5','TC6','TC7','EIC','EVSYS'])
    f=tmp_path/'plan.h';write_ccl_logic_header(p,f)
    assert 'CCL_LUT_NUM == 4' in f.read_text() and 'TCC2_GCLK_ID == 29' in f.read_text()
    assert 'TC7_REGS' not in f.read_text()


@pytest.mark.parametrize('revision',[None,0,1,3])
def test_unreviewed_revision_is_refused(revision):
    with pytest.raises(ValueError):ccl_logic_plan('ev29g58a',revision,ROOT)


def test_missing_tcc_geometry_and_source_review_are_refused(monkeypatch):
    from tools.pp import ccl_fixture
    original=ccl_fixture.load_modes
    def altered(*args):
        p=original(*args);p['plans']['TCC2']['peripheral_binding']['params']['CC_NUM']='3';return p
    monkeypatch.setattr(ccl_fixture,'load_modes',altered)
    with pytest.raises(ValueError,match='repeat/channel'):ccl_logic_plan('ev29g58a',2,ROOT)


def test_missing_safe_output_does_not_choose_loaded_pad(monkeypatch):
    from tools.pp import ccl_fixture
    original=ccl_fixture.load_facts
    def altered(*args):
        p=original(*args);p['unloaded_edge_gpio_candidates']=[];return p
    monkeypatch.setattr(ccl_fixture,'load_facts',altered)
    with pytest.raises(ValueError,match='unloaded'):ccl_logic_plan('ev29g58a',2,ROOT)

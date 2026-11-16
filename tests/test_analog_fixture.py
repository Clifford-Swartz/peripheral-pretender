"""Reject unsupported analog/logic stimulus before workspace/hardware access."""
from copy import deepcopy
from pathlib import Path
import pytest
from tools.pp import analog_fixture as af
ROOT=Path(__file__).resolve().parents[1]

def test_exact_internal_routes_use_free_pads_and_never_ptc_user(tmp_path):
    p=af.analog_logic_plan('ev29g58a',2,ROOT)
    assert [o['pad'] for o in p['outputs']]==['PA07','PA11','PA25']
    assert p['lut_observers']==[0,1,2,2] and p['lut3_observer']['next_lut']==3
    assert p['named_dac_start']['index']==36
    assert p['excluded_dac_users']==[dict(index=37,name='PTC_STCONV',instance='DAC')]
    assert p['bindings']['AC']['params']['NUM_CMP']=='4' and p['identity']['did_expected']==0x11060202
    h=tmp_path/'plan.h';af.write_analog_logic_header(p,h)
    assert '_Static_assert(DAC_BASE_ADDRESS == 0x42005000U' in h.read_text()
    assert '_Static_assert(AC_GCLK_ID == 42' in h.read_text()
    assert p['expected_line'] in h.read_text()

@pytest.mark.parametrize('revision',[None,1,True])
def test_other_revision_cannot_inherit_analog_review(revision):
    with pytest.raises(ValueError,match='exact-revision'):af.analog_logic_plan('ev29g58a',revision,ROOT)

def test_other_board_needs_its_own_reviews_and_facts():
    with pytest.raises(ValueError,match='exact-revision'):af.analog_logic_plan('ev15n46a',2,ROOT)

@pytest.mark.parametrize('missing',['AC','DAC','CCL'])
def test_unreviewed_ip_is_not_silently_assumed(monkeypatch,missing):
    review=deepcopy(af.load_modes('ev29g58a',2,ROOT));review['plans'].pop(missing)
    monkeypatch.setattr(af,'load_modes',lambda *a:review)
    with pytest.raises(ValueError,match='compatible'):af.analog_logic_plan('ev29g58a',2,ROOT)

@pytest.mark.parametrize('defect',['comparators','luts','start','bus'])
def test_binding_changes_require_probe_adaptation(monkeypatch,defect):
    review=deepcopy(af.load_modes('ev29g58a',2,ROOT))
    if defect=='comparators':review['plans']['AC']['peripheral_binding']['params']['NUM_CMP']='2'
    if defect=='luts':review['plans']['CCL']['peripheral_binding']['params']['LUT_NUM']='2'
    if defect=='start':next(e for e in review['plans']['DAC']['peripheral_binding']['events']['users'] if e['name']=='DAC_START')['name']='PTC_STCONV'
    if defect=='bus':review['plans']['DAC']['peripheral_binding']['bus']='HPB1'
    monkeypatch.setattr(af,'load_modes',lambda *a:review)
    with pytest.raises(ValueError):af.analog_logic_plan('ev29g58a',2,ROOT)

def test_no_unloaded_observer_is_a_real_fixture_requirement(monkeypatch):
    facts=deepcopy(af.load_facts('ev29g58a',ROOT));facts['unloaded_edge_gpio_candidates'].remove('PA07')
    monkeypatch.setattr(af,'load_facts',lambda *a:facts)
    with pytest.raises(ValueError,match='unloaded observation'):af.analog_logic_plan('ev29g58a',2,ROOT)

def test_ac_legacy_probe_routes_leave_lin_and_loaded_pins_alone(tmp_path):
    p=af.ac_pin_plan('ev29g58a',2,ROOT)
    assert p['inputs']==['PA04','PA05'] and p['cmp0']['pad']=='PA12' and p['event_output']['pad']=='PA10'
    h=tmp_path/'ac.h';af.write_ac_pin_header(p,h)
    assert '#define PP_AC_CMP0_PIN 12U' in h.read_text() and p['expected_line'] in h.read_text()

@pytest.mark.parametrize('defect',['input','output'])
def test_ac_pin_fixture_refuses_loaded_stimulus_or_missing_output(monkeypatch,defect):
    facts=deepcopy(af.load_facts('ev29g58a',ROOT));facts['unloaded_edge_gpio_candidates'].remove('PA04' if defect=='input' else 'PA12')
    monkeypatch.setattr(af,'load_facts',lambda *a:facts)
    with pytest.raises(ValueError):af.ac_pin_plan('ev29g58a',2,ROOT)

def test_ac_pin_fixture_refuses_other_ip_semantics(monkeypatch):
    review=deepcopy(af.load_modes('ev29g58a',2,ROOT));review['plans']['AC']['peripheral_binding']['ip_version']='unknown'
    monkeypatch.setattr(af,'load_modes',lambda *a:review)
    with pytest.raises(ValueError,match='compatible reviewed IP'):af.ac_pin_plan('ev29g58a',2,ROOT)

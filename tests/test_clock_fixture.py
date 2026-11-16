"""Clock fixtures preserve core/VCOM and bind exact source-reviewed routes."""
from copy import deepcopy
from pathlib import Path

import pytest

from tools.pp import clock_fixture as cf

ROOT=Path(__file__).resolve().parents[1]


def test_exact_internal_routes_divider_limits_and_identity(tmp_path):
    p=cf.internal_freqm_plan('ev29g58a',2,ROOT)
    assert p['identity']['did_expected']==0x11060202
    assert p['clocks']['measurement']==3 and p['clocks']['reference']==4 and p['clocks']['pll_reference']==0
    assert p['generators']==dict(reference_generator=1,measurement_generator=2,pll_reference_generator=8,pll_measurement_generator=2)
    assert p['divider_bits']==[8,16,8,8,8,8,8,8,8]
    assert p['sources']==dict(OSC48M=6,FDPLL96M=7)
    assert p['freqm_apba_mask']==0x800 and p['generator_max_hz'][2]==96000000
    assert not p['policy']['external_xosc_test'] and not p['policy']['output_pins_enabled']
    header=tmp_path/'plan.h';cf.write_internal_freqm_header(p,header)
    assert '#define PLL_MSR_GEN 2U' in header.read_text() and '#define PP_FM_MSR_STALL 0U' in header.read_text()
    assert p['policy']['msr_channel_off_behavior']=='zero_done_observed' and p['policy']['stopped_signal_erratum_unresolved']


@pytest.mark.parametrize('revision',[None,1,True])
def test_unknown_or_other_revision_cannot_inherit_clock_review(revision):
    with pytest.raises(ValueError,match='exact-revision'):cf.internal_freqm_plan('ev29g58a',revision,ROOT)


@pytest.mark.parametrize('defect',['core','pins','external','width','limit','erratum','overlap'])
def test_unsafe_or_unreviewed_clock_policy_is_rejected(monkeypatch,defect):
    review=deepcopy(cf.load_modes('ev29g58a',2,ROOT));p=review['spec']['fixture_routes']['internal_freqm']
    if defect=='core':p['reference_generator']=0
    if defect=='pins':p['output_pins_enabled']=True
    if defect=='external':p['external_xosc_test']=True
    if defect=='width':p['divider_bits'][1]=8
    if defect=='limit':p['generator_max_hz'][2]=66000000
    if defect=='erratum':p['errata'].remove('2.6.3')
    if defect=='overlap':p['reference_generator']=2
    monkeypatch.setattr(cf,'load_modes',lambda *a:review)
    with pytest.raises(ValueError):cf.internal_freqm_plan('ev29g58a',2,ROOT)

from copy import deepcopy
from pathlib import Path
import pytest
from tools.pp import ccl_fixture as cf
from tools.pp.gpio_fixture import select_eic_pull_pin
ROOT=Path(__file__).resolve().parents[1]
HEADER=ROOT/'firmware/hello/boards/pic32cm_jh01_cnano/board.h'

def test_mixed_bus_clocks_and_exact_event_routes(tmp_path):
    p=cf.ccl_extended_plan('ev29g58a',2,ROOT,HEADER)
    assert p['bus_masks']==dict(APBAMASK=0x400,APBBMASK=1,APBCMASK=0x41F001,APBDMASK=0x1C)
    assert p['event_generator']['index']==20 and [u['index'] for u in p['event_users']]==[38,39,40,41]
    assert p['clock_channels']==[2,30,31,32,33,34,35,40]
    assert [o['pad'] for o in p['outputs']]==['PA07','PA11','PA25']
    assert p['source_monitor']['pad']=='PA02' and p['source_monitor']['user']['index']==1
    assert p['timer_waveform_observer']['pad']=='PA14' and p['timer_waveform_observer']['pmux']==4
    h=tmp_path/'plan.h';cf.write_ccl_extended_header(p,h)
    assert '_Static_assert(MCLK_APBDMASK_TC7_Msk == 0x10U' in h.read_text() and p['expected_line'] in h.read_text()
    assert '#define PP_CCL_EIC_CONFIG EIC_REGS->EIC_CONFIG0' in h.read_text()
    assert '#define PP_CCL_TC4_OBSERVER_PIN 14U' in h.read_text()

@pytest.mark.parametrize('revision',[None,1,True])
def test_unreviewed_revision_refused(revision):
    with pytest.raises(ValueError,match='exact-revision'):cf.ccl_extended_plan('ev29g58a',revision,ROOT,HEADER)

@pytest.mark.parametrize('missing',['TC5','TC6','TC7'])
def test_upper_timers_cannot_be_invented(monkeypatch,missing):
    review=deepcopy(cf.load_modes('ev29g58a',2,ROOT));review['plans'].pop(missing)
    monkeypatch.setattr(cf,'load_modes',lambda *a:review)
    with pytest.raises(ValueError,match='compatible'):cf.ccl_extended_plan('ev29g58a',2,ROOT,HEADER)

@pytest.mark.parametrize('defect',['bus','event','mode'])
def test_source_binding_drift_requires_adaptation(monkeypatch,defect):
    review=deepcopy(cf.load_modes('ev29g58a',2,ROOT))
    if defect=='bus':review['plans']['TC5']['peripheral_binding']['bus']='HPB2'
    if defect=='event':review['plans']['CCL']['peripheral_binding']['events']['users']=[]
    if defect=='mode':review['plans']['CCL']['modes']=[]
    monkeypatch.setattr(cf,'load_modes',lambda *a:review)
    with pytest.raises(ValueError):cf.ccl_extended_plan('ev29g58a',2,ROOT,HEADER)

def test_high_bank_route_and_observer_collision(tmp_path):
    gpio=select_eic_pull_pin('ev29g58a',HEADER,ROOT,'PA10')
    p=cf.ccl_extended_plan('ev29g58a',2,ROOT,HEADER,prepared_text=gpio['prepared_header'])
    assert p['gpio']['extint']==10 and p['event_generator']['index']==26
    h=tmp_path/'high.h';cf.write_ccl_extended_header(p,h)
    assert '#define PP_CCL_EIC_CONFIG EIC_REGS->EIC_CONFIG1' in h.read_text()
    gpio=select_eic_pull_pin('ev29g58a',HEADER,ROOT,'PA07')
    with pytest.raises(ValueError,match='observation output'):cf.ccl_extended_plan('ev29g58a',2,ROOT,HEADER,prepared_text=gpio['prepared_header'])


def test_optional_timer_pad_does_not_restrict_standard_event_source(tmp_path):
    gpio=select_eic_pull_pin('ev29g58a',HEADER,ROOT,'PA14')
    p=cf.ccl_extended_plan('ev29g58a',2,ROOT,HEADER,prepared_text=gpio['prepared_header'])
    assert p['timer_waveform_observer'] is None
    h=tmp_path/'plan.h';cf.write_ccl_extended_header(p,h)
    assert '#define PP_CCL_TC4_OBSERVER_PRESENT 0' in h.read_text() and 'PP_CCL_TC4_OBSERVER_PIN' not in h.read_text()
    with pytest.raises(ValueError,match='free TC4 WO0'):
        cf.ccl_extended_plan('ev29g58a',2,ROOT,HEADER,prepared_text=gpio['prepared_header'],require_timer_observer=True)

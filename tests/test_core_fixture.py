from copy import deepcopy
from pathlib import Path
import json
import pytest
from tools.pp import core_fixture as cf
ROOT=Path(__file__).resolve().parents[1]


def test_full_stack_memory_and_independent_irq_bindings(tmp_path):
    p=cf.core_mpu_plan('ev29g58a',2,ROOT)
    assert p['memory']==dict(FLASH=dict(base=0,size=524288,size_log2=19),DRAM=dict(base=0x20000000,size=65536,size_log2=16))
    assert p['irq']['low']['line']==31 and p['irq']['high']['line']==30 and p['identity']['did_expected']==0x11060202
    h=tmp_path/'core.h';cf.write_core_mpu_header(p,h);s=h.read_text()
    assert '#define PP_CORE_DRAM_LOG2 0x10U' in s and '_Static_assert(MPU_BASE == 0xe000ed90U' in s
    assert '#define PP_CORE_LOW_HANDLER ICM_Handler' in s and p['expected_line'] in s


@pytest.mark.parametrize('revision',[None,1,True])
def test_no_unknown_or_sibling_revision_inheritance(revision):
    with pytest.raises(ValueError,match='exact-revision'):cf.core_mpu_plan('ev29g58a',revision,ROOT)


@pytest.mark.parametrize('defect',['shared','same-vector','mpu-count','architecture','missing-core'])
def test_review_binding_drift_requires_adaptation(monkeypatch,defect):
    r=deepcopy(cf.load_modes('ev29g58a',2,ROOT))
    if defect=='shared':r['plans']['ICM']['peripheral_binding']['irq']['shared']=True
    if defect=='same-vector':r['plans']['ICM']['peripheral_binding']['irq']['line']=30
    if defect=='mpu-count':r['spec']['fixture_routes']['core_mpu']['mpu_regions']=16
    if defect=='architecture':r['spec']['fixture_routes']['core_mpu']['architecture']='armv7-m'
    if defect=='missing-core':r['plans'].pop('MPU')
    monkeypatch.setattr(cf,'load_modes',lambda *a:r)
    with pytest.raises(ValueError):cf.core_mpu_plan('ev29g58a',2,ROOT)


@pytest.mark.parametrize('defect',['sram-not-power-two','sram-misaligned','no-mpu','priority-width','cpuid'])
def test_unsafe_or_incompatible_descriptor_is_refused(monkeypatch,defect):
    original=json.loads
    def changed(text,*a,**kw):
        d=original(text,*a,**kw)
        if isinstance(d.get('device'),dict) and d['device'].get('name','').lower()=='pic32cm5164jh01048':
            if defect=='no-mpu':d['core']['mpu_present']=False
            elif defect=='priority-width':d['core']['nvic_prio_bits']=3
            elif defect=='cpuid':d['core']['cpuid']=0x410FC231
            else:
                s=next(m for m in d['memory'] if m['name']=='DRAM');s['size' if defect=='sram-not-power-two' else 'base']+=256
        return d
    monkeypatch.setattr(cf.json,'loads',changed)
    with pytest.raises(ValueError):cf.core_mpu_plan('ev29g58a',2,ROOT)

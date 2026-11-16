"""Reject unsupported SRAM ECC geometry/bindings before creating firmware."""
from copy import deepcopy
import json
from pathlib import Path
import pytest
from tools.pp import ram_fixture as rf
ROOT=Path(__file__).resolve().parents[1]

def test_exact_sram_and_sdk_bindings(tmp_path):
    p=rf.sram_ecc_plan('ev29g58a',2,ROOT)
    assert p['memory']['base']==0x20000000 and p['memory']['size']==65536
    assert p['identity']['did_expected']==0x11060202
    assert p['peripheral_binding']['pac_id']==12 and p['peripheral_binding']['irq']['line']==5
    h=tmp_path/'plan.h';rf.write_sram_ecc_header(p,h)
    assert p['expected_line'] in h.read_text() and '_Static_assert(MCRAMC_IRQn == 5' in h.read_text()

@pytest.mark.parametrize('revision',[None,1,True])
def test_unreviewed_revision_cannot_inherit_sram_ecc(revision):
    with pytest.raises(ValueError,match='exact-revision'):rf.sram_ecc_plan('ev29g58a',revision,ROOT)

@pytest.mark.parametrize('defect',['ip','irq','pac','review'])
def test_incompatible_controller_or_unreviewed_scratch_requires_adaptation(monkeypatch,defect):
    review=deepcopy(rf.load_modes('ev29g58a',2,ROOT));b=review['plans']['MCRAMC']['peripheral_binding']
    if defect=='ip':b['ip_version']='unknown'
    if defect=='irq':b['irq']['shared']=True
    if defect=='pac':b['pac_id']=33
    if defect=='review':review['plans']['MCRAMC']['modes']=[]
    monkeypatch.setattr(rf,'load_modes',lambda *a:review)
    with pytest.raises(ValueError):rf.sram_ecc_plan('ev29g58a',2,ROOT)

@pytest.mark.parametrize('defect',['base','size','multiple'])
def test_unreviewed_memory_geometry_is_rejected_before_identity_generation(monkeypatch,tmp_path,defect):
    review=deepcopy(rf.load_modes('ev29g58a',2,ROOT));d=json.loads((ROOT/'devices/pic32cm5164jh01048.json').read_text())
    m=next(m for m in d['memory'] if m['type']=='ram')
    if defect=='base':m['base']+=0x1000
    if defect=='size':m['size']=32768
    if defect=='multiple':d['memory'].append(dict(m,name='SECOND'))
    (tmp_path/'devices').mkdir();(tmp_path/'devices/pic32cm5164jh01048.json').write_text(json.dumps(d))
    monkeypatch.setattr(rf,'load_modes',lambda *a:review)
    with pytest.raises(ValueError,match='geometry'):rf.sram_ecc_plan('ev29g58a',2,tmp_path)


def test_master_plan_binds_dsu_dma_and_sdk(tmp_path):
    p=rf.sram_master_plan('ev29g58a',2,ROOT)
    assert p['bindings']['DSU']['pac_id']==33 and p['bindings']['DMAC']['params']['CH_NUM']=='12'
    h=tmp_path/'masters.h';rf.write_sram_master_header(p,h)
    assert p['expected_line'] in h.read_text() and '_Static_assert(DMAC_IRQn == 7' in h.read_text()
    assert '_Static_assert(DSU_BASE_ADDRESS == 0x41002000U' in h.read_text()
    assert '_Static_assert(DMAC_BASE_ADDRESS == 0x41006000U' in h.read_text()


@pytest.mark.parametrize('defect',['dsu','channels','dma_irq'])
def test_master_binding_drift_requires_adaptation(monkeypatch,defect):
    review=deepcopy(rf.load_modes('ev29g58a',2,ROOT))
    if defect=='dsu':review['plans']['DSU']['peripheral_binding']['ip_version']='unknown'
    if defect=='channels':review['plans']['DMAC']['peripheral_binding']['params']['CH_NUM']='8'
    if defect=='dma_irq':review['plans']['DMAC']['peripheral_binding']['irq']['shared']=True
    monkeypatch.setattr(rf,'load_modes',lambda *a:review)
    with pytest.raises(ValueError):rf.sram_master_plan('ev29g58a',2,ROOT)

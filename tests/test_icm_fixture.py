"""Independent vector and descriptor-drift holdouts for the ICM fixture."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

import pytest
from tools.pp import icm_fixture as icm

ROOT=Path(__file__).resolve().parents[1]


def test_fips_known_answers_and_padding_boundaries():
    vectors=icm.hash_vectors()
    assert [v['length'] for v in vectors]==[0,3,55,56,63,64,119,120,256]
    assert vectors[1]['digests']==dict(sha1='a9993e364706816aba3e25717850c26c9cd0d89d',
        sha224='23097d223405d8228642a477bda255b32aadbce4bda0b3f7e36c9da7',
        sha256='ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad')
    for v in vectors:
        p=bytes.fromhex(v['padded']);n=v['length']
        assert len(p)%64==0 and len(p)>n+8 and p[n]==0x80
        assert not any(p[n+1:-8]) and int.from_bytes(p[-8:],'big')==n*8
        for a,digest in v['digests'].items():assert hashlib.new(a,p[:n]).hexdigest()==digest
    assert [len(bytes.fromhex(v['padded'])) for v in vectors]==[64,64,64,128,128,128,128,192,320]


def test_generated_exact_identity_and_independent_algorithms(tmp_path):
    plan=icm.icm_hash_plan('ev29g58a',2,ROOT)
    assert plan['identity']['did_expected']==0x11060202
    assert plan['binding']['irq']['line']==31 and plan['binding']['pac_id']==89
    assert plan['gates']==dict(AHBMASK=1<<14,APBCMASK=1<<25)
    p=tmp_path/'plan.h';icm.write_icm_hash_header(plan,p);first=p.read_bytes();icm.write_icm_hash_header(plan,p)
    assert first==p.read_bytes() and b'data[320]' in first and plan['expected_line'].encode() in first
    assert b'ICM_INSTANCE_ID == 89' in first and b'ICM_IRQn == 31' in first


@pytest.mark.parametrize('revision',[None,1,True])
def test_revision_review_does_not_leak(revision):
    with pytest.raises(ValueError,match='exact-revision'):icm.icm_hash_plan('ev29g58a',revision,ROOT)


@pytest.mark.parametrize('defect',['ip','shared','gclk','dma','event','missing'])
def test_binding_drift_requires_review(monkeypatch,defect):
    review=deepcopy(icm.load_modes('ev29g58a',2,ROOT));b=review['plans']['ICM']['peripheral_binding']
    if defect=='ip':b['ip_version']='2.0.0'
    if defect=='shared':b['irq']['shared']=True
    if defect=='gclk':b['gclk_core']=9
    if defect=='dma':b['dma_triggers']=[dict(index=3)]
    if defect=='event':b['events']['users']=[dict(index=2)]
    if defect=='missing':review['plans'].pop('ICM')
    monkeypatch.setattr(icm,'load_modes',lambda *a:review)
    with pytest.raises(ValueError):icm.icm_hash_plan('ev29g58a',2,ROOT)


@pytest.mark.parametrize('defect',['gate','layout','descriptor-alignment','hash-alignment'])
def test_descriptor_drift_is_rejected(monkeypatch,defect):
    original=json.loads
    def changed(text,*a,**kw):
        d=original(text,*a,**kw)
        if isinstance(d.get('device'),dict) and d['device'].get('name','').lower()=='pic32cm5164jh01048':
            if defect=='gate':
                r=next(r for r in d['ips']['mclk_u2234']['views'][0]['registers'] if r['name']=='AHBMASK')
                r['fields']=[f for f in r['fields'] if f['name'].rstrip('_')!='ICM']
            else:
                regs={r['name']:r for r in d['ips']['icm_u2010']['views'][0]['registers']}
                if defect=='layout':regs['HASH']['offset']+=4
                if defect=='descriptor-alignment':regs['DSCR']['wmask']=0xFFFFFFFC
                if defect=='hash-alignment':regs['HASH']['wmask']=0xFFFFFFFC
        return d
    monkeypatch.setattr(icm.json,'loads',changed)
    with pytest.raises(ValueError):icm.icm_hash_plan('ev29g58a',2,ROOT)

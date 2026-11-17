import copy,json
from pathlib import Path
import pytest
from tools.pp.ccl_register_fixture import register_plan,write_header
ROOT=Path(__file__).resolve().parents[1]

def test_contract_covers_all_local_topologies_lanes_and_both_sequencers(tmp_path):
    p=register_plan('ev29g58a',2,ROOT)
    assert p['observations']==6111 and len(p['scenarios'])==612
    assert p['pac_mask']==1<<22 and all(o['mask']==1<<22 and o['value'] in [0,1<<22] for o in p['operations'] if o['kind'] in [4,5])
    cases={c['id']:c for c in p['scenarios']}
    assert sum(s.startswith('local-') for s in cases)==512
    assert sum(s.startswith('reset-') for s in cases)==32
    assert sum(s.startswith('seq-g') for s in cases)==32
    assert sum('-width' in s for s in cases)==28
    for name,want in [('local-v0-g1-l01-n1-e1',0xA57555A2),('local-v0-g1-l03-n1-e0',0x22000000)]:
        c=cases[name];reads=p['expected_values'][c['observation_start']:c['observation_end']]
        assert reads[4]==want # LUT1, independent of global/other-LUT enable.
        assert reads[-1]==0
    out=tmp_path/'contract.h';write_header(p,out)
    assert 'PAC_WRCTRL_KEY_LOCK' not in out.read_text() and '0x42005800U' in out.read_text()

def test_wrong_pac_mask_cannot_be_compiled(tmp_path):
    p=register_plan('ev29g58a',2,ROOT);p['pac_mask']=31
    with pytest.raises(ValueError,match='PAC binding/mask'):write_header(p,tmp_path/'bad.h')

@pytest.mark.parametrize('revision',[None,0,1,3])
def test_unreviewed_revision_is_refused(revision):
    with pytest.raises(ValueError):register_plan('ev29g58a',revision,ROOT)

@pytest.mark.parametrize('offset,width',[(0x1000,4),(2,1),(7,2),(9,2),(22,4)])
def test_header_rejects_operations_outside_reviewed_lanes(tmp_path,offset,width):
    p=register_plan('ev29g58a',2,ROOT);p['operations'][0].update(offset=offset,width=width)
    with pytest.raises(ValueError,match='lanes'):write_header(p,tmp_path/'bad.h')

def test_register_mask_change_requires_source_review(monkeypatch):
    original=Path.read_text;path=ROOT/'devices/pic32cm5164jh01048.json';d=json.loads(path.read_text())
    d['ips']['ccl_u2225']['views'][0]['registers'][2]['wmask']^=0x100
    def altered(p,*args,**kwargs):return json.dumps(d) if p==path else original(p,*args,**kwargs)
    monkeypatch.setattr(Path,'read_text',altered)
    with pytest.raises(ValueError,match='layout/masks'):register_plan('ev29g58a',2,ROOT)

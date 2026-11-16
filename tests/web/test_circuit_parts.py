"""Scoped part edits preserve identities and other wires; invalid edits are atomic."""
import asyncio
from copy import deepcopy
import pytest
from tools.pp_web.server import App


def request(app,action,**args):return asyncio.run(app.request({'type':'circuit-part','action':action,**args}))


def setup(tmp_path):
    app=App(None,None,workspace=tmp_path/'parts.json')
    app.load_bench({'parts':[{'id':'R1','type':'resistor'},{'id':'R2','type':'resistor'},{'id':'D1','type':'led'}],
                    'wires':[['R1.a','R2.a'],['R2.b','D1.a']]})
    app.project_document();return app


@pytest.mark.parametrize('action,args',[
 ('add',{'part_type':'bogus','ref':'X1'}),('add',{'part_type':'resistor','ref':'R1'}),
 ('add',{'part_type':'resistor','ref':'bad.name'}),('add',{'part_type':'resistor','ref':'bad:name'}),
 ('update',{'properties':{'ohms':0}}),('update',{'properties':{'ohms':float('nan')}}),
 ('update',{'properties':{'ohms':float('inf')}}),('update',{'properties':{'ohms':True}}),
 ('update',{'properties':{'ohms':1e100}}),('update',{'properties':{'unexpected':1}}),
 ('add',{'part_type':'led','ref':'D2','properties':{'color':'not-a-color'}}),
 ('add',{'part_type':'switch','ref':'SW1','properties':{'on':'yes'}}),
 ('add',{'part_type':'pot','ref':'RV1','properties':{'position':2}}),
 ('add',{'part_type':'click','ref':'U1'}),('wrong',{}),
])
def test_reject_invalid_part_edits_without_mutating(tmp_path,action,args):
    app=setup(tmp_path);before=deepcopy(app.project.data);bench=deepcopy(app.bench.data)
    cid=before['components'][0]['id']
    assert request(app,action,component=cid,**args)
    assert app.bench.data==bench and app.project.data==before


def test_update_and_remove_preserve_other_parts_wires_and_ids(tmp_path):
    app=setup(tmp_path);before=deepcopy(app.project_document());cid=before['components'][0]['id']
    assert request(app,'update',component=cid,properties={'ohms':1000}) is None
    updated=app.project_document();assert updated['components'][0]['id']==cid
    assert updated['components'][0]['properties']['ohms']==1000
    assert updated['connections']==before['connections']
    assert request(app,'remove',component=cid) is None
    after=app.project_document();assert len(after['connections'])==1
    assert [c['id'] for c in after['components']]==[c['id'] for c in before['components'][1:]]
    assert app.bench.data['wires']==[['R2.b','D1.a']]
    again=App(None,None,workspace=app.workspace_file).project_document()
    assert again['components']==after['components']


def test_recording_blocks_scoped_part_mutations(tmp_path):
    app=App('chip-avr64ea48-tqfp48',None,workspace=tmp_path/'recording.json')
    app.primary.recording_since=1
    assert 'recording' in request(app,'add',part_type='resistor',ref='R1')
    assert not app.bench.data['parts']

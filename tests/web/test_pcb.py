"""PCB placement remains independent of logical connectivity and Circuit geometry."""
import asyncio
from copy import deepcopy
import pytest
from tools.pp_web.server import App
from tools.pp_web import pcb


def setup(tmp_path):
    app=App('chip-avr64ea48-tqfp48',None,workspace=tmp_path/'pcb.json')
    app.load_bench({'parts':[{'id':'R1','type':'resistor'},{'id':'D1','type':'led'}]})
    app.project_document()
    return app


def edit(app,action,**args):return asyncio.run(app.request({'type':'pcb-edit','action':action,**args}))


def test_real_footprints_and_led_polarity(tmp_path):
    app=setup(tmp_path);doc=app.project_document();chip,resistor,led=doc['components']
    assert len(pcb.LIBRARY['TQFP-48_7x7mm_P0.5mm']['pads'])==48
    assert len(pcb.LIBRARY['TQFP-64_10x10mm_P0.5mm']['pads'])==64
    assert len(pcb.LIBRARY['TQFP-100_14x14mm_P0.5mm']['pads'])==100
    assert len(pcb.LIBRARY['R_0805_2012Metric']['pads'])==2
    assert pcb.pin_map(led)['1']==next(p['id'] for p in led['pins'] if p['number']=='k')
    assert pcb.pin_map(led)['2']==next(p['id'] for p in led['pins'] if p['number']=='a')


def test_pcb_edits_preserve_circuit_and_round_trip(tmp_path):
    app=setup(tmp_path);doc=deepcopy(app.project_document());cid=doc['components'][0]['id']
    before=deepcopy(app.bench.data)
    assert edit(app,'outline',width=60,height=45) is None
    assert edit(app,'assign',component=cid,footprint='TQFP-48_7x7mm_P0.5mm') is None
    assert edit(app,'place',component=cid,at=[22.5,18],rotation=90) is None
    after=app.project_document()
    assert after['views']['circuit']==doc['views']['circuit']
    assert after['nets']==doc['nets'] and after['connections']==doc['connections']
    assert app.bench.data==before
    assert after['components'][0]['footprint']=='TQFP-48_7x7mm_P0.5mm'
    again=App(None,None,workspace=app.workspace_file).project_document()
    assert again['views']['pcb']==after['views']['pcb']
    assert again['components'][0]['id']==cid
    assert again['pcb_pin_maps'][cid]==after['pcb_pin_maps'][cid]


@pytest.mark.parametrize('action,args',[
 ('outline',{'width':float('nan'),'height':40}),('outline',{'width':True,'height':40}),
 ('assign',{'footprint':'LED_0805_2012Metric'}),('place',{'at':[1,2],'rotation':45}),
 ('place',{'at':[float('inf'),2]}),('bad',{}),
])
def test_invalid_edits_are_atomic(tmp_path,action,args):
    app=setup(tmp_path);cid=app.project_document()['components'][0]['id']
    edit(app,'assign',component=cid,footprint='TQFP-48_7x7mm_P0.5mm')
    before=deepcopy(app.project.data)
    assert edit(app,action,component=cid,**args)
    assert app.project.data==before


def test_delete_unassign_and_nonmatching_components(tmp_path):
    app=setup(tmp_path);chip=app.project_document()['components'][0]
    edit(app,'assign',component=chip['id'],footprint='TQFP-48_7x7mm_P0.5mm')
    assert edit(app,'assign',component=chip['id'],footprint=None) is None
    assert not app.project_document()['views']['pcb']['placements']
    assert not pcb.options({'kind':'assembly','model':'click:abc'})
    app=App('chip-avr64ea48-vqfn48',None)
    assert not pcb.options(app.project_document()['components'][0])

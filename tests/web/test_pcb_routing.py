"""Copper stays on circuit nets; geometry and layer transitions are checked."""
import asyncio
from copy import deepcopy
import pytest
from tools.pp_web.server import App
from tools.pp_web import pcb, pcb_routing as routing


def request(app,action,**args):return asyncio.run(app.request({'type':'pcb-edit','action':action,**args}))


def setup(tmp_path):
    app=App(None,None,workspace=tmp_path/'routes.json')
    app.load_bench({'parts':[{'id':'R'+str(i),'type':'resistor'} for i in range(1,5)],
                    'wires':[['R1.a','R2.a'],['R3.a','R4.a']]})
    doc=app.project_document();components=doc['components']
    request(app,'outline',width=50,height=40)
    for c,at in zip(components,[[10,15],[30,15],[20,5],[20,25]]):
        assert request(app,'assign',component=c['id'],footprint='R_0805_2012Metric') is None
        assert request(app,'place',component=c['id'],at=at) is None
    return app


def pin(app,ref,number='a'):
    c=next(c for c in app.project_document()['components'] if c['ref']==ref)
    return next(p['id'] for p in c['pins'] if p['number']==number)


def route_a(app):
    a,b=pin(app,'R1'),pin(app,'R2');pads=routing.pads(app.project.data,pcb.LIBRARY,pcb.pin_map)
    p,q=pads[a]['at'],pads[b]['at']
    return {'a':a,'b':b,'points':[p,[p[0],10],[q[0],10],q],'layers':['F.Cu']*3,'width':.25}


def route_b(app,bottom=False):
    a,b=pin(app,'R3'),pin(app,'R4');pads=routing.pads(app.project.data,pcb.LIBRARY,pcb.pin_map)
    p,q=pads[a]['at'],pads[b]['at']
    if bottom:return {'a':a,'b':b,'points':[p,[p[0],8],[q[0],20],q],'layers':['F.Cu','B.Cu','F.Cu'],'width':.25}
    return {'a':a,'b':b,'points':[p,q],'layers':['F.Cu'],'width':.25}


def test_route_persistence_and_circuit_is_unchanged(tmp_path):
    app=setup(tmp_path);before=deepcopy(app.project_document());bench=deepcopy(app.bench.data)
    assert request(app,'route',**route_a(app)) is None
    after=app.project_document();assert not after['pcb_routing']['violations']
    assert len(after['pcb_routing']['connections'])==1
    assert after['nets']==before['nets'] and after['connections']==before['connections']
    assert app.bench.data==bench
    again=App(None,None,workspace=app.workspace_file).project_document()
    assert again['views']['pcb']['routes']==after['views']['pcb']['routes']
    assert again['pcb_routing']==after['pcb_routing']


def test_same_layer_crossing_rejected_but_via_bridge_works(tmp_path):
    app=setup(tmp_path);assert request(app,'route',**route_a(app)) is None
    before=deepcopy(app.project.data)
    error=request(app,'route',**route_b(app));assert 'Copper' in error
    assert app.project.data==before
    assert request(app,'route',**route_b(app,True)) is None
    doc=app.project_document();assert not doc['pcb_routing']['violations']
    assert doc['views']['pcb']['routes'][1]['layers']==['F.Cu','B.Cu','F.Cu']
    assert doc['views']['pcb']['routes'][1]['via_drill']==.3


def test_route_to_wrong_net_and_unconnected_pad_rejected(tmp_path):
    app=setup(tmp_path);req=route_a(app);req['b']=pin(app,'R3')
    assert 'same circuit net' in request(app,'route',**req)
    req['b']=pin(app,'R2','b');assert 'same circuit net' in request(app,'route',**req)
    assert not app.project.data['views']['pcb']['routes']


@pytest.mark.parametrize('change',[{'width':float('nan')},{'width':True},{'width':.01},
 {'layers':['B.Cu']*3},{'layers':['F.Cu']},{'points':[[True,0],[1,2]]},
 {'points':[[float('inf'),0],[1,2]]},{'points':[]},{'points':[[0,0]]}])
def test_bad_route_input_is_atomic(tmp_path,change):
    app=setup(tmp_path);req=route_a(app);req.update(change);before=deepcopy(app.project.data)
    assert request(app,'route',**req)
    assert app.project.data==before


def test_pad_collision_and_edge_clearance_reject_new_copper(tmp_path):
    app=setup(tmp_path);req=route_a(app)
    req['points']=[req['points'][0],req['points'][-1]];req['layers']=['F.Cu']
    assert 'Copper near' in request(app,'route',**req)
    req=route_a(app);req['points'][1][1]=.1;req['points'][2][1]=.1
    assert 'board edge' in request(app,'route',**req)


def test_moving_footprint_keeps_route_anchors_and_flags_new_shorts(tmp_path):
    app=setup(tmp_path);request(app,'route',**route_a(app));before=deepcopy(app.project_document())
    c=before['components'][0]
    request(app,'place',component=c['id'],at=[20,5])
    after=app.project_document();route=after['pcb_routing']['routes'][0]
    pads=routing.pads(app.project.data,pcb.LIBRARY,pcb.pin_map)
    assert route['points'][0]==pads[route['a']]['at']
    assert any(v['kind']=='short' for v in after['pcb_routing']['violations'])
    assert before['nets']==after['nets']


def test_deleted_circuit_connection_marks_route_stale(tmp_path):
    app=setup(tmp_path);request(app,'route',**route_a(app))
    app.bench.data['wires'].clear();app.bench.set(app.bench.data)
    doc=app.project_document()
    assert any(v['kind']=='stale-route' for v in doc['pcb_routing']['violations'])
    assert not doc['pcb_routing']['connections']
    rid=doc['views']['pcb']['routes'][0]['id'];assert request(app,'delete-route',route=rid) is None
    assert not app.project_document()['views']['pcb']['routes']


def test_geometry_handles_rotated_pads_and_collinear_segments(tmp_path):
    app=setup(tmp_path);c=app.project_document()['components'][0]
    request(app,'place',component=c['id'],at=[10,15],rotation=90)
    p=routing.pads(app.project.data,pcb.LIBRARY,pcb.pin_map)[pin(app,'R1')]
    assert p['at'][0]==pytest.approx(10)
    assert routing.segments([0,0],[2,0],[1,0],[3,0])==0
    assert routing.segments([0,0],[2,2],[0,2],[2,0])==0
    assert routing.segment_rect([-2,0],[2,0],[-1,-1,1,1])==0
    assert routing.segment_rect([-2,2],[2,2],[-1,-1,1,1])==pytest.approx(1)

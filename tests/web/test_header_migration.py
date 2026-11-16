"""A better board pin map must preserve existing pad wiring and named nets."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools.pp_web.bench import Bench,header_holes
from tools.pp_web.project import Project

ROOT=Path(__file__).resolve().parents[2]


def setup(pads=('PA02','PA03')):
    board=json.loads((ROOT/'tools/pp_web/boards/ev29g58a/board.json').read_text())
    old=deepcopy(board);old.pop('pin_headers')
    twin=SimpleNamespace(key='b1',board=old,pads=list(pads),at=[0,0],kept_elf=None,elf=None,clicks={},chip_setup={})
    def holes():
        return {'hole:b1/'+key[5:]:{**h,'net':'pin:b1/'+h['net'][4:] if (h['net'] or '').startswith('pin:') else h['net']}
                for key,h in header_holes(twin.board).items()}
    twin.holes=holes
    data=dict(parts=[],wires=[['pin:b1/'+pads[0],'pin:b1/'+pads[1]]])
    def reconcile(project):
        project.reconcile([twin],Bench(data,holes=holes()),catalog={})
        return project.data
    return board,twin,reconcile


@pytest.mark.parametrize('pads',[('PA02','PA03'),('PA27','PA28')])
def test_new_headers_preserve_named_net_selection_wires_and_reload(pads):
    board,twin,reconcile=setup(pads)
    project=Project();before=reconcile(project)
    net=before['nets'][0];net['name']='User wire';before['ui']['selected']=net['id']
    old_net=net['id'];old_connection=deepcopy(before['connections'])
    old_pins={p['number']:p['id'] for p in before['components'][0]['pins']}
    component=before['components'][0]['id']
    before['views']['circuit']['placements'][component]=[123,456]
    twin.board=board
    after=reconcile(project)
    assert next(n for n in after['nets'] if n['id']==old_net)['name']=='User wire'
    assert after['ui']['selected']==old_net and after['connections']==old_connection
    assert after['components'][0]['id']==component and after['views']['circuit']['placements'][component]==[123,456]
    pins=after['components'][0]['pins']
    assert len({p['id'] for p in pins})==len(pins)
    for pad in pads:
        assert len([p for p in pins if p['id']==old_pins[pad]])==1
        assert any('pin:b1/'+pad in p['endpoints'] and p['id']==old_pins[pad] for p in pins)
    reloaded=Project(deepcopy(after));again=reconcile(reloaded)
    assert again['components']==after['components'] and again['nets']==after['nets']
    assert again['connections']==old_connection and again['ui']['selected']==old_net


def test_existing_header_contact_ids_do_not_change():
    board,twin,reconcile=setup()
    twin.board=board;project=Project();first=deepcopy(reconcile(project))
    assert reconcile(project)==first
    assert reconcile(Project(first))==first


def test_a_different_board_model_does_not_borrow_old_pad_ids():
    board,twin,reconcile=setup()
    project=Project();before=deepcopy(reconcile(project))
    twin.board={**board,'id':'another-exact-board'}
    after=reconcile(project)
    assert after['components'][0]['id']!=before['components'][0]['id']
    assert {p['id'] for p in before['components'][0]['pins']}.isdisjoint(p['id'] for p in after['components'][0]['pins'])


def test_corrupt_saved_pin_id_does_not_poison_the_new_graph():
    board,twin,reconcile=setup()
    project=Project();before=reconcile(project)
    before['components'][0]['pins'][0]['id']='not-a-uuid'
    twin.board=board;after=reconcile(project)
    assert all(p['id']!='not-a-uuid' for p in after['components'][0]['pins'])
    assert len({p['id'] for p in after['components'][0]['pins']})==len(after['components'][0]['pins'])


def test_saved_wire_reference_cannot_select_an_unrelated_signal():
    board,twin,reconcile=setup()
    twin.board=board;project=Project();saved=deepcopy(reconcile(project))
    unrelated=next(p['id'] for p in saved['components'][0]['pins'] if p['number']=='J5.20.1')
    saved['connections'][0]['a']=unrelated
    after=reconcile(Project(saved))
    source=next(p for p in after['components'][0]['pins'] if p['id']==after['connections'][0]['a'])
    assert source['id']!=unrelated and 'pin:b1/PA02' in source['endpoints']

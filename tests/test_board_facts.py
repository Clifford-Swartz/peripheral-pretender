"""Source-reviewed wiring facts must not turn loaded/unbonded pins into fixtures."""
import json

import pytest

from scripts.prepare_board_goal import prepare
from tools.pp.board_facts import ROOT, load, validate
from tools.pp_web.bench import header_holes


def inputs():
    board = json.loads((ROOT/'tools/pp_web/boards/ev29g58a/board.json').read_text())
    descriptor = json.loads((ROOT/'devices/pic32cm5164jh01048.json').read_text())
    return load('ev29g58a'), board, descriptor


def test_complete_exact_package_edge_and_shared_pad_inventory():
    facts,board,_ = inputs()
    assert len(facts['package']['pins']) == 48
    assert len({p['pad'] for p in facts['package']['pins'] if p['pad'].startswith(('PA','PB'))}) == 38
    assert facts['package']['name'] == 'QFN48' and facts['package']['extra_terminal']['number'] == 49
    assert len(facts['edge_connector']['pins']) == 48
    assert len(facts['unloaded_edge_gpio_candidates']) == 23
    assert set(facts['unloaded_edge_gpio_candidates']).isdisjoint({'PA00','PA01','PA08','PA09','PA16','PA17','PA18','PA19','PA27','PA30','PA31','PB02','PB03','PB22','PB23'})
    holes = header_holes(board)
    assert len(holes) == 96
    for number,pad in [(3,'PA00'),(4,'PA01'),(5,'PA30'),(6,'PA27'),(20,'PA19'),(21,'PB02'),(28,'PB03'),(29,'PA27'),(45,'PA31')]:
        assert holes[f'hole:J5.{number}.1']['net'] == 'pin:'+pad
    assert holes['hole:J5.6.1']['net'] == holes['hole:J5.29.1']['net']
    for number in [1,2,22,23,26,46,47,48]:
        assert holes[f'hole:J5.{number}.1']['net'] is None
    assert holes['hole:J5.43.1']['net'] == 'rail:3V3'
    assert all(holes[f'hole:J5.{n}.1']['net']=='rail:GND' for n in [15,24,25,34,44])
    for number in range(1,49):
        regular,edge = holes[f'hole:J5.{number}.1'],holes[f'hole:J5.{number}.1a']
        assert regular['net'] == edge['net'] and regular['at_mm'][0] == edge['at_mm'][0]
        assert edge['at_mm'][1] == (0 if number<=24 else board['size_mm'][1])
        assert all(0<=v<=board['size_mm'][i] for i,v in enumerate(regular['at_mm']))


@pytest.mark.parametrize('defect',['device','package','unbonded','missing-pin','duplicate-contact','loaded-candidate','missing-candidate','missing-constraint','source','hidden-conflict','fake-qualified','catalog-drift','false-rail'])
def test_bad_fixture_planning_inputs_are_rejected(defect):
    facts,board,descriptor = inputs()
    if defect=='device': facts['device']='pic32cm1216mc00048'
    if defect=='package': facts['package']['name']='TQFP100'
    if defect=='unbonded': facts['edge_connector']['pins'][0]['pad']='PA26'
    if defect=='missing-pin': facts['package']['pins'].pop()
    if defect=='duplicate-contact': facts['edge_connector']['pins'][1]['number']=1
    if defect=='loaded-candidate': facts['unloaded_edge_gpio_candidates'].append('PA30')
    if defect=='missing-candidate': facts['unloaded_edge_gpio_candidates'].pop()
    if defect=='missing-constraint': facts['connections']=[c for c in facts['connections'] if c['id']!='can']
    if defect=='source': facts['sources'][0]['sha256']='unverified'
    if defect=='hidden-conflict': facts['documentation_conflicts'][0]['status']='resolved-by-guess'
    if defect=='fake-qualified': facts['physical_qualification_complete']=True
    if defect=='catalog-drift': next(h for h in board['pin_headers'] if h['id']=='J5.3')['pins'][0][0]='PA01'
    if defect=='false-rail': facts['edge_connector']['pins'][-1]['bench_net']='3V3'
    with pytest.raises(ValueError): validate(facts,board,descriptor)


def test_new_queues_inherit_constraints_without_claiming_passes():
    goal=prepare('ev29g58a','dedicated',revision=2)
    facts=goal['tasks'][0]['catalog_facts']
    assert facts['physical_qualification_complete'] is False and len(facts['documentation_conflicts'])==4
    assert 'tools/pp_web/boards/ev29g58a/qualification.json' in goal['input_sha256']
    assert all(t['status']=='todo' for t in goal['tasks'])
    assert load('ev15n46a') is None
    other=prepare('ev15n46a','other')
    assert 'catalog_facts' not in other['tasks'][0]


def test_only_the_fixed_board_local_fact_file_can_be_read(tmp_path):
    board_path=tmp_path/'tools/pp_web/boards/test/board.json'
    board_path.parent.mkdir(parents=True)
    board_path.write_text(json.dumps(dict(id='test',device='test',qualification_facts='../secret.json')))
    with pytest.raises(ValueError,match='local'): load('test',tmp_path)
    with pytest.raises(ValueError,match='catalog'): load('../test',tmp_path)

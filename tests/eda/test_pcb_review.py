"""Physical footprint evidence and circuit comparison regressions."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import pytest
from tools import pp_eda
from tools.pp_eda.review import compare

ROOT = Path(__file__).resolve().parents[2]

def module(path):
    spec = importlib.util.spec_from_file_location('test_recipe', ROOT / path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def small():
    expected = {'parts': [{'ref': 'U1', 'value': 'IC', 'footprint': 'Lib:IC', 'pins': [{'number': '1', 'net': 'VDD'}, {'number': '2'}]}]}
    design = {'components': [{'reference': 'U1', 'value': 'IC', 'placement': {'at': [0, 0]}, 'footprint': {'name': 'Lib:IC', 'pads': [{'number': '1'}, {'number': '2'}]}}],
              'nets': [{'name': 'VDD', 'nodes': [{'reference': 'U1', 'pin': '1'}]}]}
    return expected, design


def test_comparison_checks_unused_pins_and_missing_design_parts():
    expected, design = small()
    assert compare(expected, design)['complete_circuit']
    design['nets'][0]['nodes'].append({'reference': 'U1', 'pin': '2'})
    report = compare(expected, design)
    assert report['differences'] == [{'kind': 'pad-net', 'reference': 'U1', 'pin': '2', 'expected': None, 'actual': 'VDD'}]
    report = compare(*small(), missing=[{'ref': 'SW2'}])
    assert report['placed_circuit_matches'] and not report['complete_circuit']


@pytest.mark.parametrize('mutation,kind', [
    (lambda d: d['components'].append(deepcopy(d['components'][0])), 'duplicate-reference'),
    (lambda d: d['components'][0].update(value='wrong'), 'value'),
    (lambda d: d['components'][0]['footprint'].update(name='Lib:Wrong'), 'footprint'),
    (lambda d: d['components'][0]['footprint']['pads'].pop(), 'missing-pad'),
    (lambda d: d['components'].clear(), 'missing-component'),
    (lambda d: d['components'][0].update(placement=None), 'unplaced-component'),
    (lambda d: d['nets'][0].update(name='WRONG'), 'pad-net'),
])
def test_comparison_rejects_drift(mutation, kind):
    expected, design = small()
    mutation(design)
    assert kind in {d['kind'] for d in compare(expected, design)['differences']}


def test_candidate_is_generated_from_documented_dimensions():
    generator = module('scripts/build_ec12d_candidate.py')
    spec = json.loads(generator.SPEC.read_text(encoding='utf8'))
    assert generator.OUTPUT.read_text(encoding='utf8') == generator.generate(spec)
    assert spec['mounting_holes']['centres'] == [[-5.625, 0], [5.625, 0]]
    # The draft remains isolated; production cannot silently acquire it.
    recipe = module('eda/examples/mc00_rotary_oled/make_board.py')
    assert recipe.build()[1]['missing'][0]['ref'] == 'SW2'


@pytest.mark.skipif(not pp_eda.available(), reason='Native EDA module required')
def test_encoder_cutouts_survive_cam_and_obstruct_routing(tmp_path):
    generator = module('scripts/build_ec12d_candidate.py')
    design = generator.coupon(tmp_path)
    result = pp_eda.gerbers(design)
    assert result['verification']['ok']
    edges = next(l for l in result['verification']['layers'] if l['layer'] == 'Edge_Cuts')
    assert edges['draws'] == 12 and edges['differing_pixels'] == 0
    assert result['verification']['plated_holes'] == 5
    # Exact rotated left opening: x=13.925..16.075, y=19.6..21.65.
    # CAM has Y up, hence the lower Y coordinates below.
    assert b'X13925000Y8350000D02*' in result['Edge_Cuts']
    assert pp_eda.save_dsn(design).count('(keepout') == 2
    with_alignment_hole = deepcopy(design)
    with_alignment_hole['components'][0]['footprint']['pads'].append({
        'number': '', 'kind': 'np_thru_hole', 'shape': 'circle', 'at': [0, 10000000],
        'size': [700000, 700000], 'drill': {'w': 700000, 'h': 700000}, 'layers': ['*.Cu', '*.Mask']})
    protected = pp_eda.save_dsn(with_alignment_hole)
    assert protected.count('(keepout') == 3
    assert '24150' in protected and '25850' in protected
    again = pp_eda.load_board(pp_eda.save_board(design))['design']
    assert pp_eda.gerbers(again)['verification']['ok']
    # Put copper inside the opening: must not pass as solid board.
    bad = deepcopy(design)
    bad['board']['tracks'] = [{'start': [14500000, 20550000], 'end': [15500000, 20550000], 'width': 200000, 'net': 'TEST_AC', 'layer': 'F.Cu'}]
    drc = pp_eda.check(bad, pp_eda.profile('jlcpcb-2layer-1oz'))
    assert 'outside-board' in {v['rule'] for v in drc['violations'] if v['severity'] == 'error'}


@pytest.mark.skipif(not pp_eda.available(), reason='Native EDA module required')
def test_saved_layout_review_preserves_copper_and_records_release_gaps(tmp_path):
    reviewer = module('scripts/review_pcb.py')
    config = ROOT / 'eda/examples/mc00_rotary_oled/workflow.json'
    board = ROOT / json.loads(config.read_text())['board']
    before = board.read_bytes()
    report = reviewer.run(config, out=tmp_path)
    assert board.read_bytes() == before
    assert report['comparison']['placed_circuit_matches']
    assert report['comparison']['pins_checked'] == 281
    assert report['footprint_differences'] == []
    assert report['native_drc']['errors'] == report['native_drc']['unrouted'] == 0
    assert report['cam_readback']['ok']
    assert not report['ready']
    assert any('SW2' in b for b in report['blockers'])
    assert report['inputs_sha256'][str(board.resolve())] == reviewer.digest(board)
    # An interrupted or failed rerun must invalidate a previously complete report.
    with pytest.raises(FileNotFoundError):
        reviewer.run(config, board_path=tmp_path / 'missing.kicad_pcb', out=tmp_path)
    failed = json.loads((tmp_path / 'review.json').read_text())
    assert not failed['ready'] and failed['status'] == 'review-in-progress-or-interrupted'


@pytest.mark.skipif(not pp_eda.available(), reason='Native EDA module required')
def test_full_encoder_draft_keeps_missing_part_explicitly_experimental(tmp_path):
    generator = module('scripts/build_ec12d_candidate.py')
    report = generator.product_candidate(tmp_path, None)
    assert not report['qualified'] and not report['fabrication_files_written']
    assert report['comparison']['complete_circuit']
    assert report['comparison']['pins_checked'] == 286
    expected = json.loads((tmp_path / 'expected-board.json').read_text())
    encoder = next(p for p in expected['parts'] if p['ref'] == 'SW2')
    assert {p['number'] for p in encoder['pins']} == set('ABCDE')
    assert encoder['footprint'].endswith('_DRAFT')
    assert not [v for v in report['placement']['violations'] if v['severity'] == 'error' and v['rule'] != 'unconnected']
    assert not list(tmp_path.glob('*.zip'))


@pytest.mark.skipif(not pp_eda.available(), reason='Native EDA module required')
def test_saved_routing_cannot_be_reused_for_different_geometry(tmp_path):
    generator = module('scripts/build_ec12d_candidate.py')
    session = tmp_path / 'session'
    session.mkdir()
    (session / 'router-input.dsn').write_text('different board')
    with pytest.raises(ValueError, match='different geometry or nets'):
        generator.product_candidate(tmp_path / 'output', None, session)
    interrupted = json.loads((tmp_path / 'output/review.json').read_text())
    assert not interrupted['qualified'] and not interrupted['software_checks_passed']

@pytest.mark.skipif(not pp_eda.available(), reason='Native EDA module required')
def test_drill_clearance_repair_preserves_the_circuit(tmp_path):
    from tools.pp_eda.review import repair_hole_clearance
    lib = tmp_path / 'Fixture.pretty'
    lib.mkdir()
    (lib / 'Hole.kicad_mod').write_text('''(footprint "Hole" (layer "F.Cu")
        (pad "1" smd circle (at -8 0) (size 1 1) (layers "B.Cu" "B.Mask"))
        (pad "2" smd circle (at 8 0) (size 1 1) (layers "B.Cu" "B.Mask"))
        (pad "" np_thru_hole circle (at 0 0) (size 1 1) (drill 1) (layers "*.Cu" "*.Mask")))''')
    board = {'schema': 1, 'name': 'NPTH repair regression', 'outline': [[0, 0], [20, 0], [20, 10], [0, 10]],
             'parts': [{'ref': 'J1', 'value': 'Fixture', 'footprint': 'Fixture:Hole', 'at': [10, 5],
                        'pins': [{'number': '1', 'net': 'N'}, {'number': '2', 'net': 'N'}]}]}
    design = pp_eda.from_netlist(board, tmp_path)['design']
    design['board']['tracks'] = [{'start': [2000000, 5000000], 'end': [18000000, 5000000],
                                 'width': 200000, 'net': 'N', 'layer': 'B.Cu'}]
    rules = pp_eda.profile('jlcpcb-2layer-1oz')
    before = pp_eda.check(design, rules)
    assert before['unrouted'] == 0 and before['errors'] > 0
    original = deepcopy(design)
    repaired = repair_hole_clearance(design, rules)
    assert repaired['report']['ok']
    assert design == original
    assert repaired['design']['nets'] == original['nets']
    assert {c['reference'] for c in repaired['design']['components']} == {'J1'}
    assert not pp_eda.check(repaired['design'], rules)['errors']
    assert pp_eda.save_dsn(design).count('(keepout') == 1


def test_metadata_sync_carries_real_bom_fields_and_refuses_net_changes():
    from tools.pp_eda.project_files import metadata
    expected, design = small()
    expected['parts'][0].update(mpn='PART-123', manufacturer='Maker')
    original = deepcopy(design)
    synced = metadata(design, expected)
    assert synced['components'][0]['mpn'] == 'PART-123'
    assert synced['components'][0]['manufacturer'] == 'Maker'
    assert compare(expected, synced)['complete_circuit']
    assert design == original
    bad = deepcopy(design)
    bad['nets'][0]['name'] = 'WRONG'
    with pytest.raises(ValueError, match='connectivity differs'):
        metadata(bad, expected)


@pytest.mark.skipif(not pp_eda.available(), reason='Native EDA module required')
def test_line_chain_cutouts_match_rectangles_and_incomplete_edges_block_cam(tmp_path):
    generator = module('scripts/build_ec12d_candidate.py')
    design = generator.coupon(tmp_path)
    original_edges = pp_eda.gerbers(design)['Edge_Cuts']
    fp = design['components'][0]['footprint']
    graphics = []
    for graphic in fp['graphics']:
        if graphic['layer'] == 'Edge.Cuts' and graphic['type'] == 'rect':
            a, c = graphic['start'], graphic['end']
            b, d = [c[0], a[1]], [a[0], c[1]]
            # Deliberately shuffled and reversed: all describe the same opening.
            graphics.extend({'type': 'line', 'start': x, 'end': y, 'layer': 'Edge.Cuts', 'width': 50000}
                            for x, y in [(c, b), (a, d), (a, b), (d, c)])
        else:
            graphics.append(graphic)
    fp['graphics'] = graphics
    packet = pp_eda.gerbers(design)
    verification = packet['verification']
    import re
    vertices = lambda content: set(re.findall(rb'X(-?\d+)Y(-?\d+)D0[12]\*', content))
    assert vertices(packet['Edge_Cuts']) == vertices(original_edges)
    assert verification['ok']
    assert next(v['draws'] for v in verification['layers'] if v['layer'] == 'Edge_Cuts') == 12
    # A missing contour edge must be an explicit error, not a disappearing hole.
    fp['graphics'].pop()
    checks = pp_eda.check(design, pp_eda.profile('jlcpcb-2layer-1oz'))
    assert any(v['rule'] == 'footprint-edge' and v['severity'] == 'error' for v in checks['violations'])
    for action in (lambda: pp_eda.gerbers(design), lambda: pp_eda.save_dsn(design),
                   lambda: pp_eda.route(design, pp_eda.profile('jlcpcb-2layer-1oz'))):
        with pytest.raises(pp_eda.EdaError, match='footprint Edge.Cuts'):
            action()

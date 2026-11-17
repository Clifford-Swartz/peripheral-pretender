from copy import deepcopy
import pytest
from tools.pp_web import pcb, pcb_native, pcb_probe


def pin(pid, number, end, name=''):
    return dict(id=pid, number=number, name=name, endpoints=[end])


def pad(number, layers=None):
    return {'number': number, 'layers': layers if layers is not None else ['F.Cu']}


def fixture():
    doc = {'components': [dict(id='r', ref='R1', kind='resistor', model='resistor', source='part:R1', properties={},
                              pins=[pin('r-a', 'a', 'R1.a'), pin('r-b', 'b', 'R1.b')])],
           'nets': [dict(id='n1', name='Different name', pins=['r-a'], rails=[])], 'views': {'pcb': {}}}
    physical = [dict(reference='R1', kind='resistor', value='10k', pins=[], footprint={'pads': [pad('1'), pad('2')]}),
                dict(reference='J1', kind='connector', value='Test point', pins=[], footprint={'pads': [pad('1')]})]
    native = {'design': {'components': physical, 'nets': [dict(name='PCB signal', nodes=[dict(reference='R1', pin='1'), dict(reference='J1', pin='1')])]},
              'graph_signature': pcb_native.signature(doc)}
    doc['views']['pcb']['native'] = native
    return doc


def test_physical_net_propagates_identity_without_matching_names():
    doc = fixture()
    result = pcb_probe.bindings(doc, pcb.pin_map)
    assert result['J1']['1']['endpoints'] == ['R1.a']
    assert result['J1']['1']['net'] == 'PCB signal'
    assert result['J1']['1']['status'] == 'mapped'
    assert result['R1']['2']['endpoints'] == ['R1.b']


def test_changed_circuit_invalidates_probe_and_conflicting_nets_refuse_sample():
    doc = fixture()
    doc['nets'].append(dict(id='n2', name='Other', pins=['r-b'], rails=[]))
    assert pcb_probe.bindings(doc, pcb.pin_map)['J1']['1']['status'] == 'stale'
    native = doc['views']['pcb']['native']
    native['graph_signature'] = pcb_native.signature(doc)
    native['design']['nets'][0]['nodes'].append(dict(reference='R1', pin='2'))
    assert pcb_probe.bindings(doc, pcb.pin_map)['J1']['1']['status'] == 'conflict'


def test_development_board_mcu_uses_exact_device_and_gpio_endpoint():
    doc = fixture()
    doc['components'] = [dict(id='m', ref='b1', kind='assembly', model='board', source='twin:b1', properties={'device': 'chip123'},
                              pins=[pin('spi', 'EXT1.16', 'pin:b1/PA18', 'MOSI')])]
    native = doc['views']['pcb']['native']
    native['design']['components'][0] = dict(reference='U1', kind='mcu', value='CHIP123', pins=[{'number': '27', 'name': 'PA18'}], footprint={'pads': [pad('27')]})
    native['design']['nets'][0]['nodes'][0] = dict(reference='U1', pin='27')
    native['graph_signature'] = pcb_native.signature(doc)
    assert pcb_probe.bindings(doc, pcb.pin_map)['J1']['1']['endpoints'] == ['pin:b1/PA18']
    doc['components'].append(deepcopy(doc['components'][0]))
    native['graph_signature'] = pcb_native.signature(doc)
    assert pcb_probe.bindings(doc, pcb.pin_map)['U1']['27']['status'] == 'unmapped'
    doc['components'] = doc['components'][:1]
    doc['components'][0]['properties']['device'] = 'different-chip'
    native['graph_signature'] = pcb_native.signature(doc)
    assert pcb_probe.bindings(doc, pcb.pin_map)['U1']['27']['status'] == 'unmapped'


def test_legacy_led_uses_physical_cathode_mapping():
    doc = fixture()
    doc['views']['pcb'].pop('native')
    c = doc['components'][0]
    c.update(model='led:red', pins=[pin('anode', 'a', 'D1.a'), pin('cathode', 'k', 'D1.k')])
    assert pcb_probe.bindings(doc, pcb.pin_map)['r']['1']['endpoints'] == ['D1.k']


def test_legacy_passive_pad_includes_connected_gpio_telemetry():
    doc = fixture()
    doc['views']['pcb'].pop('native')
    doc['components'].append(dict(id='m', ref='b1', kind='mcu', model='chip', source='twin:b1', properties={},
                                  pins=[pin('gpio', '27', 'pin:b1/PA18', 'PA18')]))
    doc['nets'][0]['pins'].append('gpio')
    assert 'pin:b1/PA18' in pcb_probe.bindings(doc, pcb.pin_map)['r']['1']['endpoints']


def test_numbered_packages_encoder_and_diode_cathode():
    def component(model, numbers):
        return dict(kind='part', model=model, pins=[pin(n, n, 'part.' + n) for n in numbers])
    assert pcb.pin_map(component('tps61041_dbv:', ['1', '2', '3', '4', '5'])) == {n: n for n in ['1', '2', '3', '4', '5']}
    assert pcb.pin_map(component('ec12d_switch:', ['A', 'B', 'C', 'D', 'E'])) == {n: n for n in 'ABCDE'}
    assert pcb.pin_map(component('diode:', ['a', 'k'])) == {'2': 'a', '1': 'k'}


def test_no_connect_and_mechanical_pads_are_not_probed_as_zero_volts():
    doc = fixture()
    physical = doc['views']['pcb']['native']['design']['components'][1]
    physical['pins'] = [{'number': '2', 'no_connect': True}]
    physical['footprint']['pads'] += [pad('2'), pad('')]
    result = pcb_probe.bindings(doc, pcb.pin_map)
    assert result['J1']['2']['status'] == 'no_connect'
    assert result['J1']['']['status'] == 'mechanical'


@pytest.mark.parametrize('mpn,value,mapped', [
    ('CHIP123', 'Friendly chip · QFN48', True),
    ('different-chip', 'chip123', False),
    ('', 'chip123', True),
    ('', 'chip123 · QFN48', False),
])
def test_explicit_mcu_identity_precedes_display_value(mpn, value, mapped):
    doc = fixture()
    doc['components'] = [dict(id='m', ref='U1', kind='mcu', model='chip', source='twin:b1',
                              properties={'device': 'chip123'}, pins=[pin('gpio', '27', 'pin:b1/PA18', 'PA18')])]
    native = doc['views']['pcb']['native']
    physical = dict(reference='U1', kind='mcu', value=value, mpn=mpn,
                    pins=[{'number': '27', 'name': 'PA18'}], footprint={'pads': [pad('27')]})
    native['design']['components'] = [physical]
    native['design']['nets'] = []
    native['graph_signature'] = pcb_native.signature(doc)
    assert (pcb_probe.bindings(doc, pcb.pin_map)['U1']['27']['status'] == 'mapped') == mapped
    duplicate = deepcopy(physical)
    duplicate['reference'] = 'U2'
    native['design']['components'].append(duplicate)
    assert pcb_probe.bindings(doc, pcb.pin_map)['U1']['27']['status'] == 'unmapped'


def test_paste_and_mask_only_objects_are_not_electrical_or_mechanical_pads():
    doc = fixture()
    component = doc['views']['pcb']['native']['design']['components'][1]
    component['footprint']['pads'] += [pad('', ['F.Paste']) for _ in range(16)] + [pad('M', ['F.Mask'])]
    result = pcb_probe.bindings(doc, pcb.pin_map)
    assert set(result['J1']) == {'1'}
    assert pcb_probe.report(doc, result)['counts'] == {'mapped': 3}
    assert len(component['footprint']['pads']) == 18


def test_exact_ordercode_aliases_include_atdf_and_reviewed_source_only():
    from tools.pp_web.probe_catalog import load
    catalog = load()[0]
    for mpn in ['PIC32CM5164JH01048-I/U5B', 'PIC32CM5164JH01048-E/Y8X']:
        assert pcb_native.device_matches({'mpn': mpn, 'value': 'Display'}, 'pic32cm5164jh01048', catalog)
    assert pcb_native.device_matches({'mpn': 'PIC32CM1216MC00048-I/Y8X'}, 'pic32cm1216mc00048', catalog)
    assert not pcb_native.device_matches({'mpn': 'PIC32CM5164JH01048-made-up'}, 'pic32cm5164jh01048', catalog)
    assert not pcb_native.device_matches({'mpn': 'PIC32CM5164JH01032-I/U5B', 'value': 'pic32cm5164jh01048'}, 'pic32cm5164jh01048', catalog)
    assert not pcb_native.device_matches({'value': ''}, '', catalog)
    assert not pcb_native.device_matches({'value': 'anything'}, '../anything', catalog)


def test_full_saved_product_circuit_pad_coverage(tmp_path):
    """Use the reproducible product template, not a user-specific saved file."""
    import json
    import pytest
    from pathlib import Path
    from tools import pp_eda, store
    from tools.pp_web import product
    from tools.pp_web.server import App, ADAPTERS
    if not pp_eda.available():
        pytest.skip('EDA native module required')
    board = json.loads((store.board('ev15n46a') / 'board.json').read_text(encoding='utf8'))
    made = product.convert(board, {'ext1': 'oledc', 'ext2': 'rotaryr'}, ADAPTERS)
    app = App(made['board'], None, workspace=tmp_path/'full.json')
    app.project.data['design'] = made['design']
    app.load_bench(made['bench'])
    doc = app.project_document()
    source = Path('eda/examples/mc00_rotary_oled/experimental-layout/MC00-rotary-OLED-EXPERIMENTAL.kicad_pcb')
    doc['views']['pcb']['native'] = pcb_native.load(doc, {'board': source.read_text(encoding='utf8'), 'project': source.with_suffix('.kicad_pro').read_text(encoding='utf8')})
    result = pcb_probe.bindings(doc, pcb.pin_map)
    from collections import Counter
    counts = Counter(result[c['reference']][p['number']]['status'] for c in doc['views']['pcb']['native']['design']['components'] for p in (c.get('footprint') or {}).get('pads', []))
    assert counts == {'mapped': 282, 'no_connect': 6, 'mechanical': 2}
    assert sum(p['status'] == 'mapped' for pads in result.values() for p in pads.values()) == 280
    assert result['U3']['15']['telemetry']['bit'] == 0
    assert result['U4']['7']['telemetry']['bit'] == 15
    assert result['D3']['2']['telemetry']['kind'] == 'indicator_bit'
    assert 'not electrically modelled' in result['U2']['1']['unavailable']
    assert 'not electrically modelled' in result['R9']['1']['unavailable']
    coverage = pcb_probe.report(doc, result)
    assert coverage['binding_complete']
    assert not coverage['electrical_model_complete']
    assert coverage['unique_mapped_terminals'] == 280
    assert not coverage['missing_model_profiles']


def test_new_model_definition_reuses_renamed_parts_and_slots_without_code(tmp_path, monkeypatch):
    import json
    from tools.pp_web import probe_catalog
    doc = fixture()
    doc['components'][0]['ref'] = 'R200'
    native = doc['views']['pcb']['native']
    native['design']['components'][0]['reference'] = 'R200'
    native['design']['components'][1]['reference'] = 'J300'
    for node in native['design']['nets'][0]['nodes']:
        node['reference'] = {'R1': 'R200', 'J1': 'J300'}[node['reference']]
    native['graph_signature'] = pcb_native.signature(doc)
    doc['design'] = {'twin': 'b42', 'circuits': {'slot9': {'model': 'new-model', 'parts': {'driver': 'J300'}}}}
    path = tmp_path/'catalog.json'
    catalog = {'schema': 1, 'circuits': {'new-model': {'signals': [
        {'part': 'driver', 'pins': ['1'], 'kind': 'model_bit', 'property': 'latch', 'bits': [7]}]}}}
    path.write_text(json.dumps(catalog), encoding='utf8')
    monkeypatch.setattr(probe_catalog, 'PATH', path)
    result = pcb_probe.bindings(doc, pcb.pin_map)
    assert result['J300']['1']['telemetry'] == {'kind': 'model_bit', 'property': 'slot9.latch', 'bit': 7, 'twin': 'b42'}
    assert result['R200']['1']['telemetry'] == result['J300']['1']['telemetry']
    revision = pcb_probe.report(doc, result)['catalog_sha256']
    catalog['circuits']['new-model']['signals'][0]['bits'] = [6]
    path.write_text(json.dumps(catalog), encoding='utf8')
    changed = pcb_probe.bindings(doc, pcb.pin_map)
    assert changed['J300']['1']['telemetry']['bit'] == 6
    assert pcb_probe.report(doc, changed)['catalog_sha256'] != revision
    catalog['circuits'].clear()
    path.write_text(json.dumps(catalog), encoding='utf8')
    report = pcb_probe.report(doc, pcb_probe.bindings(doc, pcb.pin_map))
    assert report['missing_model_profiles'] == ['new-model']
    assert not report['electrical_model_complete']


def test_invalid_model_definition_refuses_silent_bit_mapping():
    import json
    import pytest
    from tools.pp_web.probe_catalog import parse
    invalid = {'schema': 1, 'circuits': {'bad': {'signals': [
        {'part': 'driver', 'pins': ['1'], 'kind': 'model_bit', 'property': 'latch', 'bits': [True]}]}}}
    with pytest.raises(ValueError, match='Invalid probe bit'):
        parse(json.dumps(invalid))


def test_template_preparation_needs_no_saved_demo_and_persists_no_derived_bindings(tmp_path):
    import json
    import pytest
    from pathlib import Path
    from tools import pp_eda
    from scripts.prepare_pcb_probe import prepare
    from tools.pp_web.server import App
    if not pp_eda.available():
        pytest.skip('EDA native module required')
    output = tmp_path/'fresh.json'
    source = Path('eda/examples/mc00_rotary_oled/experimental-layout/MC00-rotary-OLED-EXPERIMENTAL.kicad_pcb')
    assert prepare(None, output, source)['mapped'] == 282
    saved = json.loads(output.read_text(encoding='utf8'))
    assert 'pcb_probe_report' not in saved['project']
    assert 'pcb_probe_bindings' not in saved['project']
    doc = App(None, None, workspace=output).project_document()
    assert doc['pcb_probe_report']['binding_complete']
    assert doc['pcb_probe_report']['counts']['mapped'] == 282
    before = output.read_bytes()
    with pytest.raises(ValueError, match='new output'):
        prepare(None, output, source)
    assert output.read_bytes() == before


def test_readonly_signal_snapshot_has_no_stale_or_invented_values():
    binding={'status':'mapped','endpoints':['pin:b1/PA18','R1.a']}
    targets={'b1':{'running':True,'levels':{'a':1<<18},'clicks':{'ext2.outputs':256}}}
    solved={'nets':{'R1.a':3.298},'solver':'dc'}
    sample=pcb_probe.sample(binding,targets,solved,'b1')
    assert sample['digital'][0]['level']==1 and sample['volts']==3.298
    model={**binding,'telemetry':{'kind':'model_bit','twin':'b1','property':'ext2.outputs','bit':8}}
    assert pcb_probe.sample(model,targets,solved,'b1')['level']==1
    assert 'volts' not in pcb_probe.sample(model,targets,solved,'b1')
    targets['b1']['running']=False
    assert not pcb_probe.sample(binding,targets,solved,'b1')['available']
    assert 'volts' not in pcb_probe.sample(binding,targets,solved,'b1')
    assert not pcb_probe.sample({'status':'no_connect'},targets,solved)['available']
    assert 'reason' in pcb_probe.sample({**binding,'unavailable':'Copper island disconnected'},targets,solved)

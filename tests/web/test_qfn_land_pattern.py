"""Exact U5B copper, stencil, identity and unsupported-terminal boundaries."""
import asyncio
from copy import deepcopy
import io
import json
from pathlib import Path
import zipfile

import pytest

from scripts.build_chip_packages import generate
from scripts.build_qfn_footprints import footprint
from tools import pp_eda
from tools.pp_web import pcb, pcb_export, pcb_probe
from tools.pp_web.server import App

ROOT = Path(__file__).resolve().parents[2]
BOARD = 'chip-pic32cm5164jh01048-qfn48'
FOOTPRINT = 'Microchip_U5B_QFN-48-1EP_7x7mm_P0.5mm_EP5.25x5.25mm'


def edit(app, action, **kw):
    assert asyncio.run(app.request({'type': 'pcb-edit', 'action': action, **kw})) is None


def placed(tmp_path):
    app = App(BOARD, None, workspace=tmp_path/'workspace.json')
    chip = app.project_document()['components'][0]
    assert pcb.options(chip) == [FOOTPRINT]
    edit(app, 'assign', component=chip['id'], footprint=FOOTPRINT)
    edit(app, 'place', component=chip['id'], at=[15, 20], rotation=90)
    edit(app, 'outline', width=50, height=40)
    return app, chip['id']


def test_source_dimensions_and_stencil_are_separate_from_copper():
    fp = pcb.LIBRARY[FOOTPRINT]
    pads = {p['number']: p for p in fp['pads']}
    assert set(pads) == set(map(str, range(1, 50)))
    assert len(fp['paste_apertures']) == 16
    assert 'DS60001632' in fp['source'] and 'gitlab' not in fp['source']
    assert (pads['1']['x'], pads['1']['y'], pads['1']['width'], pads['1']['height']) == (-3.45, -2.75, .85, .3)
    assert (pads['13']['x'], pads['13']['y'], pads['13']['width'], pads['13']['height']) == (-2.75, 3.45, .3, .85)
    assert (pads['25']['x'], pads['25']['y']) == (3.45, 2.75)
    assert (pads['37']['x'], pads['37']['y']) == (2.75, -3.45)
    ep = pads['49']
    assert (ep['x'], ep['y'], ep['width'], ep['height']) == (0, 0, 5.25, 5.25)
    assert 'F.Paste' not in ep['layers']
    for aperture in fp['paste_apertures']:
        assert aperture['number'] == '' and aperture['layers'] == ['F.Paste']
        assert abs(aperture['x'])+aperture['width']/2 < ep['width']/2
        assert abs(aperture['y'])+aperture['height']/2 < ep['height']/2


def test_generation_is_current_and_preserves_existing_line_endings(tmp_path):
    target = tmp_path/'tools/pp_web/chips/catalog.json'
    target.parent.mkdir(parents=True)
    target.write_bytes((ROOT/'tools/pp_web/chips/catalog.json').read_bytes())
    paths = generate(tmp_path)
    assert any(p.name == FOOTPRINT+'.kicad_mod' for p in paths)
    for p in paths:
        assert p.read_bytes().replace(b'\r\n', b'\n') == (ROOT/p.relative_to(tmp_path)).read_bytes().replace(b'\r\n', b'\n')
    legacy = tmp_path/'tools/pp_web/boards/chip-avr64ea48-tqfp48/top.svg'
    raw = legacy.read_bytes().replace(b'\n', b'\r\n')
    legacy.write_bytes(raw)
    generate(tmp_path)
    assert legacy.read_bytes() == raw


@pytest.mark.parametrize('bad', ['window_overlap', 'window_outside', 'contact_overlap', 'nan'])
def test_invalid_land_or_stencil_geometry_is_refused(bad):
    chip = json.loads((ROOT/'tools/pp_web/chips/catalog.json').read_text())[-1]
    package = deepcopy(chip['packages'][0])
    if bad == 'window_overlap': package['land_pattern']['paste']['window_mm'] = [2, 2]
    if bad == 'window_outside': package['land_pattern']['paste']['columns'] = 8
    if bad == 'contact_overlap': package['land_pattern']['contact_size_mm'][1] = .6
    if bad == 'nan': package['land_pattern']['contact_span_mm'][0] = float('nan')
    with pytest.raises(ValueError, match='Invalid'):
        footprint(chip, package)


def test_all_numbered_bindings_ep_isolation_grounding_and_reload(tmp_path):
    app, cid = placed(tmp_path)
    doc = app.project_document()
    chip = next(c for c in doc['components'] if c['id'] == cid)
    bindings = doc['pcb_probe_bindings'][cid]
    assert set(bindings) == set(map(str, range(1, 50)))
    for pin in chip['pins']:
        binding = bindings[pin['number']]
        assert binding['name'] == pin['name'] and binding['owners'] == ['b1']
        if pin['name'].startswith(('PA', 'PB')):
            assert 'pin:b1/'+pin['name'] in binding['endpoints']
            assert 'unavailable' not in binding
        else:
            assert 'Package wiring reference' in binding['unavailable']
    assert 'pin:b1/PA19' in bindings['28']['endpoints']
    assert bindings['49']['name'] == 'EP' and 'rail:GND' not in bindings['49']['endpoints']
    app.load_bench({'parts': [], 'wires': [['hole:b1/U.49', 'rail:GND']]})
    ground = app.project_document()['pcb_probe_bindings'][cid]['49']
    assert 'unavailable' not in ground and 'rail:GND' in ground['endpoints']
    assert pcb_probe.sample(ground, {'b1': {'running': True}}, {'nets': {'rail:GND': 0}})['volts'] == 0
    assert not pcb_probe.sample(ground, {'b1': {'running': False}}, {'nets': {'rail:GND': 0}})['available']
    app.save_workspace()
    restored = App(None, None, workspace=app.workspace_file).project_document()
    assert restored['pcb_pin_maps'][cid] == doc['pcb_pin_maps'][cid]
    assert restored['views']['pcb'] == doc['views']['pcb']


@pytest.mark.skipif(not pp_eda.available(), reason='EDA native module required')
def test_native_qfn_roundtrip_edits_keep_identity_stencil_and_review_gate(tmp_path):
    from tools.pp_web import pcb_native, pcb_routing
    app, cid = placed(tmp_path)
    before = deepcopy(app.project_document())
    reference = next(c['ref'] for c in before['components'] if c['id'] == cid)
    source = pp_eda.from_project(pcb_routing.core_document(before, pcb.pin_map, []), pcb.ROOT)
    board = pp_eda.save_board(source['design'])
    edit(app, 'import-kicad', board=board)
    imported = deepcopy(app.project_document())

    def check(doc):
        native = doc['views']['pcb']['native']
        chip = next(c for c in native['design']['components'] if c['reference'] == reference)
        assert chip['mpn'] == 'pic32cm5164jh01048'
        assert chip['value'] == 'PIC32CM5164JH01048 · QFN48'
        assert len(chip['footprint']['pads']) == 65
        assert len(pcb_native.copper_pads(chip)) == 49
        assert sum(p['layers'] == ['F.Paste'] for p in chip['footprint']['pads']) == 16
        bindings = doc['pcb_probe_bindings'][reference]
        assert set(bindings) == set(map(str, range(1, 50)))
        assert all(p['status'] == 'mapped' for p in bindings.values())
        assert 'pin:b1/PA19' in bindings['28']['endpoints']
        assert bindings['49']['name'] == 'EP'
        assert 'rail:GND' not in bindings['49']['endpoints']
        assert 'Package wiring reference' in bindings['49']['unavailable']
        assert doc['pcb_probe_report']['counts'] == {'mapped': 49}
        assert doc['pcb_probe_report']['binding_complete']
        assert not doc['pcb_probe_report']['electrical_model_complete']
        assert doc['nets'] == before['nets'] and doc['connections'] == before['connections']
        assert doc['views']['circuit'] == before['views']['circuit']
        assert doc['views']['simulation'] == before['views']['simulation']
        assert not doc['pcb_native_report']['ready']
        assert 'complete product circuit' in ' '.join(doc['pcb_routed_report']['blockers'])
        return chip

    chip = check(imported)

    def native_edit(action, **kw):
        n = app.project.data['views']['pcb']['native']
        edit(app, action, session=n['session'], revision=n['revision'], **kw)

    native_edit('native-edit', command={'type': 'place_footprint', 'reference': reference,
                                      'at': [chip['placement']['at'][0]+1000000, chip['placement']['at'][1]], 'rotation': 180000})
    moved = deepcopy(app.project_document())
    check(moved)
    native_edit('native-undo')
    check(app.project_document())
    assert app.project.data['views']['pcb']['native']['design'] == imported['views']['pcb']['native']['design']
    native_edit('native-redo')
    check(app.project_document())
    app.save_workspace()
    restored = App(None, None, workspace=app.workspace_file).project_document()
    check(restored)
    archive, _, report = pcb_export.build(restored, 'review')
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        final = pp_eda.load_board(z.read('board.kicad_pcb').decode())['design']
        assert next(c for c in final['components'] if c['reference'] == reference) == check(restored)
        assert not any(n.endswith('.gbr') for n in z.namelist())
    assert not report['ready']
    with pytest.raises(ValueError, match='Export blocked'):
        pcb_export.build(restored, 'fabrication')


@pytest.mark.parametrize('value', [None, True, '0', float('nan'), float('inf'), 1.5, 2**32])
def test_snapshot_does_not_invent_low_from_invalid_masks(value):
    binding = {'status': 'mapped', 'endpoints': ['pin:b1/PA19']}
    result = pcb_probe.sample(binding, {'b1': {'running': True, 'levels': {'a': value}}}, {})
    assert not result['available'] and result['digital'] == []


@pytest.mark.parametrize('engine', ['core', 'python'])
def test_cam_preserves_stencil_windows_without_copper_or_full_ep_paste(tmp_path, monkeypatch, engine):
    gerbonara = pytest.importorskip('gerbonara')
    if engine == 'core' and not pp_eda.available(): pytest.skip('Rust EDA module not installed')
    app, _ = placed(tmp_path)
    if engine == 'python': monkeypatch.setattr(pp_eda, 'available', lambda: False)
    raw, _, report = pcb_export.build(app.project_document(), 'review')
    assert report['mode'] == 'review'
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        files = {}
        for name in ('F_Cu.gtl', 'F_Paste.gtp'):
            path = tmp_path/name
            path.write_bytes(archive.read(name))
            files[name] = gerbonara.GerberFile.open(path)
    copper = [o for o in files['F_Cu.gtl'].objects if type(o).__name__ == 'Flash']
    paste = [o for o in files['F_Paste.gtp'].objects if type(o).__name__ == 'Flash']
    assert len(copper) == 49 and len(paste) == 64
    assert all(abs(o.x-15) > 1e-6 or abs(o.y-20) > 1e-6 for o in paste)
    assert sum(abs(o.x-15) < 1e-6 and abs(o.y-20) < 1e-6 for o in copper) == 1

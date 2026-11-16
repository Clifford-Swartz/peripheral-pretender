# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The Rust EDA core through its Python binding (tools/pp_eda), and the web
PCB tools that now call it. Skipped as a whole when the module has not been
built (py scripts/build_eda.py); the pure-Python fallback has its own test
at the end, which always runs."""
import asyncio
import hashlib
import io
import json
import shutil
import subprocess
import sys
import zipfile
from copy import deepcopy
from pathlib import Path

import pytest

from tools import pp_eda

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / 'eda' / 'examples' / 'mc00_minimum'
GOLDEN = EXAMPLE / 'golden'
STEM = 'MC00-minimum-system'

native = pytest.mark.skipif(not pp_eda.available(), reason=f'EDA core: {pp_eda.why_unavailable()}')


def golden_design():
    return json.loads((GOLDEN / 'design.json').read_text(encoding='utf8'))


@native
def test_version_and_dialect():
    assert pp_eda.version() == '0.1.0'
    assert pp_eda.kicad_dialect() == (20260206, 20241229)


@native
def test_board_description_is_what_the_generator_writes():
    """board.json is generated from the chip's support-circuit record: the
    checked-in file must be what make_board.py writes today."""
    before = (EXAMPLE / 'board.json').read_bytes()
    out = subprocess.run([sys.executable, str(EXAMPLE / 'make_board.py')], capture_output=True, text=True)
    try:
        assert out.returncode == 0, out.stderr
        assert (EXAMPLE / 'board.json').read_bytes() == before
    finally:
        (EXAMPLE / 'board.json').write_bytes(before)
    board = json.loads(before)
    cited = [p for p in board['parts'] if 'DS60001638E' in p['source']]
    assert len(board['parts']) == 21 and len(cited) == 17
    assert all(p['source'] for p in board['parts'])


@native
def test_pipeline_reproduces_the_golden_board():
    files = pp_eda.build_board((EXAMPLE / 'board.json').read_text(encoding='utf8'), pp_eda.profile('jlcpcb-2layer-1oz'))
    report = json.loads(files['report.json'])
    steps = {s['step']: s for s in report['steps']}
    assert (steps['netlist']['components'], steps['netlist']['nets']) == (21, 13)
    assert steps['erc']['errors'] == 0
    assert (steps['route']['connections'], steps['route']['routed'], steps['route']['failed']) == (53, 53, [])
    assert (steps['drc']['errors'], steps['drc']['unrouted'], steps['drc']['skipped_rules']) == (0, 0, [])
    assert steps['kicad']['re_read_identical'] and steps['kicad']['dialect'] == 20260206
    for packet in steps['fabrication']['packets']:
        assert packet['read_back']['ok'] and packet['read_back']['plated_holes'] == 32
        assert all(layer['differing_pixels'] == 0 for layer in packet['read_back']['layers'])
    golden = json.loads((GOLDEN / 'report.json').read_text(encoding='utf8'))
    assert {name: hashlib.sha256(data).hexdigest() for name, data in files.items() if name != 'report.json'} == golden['sha256']
    for name in (f'{STEM}-jlcpcb-gerbers.zip', f'{STEM}-pcbway-gerbers.zip'):
        z = zipfile.ZipFile(io.BytesIO(files[name]))
        assert z.testzip() is None and len(z.namelist()) == 11
        assert z.read(f'{STEM}-F_Cu.gtl') == (GOLDEN / f'{STEM}-F_Cu.gtl').read_bytes()


@native
def test_kicad_board_loads_saves_and_checks():
    board = (GOLDEN / f'{STEM}.kicad_pcb').read_text(encoding='utf8')
    project = (GOLDEN / f'{STEM}.kicad_pro').read_text(encoding='utf8')
    read = pp_eda.load_board(board, project)
    assert read['issues'] == []
    assert read['design'] == golden_design()
    assert pp_eda.save_board(read['design']) == board
    rules = pp_eda.profile('jlcpcb-2layer-1oz')
    assert pp_eda.save_project(read['design'], rules, f'{STEM}.kicad_pro') == project
    report = pp_eda.check(read['design'], rules)
    assert (report['errors'], report['unrouted']) == (0, 0)
    assert pp_eda.check(read['design'], pp_eda.profile('pcbway-2layer-standard'))['errors'] == 0
    assert [f for f in pp_eda.erc(read['design']) if f['severity'] == 'error'] == []
    # A stray track next to a pad of another net.
    bad = deepcopy(read['design'])
    bad['board']['tracks'].append({'start': [1_500_000, 13_540_000], 'end': [5_500_000, 13_540_000], 'width': 200_000, 'layer': 'F.Cu', 'net': 'GND'})
    found = pp_eda.check(bad, rules)
    assert found['errors'] > 0 and 'clearance' in {v['rule'] for v in found['violations']}
    with pytest.raises(pp_eda.EdaError, match='not a KiCad board'):
        pp_eda.load_board('(kicad_sch (version 1))')


@native
def test_route_export_and_specctra():
    design = golden_design()
    rules = pp_eda.profile('jlcpcb-2layer-1oz')
    unrouted = deepcopy(design)
    unrouted['board']['tracks'], unrouted['board']['vias'] = [], []
    assert pp_eda.check(unrouted, rules)['unrouted'] == 53
    routed = pp_eda.route(unrouted, rules)
    assert routed['outcome']['routed'] == 53 and routed['outcome']['failed'] == []
    geometry = lambda d: [(t['net'], t['layer'], t['start'], t['end'], t['width']) for t in d['board']['tracks']]
    assert geometry(routed['design']) == geometry(design), 'the same board routes to the same copper'
    # Out to an external router and back.
    dsn = pp_eda.save_dsn(unrouted)
    assert dsn.startswith('(pcb "MC00 minimum system"') and '(net "VDDCORE"' in dsn
    packet = pp_eda.export(design, 'jlcpcb')
    assert packet['verification']['ok']
    bom = packet[f'{STEM}-jlcpcb-bom.csv'].decode('utf8').split('\r\n')
    assert bom[0] == 'Comment,Designator,Footprint,JLCPCB Part #（optional）'
    assert '100nF,"C2,C3,C4,C6,C8",C_0805_2012Metric,' in bom
    cpl = packet[f'{STEM}-jlcpcb-cpl.csv'].decode('utf8').split('\r\n')
    assert cpl[0] == 'Designator,Mid X,Mid Y,Layer,Rotation' and 'U1,22,17,Top,0' in cpl
    centroid = pp_eda.export(design, 'pcbway')[f'{STEM}-pcbway-centroid.csv'].decode('utf8')
    assert 'J2' not in centroid and 'U1,TQFP-48_7x7mm_P0.5mm,22mm,17mm' in centroid
    with pytest.raises(pp_eda.EdaError, match='unknown fabricator'):
        pp_eda.export(design, 'elsewhere')


@native
def test_independent_parser_reads_our_gerbers(tmp_path):
    gerbonara = pytest.importorskip('gerbonara', reason='install requirements-cam-test.txt for independent CAM validation')
    top = gerbonara.GerberFile.open(GOLDEN / f'{STEM}-F_Cu.gtl')
    assert top.file_attrs['.FileFunction'] == ('Copper', 'L1', 'Top', 'Signal')
    flashes = [o for o in top.objects if type(o).__name__ == 'Flash']
    assert len(flashes) == 102 + 18, 'every pad and via is one flash'
    (x0, y0), (x1, y1) = gerbonara.GerberFile.open(GOLDEN / f'{STEM}-Edge_Cuts.gm1').bounding_box()
    assert (x0, y0, x1, y1) == pytest.approx((-0.025, -0.025, 44.025, 34.025))
    drill = gerbonara.ExcellonFile.open(GOLDEN / f'{STEM}-PTH.drl')
    assert len(list(drill.objects)) == 32


def test_wasm_build_checks_the_golden_board(tmp_path):
    module = ROOT / 'tools' / 'pp_eda' / '_wasm' / 'nodejs' / 'pp_eda_wasm.js'
    node = shutil.which('node')
    if not module.exists() or not node:
        pytest.skip('the WebAssembly build (py scripts/build_eda.py --wasm) or node is not here')
    script = tmp_path / 'run.cjs'
    script.write_text(
        "const fs = require('fs');\n"
        "const eda = require(process.argv[2]);\n"
        "const design = fs.readFileSync(process.argv[3], 'utf8');\n"
        "const profile = fs.readFileSync(process.argv[4], 'utf8');\n"
        "const report = JSON.parse(eda.check(design, profile, false));\n"
        "const shapes = JSON.parse(eda.copper_shapes(design));\n"
        "const hit = JSON.parse(eda.hit_test(design, 17837500, 14250000, 'F.Cu', 0));\n"
        "let refused = false; try { eda.check('{', profile, false); } catch (e) { refused = true; }\n"
        "console.log(JSON.stringify({version: eda.version(), errors: report.errors, unrouted: report.unrouted,\n"
        "  shapes: shapes.length, rats: JSON.parse(eda.ratsnest(design)).length, hit: hit[0].item, refused}));\n",
        encoding='utf8')
    out = subprocess.run([node, str(script), str(module), str(GOLDEN / 'design.json'), str(pp_eda.PROFILES / 'jlcpcb-2layer-1oz.json')],
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    assert got == {'version': '0.1.0', 'errors': 0, 'unrouted': 0, 'shapes': 354, 'rats': 0,
                   'hit': {'type': 'pad', 'reference': 'U1', 'number': '1', 'index': 0}, 'refused': True}


def test_every_linked_crate_is_permissively_licensed():
    """eda/licences.py --check: no GPL, LGPL, AGPL or CC-BY-SA crate in
    Cargo.lock, and the table in eda/README.md is the current one."""
    if not shutil.which('cargo'):
        pytest.skip('cargo is not here')
    out = subprocess.run([sys.executable, str(ROOT / 'eda' / 'licences.py'), '--check'], capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stdout + out.stderr


def test_footprints_are_data_never_compiled_in():
    """The KiCad library is CC-BY-SA: it may be read at run time, never
    embedded. No crate source names the library folder in an include."""
    for path in (ROOT / 'eda' / 'crates').rglob('*.rs'):
        text = path.read_text(encoding='utf8')
        for line in text.splitlines():
            if 'include_str!' in line or 'include_bytes!' in line:
                assert 'library' not in line and '.kicad_mod' not in line, f'{path}: {line.strip()}'
    listed = (ROOT / 'eda' / 'library' / 'kicad-footprints' / 'ATTRIBUTION.txt').read_text(encoding='utf8')
    for mod in sorted((ROOT / 'eda' / 'library' / 'kicad-footprints').rglob('*.kicad_mod')):
        digest = hashlib.sha256(mod.read_bytes()).hexdigest()
        assert f'{digest}  {mod.parent.name}/{mod.name}' in listed, f'{mod.name} is not in ATTRIBUTION.txt as copied'


# ------------------------------------------------- the web tools on the core

def _app(tmp_path):
    from tools.pp_web.server import App
    app = App(None, None, workspace=tmp_path / 'routes.json')
    app.load_bench({'parts': [{'id': 'R' + str(i), 'type': 'resistor'} for i in range(1, 5)],
                    'wires': [['R1.a', 'R2.a'], ['R3.a', 'R4.a']]})
    edit = lambda action, **args: asyncio.run(app.request({'type': 'pcb-edit', 'action': action, **args}))
    components = app.project_document()['components']
    edit('outline', width=50, height=40)
    for c, at in zip(components, [[10, 15], [30, 15], [20, 5], [20, 25]]):
        assert edit('assign', component=c['id'], footprint='R_0805_2012Metric') is None
        assert edit('place', component=c['id'], at=at) is None
    return app, edit


def _pin(app, ref, number='a'):
    c = next(c for c in app.project_document()['components'] if c['ref'] == ref)
    return next(p['id'] for p in c['pins'] if p['number'] == number)


def _scenarios(app):
    """Routes written straight into the project (past the editor's own
    refusal), each a different fault."""
    from tools.pp_web import pcb, pcb_routing
    pads = pcb_routing.pads(app.project.data, pcb.LIBRARY, pcb.pin_map)
    net = lambda pin: pads[pin]['net']
    a, b, c, d = _pin(app, 'R1'), _pin(app, 'R2'), _pin(app, 'R3'), _pin(app, 'R4')
    route = lambda rid, p, q, points, layers: {'id': rid, 'a': p, 'b': q, 'net': net(p), 'points': points, 'layers': layers,
                                               'width': .25, 'via_diameter': .6, 'via_drill': .3}
    pa, pb, pc, pd = (pads[x]['at'] for x in (a, b, c, d))
    return {
        'clean': [route('r1', a, b, [pa, [pa[0], 10], [pb[0], 10], pb], ['F.Cu'] * 3)],
        'crossing': [route('r1', a, b, [pa, [pa[0], 10], [pb[0], 10], pb], ['F.Cu'] * 3), route('r2', c, d, [pc, pd], ['F.Cu'])],
        'bridged': [route('r1', a, b, [pa, [pa[0], 10], [pb[0], 10], pb], ['F.Cu'] * 3),
                    route('r2', c, d, [pc, [pc[0], 8], [pd[0], 20], pd], ['F.Cu', 'B.Cu', 'F.Cu'])],
        'over a pad': [route('r1', a, b, [pa, pb], ['F.Cu'])],
        'at the edge': [route('r1', a, b, [pa, [pa[0], .1], [pb[0], .1], pb], ['F.Cu'] * 3)],
    }


@native
def test_web_checks_agree_between_core_and_fallback(tmp_path, monkeypatch):
    """The PCB view's copper check gives the same findings, by kind and
    by the items named, whether the Rust core or the old Python does it."""
    from tools.pp_web import pcb, pcb_routing
    app, _ = _app(tmp_path)
    expected = {'clean': set(), 'crossing': {('short', ('r1', 'r2'))}, 'bridged': set(), 'at the edge': {('edge', ('r1',))}}
    for name, routes in _scenarios(app).items():
        data = deepcopy(app.project.data)
        data['views']['pcb']['routes'] = routes
        found = {}
        for engine in ('core', 'python'):
            with monkeypatch.context() as m:
                if engine == 'python':
                    m.setattr(pp_eda, '_native', None)
                result = pcb_routing.inspect(data, pcb.LIBRARY, pcb.pin_map)
            found[engine] = {(v['kind'], tuple(sorted(v['items']))) for v in result['violations']}
            assert all(set(v) >= {'kind', 'items', 'at', 'message'} for v in result['violations'])
        assert found['core'] == found['python'], name
        if name in expected:
            assert found['core'] == expected[name], name
        else:
            assert ('short', tuple(sorted(['r1', _pin(app, 'R1', 'b')]))) in found['core'], name


@native
def test_a_core_failure_is_reported_and_the_board_is_still_checked(tmp_path, monkeypatch):
    from tools.pp_web import pcb, pcb_routing
    app, _ = _app(tmp_path)
    data = deepcopy(app.project.data)
    data['views']['pcb']['routes'] = _scenarios(app)['crossing']
    def refuse(*args, **kwargs):
        raise pp_eda.EdaError('no such library')
    monkeypatch.setattr(pp_eda, 'from_project', refuse)
    kinds = {v['kind'] for v in pcb_routing.inspect(data, pcb.LIBRARY, pcb.pin_map)['violations']}
    assert kinds == {'check-error', 'short'}


@native
def test_web_export_is_made_by_the_core_and_reads_back(tmp_path):
    from tools.pp_web import pcb, pcb_export, pcb_routing
    app, _ = _app(tmp_path)
    app.project.data['views']['pcb']['routes'] = _scenarios(app)['bridged']
    doc = app.project_document()
    raw, name, report = pcb_export.build(doc)
    assert report['ready'] and report['via_count'] == 2 and report['cam_engine'] == 'pp-eda 0.1.0'
    z = zipfile.ZipFile(io.BytesIO(raw))
    top = z.read('F_Cu.gtl').decode()
    assert '%TF.GenerationSoftware,Peripheral Pretender,pp-eda,0.1.0*%' in top and '%TF.CreationDate,' in top
    assert '%AMPPRoundRect*' in top and top.count('D03*') == 8 + 2, 'eight rounded pads and two vias, each one flash'
    assert 'X19.087500Y32.000000' in z.read('PTH.drl').decode()
    # The same board through the core directly: the files read back as the model.
    read = pp_eda.from_project(pcb_routing.core_document(doc, pcb.pin_map, report_routes(doc)), pcb.ROOT)
    made = pp_eda.gerbers(read['design'], {'mask_expansion': pcb_export.MASK_EXPANSION, 'silk_clearance': pcb_export.SILK_CLEARANCE})
    assert made['verification']['ok'] and all(l['differing_pixels'] == 0 for l in made['verification']['layers'])
    assert made['verification']['plated_holes'] == 2


def report_routes(doc):
    from tools.pp_web import pcb, pcb_routing
    return pcb_routing.inspect(doc, pcb.LIBRARY, pcb.pin_map)['routes']


def test_without_the_module_the_web_tools_fall_back(tmp_path):
    """PP_EDA_NATIVE=0 stands for a checkout where the module was never
    built: the export still works, by the Python writer, and says so."""
    script = tmp_path / 'fallback.py'
    script.write_text(
        "import asyncio, io, json, sys, zipfile\n"
        "from pathlib import Path\n"
        "from tools import pp_eda\n"
        "from tools.pp_web import pcb_export\n"
        "from tools.pp_web.server import App\n"
        "app = App(None, None, workspace=Path(sys.argv[1]) / 'w.json')\n"
        "app.load_bench({'parts': [{'id': 'R1', 'type': 'resistor'}]})\n"
        "edit = lambda action, **a: asyncio.run(app.request({'type': 'pcb-edit', 'action': action, **a}))\n"
        "cid = app.project_document()['components'][0]['id']\n"
        "edit('outline', width=30, height=20); edit('assign', component=cid, footprint='R_0805_2012Metric'); edit('place', component=cid, at=[10, 10])\n"
        "raw, name, report = pcb_export.build(app.project_document(), 'review')\n"
        "names = sorted(zipfile.ZipFile(io.BytesIO(raw)).namelist())\n"
        "print(json.dumps({'available': pp_eda.available(), 'why': pp_eda.why_unavailable(), 'engine': report['cam_engine'], 'files': len(names)}))\n",
        encoding='utf8')
    import os
    env = dict(os.environ, PP_EDA_NATIVE='0', PYTHONPATH=str(ROOT))
    out = subprocess.run([sys.executable, str(script), str(tmp_path)], capture_output=True, text=True, cwd=ROOT, env=env, timeout=300)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert got == {'available': False, 'why': 'disabled by PP_EDA_NATIVE=0', 'engine': 'python', 'files': 11}
    if not pp_eda.available():
        with pytest.raises(pp_eda.EdaError, match='not available'):
            pp_eda.version()

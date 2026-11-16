"""KiCad snapshots preserve sources and cannot leak into legacy CAM export."""
from copy import deepcopy
from pathlib import Path
import io
import zipfile
import pytest
from tools import pp_eda
from tools.pp_web import pcb_native, pcb_export
from tests.web.test_pcb import setup, edit

pytestmark = pytest.mark.skipif(not pp_eda.available(), reason='EDA native module required')


def test_kicad_snapshot_round_trip_and_gates(tmp_path):
    app = setup(tmp_path)
    source = Path('eda/examples/mc00_minimum/golden/MC00-minimum-system.kicad_pcb').read_text(encoding='utf8')
    before = deepcopy(app.project_document())
    edit(app, 'import-kicad', board=source)
    doc = app.project_document()
    assert doc['nets'] == before['nets']
    assert doc['views']['simulation'] == before['views']['simulation']
    assert doc['views']['circuit'] == before['views']['circuit']
    assert doc['views']['pcb']['native']['board'] == source
    from tools.pp_web.server import App
    saved = App(None, None, workspace=app.workspace_file).project_document()
    assert saved['views']['pcb']['native'] == doc['views']['pcb']['native']
    archive, name, report = pcb_export.build(doc, 'review')
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        assert z.read('board.kicad_pcb').decode() == source
        assert not any(n.endswith('.gbr') for n in z.namelist())
    assert not report['ready']
    with pytest.raises(ValueError, match='Export blocked'):
        pcb_export.build(doc, 'fabrication')
    assert 'unsupported on an imported Rust PCB' in str(edit(app, 'outline', width=60, height=40))
    changed = deepcopy(doc)
    changed['nets'].append({'id': 'changed'})
    assert any('changed since import' in b for b in pcb_native.report(changed)['blockers'])
    invalid = deepcopy(app.project.data['views']['pcb'])
    assert edit(app, 'import-kicad', board='this is not a board')
    assert app.project.data['views']['pcb'] == invalid



def native_request(app, action, command=None, **overrides):
    n = app.project.data['views']['pcb']['native']
    args = {'revision': n.get('revision', 0), 'session': n.get('session') or n.get('original_sha256') or n['sha256']}
    if command is not None: args['command'] = command
    args.update(overrides)
    return edit(app, action, **args)


def test_rust_physical_edit_undo_redo_persist_and_preserve_circuit(tmp_path):
    app = setup(tmp_path)
    source = Path('eda/examples/mc00_minimum/golden/MC00-minimum-system.kicad_pcb').read_text(encoding='utf8')
    assert edit(app, 'import-kicad', board=source) is None
    doc = deepcopy(app.project_document())
    original = deepcopy(doc['views']['pcb']['native']['design'])
    footprint = next(c for c in original['components'] if c['reference'] == 'U1')
    at = [footprint['placement']['at'][0] + 1000000, footprint['placement']['at'][1]]
    command = {'type': 'place_footprint', 'reference': 'U1', 'at': at, 'rotation': 90000}
    assert native_request(app, 'native-edit', command) is None
    moved = app.project_document()
    assert moved['nets'] == doc['nets'] and moved['connections'] == doc['connections']
    assert moved['views']['simulation'] == doc['views']['simulation']
    assert moved['views']['circuit'] == doc['views']['circuit']
    assert moved['views']['pcb']['native']['design']['board']['tracks'] == original['board']['tracks']
    assert moved['pcb_native_report']['undo_available']
    from tools.pp_web.server import App
    saved = App(None, None, workspace=app.workspace_file)
    assert native_request(saved, 'native-undo') is None
    assert saved.project.data['views']['pcb']['native']['design'] == original
    assert native_request(saved, 'native-redo') is None
    assert saved.project.data['views']['pcb']['native']['design'] == moved['views']['pcb']['native']['design']
    assert native_request(saved, 'native-edit', command, revision=0)
    assert native_request(saved, 'native-undo', session='old-board')


def test_track_delete_and_atomic_failure_are_reversible(tmp_path):
    app = setup(tmp_path)
    source = Path('eda/examples/mc00_minimum/golden/MC00-minimum-system.kicad_pcb').read_text(encoding='utf8')
    assert edit(app, 'import-kicad', board=source) is None
    native = deepcopy(app.project.data['views']['pcb']['native'])
    track = native['design']['board']['tracks'][0]
    command = {'type': 'delete_tracks', 'uuids': [track['uuid']]}
    bad = {'type': 'batch', 'edits': [command, {'type': 'place_footprint', 'reference': 'missing', 'at': [0, 0], 'rotation': 0}]}
    assert native_request(app, 'native-edit', bad)
    assert app.project.data['views']['pcb']['native'] == native
    assert native_request(app, 'native-edit', command) is None
    assert len(app.project.data['views']['pcb']['native']['design']['board']['tracks']) == len(native['design']['board']['tracks']) - 1
    assert native_request(app, 'native-undo') is None
    assert app.project.data['views']['pcb']['native']['design'] == native['design']
    # A new edit after undo discards the redo branch.
    c = native['design']['components'][0]
    move = {'type': 'place_footprint', 'reference': c['reference'], 'at': [1000000, 1000000], 'rotation': 0}
    assert native_request(app, 'native-edit', move) is None
    assert not app.project_document()['pcb_native_report']['redo_available']


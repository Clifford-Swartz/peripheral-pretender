"""Physical copper faults affect digital model attachments, not the intended graph."""
import asyncio
from copy import deepcopy
from pathlib import Path
import pytest
from tools import pp_eda
from tools.pp_web import pcb_routed, pcb_probe, pcb
from tools.pp_web.server import App
from scripts.prepare_pcb_probe import prepare

pytestmark = pytest.mark.skipif(not pp_eda.available(), reason='EDA native module required')
BOARD = Path('eda/examples/mc00_rotary_oled/experimental-layout/MC00-rotary-OLED-EXPERIMENTAL.kicad_pcb')
CLOCK_TRACK = '1be428a4-7bf4-857c-8544-1dfe69a5d803'


def request(app, action, **args):
    n = app.project.data['views']['pcb']['native']
    return asyncio.run(app.request({'type': 'pcb-edit', 'action': action,
                                  'session': n['session'], 'revision': n['revision'], **args}))


def test_cut_undo_mode_and_reload_preserve_intended_circuit(tmp_path):
    output = tmp_path/'board.json'
    prepare(None, output, BOARD)
    app = App(None, None, workspace=output)
    before = deepcopy(app.project_document())
    assert not before['pcb_routed_report']['split_nets']
    assert all(c['connected'] for c in before['pcb_routed_report']['circuits'].values())
    assert request(app, 'simulate-routed', enabled=True) is None
    assert request(app, 'native-edit', command={'type': 'delete_tracks', 'uuids': [CLOCK_TRACK]}) is None
    after = app.project_document()
    assert not after['pcb_routed_report']['circuits']['ext1']['connected']
    assert after['pcb_routed_report']['circuits']['ext2']['connected']
    assert not app.wired['ext1']['plugged'] and app.wired['ext2']['plugged']
    assert 'ext1' not in app.primary.renode_clicks()
    assert 'ext2' in app.primary.renode_clicks()
    assert 'disconnected' in after['pcb_probe_bindings']['DS1']['14']['unavailable']
    assert 'unavailable' not in after['pcb_probe_bindings']['U1']['28']
    assert after['nets'] == before['nets'] and after['connections'] == before['connections']
    assert after['views']['circuit'] == before['views']['circuit']
    saved = App(None, None, workspace=output)
    assert saved.project.data['views']['pcb']['simulate_routed']
    assert not saved.wired['ext1']['plugged']
    assert request(saved, 'native-undo') is None
    assert saved.wired['ext1']['plugged']
    assert 'ext1' in saved.primary.renode_clicks()
    assert saved.project.data['views']['pcb']['native']['design'] == before['views']['pcb']['native']['design']
    assert request(saved, 'native-redo') is None
    assert not saved.wired['ext1']['plugged']
    assert request(saved, 'simulate-routed', enabled=False) is None
    assert saved.wired['ext1']['plugged']
    assert 'unavailable' not in saved.project_document()['pcb_probe_bindings']['DS1']['14']


def test_routed_mode_rejects_unbound_and_unsupported_copper_errors(tmp_path):
    output = tmp_path/'board.json'
    prepare(None, output, BOARD)
    app = App(None, None, workspace=output)
    doc = app.project_document()
    report = deepcopy(doc['pcb_native_report'])
    report['drc']['violations'].append({'severity': 'error', 'rule': 'clearance'})
    result = pcb_routed.inspect(doc, doc['pcb_probe_bindings'], report, pcb.pin_map)
    assert result['blockers']
    assert not any(c['connected'] for c in result['circuits'].values())
    result['enabled'] = True
    constrained = deepcopy(doc['pcb_probe_bindings'])
    pcb_routed.constrain_probes(constrained, result, report['connectivity'])
    assert 'simulation blocked' in constrained['U1']['28']['unavailable']
    doc['nets'].append({'id': 'changed', 'pins': [], 'rails': []})
    bindings = pcb_probe.bindings(doc, pcb.pin_map)
    assert pcb_routed.inspect(doc, bindings, report, pcb.pin_map)['blockers']


def test_no_routed_definition_is_explicit_not_silently_connected(tmp_path):
    output = tmp_path/'board.json'
    prepare(None, output, BOARD)
    app = App(None, None, workspace=output)
    doc = app.project_document()
    doc['design']['circuits']['ext1']['model'] = 'unknown-model'
    report = pcb_routed.inspect(doc, doc['pcb_probe_bindings'], doc['pcb_native_report'], pcb.pin_map)
    assert any('no routed-connection definition' in b for b in report['blockers'])


def test_routed_host_uses_explicit_device_identity_not_display_value(tmp_path):
    output = tmp_path/'board.json'
    prepare(None, output, BOARD)
    doc = App(None, None, workspace=output).project_document()
    chip = next(c for c in doc['views']['pcb']['native']['design']['components'] if c['reference'] == 'U1')
    exact = chip['value']
    chip.update(mpn=exact, value='Friendly chip · TQFP48')
    result = pcb_routed.inspect(doc, doc['pcb_probe_bindings'], doc['pcb_native_report'], pcb.pin_map)
    assert all(c['connected'] for c in result['circuits'].values())
    chip.update(mpn='different-chip', value=exact)
    result = pcb_routed.inspect(doc, doc['pcb_probe_bindings'], doc['pcb_native_report'], pcb.pin_map)
    assert not any(c['connected'] for c in result['circuits'].values())

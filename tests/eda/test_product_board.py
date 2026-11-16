# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The owner's example as a board through the EDA core
(eda/examples/mc00_rotary_oled): the product design of the rotary/OLED
prototype, every part with its footprint, as far as the core takes it.

The board is not finished and the tests hold it to saying so: one part has
no footprint, the router leaves connections unmade, and no fabrication
file is written until both are fixed.
"""
import importlib.util
import json
from pathlib import Path

import pytest

from tools import pp_eda

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / 'eda' / 'examples' / 'mc00_rotary_oled'
LIBRARIES = [ROOT / 'eda' / 'library' / name for name in ('kicad-footprints', 'pp-footprints')]

native = pytest.mark.skipif(not pp_eda.available(), reason=f'EDA core: {pp_eda.why_unavailable()}')


@pytest.fixture(scope='module')
def example():
    spec = importlib.util.spec_from_file_location('mc00_rotary_oled', EXAMPLE / 'make_board.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_board_is_the_conversion_with_a_footprint_for_each_part(example):
    board, desc, info = example.build()
    # board.json is what the generator writes: nothing is edited by hand
    assert json.loads((EXAMPLE / 'board.json').read_text(encoding='utf8')) == board
    parts = {p['ref']: p for p in board['parts']}
    # The chip, 79 of the conversion's 80 parts, and the supply header
    assert len(parts) == 81 and len(info['parts']) == 80
    assert desc['missing'] == [{'ref': 'SW2', 'what': 'EC12D1564402', 'why': desc['missing'][0]['why']}]
    assert 'drawing No.1' in desc['missing'][0]['why']
    assert any('Not on this board, no footprint: SW2' in note for note in board['notes'])
    # Every footprint named is a file of one of the two libraries
    for part in parts.values():
        lib, name = part['footprint'].split(':')
        assert any((root / f'{lib}.pretty' / f'{name}.kicad_mod').is_file() for root in LIBRARIES), part['ref']
        assert part['source'], part['ref']
    listed = (LIBRARIES[0] / 'ATTRIBUTION.txt').read_text(encoding='utf8')
    for path in LIBRARIES[0].glob('*.pretty/*.kicad_mod'):
        assert f'{path.parent.name}/{path.name}' in listed
    assert 'page 20' in (LIBRARIES[1] / 'README.txt').read_text(encoding='utf8')
    # Part numbers where a record's source names one, and nowhere else
    mpn = {ref: p.get('mpn') for ref, p in parts.items() if p.get('mpn')}
    assert mpn == {'U1': 'PIC32CM1216MC00048-I/Y8X', 'DS1': 'PSP27801', 'U2': 'TPS61041DBVR',
                   'D1': 'RB480KTL', 'D2': 'PMEG3010ER,115', 'FB2': 'BLM21PG221SN1D'}
    assert parts['FB2']['value'] == 'bead 220R@100MHz'
    assert parts['FB2']['manufacturer'] == 'Murata'
    assert desc['missing'][0]['ref'] == 'SW2'
    assert info['gaps'] == []
    assert parts['DS1']['footprint'] == 'PP_Display:PSP27801_FPC34_P0.7mm_Solder'
    assert parts['U3']['footprint'] == 'Package_SO:SOIC-16_3.9x9.9mm_P1.27mm'
    assert parts['U2']['footprint'] == 'Package_TO_SOT_SMD:SOT-23-5'
    # The nets are the product design's: the display's chip select on the
    # chip's pin 26 (PA17), its two VCC pins and the boost output together
    net = lambda ref, number: next(p.get('net') for p in parts[ref]['pins'] if p['number'] == number)  # noqa: E731
    assert net('DS1', '9') == net('U1', '26') == 'PA17'
    assert net('DS1', '3') == net('DS1', '33') == net('D2', '1') == 'EXT1.VCC_15V'
    assert net('U3', '11') == net('U4', '11') == net('DS1', '14') == net('U1', '28') == 'PA19'
    assert net('DS1', '34') == 'GND' and net('DS1', '4') == 'VDD'
    # A diode's and an LED's pad 1 is the cathode
    assert net('D2', '2') == 'EXT1.SW'
    led = next(ref for ref, note in info['parts'].items() if note['record'] == 'led1')
    assert net(led, '1') == 'GND'
    # Open pins are marked, not left to look forgotten
    assert [p['number'] for p in parts['DS1']['pins'] if p.get('no_connect')] == ['1', '16']


@native
def test_external_router_accepts_exported_pin_identifiers():
    """Optional real DSN/SES integration, not a round trip through our writer."""
    import os
    configured = os.environ.get('PP_EDA_ROUTER_COMMAND')
    if not configured:
        pytest.skip('set PP_EDA_ROUTER_COMMAND to a local router command JSON file')
    spec = importlib.util.spec_from_file_location('router_example', EXAMPLE / 'make_board.py')
    example = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(example)
    design = json.loads((EXAMPLE.parent / 'mc00_minimum/golden/design.json').read_text(encoding='utf8'))
    design['components'] = [c for c in design['components'] if c['reference'] in ('R1', 'R2')]
    design['nets'] = [{'name': 'TEST', 'class': 'Default', 'nodes': [
        {'reference': 'R1', 'pin': '1'}, {'reference': 'R2', 'pin': '1'}]}]
    design['board']['tracks'], design['board']['vias'] = [], []
    rules = pp_eda.profile('jlcpcb-2layer-1oz')
    command = json.loads(Path(configured).read_text(encoding='utf8'))
    routed, evidence = example.external_route(design, rules, command)
    assert routed['outcome']['connections'] == routed['outcome']['routed'] == 1
    assert routed['outcome']['failed'] == []
    assert pp_eda.check(routed['design'], rules)['errors'] == 0
    assert evidence['router-output.ses'] and evidence['router.log']


@native
def test_external_router_success_is_checked_before_fabrication(example, monkeypatch):
    """A router can exit successfully while importing no nets at all."""
    from types import SimpleNamespace

    def netless_success(args, **kwargs):
        dsn, ses = Path(args[1]), Path(args[2])
        assert '"U1"-"44"' in dsn.read_text(encoding='utf8')
        ses.write_text('(session "empty" (routes (resolution um 1000) (network_out)))',
                       encoding='utf8')
        return SimpleNamespace(returncode=0, stdout='Successfully routed', stderr='')

    monkeypatch.setattr(example.subprocess, 'run', netless_success)
    report, files = example.run(*example.build(),
                               router_command=['router', '{dsn}', '{ses}'])
    steps = {s['step']: s for s in report['steps']}
    assert steps['route']['routed'] == 0
    assert steps['drc']['unrouted'] == 189 and steps['drc']['errors'] > 0
    assert 'fabrication' not in steps
    assert not any(n.endswith(('.zip', '.gtl', '.drl', '.csv')) for n in files)


@native
def test_the_pipeline_gets_as_far_as_the_report_says(example):
    """Description, ERC, placement, route, DRC under jlcpcb-2layer-1oz. The
    router and the DRC are deterministic, so the numbers are the checked-in
    report's exactly; when the core gets better, the report is rewritten."""
    board, desc, info = example.build()
    report, files = example.run(board, desc, info)
    assert report == json.loads((EXAMPLE / 'report.json').read_text(encoding='utf8'))
    steps = {s['step']: s for s in report['steps']}
    assert steps['netlist']['components'] == 81 and steps['netlist']['issues'] == []
    assert steps['erc']['errors'] == 0
    assert steps['placement']['errors'] == 0
    route = steps['route']
    assert route['connections'] == 189 and route['routed'] + len(route['failed']) == 189
    assert route['routed'] >= 170
    # What copper there is breaks no rule: every DRC error is a connection
    # the router did not make
    drc = steps['drc']
    assert drc['skipped'] == []
    assert [k for k in drc['by_rule'] if k.startswith('error')] == ['error unconnected']
    assert drc['unrouted'] == len(route['failed']) > 0
    # ... so it is not a board to order, and nothing pretends it is
    assert 'fabrication' not in steps and not report['whole_design']
    assert not [name for name in files if name.endswith(('.zip', '.gtl', '.drl', '.csv'))]
    # The KiCad file of the board so far reads back as the same design
    stem = example.NAME.replace(' ', '-')
    again = pp_eda.load_board(files[f'{stem}.kicad_pcb'].decode('utf8'), files[f'{stem}.kicad_pro'].decode('utf8'))
    assert again['issues'] == []
    assert len(again['design']['components']) == 81
    # KiCad's own DRC, where there is a kicad-cli: the same connections
    # unmade, and no copper fault ours missed
    theirs = example.kicad_drc(files)
    if theirs is None:
        pytest.skip('kicad-cli not found (set PP_KICAD_CLI): the KiCad cross-check did not run')
    assert theirs['unconnected'] == drc['unrouted']
    assert not [k for k in theirs['violations']
                if k.split(' ', 1)[1] in ('clearance', 'shorting_items', 'track_width', 'hole_clearance',
                                          'copper_edge_clearance', 'annular_width', 'tracks_crossing')]

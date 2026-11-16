# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Reviewed board constraints for repeatable qualification, without hardware I/O.

The descriptor supplies mux possibilities; these facts distinguish exposed,
loaded and reserved pads on a particular kit. They are planning inputs, never
proof that an electrical path or peripheral mode passed.
"""
from __future__ import annotations

import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = 'pp-board-facts/1'


def validate(facts, board, descriptor):
    def need(condition, message):
        if not condition:
            raise ValueError(message)

    need(facts.get('schema') == SCHEMA, 'Unsupported board-facts schema')
    need(facts.get('board') == board['id'] and facts.get('device') == board['device'] == descriptor['device']['name'].lower(),
         'Board facts must name the exact catalog board/device')
    package = facts['package']
    need(any(v['package'] == package['name'] and v['pinout'] == package['pinout'] for v in descriptor['device']['variants']),
         'Package/pinout is not declared for this exact device')
    pins = package['pins']
    need(len(pins) == package['pin_count'] and {p['number'] for p in pins} == set(range(1, package['pin_count']+1)),
         'Package must account for every numbered pin exactly once')
    bonded = {p['pad'] for p in pins if re.fullmatch(r'P[A-Z]\d{2}', p['pad'])}
    descriptor_pads = {s['pad'] for s in descriptor['signals'] if s['instance'] == 'PORT'}
    need(bonded == descriptor_pads, 'Bonded GPIO inventory disagrees with exact-device descriptor')
    source_ids = {s['id'] for s in facts['sources']}
    need(len(source_ids) == len(facts['sources']) and all(re.fullmatch('[a-f0-9]{64}', s['sha256']) for s in facts['sources']),
         'Sources need unique IDs and immutable SHA-256 fingerprints')
    edge = facts['edge_connector']
    need({p['number'] for p in edge['pins']} == set(range(1,edge['pin_count']+1)) and len(edge['pins']) == edge['pin_count'],
         'Edge connector must account for every numbered contact exactly once')
    need(all(p.get('pad') is None or p['pad'] in bonded for p in edge['pins']), 'Edge contact names an unbonded GPIO')
    need(all(p.get('source') in source_ids for p in edge['pins']), 'Edge contacts need source provenance')
    headers = {h['id']:h for h in board.get('pin_headers',[])}
    for contact in edge['pins']:
        role,net,pad = contact.get('role'),contact.get('bench_net'),contact.get('pad')
        expected = pad if pad else 'GND' if role == 'ground' else '3V3' if role == 'target-rail' else None
        need(role in {'gpio','ground','target-rail','unmodeled-control','unmodeled-power','nc'} and
             (role == 'gpio') == (pad is not None) and net == expected,
             'Contact role/net must distinguish GPIO, modeled rails and unmodeled terminals')
        target = contact.get('catalog_pin',{})
        header = headers.get(target.get('header'))
        number = target.get('number')
        need(header is not None and type(number) is int and 1 <= number <= len(header['pins']) and header['pins'][number-1][0] == net,
             'Reviewed edge contacts disagree with the catalog header wiring')
    constraints = facts['connections']
    ids = {c['id'] for c in constraints}
    need(len(ids) == len(constraints), 'Connection constraints need unique IDs')
    need(all(c['pads'] and set(c['pads']) <= bonded and c['constraint'] and c['source'] in source_ids for c in constraints),
         'Board constraints must name bonded pads, sources and concrete restrictions')
    constrained = {pad for c in constraints for pad in c['pads']}
    unloaded = facts['unloaded_edge_gpio_candidates']
    exposed = {p['pad'] for p in edge['pins'] if p.get('pad')}
    need(len(unloaded) == len(set(unloaded)) and set(unloaded) == exposed-constrained,
         'Unloaded candidates must exclude every loaded/reserved pad and cover the remaining exposed GPIOs')
    need(bonded == exposed | constrained, 'Every bonded GPIO needs an edge connection or an onboard constraint')
    need(all(c['id'] and c['sources'] and set(c['sources']) <= source_ids and c['resolution'] and c['status'] == 'unresolved'
             for c in facts['documentation_conflicts']), 'Documentation conflicts need explicit unresolved decisions')
    need(facts['physical_qualification_complete'] is False, 'Reviewed wiring facts are not electrical qualification')
    return facts


def load(board_id, root=None):
    if not isinstance(board_id,str) or not re.fullmatch('[a-z0-9][a-z0-9_-]{0,127}',board_id):
        raise ValueError('Use an exact board catalog ID')
    if root is None:
        from tools import store
        folder = store.board(board_id)
        if folder is None:
            raise ValueError('Board is not installed')
    else:
        folder = root/'tools/pp_web/boards'/board_id
    board = json.loads((folder/'board.json').read_text(encoding='utf8'))
    name = board.get('qualification_facts')
    if name is None:
        return None
    if name != 'qualification.json':
        raise ValueError('Board facts must use the local qualification.json file')
    facts = json.loads((folder/name).read_text(encoding='utf8'))
    device = board.get('device','')
    if not re.fullmatch('[a-z0-9_-]+',device):
        raise ValueError('Invalid exact catalog device')
    descriptor_file = root/'devices'/(device+'.json') if root is not None else store.path('devices/'+device+'.json')
    descriptor = json.loads(descriptor_file.read_text(encoding='utf8'))
    return validate(facts,board,descriptor)

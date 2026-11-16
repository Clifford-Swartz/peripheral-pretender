"""Qualification must reject good-looking values with stale/wrong stop provenance."""
from copy import deepcopy
import json

import pytest

from scripts.probe_renode_watchpoints import ROOT, did_identity, validate_observations


def observation(access):
    kind = dict(write=7, read=8, readWrite=9)[access]
    watch = [dict(number=2, type=kind)]
    event = dict(event='BreakpointEvent', breakpoints=watch)
    result = dict(did=0x11060202, expected_type=kind, installed=watch,
                  gate=dict(pc=0xc0, iteration=1, value=0, visits=0), after_removal=[],
                  first=dict(state=dict(pc=0x11e if access == 'read' else 0xcc, iteration=1, value=0x50500001,
                                        visits=1 if access == 'read' else 0), event=event),
                  negative=dict(state=dict(pc=0xc0, iteration=2, value=0x50500001, visits=1),
                                event=dict(event='BreakpointEvent', breakpoints=[dict(number=3, type=1)])),
                  stop_count=3 if access == 'readWrite' else 2)
    if access == 'readWrite':
        result['second'] = dict(state=dict(pc=0x11e, iteration=1, value=0x50500001, visits=1), event=deepcopy(event))
    return deepcopy(result)


@pytest.mark.parametrize('access', ['write', 'read', 'readWrite'])
def test_registered_access_phases_and_second_checkpoint_pass(access):
    validate_observations(observation(access), access, 0x11060202)


@pytest.mark.parametrize('defect', ['revision', 'type', 'id', 'extra', 'phase', 'pc', 'removed', 'negative', 'stale', 'count'])
def test_plausible_values_do_not_hide_wrong_provenance(defect):
    result = observation('read')
    if defect == 'revision': result['did'] ^= 0x100
    if defect == 'type': result['installed'][0]['type'] = 7
    if defect == 'id': result['first']['event']['breakpoints'] = [dict(number=22, type=8)]
    if defect == 'extra': result['first']['event']['breakpoints'] = [dict(number=2, type=8), dict(number=9, type=8)]
    if defect == 'phase': result['first']['state']['visits'] = 0
    if defect == 'pc': result['first']['state']['pc'] = 0xc0
    if defect == 'removed': result['after_removal'] = result['installed']
    if defect == 'negative': result['negative']['state']['iteration'] = 1
    if defect == 'stale': result['negative']['event']['breakpoints'] = result['installed']
    if defect == 'count': result['stop_count'] += 1
    with pytest.raises(ValueError):
        validate_observations(result, 'read', 0x11060202)


@pytest.mark.parametrize('defect', ['same-pc', 'wrong-id', 'swapped', 'missing-second'])
def test_access_watch_requires_separate_write_and_read(defect):
    result = observation('readWrite')
    if defect == 'same-pc': result['second']['state']['pc'] = result['first']['state']['pc']
    if defect == 'wrong-id': result['second']['event']['breakpoints'][0]['number'] = 99
    if defect == 'swapped': result['first'], result['second'] = result['second'], result['first']
    if defect == 'missing-second': del result['second']
    with pytest.raises((ValueError, KeyError)):
        validate_observations(result, 'readWrite', 0x11060202)


def test_did_comes_from_exact_device_descriptor_and_declared_revision():
    descriptor = json.loads((ROOT/'devices/pic32cm5164jh01048.json').read_text())
    assert did_identity(descriptor, 2) == dict(address=0x41002018, value=0x11060202)
    assert did_identity(descriptor, 1)['value'] == 0x11060102
    for revision in [0, 3, -1, True, '2']:
        with pytest.raises(ValueError, match='Revision'):
            did_identity(descriptor, revision)

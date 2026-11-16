import base64
import copy
import hashlib
import json
from pathlib import Path

import pytest

from scripts.analyze_nvm_read_control import analyze, stream


def capture(text=None):
    if text is None:
        text = (Path(__file__).parent / 'fixtures/nvmread-c0.txt').read_text()
    raw = text.replace('\n', '\r\n').encode()
    return dict(text=text, raw_base64=base64.b64encode(raw).decode(), raw_sha256=hashlib.sha256(raw).hexdigest(),
        bytes=len(raw), startup_text='', synchronized=True, reason='complete',
        checks=dict(passed=True, firmware_exit_code=0))


def test_physical_trace_retains_all_outliers_and_all_configurations():
    result = stream(capture())
    assert len(result['samples']) == 192 and len(result['groups']) == 48
    assert result['nominal_outliers'] == 30 and result['counter_disagreements'] == 0
    assert all(g['count'] == 4 for g in result['groups'])
    assert {r['op'] for r in result['samples'] if r['outside-nominal']} == {'erase'}


@pytest.mark.parametrize('old,new', [
    ('DID=0x11060202', 'DID=0x11060201'), ('revision=2', 'revision=1'),
    ('cpu-div1=0x01', 'cpu-div1=0x02'), ('osc-div1=0x00', 'osc-div1=0x01'),
    ('gclk0=0x00010106', 'gclk0=0x00010107'), ('main-row-unlocked=0x1', 'main-row-unlocked=0x0'),
    ('ram-handler=0x1', 'ram-handler=0x0'), ('timer-rate-ok=0x1', 'timer-rate-ok=0x0'),
    ('ready-irq-control=0x1', 'ready-irq-control=0x0'), ('row=0x0007FF00', 'row=0x0007FE00'),
    ('readmode=0', 'readmode=3'), ('rws=2', 'rws=1'), ('cache=0', 'cache=2'),
    ('ctrlb=132', 'ctrlb=134'), ('cfg=0', 'cfg=1'), ('rep=0', 'rep=4'),
    ('busy=1', 'busy=0'), ('irq-hits=1', 'irq-hits=2'), ('active=22', 'active=21'),
    ('outside-nominal=1', 'outside-nominal=0'), ('observations=0x00C0', 'observations=0x00BF'),
    ('PP:EXIT 0', 'PP:EXIT 1'),
])
def test_changed_physical_control_is_rejected(old, new):
    original = capture()['text']
    assert old in original
    with pytest.raises(ValueError):
        stream(capture(original.replace(old, new, 1)))


@pytest.mark.parametrize('field,value', [
    ('raw_sha256', '0' * 64), ('bytes', 1), ('startup_text', 'boot\n'),
    ('synchronized', False), ('reason', 'timeout'), ('checks', dict(passed=True, firmware_exit_code=False)),
])
def test_raw_integrity_and_completion_are_required(field, value):
    serial = capture()
    serial[field] = value
    with pytest.raises(ValueError):
        stream(serial)


def test_duplicate_or_missing_sample_cannot_pass():
    lines = capture()['text'].splitlines()
    lines[9] = lines[8]
    with pytest.raises(ValueError):
        stream(capture('\n'.join(lines) + '\n'))
    with pytest.raises(ValueError):
        stream(capture('\n'.join(lines[:-1]) + '\n'))


def test_counter_disagreement_is_preserved():
    lines = capture()['text'].splitlines()
    parts = lines[8].split()
    parts = ['tc=1' if p.startswith('tc=') else p for p in parts]
    lines[8] = ' '.join(parts)
    result = stream(capture('\n'.join(lines) + '\n'))
    assert result['counter_disagreements'] == 1
    assert result['samples'][0]['tc_minus_sys'] < 0
    assert len(result['samples']) == 192 and result['nominal_outliers'] == 30


def pair(tmp_path):
    elf = tmp_path / 'saved.elf'
    elf.write_bytes(b'portable-analysis-test-elf-container')
    archive = tmp_path / 'saved.zip'
    archive.write_bytes(b'portable-analysis-test-archive-container')
    digest = hashlib.sha256(elf.read_bytes()).hexdigest()
    frozen = dict(board='ev29g58a', device='PIC32CM5164JH01048', revision=2, probe_serial='MC020093005RYN000804',
        scratch_row=0x7FF00, model_version='frozen-test-model', elf=dict(path=str(elf), sha256=digest),
        archive=dict(path=str(archive), sha256=hashlib.sha256(archive.read_bytes()).hexdigest()))
    plan = dict(target=dict(device=frozen['device'], serial=frozen['probe_serial']), simulation=dict(board=frozen['board'],
        engine='renode', revision=2, coverage=dict(model_version=frozen['model_version'])))
    report = dict(run_id='portable-test-container', plan=plan, status='passed', hardware_status='passed',
        programmed_file=str(elf), firmware_sha256=digest, comparison=dict(same_elf=True, coverage_gaps=[]),
        debugger_disconnected=True, recovery_state=dict(state='idle', process_guard=dict(
            cleanup_verified_by='empty-kernel-job', active=False, stopped=True, observed_processes=0)), serial=capture(),
        simulation=dict(status='passed', firmware_sha256=digest, serial=capture(), coverage=dict(gaps=[]),
            runner=dict(exit_code=0, diagnostics=dict(available=True, summary=dict(total=0)))))
    frozen_path, report_path = tmp_path / 'frozen.json', tmp_path / 'report.json'
    frozen_path.write_text(json.dumps(frozen))
    report_path.write_text(json.dumps(report))
    return report, report_path, frozen_path


def test_pair_binding_retains_failed_nominal_agreement(tmp_path):
    _, path, frozen = pair(tmp_path)
    result = analyze([path], frozen)
    assert result['analysis_integrity_verified'] and not result['nominal_agreement']
    with pytest.raises(ValueError, match='distinct'):
        analyze([path, path], frozen)


@pytest.mark.parametrize('keys,value', [
    (('plan', 'target', 'serial'), 'different-probe'), (('plan', 'simulation', 'revision'), 1),
    (('plan', 'simulation', 'coverage', 'model_version'), 'different-model'),
    (('firmware_sha256',), '0' * 64), (('comparison', 'same_elf'), False),
    (('comparison', 'coverage_gaps'), [{'kind': 'missing'}]), (('hardware_status',), 'failed'),
    (('comparison', 'coverage_gaps'), None), (('simulation', 'coverage', 'gaps'), None),
    (('simulation', 'runner', 'diagnostics', 'available'), False),
    (('simulation', 'runner', 'diagnostics', 'summary', 'total'), 1),
    (('debugger_disconnected',), False), (('recovery_state', 'state'), 'running'),
    (('recovery_state', 'process_guard', 'observed_processes'), 1),
])
def test_pair_rejects_wrong_binding_or_incomplete_cleanup(tmp_path, keys, value):
    report, path, frozen = pair(tmp_path)
    changed = copy.deepcopy(report)
    item = changed
    for key in keys[:-1]:
        item = item[key]
    item[keys[-1]] = value
    path.write_text(json.dumps(changed))
    with pytest.raises(ValueError):
        analyze([path], frozen)

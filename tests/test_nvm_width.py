"""Negative controls for the complete page-buffer observation matrix and pair binding."""
import base64
import copy
import hashlib
import json

import pytest

from scripts.analyze_nvm_width import BANNER, COMPLETE, IDENTITY, MATRIX, analyze, compare, parse_stream


def capture(text):
    raw = text.replace('\n', '\r\n').encode()
    return dict(text=text, startup_text='', raw_base64=base64.b64encode(raw).decode(),
                raw_sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw), reason='complete', synchronized=True,
                checks=dict(passed=True, firmware_exit_code=0))


@pytest.fixture
def stream():
    lines = [BANNER, IDENTITY, ' param=0x08032000 ecc-enabled=0x0000']
    for array, page, cache, width in MATRIX:
        count = 65 - width
        faults = sum(offset % width != 0 for offset in range(count))
        lines.append(f'width-group array={array} page={page} cache={cache} width={width} count={count} faults={faults} controls=0')
        records = [f'{int(offset % width != 0):02X}{2:04X}{1:02X}{page*32+offset//2:08X}{array*0x10000+cache*256+offset:08X}{0xFFFFFFFF:08X}' for offset in range(count)]
        lines.append('width-data ' + ''.join(records))
    lines.extend([' control-restore-errors=0x0000 observations=0x1780 groups=0x0060', COMPLETE, 'PP:EXIT 0'])
    return capture('\n'.join(lines) + '\n')


def test_complete_stream_compares_every_field_including_final_record(stream):
    parsed = parse_stream(stream)
    assert len(parsed['rows']) == 6016 and len(parsed['groups']) == 96
    assert compare(parsed, parsed)['mismatches'] == 0
    for field in ('faults', 'status', 'flags', 'addr', 'lo', 'hi'):
        altered = copy.deepcopy(parsed)
        altered['rows'][-1][field] ^= 1
        result = compare(parsed, altered)
        assert result['mismatches'] == 1 and result['field_mismatches'] == {field:1}
        assert result['first_differences'][0]['identity'] == [1, 3, 3, 4, 60]


@pytest.mark.parametrize('change', [
    lambda t:t.replace('DID=0x11060202', 'DID=0x11060102'),
    lambda t:t.replace('ecc-enabled=0x0000', 'ecc-enabled=0x0001'),
    lambda t:t.replace('param=0x08032000', 'param=0x08032001'),
    lambda t:t.replace('width=1 count=64', 'width=1 count=63', 1),
    lambda t:t.replace('width=1 count=64 faults=0', 'width=1 count=64 faults=1', 1),
    lambda t:t.replace('controls=0', 'controls=1', 1),
    lambda t:t.replace('page=0 cache=0 width=1', 'page=1 cache=0 width=1', 1),
    lambda t:t.replace('width-data ', 'width-data 00', 1),
    lambda t:t.replace('width-data 00', 'width-data 02', 1),
    lambda t:t.replace('control-restore-errors=0x0000', 'control-restore-errors=0x0001'),
    lambda t:t.replace('observations=0x1780', 'observations=0x177F'),
    lambda t:t.replace('PP:EXIT 0', 'PP:EXIT 1'),
    lambda t:t.replace('PP:EXIT 0', 'PP:EXIT 0\nPP:EXIT 0'),
    lambda t:'\n'.join(t.split('\n')[:-5]) + '\n',
])
def test_shape_and_control_failures_reject_even_with_recomputed_raw_hash(stream, change):
    with pytest.raises(ValueError):
        parse_stream(capture(change(stream['text'])))


@pytest.mark.parametrize('field,value', [('raw_sha256','0'*64), ('bytes',0), ('reason','output_limit'), ('synchronized',False), ('startup_text','hidden\n')])
def test_capture_integrity_and_completion_are_required(stream, field, value):
    stream[field] = value
    with pytest.raises(ValueError):
        parse_stream(stream)


@pytest.fixture
def paired(tmp_path, stream):
    elf = tmp_path/'frozen.elf'
    elf.write_bytes(b'unchanged ELF identity fixture; never executed')
    digest = hashlib.sha256(elf.read_bytes()).hexdigest()
    report = dict(plan=dict(target=dict(device='PIC32CM5164JH01048',serial='test-only'),
                           simulation=dict(board='ev29g58a',engine='renode',revision=2),
                           serial=dict(usb_serial='test-only',max_bytes=262144)),
                  programmed_file=str(elf), firmware_sha256=digest, comparison=dict(same_elf=True),
                  debugger_disconnected=True, recovery_state=dict(state='idle',process_guard=dict(cleanup_verified_by='empty-kernel-job',observed_processes=0,stopped=True,active=False)),
                  hardware_status='passed',status='passed',serial=copy.deepcopy(stream),
                  simulation=dict(firmware_sha256=digest,serial=copy.deepcopy(stream),coverage=dict(gaps=[]),runner=dict(exit_code=0,diagnostics=dict(available=True))))
    return tmp_path/'report.json', report


@pytest.mark.parametrize('strict',[False,True])
def test_coarse_observation_pass_does_not_hide_semantic_divergence(paired,strict):
    path, report = paired
    # Change the final PBL1 only; preserve every firmware control and raw hash.
    lines = report['simulation']['serial']['text'].splitlines()
    lines[-4] = lines[-4][:-8] + '12345678'
    report['simulation']['serial'] = capture('\n'.join(lines)+'\n')
    if strict:
        report['plan']['comparison']={'uart':'normalized-bytes'}
        report['status']='diverged'
        report['comparison']['uart_comparison']={'available':True,'equal':False}
    path.write_text(json.dumps(report))
    result = analyze(path)
    assert result['analysis_integrity_verified'] and result['status'] == 'diverged'
    assert result['comparison']['mismatches'] == 1 and result['comparison']['field_mismatches'] == {'hi':1}
    assert not result['whole_board_qualified']


@pytest.mark.parametrize('change', [
    lambda r:r['plan']['simulation'].update(revision=True),
    lambda r:r['plan']['simulation'].update(nvm_timing_profile='published-max'),
    lambda r:r['comparison'].update(same_elf=False),
    lambda r:r['simulation'].update(firmware_sha256='0'*64),
    lambda r:r['recovery_state']['process_guard'].update(observed_processes=1),
    lambda r:r.update(debugger_disconnected=False),
    lambda r:r['simulation']['runner']['diagnostics'].update(available=False),
    lambda r:r['simulation']['coverage'].update(gaps=[{'kind':'unimplemented'}]),
    lambda r:r['serial']['checks'].update(firmware_exit_code=True),
    lambda r:(r['plan'].update(comparison={'uart':'normalized-bytes'}),r['comparison'].update(uart_comparison={'available':True,'equal':False})),
])
def test_pair_binding_and_cleanup_cannot_be_replaced_by_success_labels(paired, change):
    path, report = paired
    change(report)
    path.write_text(json.dumps(report))
    with pytest.raises(ValueError):
        analyze(path)

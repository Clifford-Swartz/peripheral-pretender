import base64
import hashlib
import json
from pathlib import Path

import pytest

from scripts.analyze_nvm_empty_holdout import analyze,stream


def serial(cycles=1184):
    lines=['did=0x11060202 ram-handler=0x1 timer-rate-ok=0x1 ready-irq-control=0x1']
    for page in range(4):
        for cache in [1,3]:
            for form in [0,1]:
                for rep in range(4):
                    annotation='(expected 1056..1440)' if not 1056<=cycles<=1440 else ''
                    lines.append(f'empty-observe page={page} cache={cache} form={form} rep={rep} load={form} sys={cycles}{annotation} tc={cycles+87} bracket=162 busy=1 progress=50 irq-hits=1 active=22')
    failed=0 if 1056<=cycles<=1440 else 64
    lines+=['data-control-restore-errors=0x0000 observations=0x0040',
        'nvmempty: 64 page/cache/empty-form holdout samples checked',f'PP:EXIT {failed}']
    return encoded('\n'.join(lines)+'\n',failed)


def encoded(text,failed=0):
    raw=text.encode();return dict(text=text,startup_text='',raw_base64=base64.b64encode(raw).decode(),raw_sha256=hashlib.sha256(raw).hexdigest(),checks=dict(passed=failed==0,firmware_exit_code=failed))


def test_old_timing_failure_is_retained_and_distinct_from_control_failures():
    assert stream(serial())['outside_window']==0
    assert stream(serial(10560))['outside_window']==64


@pytest.mark.parametrize('before,after',[('load=1','load=0'),('irq-hits=1','irq-hits=0'),('active=22','active=21'),
    ('progress=50','progress=0'),('sys=1184','sys=1184(expected 1056..1440)'),
    ('timer-rate-ok=0x1','timer-rate-ok=0x0'),('data-control-restore-errors=0x0000','data-control-restore-errors=0x0001')])
def test_forged_or_failed_controls_cannot_be_treated_as_timing_only(before,after):
    with pytest.raises(ValueError):stream(encoded(serial()['text'].replace(before,after,1)))


def test_all_combinations_and_raw_integrity_are_required():
    value=serial();line=next(l for l in value['text'].splitlines(True) if l.startswith('empty-observe '))
    with pytest.raises(ValueError):stream(encoded(value['text'].replace(line,'',1)))
    with pytest.raises(ValueError):stream(encoded(value['text']+line))
    value['raw_sha256']='0'*64
    with pytest.raises(ValueError):stream(value)


def test_comparison_requires_distinct_runs_of_one_unchanged_elf(tmp_path):
    elf=tmp_path/'firmware.elf';elf.write_bytes(b'holdout analyzer fixture, never executed');digest=hashlib.sha256(elf.read_bytes()).hexdigest();paths=[]
    for name,cycles in [('before',10560),('after',1184)]:
        failed=64 if name=='before' else 0
        report=dict(run_id=name,programmed_file=str(elf),firmware_sha256=digest,status='diverged' if failed else 'passed',hardware_status='passed',
            plan=dict(target=dict(device='PIC32CM5164JH01048',serial='fixture'),simulation=dict(board='ev29g58a',engine='renode',revision=2)),
            comparison=dict(same_elf=True),serial=serial(),simulation=dict(firmware_sha256=digest,serial=serial(cycles),runner=dict(exit_code=failed)),
            debugger_disconnected=True,recovery_state=dict(state='idle',process_guard=dict(cleanup_verified_by='empty-kernel-job',observed_processes=0,stopped=True,active=False)))
        path=tmp_path/(name+'.json');path.write_text(json.dumps(report));paths.append(path)
    assert [r['renode']['outside_window'] for r in analyze(paths)['runs']]==[64,0]
    with pytest.raises(ValueError):analyze([paths[0],paths[0]])
    elf.write_bytes(b'changed')
    with pytest.raises(ValueError):analyze(paths)

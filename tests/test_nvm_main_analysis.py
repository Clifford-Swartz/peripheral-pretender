import base64
import hashlib
import json

import pytest

from scripts.analyze_nvm_main_control import analyze, observations


def serial(disagreement=False):
    lines = ['did=0x11060202', 'timer-rate-ok=0x1']
    for op in ('erase', 'write'):
        for rep in range(32):
            for masked in (0, 1):
                outlier = op == 'erase' and rep == 3 and masked == 1
                cycles = 40409 if outlier else 24021 if op == 'erase' else 10608
                delta = 20000 if disagreement and outlier else 69
                lines.append(f'main-observe op={op} rep={rep} masked={masked} sys={cycles} tc={cycles+delta} bracket=143 busy=1 primask={masked} outside-nominal={int(outlier)}')
    lines += ['data-status-control-errors=0x0000 commands-not-busy=0x0000 observations=0x0080',
              'nvmmain: observations complete; nominal agreement not checked', 'PP:EXIT 0']
    text = '\n'.join(lines) + '\n'; raw = text.replace('\n', '\r\n').encode()
    return dict(text=text, startup_text='', raw_base64=base64.b64encode(raw).decode(),
                raw_sha256=hashlib.sha256(raw).hexdigest(), checks=dict(passed=True, firmware_exit_code=0))


def test_outliers_and_timer_disagreement_are_retained():
    rows = observations(serial(disagreement=True))
    outliers = [r for r in rows if r['outside-nominal']]
    assert len(rows) == 128 and len(outliers) == 1
    assert outliers[0]['masked'] == 1
    assert not outliers[0]['counters_agree_within_bracket']


@pytest.mark.parametrize('defect', ['missing', 'duplicate', 'classification', 'mask', 'raw-hash', 'exit'])
def test_transcript_corruption_and_incomplete_controls_are_refused(defect):
    value = serial(); text = value['text']
    if defect == 'missing': text = text.replace(next(l for l in text.splitlines(True) if l.startswith('main-observe ')), '', 1)
    elif defect == 'duplicate': text += next(l for l in text.splitlines(True) if l.startswith('main-observe '))
    elif defect == 'classification': text = text.replace('outside-nominal=1', 'outside-nominal=0')
    elif defect == 'mask': text = text.replace('primask=1', 'primask=0', 1)
    elif defect == 'exit': text = text.replace('PP:EXIT 0', 'PP:EXIT 1')
    value.update(text=text, raw_base64=base64.b64encode(text.encode()).decode(), raw_sha256=hashlib.sha256(text.encode()).hexdigest())
    if defect == 'raw-hash': value['raw_sha256'] = '0' * 64
    with pytest.raises(ValueError): observations(value)


def pair(tmp_path):
    elf = tmp_path/'firmware.elf'; elf.write_bytes(b'isolated analyzer fixture, not firmware')
    digest = hashlib.sha256(elf.read_bytes()).hexdigest()
    value = dict(run_id='independent-1', plan=dict(target=dict(device='PIC32CM5164JH01048', serial='fixture'),
        simulation=dict(board='ev29g58a', engine='renode', revision=2)),
        programmed_file=str(elf), firmware_sha256=digest, status='passed', hardware_status='passed',
        serial=serial(), simulation=dict(status='passed', runner=dict(exit_code=0), firmware_sha256=digest, serial=serial()),
        comparison=dict(same_elf=True), debugger_disconnected=True,
        recovery_state=dict(state='idle', process_guard=dict(active=False, stopped=True, observed_processes=0, cleanup_verified_by='empty-kernel-job')))
    path = tmp_path/'report.json'; path.write_text(json.dumps(value))
    return path, value


def test_pair_is_analyzed_without_promoting_nominal_agreement(tmp_path):
    path, _ = pair(tmp_path); result = analyze([path])
    assert result['analysis_integrity_verified'] and not result['nominal_agreement']
    assert result['runs'][0]['streams']['hardware']['nominal_outliers'] == 1
    with pytest.raises(ValueError, match='independent'): analyze([path, path])


@pytest.mark.parametrize('defect', ['elf', 'revision', 'cleanup', 'sim-exit'])
def test_pair_identity_and_release_cannot_be_bypassed(tmp_path, defect):
    path, value = pair(tmp_path)
    if defect == 'elf': (tmp_path/'firmware.elf').write_bytes(b'changed')
    elif defect == 'revision': value['plan']['simulation']['revision'] = 1
    elif defect == 'cleanup': value['recovery_state']['process_guard']['observed_processes'] = 1
    else: value['simulation']['runner']['exit_code'] = 1
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError): analyze([path])


def ready_serial():
    rows = observations(serial())
    lines = ['did=0x11060202', 'timer-rate-ok=0x1', 'ready-irq-control=0x1']
    for row in rows:
        irq = row['masked']
        lines.append(f"ready-observe op={row['op']} method={'irq' if irq else 'poll'} rep={row['rep']} sys={row['sys']} tc={row['tc']} bracket=143 busy=1 progress=300 poll-reads={0 if irq else 100} irq-hits={irq} active={22 if irq else 0} outside-nominal={row['outside-nominal']}")
    lines += ['data-status-control-errors=0x0000 commands-not-busy=0x0000 observations=0x0080',
              'nvmready: observations complete; nominal agreement not checked', 'PP:EXIT 0']
    return encode('\n'.join(lines) + '\n')


def encode(text):
    return dict(text=text, startup_text='', raw_base64=base64.b64encode(text.encode()).decode(),
        raw_sha256=hashlib.sha256(text.encode()).hexdigest(), checks=dict(passed=True, firmware_exit_code=0))


def test_ready_irq_pairs_keep_nominal_failures_and_prove_no_polling(tmp_path):
    path, value = pair(tmp_path)
    value['serial'] = ready_serial(); value['simulation']['serial'] = ready_serial()
    path.write_text(json.dumps(value))
    result = analyze([path], 'nvmready')
    assert not result['nominal_agreement']
    groups = result['runs'][0]['streams']['hardware']['groups']
    assert {g['method'] for g in groups} == {'poll', 'irq'}
    assert len(next(g for g in groups if g['method'] == 'irq' and g['op'] == 'erase')['nominal_outliers']) == 1


@pytest.mark.parametrize('before,after', [('irq-hits=1', 'irq-hits=0'), ('active=22', 'active=21'),
    ('poll-reads=0', 'poll-reads=1'), ('progress=300', 'progress=0'), ('ready-irq-control=0x1', 'ready-irq-control=0x0')])
def test_ready_irq_claims_require_correct_measured_controls(before, after):
    changed = ready_serial()['text'].replace(before, after, 1)
    with pytest.raises(ValueError): observations(encode(changed), 'nvmready')


def test_stress_pair_requires_explicit_scenario_analysis_and_retains_gap(tmp_path):
    from tools.pp_renode.nvm_timing import profile
    path,value=pair(tmp_path);selected=profile('published-max','pic32cm5164jh01048',2)
    value['status']='coverage_gap';value['serial']=ready_serial();value['simulation']['serial']=ready_serial()
    value['plan']['simulation'].update(nvm_timing_profile='published-max',nvm_timing=selected)
    value['simulation']['runner']['nvm_timing']=dict(profile=selected,configuration_verified=True,platform_sha256='a'*64)
    value['simulation']['coverage']=dict(gaps=[dict(kind='simulation_scenario')])
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError,match='completed'):analyze([path],'nvmready')
    result=analyze([path],'nvmready','published-max')
    assert not result['physical_timing_equivalence'] and result['nvm_timing']['is_stress_scenario']
    import subprocess,sys
    from pathlib import Path
    output=tmp_path/'scenario-analysis.json'
    run=subprocess.run([sys.executable,str(Path(__file__).resolve().parents[1]/'scripts/analyze_nvm_main_control.py'),
        '--diagnostic','nvmready','--nvm-timing-profile','published-max',str(path),'--output',str(output)],cwd=tmp_path,capture_output=True,text=True,timeout=15)
    assert run.returncode==0,run.stderr
    assert not json.loads(output.read_text())['physical_timing_equivalence']
    value['simulation']['coverage']['gaps']=[];path.write_text(json.dumps(value))
    with pytest.raises(ValueError,match='retain'):analyze([path],'nvmready','published-max')


def robust_serial():
    lines=['did=0x11060202','timer-rate-ok=0x1 idle-ready-zero-budget=0x1']
    for array in ['main','df']:
        for mode in ['payload','ones','clear']:
            for rep in range(4):
                for op in ['erase','write']:
                    cycles=24000 if op=='erase' else 10600 if mode=='payload' or array=='main' else 900
                    enabled=int(op=='erase' or mode=='payload')
                    lines.append(f'robust-observe op={op} array={array} mode={mode} rep={rep} sys={cycles} tc={cycles+69} bracket=143 busy=1 ready=1 deadline-enabled={enabled} expired={enabled} early-ready=0 early-cyc={64 if enabled else 0} early-tc={160 if enabled else 0}')
        for kind in ['badkey','reserved']:
            lines.append(f'robust-error array={array} kind={kind} status=4 flags=3 recovered-status=0 recovered-error=0')
    lines += ['data-status-control-errors=0x0000 error-recovery-checks=0x0004 observations=0x0030',
        'nvmrobust: observations complete; nominal agreement not checked','PP:EXIT 0']
    return encode('\n'.join(lines)+'\n')


def test_robustness_analysis_requires_all_modes_deadlines_and_errors(tmp_path):
    path,value=pair(tmp_path);value['serial']=robust_serial();value['simulation']['serial']=robust_serial();path.write_text(json.dumps(value))
    result=analyze([path],'nvmrobust')
    assert result['analysis_integrity_verified'] and result['nominal_agreement'] is None and not result['nominal_timing_evaluated']
    groups=result['runs'][0]['streams']['hardware']['groups']
    assert len(groups)==12 and sum(g['samples'] for g in groups)==48
    assert sum(g['deadline_checks'] for g in groups)==32
    assert {(g['array'],g['mode']) for g in groups}=={(a,m) for a in ['main','df'] for m in ['payload','ones','clear']}


@pytest.mark.parametrize('before,after',[('expired=1','expired=0'),('early-ready=0','early-ready=1'),
    ('early-cyc=64','early-cyc=12'),('early-tc=160','early-tc=999999'),
    ('idle-ready-zero-budget=0x1','idle-ready-zero-budget=0x0'),('status=4 flags=3','status=0 flags=1'),
    ('recovered-error=0','recovered-error=2')])
def test_robustness_cannot_promote_bad_deadline_or_error_control(before,after):
    with pytest.raises(ValueError):observations(encode(robust_serial()['text'].replace(before,after,1)),'nvmrobust')

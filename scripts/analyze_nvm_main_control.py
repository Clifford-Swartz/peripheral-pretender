"""Analyze exact-C0 main-flash control pairs without calling observations timing passes.

Pass child report.json paths (not abbreviated outer acceptance receipts).
The output is exclusive-created and retains nominal outliers and timer disagreement.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
from pathlib import Path
import re
import statistics
import sys

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def robustness_rows(text):
    if not re.search(r'idle-ready-zero-budget=0x1(?:\s|$)',text):
        raise ValueError('Missing idle zero-budget positive control')
    keys={'op','array','mode','rep','sys','tc','bracket','busy','ready','deadline-enabled','expired','early-ready','early-cyc','early-tc'}
    errors=set()
    for line in text.splitlines():
        if not line.startswith('robust-error '):continue
        parts=[f.split('=') for f in line.split()[1:]]
        if any(len(p)!=2 for p in parts):raise ValueError('Malformed error observation')
        item=dict(parts)
        if set(item)!={'array','kind','status','flags','recovered-status','recovered-error'} or len(parts)!=6:raise ValueError('Unexpected error fields')
        ident=item['array'],item['kind']
        if ident in errors or item['array'] not in {'main','df'} or item['kind'] not in {'badkey','reserved'}:raise ValueError('Invalid error control')
        if any(item[k]!=v for k,v in [('status','4'),('flags','3'),('recovered-status','0'),('recovered-error','0')]):raise ValueError('Missing command error or recovery evidence')
        errors.add(ident)
    if errors!={(a,k) for a in ('main','df') for k in ('badkey','reserved')}:raise ValueError('Require four distinct command error/recovery observations')
    rows=[];seen=set()
    for line in text.splitlines():
        if not line.startswith('robust-observe '):continue
        fields=line.split()[1:]
        if any(not re.fullmatch(r'[a-z-]+=[a-z0-9]+',f) for f in fields):raise ValueError('Malformed robustness observation')
        pairs=[f.split('=') for f in fields];row=dict(pairs)
        if set(row)!=keys or len(pairs)!=len(keys):raise ValueError('Unexpected robustness fields')
        row={k:v if k in {'op','array','mode'} else int(v) for k,v in row.items()}
        if any(not 0<=v<2**32 for k,v in row.items() if k not in {'op','array','mode'}):raise ValueError('Unbounded robustness observation')
        ident=(row['op'],row['array'],row['mode'],row['rep'])
        if (ident in seen or row['op'] not in {'erase','write'} or row['array'] not in {'main','df'} or
            row['mode'] not in {'payload','ones','clear'} or not 0<=row['rep']<4 or row['ready']!=1 or
            row['busy'] not in {0,1} or not 0<row['sys']<4800000):raise ValueError('Invalid robustness operation/control')
        enabled=int(row['op']=='erase' or row['mode']=='payload')
        if row['deadline-enabled']!=enabled:raise ValueError('Required deadline control did not apply')
        if enabled:
            if (row['busy']!=1 or row['expired']!=1 or row['early-ready']!=0 or
                not 48<=row['early-cyc']<row['sys'] or not row['early-cyc']<=row['early-tc']<row['tc']):
                raise ValueError('Deadline must return while busy, after its budget and before completion')
        elif any(row[k] for k in ['expired','early-ready','early-cyc','early-tc']):
            raise ValueError('Inactive deadline control contains an observation')
        seen.add(ident);row['tc_minus_sys']=row['tc']-row['sys']
        row['counters_agree_within_bracket']=0<=row['tc_minus_sys']<=row['bracket'];rows.append(row)
    expected={(op,array,mode,rep) for op in ('erase','write') for array in ('main','df') for mode in ('payload','ones','clear') for rep in range(4)}
    if seen!=expected:raise ValueError('Require all 48 unique array/mode/control observations')
    return rows


def observations(serial, diagnostic='nvmmain'):
    if diagnostic not in {'nvmmain', 'nvmready', 'nvmrobust'}:
        raise ValueError('Unknown main-flash diagnostic')
    raw = base64.b64decode(serial['raw_base64'], validate=True)
    text = serial['text']
    if (hashlib.sha256(raw).hexdigest() != serial['raw_sha256'] or
        raw.decode('utf8').replace('\r\n', '\n').replace('\r', '\n') != serial.get('startup_text', '') + text or
        serial.get('checks', {}).get('passed') is not True or
        serial.get('checks', {}).get('firmware_exit_code') != 0 or
        diagnostic + ': observations complete; nominal agreement not checked' not in text or
        not re.search(r'timer-rate-ok=0x1(?:\s|$)', text) or 'did=0x11060202' not in text or
        re.findall(r'^PP:EXIT (\d+)\s*$', text, re.M) != ['0'] or
        ('data-status-control-errors=0x0000 error-recovery-checks=0x0004 observations=0x0030' if diagnostic=='nvmrobust' else
         'data-status-control-errors=0x0000 commands-not-busy=0x0000 observations=0x0080') not in text):
        raise ValueError('Incomplete, changed or failed diagnostic transcript')
    if diagnostic=='nvmrobust':return robustness_rows(text)
    if diagnostic == 'nvmready' and not re.search(r'ready-irq-control=0x1(?:\s|$)', text):
        raise ValueError('Missing successful RAM READY IRQ pre-control')
    rows = []
    seen = set()
    keys = {'op', 'rep', 'sys', 'tc', 'bracket', 'busy', 'outside-nominal'}
    keys |= {'masked', 'primask'} if diagnostic == 'nvmmain' else {'method', 'progress', 'poll-reads', 'irq-hits', 'active'}
    prefix = 'main-observe ' if diagnostic == 'nvmmain' else 'ready-observe '
    control = 'masked' if diagnostic == 'nvmmain' else 'method'
    variants = (0, 1) if diagnostic == 'nvmmain' else ('poll', 'irq')
    for line in text.splitlines():
        if not line.startswith(prefix):
            continue
        fields = line.split()[1:]
        if any(not re.fullmatch(r'[a-z-]+=[a-z0-9]+', f) for f in fields):
            raise ValueError('Malformed observation')
        pairs = [f.split('=') for f in fields]
        row = dict(pairs)
        if set(row) != keys or len(pairs) != len(keys) or row['op'] not in {'erase', 'write'}:
            raise ValueError('Unexpected observation fields')
        row = {k: v if k in {'op', 'method'} else int(v) for k, v in row.items()}
        if any(not 0 <= v < 2**32 for k, v in row.items() if k not in {'op', 'method'}):
            raise ValueError('Unbounded observation')
        ident = row['op'], row['rep'], row[control]
        if (ident in seen or not 0 <= row['rep'] < 32 or row[control] not in variants or
            row['busy'] != 1 or row['sys'] >= 4800000):
            raise ValueError('Duplicate, incomplete or invalid measurement control')
        if diagnostic == 'nvmmain' and row['primask'] != row['masked']:
            raise ValueError('Interrupt mask control did not apply')
        if diagnostic == 'nvmready':
            if not row['progress']:
                raise ValueError('RAM wait made no measured progress')
            if row['method'] == 'irq':
                if row['irq-hits'] != 1 or row['active'] != 22 or row['poll-reads'] != 0:
                    raise ValueError('READY IRQ control requires one correct vector and no polling')
            elif row['irq-hits'] != 0 or row['active'] != 0 or row['poll-reads'] == 0:
                raise ValueError('Polling control delivered an IRQ or made no status reads')
        seen.add(ident)
        low, high = (23520, 24480) if row['op'] == 'erase' else (10320, 11040)
        if row['outside-nominal'] != int(not low <= row['sys'] <= high):
            raise ValueError('Nominal classification disagrees with raw cycles')
        row['tc_minus_sys'] = row['tc'] - row['sys']
        # TC snapshots are taken outside the inner SysTick measurement. The
        # outer SysTick span bounds read synchronization and call overhead.
        # Retain disagreement as an observation, never discard it to fit a claim.
        row['counters_agree_within_bracket'] = 0 <= row['tc_minus_sys'] <= row['bracket']
        rows.append(row)
    expected = {(op, rep, variant) for op in ('erase', 'write') for rep in range(32) for variant in variants}
    if seen != expected:
        raise ValueError('Require all 128 unique operation/control observations')
    return rows


def grouped(rows, diagnostic='nvmmain'):
    result = []
    if diagnostic=='nvmrobust':
        for op in ('erase','write'):
            for array in ('main','df'):
                for mode in ('payload','ones','clear'):
                    group=[r for r in rows if r['op']==op and r['array']==array and r['mode']==mode]
                    values=[r['sys'] for r in group]
                    result.append(dict(op=op,array=array,mode=mode,samples=len(group),sys_min=min(values),sys_median=statistics.median(values),sys_max=max(values),
                        deadline_checks=sum(r['deadline-enabled'] for r in group),
                        counter_disagreements=sum(not r['counters_agree_within_bracket'] for r in group),nominal_timing_evaluated=False))
        return result
    control = 'masked' if diagnostic == 'nvmmain' else 'method'
    variants = (0, 1) if diagnostic == 'nvmmain' else ('poll', 'irq')
    for op in ('erase', 'write'):
        for variant in variants:
            group = [r for r in rows if r['op'] == op and r[control] == variant]
            values = [r['sys'] for r in group]
            result.append(dict(op=op, **{control: variant}, samples=len(group),
                sys_min=min(values), sys_median=statistics.median(values), sys_max=max(values),
                tc_minus_sys_min=min(r['tc_minus_sys'] for r in group),
                tc_minus_sys_max=max(r['tc_minus_sys'] for r in group),
                counter_disagreements=sum(not r['counters_agree_within_bracket'] for r in group),
                nominal_outliers=[r for r in group if r['outside-nominal']]))
    return result


def analyze(paths, diagnostic='nvmmain', nvm_timing_profile=None):
    runs = []
    seen_runs = set()
    firmware = None
    serial_number = None
    for path in paths:
        path = Path(path).resolve()
        if path.stat().st_size > 2 * 1024 * 1024:
            raise ValueError('Child report exceeds 2 MiB')
        report = json.loads(path.read_text('utf8'))
        if report['run_id'] in seen_runs:
            raise ValueError('Repeated report is not an independent run')
        seen_runs.add(report['run_id'])
        sim = report['simulation']; plan = report['plan']
        target = plan['target']; settings = plan['simulation']
        if (target['device'].lower() != 'pic32cm5164jh01048' or not target.get('serial') or
            settings['board'] != 'ev29g58a' or settings['engine'] != 'renode' or settings['revision'] != 2):
            raise ValueError('Requires an exact JH01 C0 hardware/Renode pair')
        if serial_number is not None and serial_number != target['serial']:
            raise ValueError('Reports must use the same physical board')
        serial_number = target['serial']
        selected_timing = None
        if nvm_timing_profile is not None:
            from tools.pp_renode.nvm_timing import profile
            selected_timing = profile(nvm_timing_profile, target['device'], settings['revision'], contract=settings.get('nvm_timing',{}).get('contract'))
            receipt = sim['runner'].get('nvm_timing', {})
            if (settings.get('nvm_timing_profile') != nvm_timing_profile or settings.get('nvm_timing') != selected_timing or
                receipt.get('profile') != selected_timing or receipt.get('configuration_verified') is not True):
                raise ValueError('Scenario profile and verified configuration must match the requested analysis')
            if selected_timing['is_stress_scenario'] and not any(g.get('kind') == 'simulation_scenario' for g in sim.get('coverage', {}).get('gaps', [])):
                raise ValueError('Stress scenario must retain its explicit comparison gap')
        expected_status = 'coverage_gap' if selected_timing and selected_timing['is_stress_scenario'] else 'passed'
        digest = sha(report['programmed_file'])
        if (report['status'] != expected_status or report['hardware_status'] != 'passed' or
            sim['status'] != 'passed' or sim['runner']['exit_code'] != 0 or
            report['comparison']['same_elf'] is not True or
            digest != report['firmware_sha256'] or digest != sim['firmware_sha256'] or
            (firmware is not None and digest != firmware)):
            raise ValueError('Require completed byte-identical diagnostic pairs')
        firmware = digest
        state = report['recovery_state']; guard = state.get('process_guard', {})
        if (not report['debugger_disconnected'] or state['state'] != 'idle' or
            guard.get('cleanup_verified_by') != 'empty-kernel-job' or guard.get('active') is not False or
            guard.get('stopped') is not True or guard.get('observed_processes') != 0):
            raise ValueError('Require a released probe and verified empty kernel job')
        streams = {}
        for engine, serial in [('hardware', report['serial']), ('renode', sim['serial'])]:
            rows = observations(serial, diagnostic)
            streams[engine] = dict(raw_sha256=serial['raw_sha256'], samples=rows, groups=grouped(rows, diagnostic),
                nominal_outliers=None if diagnostic=='nvmrobust' else sum(r['outside-nominal'] for r in rows),
                counter_disagreements=sum(not r['counters_agree_within_bracket'] for r in rows))
        runs.append(dict(report=dict(path=str(path), sha256=sha(path)), run_id=report['run_id'], streams=streams))
    if not runs:
        raise ValueError('Supply at least one child report')
    result = dict(schema_version=1, analysis_integrity_verified=True, diagnostic=diagnostic, board='ev29g58a',
        device='pic32cm5164jh01048', silicon_revision=2, probe_serial=serial_number,
        firmware_sha256=firmware, runs=runs,
        nominal_agreement=all(s['nominal_outliers'] == 0 for r in runs for s in r['streams'].values()),
        limitations=['Observed command completion intervals, not proof of internal program/erase pulse mechanisms.',
            'Both counters use GCLK0; absolute clock, power, temperature and electrical behavior are not qualified.',
            'Diagnostic success does not close the unchanged nvmctrl/nvmprofile acceptance failures.'])
    if nvm_timing_profile is not None:
        result.update(nvm_timing=selected_timing, physical_timing_equivalence=False)
    if diagnostic=='nvmrobust':
        result.update(nominal_agreement=None,nominal_timing_evaluated=False)
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('reports', type=Path, nargs='+')
    ap.add_argument('--output', type=Path, required=True)
    ap.add_argument('--diagnostic', choices=['nvmmain', 'nvmready', 'nvmrobust'], default='nvmmain')
    ap.add_argument('--nvm-timing-profile', choices=['observed-nominal', 'published-max'])
    args = ap.parse_args()
    result = analyze(args.reports, args.diagnostic, args.nvm_timing_profile)
    with args.output.open('x', encoding='utf8') as f:
        json.dump(result, f, indent=2); f.write('\n')
    print(json.dumps(dict(output=str(args.output), runs=len(result['runs']),
        nominal_agreement=result['nominal_agreement'],
        hardware_outliers=None if args.diagnostic=='nvmrobust' else sum(r['streams']['hardware']['nominal_outliers'] for r in result['runs']))))


if __name__ == '__main__':
    main()

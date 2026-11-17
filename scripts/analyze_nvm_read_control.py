"""Validate the frozen exact-C0 read-mode/cache/RWS timing experiment."""
import argparse
import base64
import hashlib
import itertools
import json
from pathlib import Path
import re

BANNER = 'PP nvmread: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)'
IDENTITY = 'device-fixture: DID=0x11060202 mask=0xFFFFFFFF revision=2'
COMPLETE = 'nvmread: 192 read-mode/cache/wait-state observations complete; nominal agreement not checked'
SUMMARY = ' data-status-control-errors=0x0000 commands-not-busy=0x0000 observations=0x00C0'
KEYS = {'op', 'method', 'rep', 'cfg', 'readmode', 'cache', 'rws', 'ctrlb', 'sys', 'tc',
        'bracket', 'busy', 'progress', 'poll-reads', 'irq-hits', 'active', 'outside-nominal'}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def schedule():
    for rep, slot, method, op in itertools.product(range(4), range(12), range(2), ('erase', 'write')):
        yield rep, (slot * 5 + rep * 7) % 12, ('poll', 'irq')[method ^ (rep & 1)], op


def stream(serial):
    raw = base64.b64decode(serial['raw_base64'], validate=True)
    text = raw.decode('utf8').replace('\r\n', '\n').replace('\r', '\n')
    checks = serial.get('checks', {})
    if (base64.b64encode(raw).decode() != serial['raw_base64'] or len(raw) != serial['bytes'] or
        len(raw) > 65536 or hashlib.sha256(raw).hexdigest() != serial['raw_sha256'] or
        serial.get('startup_text') or text != serial['text'] or not text.endswith('\n') or
        serial.get('synchronized') is not True or serial.get('reason') != 'complete' or
        checks.get('passed') is not True or type(checks.get('firmware_exit_code')) is not int or
        checks['firmware_exit_code'] != 0):
        raise ValueError('Read-control capture integrity/completion failed')
    lines = text.splitlines()
    if (len(lines) != 203 or lines[:4] != [BANNER, ' did=0x11060202', IDENTITY,
        ' main-row-unlocked=0x1 cpu-div1=0x01 osc-div1=0x00 gclk0=0x00010106 initial-ctrlb=0x00000084'] or
        lines[6:8] != [' ready-irq-control=0x1', ' row=0x0007FF00'] or
        lines[-3:] != [SUMMARY, COMPLETE, 'PP:EXIT 0']):
        raise ValueError('Read-control identity, clock, complete matrix or restore checks failed')
    match = re.fullmatch(r' ram-vtor=0x([0-9A-F]{8}) ram-handler=0x1', lines[4])
    if not match or not 0x20000000 <= int(match[1], 16) <= 0x20010000 - 192 or int(match[1], 16) % 512:
        raise ValueError('Read-control RAM vector check failed')
    match = re.fullmatch(r' control-sys=(\d+) control-tc=(\d+) timer-rate-ok=0x1', lines[5])
    if not match or not all(47000 <= int(x) <= 49000 for x in match.groups()):
        raise ValueError('Read-control independent counter rate check failed')
    rows = []
    for line, ident in zip(lines[8:-3], schedule(), strict=True):
        if not line.startswith('read-observe '):
            raise ValueError('Missing read-control observation')
        parts = line.split()[1:]
        if any(not re.fullmatch(r'[a-z-]+=[a-z0-9]+', part) for part in parts):
            raise ValueError('Malformed read-control observation')
        pairs = [part.split('=') for part in parts]
        if len(pairs) != len(KEYS) or set(k for k, _ in pairs) != KEYS:
            raise ValueError('Unexpected read-control fields')
        row = {k: v if k in {'op', 'method'} else int(v) for k, v in pairs}
        if any(not 0 <= v < 2**32 for k, v in row.items() if k not in {'op', 'method'}):
            raise ValueError('Unbounded read-control observation')
        rep, cfg, method, op = ident
        expected_ctrlb = 0x80 | ((2 + cfg // 6) << 1) | ((cfg % 3) << 16) | (((cfg // 3) % 2) << 18)
        if ((row['rep'], row['cfg'], row['method'], row['op']) != ident or
            (row['readmode'], row['cache'], row['rws'], row['ctrlb']) !=
            (cfg % 3, (cfg // 3) % 2, 2 + cfg // 6, expected_ctrlb) or
            row['busy'] != 1 or not row['progress'] or not 0 < row['sys'] < 4800000 or
            not 0 < row['bracket'] < 4800000):
            raise ValueError('Read-control configuration, order or progress failed')
        if method == 'irq':
            if row['irq-hits'] != 1 or row['active'] != 22 or row['poll-reads']:
                raise ValueError('Read-control IRQ path polled or delivered the wrong vector')
        elif row['irq-hits'] or row['active'] or not row['poll-reads']:
            raise ValueError('Read-control poll path lacks reads or delivered an IRQ')
        low, high = (23520, 24480) if op == 'erase' else (10320, 11040)
        if row['outside-nominal'] != int(not low <= row['sys'] <= high):
            raise ValueError('Read-control original nominal classification changed')
        row['tc_minus_sys'] = row['tc'] - row['sys']
        row['counters_agree_within_bracket'] = 0 <= row['tc_minus_sys'] <= row['bracket']
        rows.append(row)
    groups = []
    for mode, cache, rws, method, op in itertools.product(range(3), range(2), (2, 3), ('poll', 'irq'), ('erase', 'write')):
        selected = [r for r in rows if (r['readmode'], r['cache'], r['rws'], r['method'], r['op']) ==
                    (mode, cache, rws, method, op)]
        groups.append(dict(readmode=mode, cache=cache, rws=rws, method=method, op=op, count=len(selected),
            sys_min=min(r['sys'] for r in selected), sys_max=max(r['sys'] for r in selected),
            nominal_outliers=sum(r['outside-nominal'] for r in selected),
            counter_disagreements=sum(not r['counters_agree_within_bracket'] for r in selected)))
    return dict(raw_sha256=serial['raw_sha256'], samples=rows, groups=groups,
        nominal_outliers=sum(r['outside-nominal'] for r in rows),
        counter_disagreements=sum(not r['counters_agree_within_bracket'] for r in rows))


def analyze(paths, frozen_path, *, parse_stream=stream, diagnostic='nvmread'):
    frozen = json.loads(Path(frozen_path).read_text())
    row_ok=frozen.get('scratch_row')==0x7FF00
    if diagnostic in ('nvmrowrelease','nvminterleaverelease'):
        from tools.pp.nvm_row_fixture import validate,interleaved,RESERVED_START
        row_plan=validate(frozen.get('nvm_row_plan'))
        paired=interleaved(row_plan)
        if paired!=(diagnostic=='nvminterleaverelease'):raise ValueError('NVM row diagnostic/schedule mismatch')
        required=['initial_row_erased_before_commands','linker_reserves_both_rows']
        required+=['WP_bounded_to_selected_main_rows','balanced_row_interleaving','both_rows_erased_and_readback_at_cleanup'] if paired else ['WP_bounded_to_selected_main_row']
        row_ok=(frozen.get('scratch_row')==row_plan['scratch_row'] and
                frozen.get('linked_rom_length')==RESERVED_START and
                frozen.get('reserved_start')==RESERVED_START and frozen.get('reserved_bytes')==512 and
                frozen.get('initial_erased_required') is True and
                all(frozen.get('guards',{}).get(k) is True for k in required))
        if paired:
            row_ok &= (frozen.get('scratch_rows')==row_plan['scratch_rows'] and
                       frozen.get('matrix',{}).get('rows')==row_plan['scratch_rows'] and
                       frozen['matrix'].get('repeats')==2 and frozen['matrix'].get('observations_per_row')==48 and
                       frozen['matrix'].get('row_schedule')==row_plan['schedule'])
    elif frozen.get('nvm_row_plan') is not None:
        raise ValueError('Reserved NVM row requires the explicit row diagnostic')
    if ((frozen['board'], frozen['device'], frozen['revision']) !=
        ('ev29g58a', 'PIC32CM5164JH01048', 2) or not row_ok or
        not isinstance(frozen.get('probe_serial'), str) or not 1 <= len(frozen['probe_serial']) <= 128 or
        any(ord(c) < 32 for c in frozen['probe_serial']) or
        sha(frozen['elf']['path']) != frozen['elf']['sha256'] or
        sha(frozen['archive']['path']) != frozen['archive']['sha256']):
        raise ValueError('Read-control frozen target/ELF/archive binding failed')
    runs = []
    for path in paths:
        report = json.loads(Path(path).read_text())
        sim, plan = report['simulation'], report['plan']
        if (plan['target']['device'].lower() != frozen['device'].lower() or
            plan['target']['serial'] != frozen['probe_serial'] or plan['simulation']['revision'] != 2 or
            plan['simulation']['board'] != frozen['board'] or plan['simulation']['engine'] != 'renode' or
            plan['simulation']['coverage']['model_version'] != frozen['model_version'] or
            any(report[k] != 'passed' for k in ('status', 'hardware_status')) or sim['status'] != 'passed' or
            sim['runner']['exit_code'] != 0 or sim.get('coverage', {}).get('gaps') != [] or
            report['comparison'].get('coverage_gaps') != [] or report['comparison']['same_elf'] is not True or
            sha(report['programmed_file']) != frozen['elf']['sha256'] or
            any(h != frozen['elf']['sha256'] for h in (report['firmware_sha256'], sim['firmware_sha256']))):
            raise ValueError('Read-control exact-target same-ELF completed pair required')
        diagnostics = sim['runner']['diagnostics']
        state = report['recovery_state']
        guard = state['process_guard']
        if (diagnostics.get('available') is not True or diagnostics['summary']['total'] != 0 or
            report.get('debugger_disconnected') is not True or state['state'] != 'idle' or
            guard.get('cleanup_verified_by') != 'empty-kernel-job' or guard.get('active') is not False or
            guard.get('stopped') is not True or guard.get('observed_processes') != 0):
            raise ValueError('Read-control diagnostics or owned-process cleanup incomplete')
        runs.append(dict(report=dict(path=str(path), sha256=sha(path)), run_id=report['run_id'],
            streams={'hardware': parse_stream(report['serial']), 'renode': parse_stream(sim['serial'])}))
    if not runs or len({r['run_id'] for r in runs}) != len(runs):
        raise ValueError('Read-control requires distinct completed runs')
    return dict(schema_version=1, analysis_integrity_verified=True, diagnostic=diagnostic,
        frozen=dict(path=str(frozen_path), sha256=sha(frozen_path)), firmware_sha256=frozen['elf']['sha256'],
        board=frozen['board'], device=frozen['device'], silicon_revision=2, probe_serial=frozen['probe_serial'],
        runs=runs, nominal_agreement=all(s['nominal_outliers'] == 0 for r in runs for s in r['streams'].values()),
        limitations=['Read-side configurations observed at unchanged48MHz; both clocks use GCLK0.',
            'Four samples per configuration/path/operation cannot establish a distribution or rule out rare tails.',
            'All counter disagreements and original nominal outliers are retained.',
            'Diagnostic completion does not close historical timing failures or establish electrical/PVT qualification.'])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('reports', nargs='+', type=Path)
    ap.add_argument('--frozen', type=Path, required=True)
    ap.add_argument('--output', type=Path, required=True)
    args = ap.parse_args()
    result = analyze(args.reports, args.frozen)
    with args.output.open('x', encoding='utf8') as f:
        json.dump(result, f, indent=2)
        f.write('\n')
    print(json.dumps(dict(output=str(args.output), integrity=True, nominal_agreement=result['nominal_agreement'],
        streams=[{k: {name: value[name] for name in ('nominal_outliers', 'counter_disagreements')}
                  for k, value in run['streams'].items()} for run in result['runs']])))


if __name__ == '__main__':
    main()

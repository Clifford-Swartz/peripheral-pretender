"""Verify frozen main-empty holdouts, including a retained pre-fix timing failure."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import re
import statistics


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def stream(serial):
    raw=base64.b64decode(serial['raw_base64'],validate=True);text=serial['text']
    if hashlib.sha256(raw).hexdigest()!=serial['raw_sha256'] or raw.decode('utf8').replace('\r\n','\n').replace('\r','\n')!=serial.get('startup_text','')+text:
        raise ValueError('Raw holdout transcript changed')
    for control in ['did=0x11060202','ram-handler=0x1','timer-rate-ok=0x1','ready-irq-control=0x1',
        'data-control-restore-errors=0x0000 observations=0x0040','nvmempty: 64 page/cache/empty-form holdout samples checked']:
        if control not in text:raise ValueError('Missing successful holdout pre/control/restore evidence')
    rows=[];seen=set();keys={'page','cache','form','rep','load','sys','tc','bracket','busy','progress','irq-hits','active'}
    for line in text.splitlines():
        if not line.startswith('empty-observe '):continue
        annotated='(expected 1056..1440)' in line
        line=line.replace('(expected 1056..1440)','')
        fields=line.split()[1:]
        if any(not re.fullmatch(r'[a-z-]+=\d+',f) for f in fields):raise ValueError('Malformed holdout observation')
        pairs=[f.split('=') for f in fields];row={k:int(v) for k,v in pairs}
        if set(row)!=keys or len(pairs)!=len(keys) or any(not 0<=v<2**32 for v in row.values()):raise ValueError('Invalid holdout fields')
        ident=row['page'],row['cache'],row['form'],row['rep']
        if (ident in seen or row['page'] not in range(4) or row['cache'] not in {1,3} or row['form'] not in {0,1} or row['rep'] not in range(4) or
            row['load']!=row['form'] or row['busy']!=1 or row['irq-hits']!=1 or row['active']!=22 or not row['progress']):raise ValueError('Invalid or repeated holdout control')
        if not 0<=row['tc']-row['sys']<=row['bracket']:raise ValueError('Independent counters disagree')
        row['outside_window']=not 1056<=row['sys']<=1440
        if row['outside_window']!=annotated:raise ValueError('Timing result does not match the frozen window annotation')
        seen.add(ident);rows.append(row)
    expected={(p,c,f,r) for p in range(4) for c in [1,3] for f in [0,1] for r in range(4)}
    if seen!=expected:raise ValueError('Missing page/cache/form/repeat observations')
    failed=sum(r['outside_window'] for r in rows);exits=re.findall(r'^PP:EXIT (\d+)\s*$',text,re.M)
    if exits!=[str(failed)] or serial.get('checks',{}).get('firmware_exit_code')!=failed or serial.get('checks',{}).get('passed') is not (failed==0):
        raise ValueError('Firmware failure count is not explained by the timing-only result')
    values=[r['sys'] for r in rows]
    return dict(samples=rows,count=len(rows),min=min(values),median=statistics.median(values),max=max(values),outside_window=failed)


def analyze(paths):
    runs=[];firmware=None;serial_number=None;ids=set()
    for path in map(Path,paths):
        if path.stat().st_size>2*1024*1024:raise ValueError('Holdout report exceeds 2 MiB')
        report=json.loads(path.read_text('utf8'));plan=report['plan'];sim=report['simulation']
        if (plan['target']['device'].lower()!='pic32cm5164jh01048' or plan['simulation']['revision']!=2 or
            plan['simulation']['board']!='ev29g58a' or plan['simulation']['engine']!='renode' or 'nvm_timing_profile' in plan['simulation']):
            raise ValueError('Requires the exact C0 default-profile holdout')
        digest=sha(report['programmed_file'])
        if digest!=report['firmware_sha256'] or digest!=sim['firmware_sha256'] or (firmware and digest!=firmware) or not report['comparison']['same_elf']:
            raise ValueError('Holdout ELF changed')
        serial=plan['target']['serial']
        if not serial or (serial_number and serial_number!=serial) or report['run_id'] in ids:raise ValueError('Require distinct runs on the same physical board')
        firmware=digest;serial_number=serial;ids.add(report['run_id'])
        guard=report['recovery_state'].get('process_guard',{})
        if (not report['debugger_disconnected'] or report['recovery_state']['state']!='idle' or
            guard.get('cleanup_verified_by')!='empty-kernel-job' or guard.get('observed_processes')!=0 or not guard.get('stopped') or guard.get('active')):
            raise ValueError('Holdout probe/job release is unverified')
        physical=stream(report['serial']);simulated=stream(sim['serial'])
        if physical['outside_window'] or report['hardware_status']!='passed':raise ValueError('Physical holdout did not pass')
        expected='diverged' if simulated['outside_window'] else 'passed'
        if report['status']!=expected or sim['runner']['exit_code']!=simulated['outside_window']:
            raise ValueError('Reported pair result contradicts raw holdout results')
        runs.append(dict(report=dict(path=str(path.resolve()),sha256=sha(path)),run_id=report['run_id'],status=expected,hardware=physical,renode=simulated))
    if not runs:raise ValueError('Supply at least one report')
    return dict(schema_version=1,analysis_integrity_verified=True,board='ev29g58a',device='pic32cm5164jh01048',revision=2,
        firmware_sha256=firmware,probe_serial=serial_number,window_cycles=[1056,1440],runs=runs,
        whole_board_qualified=False,electrical_qualified=False)


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('reports',type=Path,nargs='+');ap.add_argument('--output',type=Path,required=True);args=ap.parse_args()
    result=analyze(args.reports)
    with args.output.open('x',encoding='utf8') as f:json.dump(result,f,indent=2);f.write('\n')
    print(json.dumps(dict(output=str(args.output),runs=len(result['runs']),hardware_misses=[r['hardware']['outside_window'] for r in result['runs']],renode_misses=[r['renode']['outside_window'] for r in result['runs']])))
if __name__=='__main__':main()

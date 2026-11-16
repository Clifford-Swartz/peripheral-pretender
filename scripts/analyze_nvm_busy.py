"""Verify and compare every frozen NVM busy-boundary register observation."""
import argparse
import base64
import collections
import hashlib
import itertools
import json
from pathlib import Path
import re

MATRIX=tuple(itertools.product(range(2),range(2),range(4),range(2),(0,192)))
FIELDS=('flags','status','ctrla','addr','pbl0','pbl1')
STAGES=('primary-start','pre-secondary','post-secondary','post-clear','drained')
BANNER='PP nvmbusy: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)'
IDENTITY='device-fixture: DID=0x11060202 mask=0xFFFFFFFF revision=2'
COMPLETE='nvmbusy: 64 overlap observations complete; original data and recovery checked'


def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def stream(serial):
    raw=base64.b64decode(serial['raw_base64'],validate=True)
    text=raw.decode('utf8').replace('\r\n','\n').replace('\r','\n')
    checks=serial.get('checks',{})
    if (len(raw)>65536 or len(raw)!=serial['bytes'] or sha_bytes(raw)!=serial['raw_sha256'] or
        serial.get('startup_text') or text!=serial['text'] or not text.endswith('\n') or
        serial.get('synchronized') is not True or serial['reason']!='complete' or checks.get('passed') is not True or
        type(checks.get('firmware_exit_code')) is not int or checks['firmware_exit_code']!=0):
        raise ValueError('Busy capture integrity/completion failed')
    lines=text.splitlines()
    if len(lines)!=133 or lines[:2]!=[BANNER,IDENTITY] or lines[-3:]!=[' data-recovery-restore-errors=0x0000 observations=0x0040',COMPLETE,'PP:EXIT 0']:
        raise ValueError('Busy identity, matrix or recovery/restore controls failed')
    rows=[]
    for index,ident in enumerate(MATRIX):
        header,data=lines[2+2*index:4+2*index]
        match=re.fullmatch(r'busy-group id=(\d+) array=(\d+) op=(\d+) second=(\d+) clear=(\d+) delay=(\d+) injected=(\d+) controls=(\d+)',header)
        if not match:raise ValueError('Malformed busy group')
        group,array,op,second,clear,delay,injected,controls=map(int,match.groups())
        if group!=index or (array,op,second,clear,delay)!=ident or controls or injected!=int(second!=0):
            raise ValueError('Missing/reordered busy group or failed injection/data controls')
        if not re.fullmatch(r'busy-data [0-9A-Fa-f]{240}',data):raise ValueError('Malformed busy snapshots')
        packet=data[10:];snapshots=[]
        for stage in range(5):
            words=[int(packet[start:start+8],16) for start in range(stage*48,(stage+1)*48,8)]
            snapshot=dict(zip(FIELDS,words))
            if snapshot['status']>0xFFFF or snapshot['ctrla']>0xFFFF:raise ValueError('Busy register width exceeded')
            snapshots.append(snapshot)
        if snapshots[0]['flags']&1 or snapshots[1]['flags']&1 or not snapshots[4]['flags']&1:
            raise ValueError('Busy overlap or completion was not observed')
        # DS60001632H CMDEX/STATUS.PROGE and INTFLAG.ERROR W1C rules.
        # Other register/buffer bits remain independent observed comparisons.
        errors=(False,False,second!=0,second!=0 and not clear,second!=0 and not clear)
        for snap,expected_error in zip(snapshots,errors,strict=True):
            if bool(snap['status']&4)!=expected_error or bool(snap['flags']&2)!=expected_error:
                raise ValueError('Busy rejection or error-clear/sticky semantics failed')
        rows.append(dict(id=index,array=array,op=op,second=second,clear=clear,delay=delay,injected=injected,snapshots=snapshots))
    return dict(rows=rows,sha256=sha_bytes(json.dumps(rows,sort_keys=True,separators=(',',':')).encode()))


def sha_bytes(b):return hashlib.sha256(b).hexdigest()


def compare(hardware,simulated):
    differences=[];field_counts=collections.Counter();stage_counts=collections.Counter();groups=set();cells=0
    for actual,model in zip(hardware['rows'],simulated['rows'],strict=True):
        if any(actual[k]!=model[k] for k in ('id','array','op','second','clear','delay','injected')):raise ValueError('Busy pair identities disagree')
        for index,(a,b) in enumerate(zip(actual['snapshots'],model['snapshots'],strict=True)):
            changed=[f for f in FIELDS if a[f]!=b[f]]
            if changed:
                cells+=1;groups.add(actual['id']);field_counts.update(changed);stage_counts.update([STAGES[index]])
                if len(differences)<32:differences.append(dict(id=actual['id'],array=actual['array'],op=actual['op'],second=actual['second'],clear=actual['clear'],delay=actual['delay'],stage=STAGES[index],fields=changed,hardware=a,renode=b))
    return dict(groups_compared=64,snapshots_compared=320,fields_compared=1920,groups_differing=len(groups),snapshots_differing=cells,field_mismatches=dict(field_counts),stage_mismatches=dict(stage_counts),first_differences=differences,differences_truncated=cells>len(differences))


def analyze(path,frozen):
    path=Path(path)
    if path.stat().st_size>4*1024*1024:raise ValueError('Busy report exceeds4MiB')
    report=json.loads(path.read_text());prereg=json.loads(Path(frozen).read_text());plan=report['plan'];sim=report['simulation']
    if (plan['target']['device'].lower()!='pic32cm5164jh01048' or plan['target']['serial']!=prereg['probe_serial'] or
        plan['simulation']['board']!='ev29g58a' or plan['simulation']['engine']!='renode' or
        type(plan['simulation']['revision']) is not int or plan['simulation']['revision']!=2 or
        'nvm_timing_profile' in plan['simulation'] or plan.get('comparison')!={'uart':'normalized-bytes'} or
        sha(report['programmed_file'])!=prereg['elf']['sha256'] or sha(prereg['source']['path'])!=prereg['source']['sha256'] or
        report['firmware_sha256']!=prereg['elf']['sha256'] or sim['firmware_sha256']!=report['firmware_sha256'] or report['comparison']['same_elf'] is not True):
        raise ValueError('Busy pair changed from its frozen exact-C0 fixture')
    guard=report['recovery_state'].get('process_guard',{})
    if (report['hardware_status']!='passed' or not report['debugger_disconnected'] or report['recovery_state']['state']!='idle' or
        guard.get('cleanup_verified_by')!='empty-kernel-job' or guard.get('observed_processes')!=0 or not guard.get('stopped') or guard.get('active') or
        type(sim['runner']['exit_code']) is not int or sim['runner']['exit_code']!=0 or not sim['runner']['diagnostics']['available'] or sim['coverage']['gaps']):
        raise ValueError('Busy completion, diagnostics or owned cleanup failed')
    actual,model=stream(report['serial']),stream(sim['serial']);comparison=compare(actual,model);different=bool(comparison['snapshots_differing'])
    if report['status']!=('diverged' if different else 'passed') or report['comparison']['uart_comparison'].get('equal') is not (not different):
        raise ValueError('Production UART result contradicts full busy snapshots')
    return dict(analysis_integrity_verified=True,status='diverged' if different else 'agreed',report=dict(path=str(path.resolve()),sha256=sha(path)),firmware_sha256=report['firmware_sha256'],hardware_sha256=actual['sha256'],renode_sha256=model['sha256'],comparison=comparison,protocol=dict(busy_rejections=48,early_error_clears=24,no_error_clear_controls=8,sticky_error_drain_cases=24),scope='64 safe-overlap observations and original-data/recovery controls; no nominal timing, permanent-bus-stall or full NVMCTRL qualification.',whole_board_qualified=False)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('report',type=Path);ap.add_argument('--frozen',type=Path,required=True);ap.add_argument('--output',type=Path,required=True);args=ap.parse_args();result=analyze(args.report,args.frozen)
    with args.output.open('x',encoding='utf8') as f:json.dump(result,f,indent=2);f.write('\n')
    print(json.dumps(dict(output=str(args.output),status=result['status'],groups_differing=result['comparison']['groups_differing'],snapshots_differing=result['comparison']['snapshots_differing'],fields=result['comparison']['field_mismatches'])))

"""Check the frozen exact-C0 READY/ERROR and NVIC pending-interrupt matrix."""
import argparse
import base64
import hashlib
import itertools
import json
from pathlib import Path
import re

MATRIX=tuple(itertools.product(range(2),range(2),range(8)))
FIELDS=('flags','status','enset','enclr','pending','hits')
STAGES=('primary-start','after-error','after-action','after-early-delivery','drained','ready-armed','after-ready-delivery')
BANNER='PP nvmirq: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)'
IDENTITY='device-fixture: DID=0x11060202 mask=0xFFFFFFFF revision=2'
COMPLETE='nvmirq: 32 READY/ERROR and pending-interrupt sequences complete'

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def expected(sequence):
    """Source-defined flags/masks plus architectural latched pending state."""
    early=int(sequence not in (0,4,6))
    initial_enable=2*int(sequence not in (0,2))
    error=int(sequence not in (3,4))
    enable=2*int(sequence in (1,2,3,4,7))
    after_enable=2*int(sequence==4)
    cells=[(0,0,0,0,0,0),(2,4,initial_enable,initial_enable,int(bool(initial_enable)),0),
           (2*error,4*error,enable,enable,early,0),
           (2*error,4*error,after_enable,after_enable,0,early),
           (1+2*error,4*error,after_enable,after_enable,0,early),
           (1,0,1,1,1,early),(1,0,0,0,0,early+1)]
    events=[(2*error,enable,22),(1,1,22)] if early else [(1,1,22),(0,0,0)]
    return cells,events

def stream(serial):
    raw=base64.b64decode(serial['raw_base64'],validate=True)
    text=raw.decode('utf8').replace('\r\n','\n').replace('\r','\n')
    checks=serial.get('checks',{})
    if (len(raw)>65536 or len(raw)!=serial['bytes'] or hashlib.sha256(raw).hexdigest()!=serial['raw_sha256'] or
        serial.get('startup_text') or text!=serial['text'] or not text.endswith('\n') or
        serial.get('synchronized') is not True or serial.get('reason')!='complete' or checks.get('passed') is not True or
        type(checks.get('firmware_exit_code')) is not int or checks['firmware_exit_code']!=0):
        raise ValueError('IRQ capture integrity/completion failed')
    lines=text.splitlines()
    if len(lines)!=69 or lines[:2]!=[BANNER,IDENTITY] or lines[-3:]!=[' data-recovery-restore-errors=0x0000 observations=0x0020',COMPLETE,'PP:EXIT 0']:
        raise ValueError('IRQ identity, complete matrix or restore control failed')
    rows=[]
    for index,ident in enumerate(MATRIX):
        header,data=lines[2+2*index:4+2*index]
        match=re.fullmatch(r'irq-group id=(\d+) array=(\d+) op=(\d+) sequence=(\d+) early=(\d+) controls=(\d+)',header)
        if not match:raise ValueError('Malformed IRQ group')
        group,array,op,sequence,early,controls=map(int,match.groups())
        if group!=index or (array,op,sequence)!=ident or controls or early!=int(sequence not in (0,4,6)):
            raise ValueError('Reordered IRQ group or failed data/delivery controls')
        if not re.fullmatch(r'irq-data [0-9a-fA-F]{384}',data):raise ValueError('Malformed IRQ register/handler packet')
        packet=data[9:];words=[int(packet[k:k+8],16) for k in range(0,len(packet),8)]
        snapshots=[tuple(words[k:k+6]) for k in range(0,42,6)]
        events=[tuple(words[k:k+3]) for k in (42,45)]
        wanted_cells,wanted_events=expected(sequence)
        for stage,(actual,wanted) in enumerate(zip(snapshots,wanted_cells,strict=True)):
            if actual!=wanted:raise ValueError(f'IRQ group{index} {STAGES[stage]} flags/masks/pending/delivery failed: {actual} != {wanted}')
        if events!=wanted_events:raise ValueError(f'IRQ group{index} handler flags/masks/IPSR or unused slot failed')
        rows.append(dict(id=index,array=array,op=op,sequence=sequence,early=early,snapshots=snapshots,events=events))
    return dict(rows=rows,sha256=hashlib.sha256(json.dumps(rows,sort_keys=True,separators=(',',':')).encode()).hexdigest())

def compare(actual,model):
    mismatches=[];count=0
    for a,b in zip(actual['rows'],model['rows'],strict=True):
        if any(a[k]!=b[k] for k in ('id','array','op','sequence','early')):raise ValueError('IRQ pair identity mismatch')
        for category in ('snapshots','events'):
            for index,(av,bv) in enumerate(zip(a[category],b[category],strict=True)):
                for field,(x,y) in enumerate(zip(av,bv,strict=True)):
                    if x!=y:
                        count+=1
                        if len(mismatches)<32:mismatches.append(dict(id=a['id'],category=category,index=index,field=field,hardware=x,renode=y))
    return dict(groups_compared=32,snapshots_compared=224,handler_slots_compared=64,fields_compared=1536,field_mismatches=count,first_differences=mismatches,differences_truncated=count>len(mismatches))

def analyze(path,frozen):
    path=Path(path)
    if path.stat().st_size>4*1024*1024:raise ValueError('IRQ report exceeds4MiB')
    report=json.loads(path.read_text());pre=json.loads(Path(frozen).read_text());plan=report['plan'];sim=report['simulation']
    if (plan['target']['device'].lower()!='pic32cm5164jh01048' or plan['target']['serial']!=pre['probe_serial'] or
        plan['simulation']['board']!='ev29g58a' or plan['simulation']['engine']!='renode' or
        type(plan['simulation']['revision']) is not int or plan['simulation']['revision']!=2 or
        'nvm_timing_profile' in plan['simulation'] or plan.get('comparison')!={'uart':'normalized-bytes'} or
        sha(report['programmed_file'])!=pre['elf']['sha256'] or sha(pre['source']['path'])!=pre['source']['sha256'] or
        report['firmware_sha256']!=pre['elf']['sha256'] or sim['firmware_sha256']!=report['firmware_sha256'] or report['comparison']['same_elf'] is not True):
        raise ValueError('IRQ pair changed from frozen exact-C0 firmware')
    guard=report['recovery_state'].get('process_guard',{})
    if (report['hardware_status']!='passed' or not report['debugger_disconnected'] or report['recovery_state']['state']!='idle' or
        guard.get('cleanup_verified_by')!='empty-kernel-job' or guard.get('observed_processes')!=0 or not guard.get('stopped') or guard.get('active') or
        type(sim['runner']['exit_code']) is not int or sim['runner']['exit_code']!=0 or not sim['runner']['diagnostics']['available'] or sim['coverage']['gaps']):
        raise ValueError('IRQ paired completion, diagnostics or cleanup failed')
    hardware,renode=stream(report['serial']),stream(sim['serial']);comparison=compare(hardware,renode)
    if report['status']!='passed' or report['comparison']['uart_comparison'].get('equal') is not True or comparison['field_mismatches']:
        raise ValueError('Production and parsed IRQ comparison disagree')
    return dict(analysis_integrity_verified=True,status='agreed',report=dict(path=str(path.resolve()),sha256=sha(path)),firmware_sha256=report['firmware_sha256'],hardware_sha256=hardware['sha256'],renode_sha256=renode['sha256'],comparison=comparison,protocol=dict(early_interrupts=20,ready_positive_controls=32,handler_entries=52,stale_source_cleared_deliveries=4,stale_source_masked_deliveries=4,explicit_pending_clear_negative_controls=8),scope='Eight mask/clear/NVIC-pending sequences across both scratch arrays and erase/nonempty write; no timing/PVT or complete IRQ/ECC mode qualification.',whole_board_qualified=False)

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('report',type=Path);ap.add_argument('--frozen',type=Path,required=True);ap.add_argument('--output',type=Path,required=True);args=ap.parse_args();result=analyze(args.report,args.frozen)
    with args.output.open('x',encoding='utf8') as f:json.dump(result,f,indent=2);f.write('\n')
    print(json.dumps(dict(output=str(args.output),status=result['status'],comparison=result['comparison'])))

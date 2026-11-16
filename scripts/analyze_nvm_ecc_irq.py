"""Validate every exact-C0 ECC IRQ snapshot and counter/capture sequence."""
import argparse
import base64
import hashlib
import itertools
import json
from pathlib import Path
import re
import struct

MATRIX=tuple(itertools.product(range(10),range(32)))
FIELDS=('flags','status','enable','pending','hits','count','address','syndrome','parity','irqflags','irqenable','ipsr')
BANNER='PP nvmeccirq: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)'
IDENTITY='device-fixture: DID=0x11060202 mask=0xFFFFFFFF revision=2'
COMPLETE='nvmeccirq: 320 flag/mask cases and 256 counter/capture sequences complete'
ROW=0x400C00
ARRAYS={'data':('nvmeccirq',ROW),'main':('nvmmainirq',0x7FF00)}

def target(array):
    if not isinstance(array,str) or array not in ARRAYS:raise ValueError('Use an exact ECC array binding')
    return ARRAYS[array]

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def expected(stimulus,code,*,array='data'):
    _,row=target(array)
    flags=(1,3,0x101,0x201,0x1000101,0x1000201,0x1000103,0x1000203,0x1000001,1)[stimulus]
    status=4*int(stimulus in (1,6,7))
    ded=stimulus in (3,5,7)
    count=1 if stimulus>=8 else 0 if stimulus>=2 and not ded else 2
    address=0 if stimulus<2 else row if stimulus<4 or stimulus==9 else row+(128 if ded else 64)
    syn=0 if stimulus<2 else 0x23 if stimulus>=8 else 0x20060 if ded else 0x10023
    parity=0 if stimulus<2 else 0xEC008C if ded else 0xAF008C
    mask=(code&3)|(0x100 if code&4 else 0)|(0x200 if code&8 else 0)|(0x1000000 if code&16 else 0)
    base=(count,address,syn,parity)
    cells=[(flags,status,0,0,0,*base,0,0,0)]
    cells.append((flags,status,mask,int(bool(flags&mask)),0,*base,0,0,0))
    hits=0;last_flags=last_enable=ipsr=0
    for index in range(6):
        if index in (1,2,3,4):flags &= ~(2,0x100,0x200,0x1000000)[index-1]
        active=bool(flags&mask)
        if active:hits+=1;last_flags=flags;last_enable=mask;ipsr=22
        cells.append((flags,status,0 if active else mask,0,hits,*base,last_flags,last_enable,ipsr))
    return cells

HANDLERS=sum(expected(s,m)[-1][4] for s,m in MATRIX)
SUMMARY=f' data-state-restore-errors=0x0000 mask-cases=0x0140 counter-cases=0x0100 counter-reads=33152 handler-entries={HANDLERS} recovered-faults=352'

def stream(serial,*,array='data'):
    case,_=target(array)
    raw=base64.b64decode(serial['raw_base64'],validate=True)
    text=raw.decode('utf8').replace('\r\n','\n').replace('\r','\n')
    checks=serial.get('checks',{})
    if (len(raw)>262144 or len(raw)!=serial['bytes'] or hashlib.sha256(raw).hexdigest()!=serial['raw_sha256'] or
        serial.get('startup_text') or text!=serial['text'] or not text.endswith('\n') or
        serial.get('synchronized') is not True or serial.get('reason')!='complete' or checks.get('passed') is not True or
        type(checks.get('firmware_exit_code')) is not int or checks['firmware_exit_code']!=0):
        raise ValueError('ECC IRQ capture integrity/completion failed')
    lines=text.splitlines()
    banner=BANNER.replace('PP nvmeccirq:',f'PP {case}:')
    complete=COMPLETE.replace('nvmeccirq:',case+':')
    if len(lines)!=901 or lines[:2]!=[banner,IDENTITY] or lines[-3:]!=[SUMMARY,complete,'PP:EXIT 0']:
        raise ValueError('ECC IRQ identity, complete matrix or restore summary failed')
    rows=[];total_hits=0
    for index,ident in enumerate(MATRIX):
        header,data=lines[2+2*index:4+2*index]
        match=re.fullmatch(r'eccirq-group id=(\d+) stimulus=(\d+) mask=(\d+) controls=(\d+) faults=(\d+)',header)
        if not match:raise ValueError('Malformed ECC IRQ group')
        group,stimulus,mask,controls,faults=map(int,match.groups())
        if group!=index or (stimulus,mask)!=ident or controls or faults!=int(stimulus in (3,5,7)):
            raise ValueError('ECC IRQ reordered group or failed state/fault controls')
        if not re.fullmatch(r'eccirq-data64 [A-Za-z0-9+/]{512}',data):raise ValueError('Malformed ECC IRQ snapshot packet')
        packet=base64.b64decode(data[14:],validate=True)
        if base64.b64encode(packet).decode()!=data[14:]:raise ValueError('Noncanonical ECC IRQ packet')
        words=struct.unpack('<96I',packet)
        snapshots=[tuple(words[k:k+12]) for k in range(0,96,12)]
        wanted=expected(stimulus,mask,array=array)
        for stage,(actual,reference) in enumerate(zip(snapshots,wanted,strict=True)):
            if actual!=reference:raise ValueError(f'ECC IRQ group{index} stage{stage} state/capture/delivery failed: {actual} != {reference}')
        total_hits+=snapshots[-1][4]
        rows.append(dict(id=index,stimulus=stimulus,mask=mask,faults=faults,snapshots=snapshots))
    counters=[]
    for initial,line in enumerate(lines[642:898]):
        match=re.fullmatch(r'eccirq-counter initial=(\d+) transitions=(\d+) controls=(\d+) remaining=(\d+) flags=(\d+) faults=(\d+)',line)
        if not match:raise ValueError('Malformed ECC counter sequence')
        observed=tuple(map(int,match.groups()));wanted=(initial,initial+2,0,max(initial-3,0),0x101 if initial<=2 else 1,1)
        if observed!=wanted:raise ValueError(f'ECC counter saturation/reload/capture control failed: {observed} != {wanted}')
        counters.append(observed)
    if len(counters)!=256 or total_hits!=HANDLERS:raise ValueError('ECC IRQ counter or handler matrix incomplete')
    digest=hashlib.sha256(json.dumps(dict(rows=rows,counters=counters),sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return dict(rows=rows,counters=counters,sha256=digest,array=array)

def compare(hardware,renode):
    if hardware.get('array','data')!=renode.get('array','data'):raise ValueError('ECC pair array bindings differ')
    count=0;first=[]
    for a,b in zip(hardware['rows'],renode['rows'],strict=True):
        if any(a[k]!=b[k] for k in ('id','stimulus','mask','faults')):raise ValueError('ECC IRQ pair identities differ')
        for stage,(x,y) in enumerate(zip(a['snapshots'],b['snapshots'],strict=True)):
            for field,(actual,model) in enumerate(zip(x,y,strict=True)):
                if actual!=model:
                    count+=1
                    if len(first)<32:first.append(dict(id=a['id'],stage=stage,field=FIELDS[field],hardware=actual,renode=model))
    for initial,(a,b) in enumerate(zip(hardware['counters'],renode['counters'],strict=True)):
        for field,(actual,model) in enumerate(zip(a,b,strict=True)):
            if actual!=model:
                count+=1
                if len(first)<32:first.append(dict(counter=initial,field=field,hardware=actual,renode=model))
    return dict(groups_compared=320,snapshots_compared=2560,register_fields_compared=30720,counter_sequences_compared=256,counter_fields_compared=1536,fields_compared=32256,field_mismatches=count,first_differences=first,differences_truncated=count>len(first))

def analyze(path,frozen):
    path=Path(path)
    if path.stat().st_size>4*1024*1024:raise ValueError('ECC IRQ report exceeds4MiB')
    report=json.loads(path.read_text());pre=json.loads(Path(frozen).read_text());plan=report['plan'];sim=report['simulation']
    array=pre.get('array','data');case,row=target(array)
    if 'array' in pre and pre.get('scratch_row')!=row:raise ValueError('ECC scratch geometry differs from the exact array')
    if 'source_inputs' in pre:
        inputs=pre['source_inputs']
        if (not isinstance(inputs,list) or not 3<=len(inputs)<=16 or len({i['path'] for i in inputs})!=len(inputs) or
            not {case+'.c','nvm_ecc_irq_probe.h','pp_device_plan.h'}<={Path(i['path']).name for i in inputs} or
            any(sha(i['path'])!=i['sha256'] for i in inputs)):
            raise ValueError('Shared ECC probe source inputs changed')
    elif array=='main':raise ValueError('Main ECC probe needs its complete shared source binding')
    if (plan['target']['device'].lower()!='pic32cm5164jh01048' or plan['target']['serial']!=pre['probe_serial'] or
        plan['simulation']['board']!='ev29g58a' or plan['simulation']['engine']!='renode' or
        type(plan['simulation']['revision']) is not int or plan['simulation']['revision']!=2 or
        'nvm_timing_profile' in plan['simulation'] or plan.get('comparison')!={'uart':'normalized-bytes'} or plan['serial'].get('max_bytes')!=262144 or
        sha(report['programmed_file'])!=pre['elf']['sha256'] or sha(pre['source']['path'])!=pre['source']['sha256'] or
        report['firmware_sha256']!=pre['elf']['sha256'] or sim['firmware_sha256']!=report['firmware_sha256'] or report['comparison']['same_elf'] is not True):
        raise ValueError('ECC IRQ pair changed from frozen exact-C0 fixture')
    guard=report['recovery_state'].get('process_guard',{})
    if (report['hardware_status']!='passed' or not report['debugger_disconnected'] or report['recovery_state']['state']!='idle' or
        guard.get('cleanup_verified_by')!='empty-kernel-job' or guard.get('observed_processes')!=0 or not guard.get('stopped') or guard.get('active') or
        type(sim['runner']['exit_code']) is not int or sim['runner']['exit_code']!=0 or not sim['runner']['diagnostics']['available'] or sim['coverage']['gaps']):
        raise ValueError('ECC IRQ paired completion, diagnostics or cleanup failed')
    hardware,model=stream(report['serial'],array=array),stream(sim['serial'],array=array);comparison=compare(hardware,model)
    if report['status']!='passed' or report['comparison']['uart_comparison'].get('equal') is not True or comparison['field_mismatches']:
        raise ValueError('Production and complete ECC IRQ comparison disagree')
    result=dict(analysis_integrity_verified=True,status='agreed',report=dict(path=str(path.resolve()),sha256=sha(path)),firmware_sha256=report['firmware_sha256'],hardware_sha256=hardware['sha256'],renode_sha256=model['sha256'],comparison=comparison,protocol=dict(handler_entries=HANDLERS,recovered_faults=352,counter_starts=256,threshold_reads=33152,other_counter_reads=1024),scope='All five listed source-enable bits and ten flag stimuli, selective W1C and256 counter/capture sequences. No full NVM/board/timing/PVT qualification.',whole_board_qualified=False)
    if 'array' in pre:result.update(array=array,scratch_row=row)
    return result

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('report',type=Path);ap.add_argument('--frozen',type=Path,required=True);ap.add_argument('--output',type=Path,required=True);args=ap.parse_args();result=analyze(args.report,args.frozen)
    with args.output.open('x',encoding='utf8') as f:json.dump(result,f,indent=2);f.write('\n')
    print(json.dumps(dict(output=str(args.output),status=result['status'],comparison=result['comparison'])))

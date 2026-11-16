"""Verify complete frozen ARMv6-M alignment controls, including retained failures."""
import argparse
import base64
import hashlib
import itertools
import json
from pathlib import Path
import re

RAM_OFFSETS=(0,1,2,3,4,5,6,7,1020,1021,1022,1023,1024,1025,1026,1027)
MATRIX=[(0,p,w,s,o) for p,w,s,o in itertools.product(range(2),range(2),(1,2,4),RAM_OFFSETS)]
MATRIX += [(1,0,w,s,o) for w,s,o in itertools.product(range(2),(1,2,4),range(4))]
HEADER='PP corealign: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)'
IDENTITY='device-fixture: DID=0x11060202 mask=0xFFFFFFFF revision=2'
COMPLETE='corealign: 216 load/store cases checked; no NVM commands'


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def stream(serial,pc_table):
    raw=base64.b64decode(serial['raw_base64'],validate=True)
    text=raw.decode('utf8').replace('\r\n','\n').replace('\r','\n')
    if (len(raw)>65536 or len(raw)!=serial['bytes'] or hashlib.sha256(raw).hexdigest()!=serial['raw_sha256'] or
        text!=serial['text'] or serial.get('startup_text') or not text.endswith('\n') or
        serial['reason'] not in {'complete','firmware_exit'} or serial.get('synchronized') is not True):
        raise ValueError('Alignment capture integrity or completion failed')
    lines=text.splitlines()
    if len(lines)!=222 or lines[:2]!=[HEADER,IDENTITY] or lines[194]!=' sram-errors=0x00' or lines[-2]!=COMPLETE:
        raise ValueError('Missing alignment matrix, identity or SRAM controls')
    footer=re.fullmatch(r' port-dir-restore=0x00080000 port-out-restore=0x([0-9A-F]{8}) ram-ctrl-restore=0x02 ccr-align-trap=0x([08])(\(expected 0x8\))? bad-cases=0x([0-9A-F]{4}) cases=0x00D8',lines[-3])
    if not footer:raise ValueError('Alignment restore/count controls failed')
    output,ccr,annotation,bad=footer.groups();output=int(output,16);ccr=int(ccr,16);bad=int(bad,16)
    if bool(annotation)!=(ccr==0):raise ValueError('CCR result and annotation disagree')
    rows=[]
    pattern=re.compile(r'align-case region=(\d+) phase=(\d+) write=(\d+) width=(\d+) offset=(\d+) faults=(\d+) active=(\d+) canary=(\d+) errors=(\d+) pc=0x([0-9A-F]{8}) value=0x([0-9A-F]{8}) expected=0x([0-9A-F]{8})')
    for ident,line in zip(MATRIX,lines[2:194]+lines[195:219],strict=True):
        match=pattern.fullmatch(line)
        if not match:raise ValueError('Malformed alignment case')
        values=list(map(int,match.groups()[:9]))+[int(v,16) for v in match.groups()[9:]]
        region,phase,write,width,offset,faults,active,canary,errors,pc,value,expected=values
        if tuple(values[:5])!=ident or faults not in (0,1) or not 0<=canary<=(2056 if region==0 else 1):
            raise ValueError('Alignment matrix identity or control range changed')
        label='align_'+('w' if write else 'r')+str(width*8)
        if (faults and (pc!=pc_table[label] or active!=3)) or (not faults and (pc or active)):
            raise ValueError('Fault PC/exception identity is unverified')
        trap=bool(offset&(width-1))
        wanted=0xDEADFA17 if trap else (sum(((((offset+i)*13+0x31)^((offset+i)>>3))&255)<<(8*i) for i in range(width)) if not region else (output>>(8*offset))&((1<<(width*8))-1))
        if expected!=wanted:raise ValueError('Alignment expected data changed')
        computed=(1 if faults!=trap else 0)|(2 if not write and value!=expected else 0)|(4 if canary else 0)|(8 if trap and (pc!=pc_table[label] or active!=3) else 0)
        if errors!=computed:raise ValueError('Firmware alignment error mask contradicts observed controls')
        rows.append(dict(zip(('region','phase','write','width','offset','faults','active','canary','errors','pc','value','expected'),values)))
    counted=sum(bool(r['errors']) for r in rows);exit_code=counted+int(ccr!=8)
    if bad!=counted or lines[-1]!=f'PP:EXIT {exit_code}' or type(serial['checks'].get('firmware_exit_code')) is not int or serial['checks'].get('firmware_exit_code')!=exit_code or serial['checks'].get('passed') is not (exit_code==0):
        raise ValueError('Firmware exit is not explained by the complete alignment controls')
    return dict(cases=len(rows),expected_unaligned=90,observed_faults=sum(r['faults'] for r in rows),bad_cases=counted,ccr_alignment_trap=ccr,firmware_exit=exit_code,
                bad_by_region={name:sum(bool(r['errors']) for r in rows if r['region']==region and r['phase']==phase) for region,phase,name in [(0,0,'startup-sram'),(0,1,'decoder-accessed-sram'),(1,0,'port')]},rows=rows)


def analyze(path,frozen):
    path=Path(path)
    if path.stat().st_size>4*1024*1024:raise ValueError('Alignment report exceeds4MiB')
    prereg=json.loads(Path(frozen).read_text());report=json.loads(path.read_text());sim=report['simulation'];plan=report['plan']
    if (plan['target']['device'].lower()!='pic32cm5164jh01048' or
        plan['target']['serial']!=prereg['probe_serial'] or plan['simulation']['board']!='ev29g58a' or
        plan['simulation']['engine']!='renode' or type(plan['simulation']['revision']) is not int or plan['simulation']['revision']!=2 or
        plan.get('comparison')!={'uart':'normalized-bytes'} or sha(report['programmed_file'])!=prereg['elf']['sha256'] or
        sha(prereg['source']['path'])!=prereg['source']['sha256'] or report['firmware_sha256']!=prereg['elf']['sha256'] or
        sim['firmware_sha256']!=report['firmware_sha256'] or report['comparison']['same_elf'] is not True):
        raise ValueError('Alignment pair is not bound to the frozen exact-C0 fixture')
    guard=report['recovery_state'].get('process_guard',{})
    if (not report['debugger_disconnected'] or report['recovery_state']['state']!='idle' or guard.get('cleanup_verified_by')!='empty-kernel-job' or
        guard.get('observed_processes')!=0 or not guard.get('stopped') or guard.get('active') or not sim['runner']['diagnostics']['available'] or sim['coverage']['gaps']):
        raise ValueError('Alignment cleanup or simulator diagnostics is unverified')
    physical=stream(report['serial'],prereg['pc_table']);simulated=stream(sim['serial'],prereg['pc_table'])
    expected='diverged' if simulated['firmware_exit'] else 'passed'
    if (physical['firmware_exit'] or report['hardware_status']!='passed' or report['status']!=expected or
        type(sim['runner']['exit_code']) is not int or sim['runner']['exit_code']!=simulated['firmware_exit'] or report['comparison']['uart_comparison'].get('equal') is not (expected=='passed')):
        raise ValueError('Reported alignment result contradicts full controls')
    return dict(analysis_integrity_verified=True,report=dict(path=str(path.resolve()),sha256=sha(path)),firmware_sha256=report['firmware_sha256'],status=expected,hardware=physical,renode=simulated,whole_board_qualified=False)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('report',type=Path);ap.add_argument('--frozen',required=True,type=Path);ap.add_argument('--output',required=True,type=Path);args=ap.parse_args()
    result=analyze(args.report,args.frozen)
    with args.output.open('x',encoding='utf8') as f:json.dump(result,f,indent=2);f.write('\n')
    print(json.dumps(dict(output=str(args.output),status=result['status'],hardware_bad=result['hardware']['bad_cases'],renode_bad=result['renode']['bad_cases'])))

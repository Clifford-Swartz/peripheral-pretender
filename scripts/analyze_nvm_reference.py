"""Validate separate-clock READY observations and preserve sampling uncertainty."""
import argparse
import base64
from fractions import Fraction
import hashlib
import itertools
import json
from pathlib import Path
import re

try:
    from scripts.analyze_nvm_read_control import analyze as analyze_pairs
except ModuleNotFoundError:
    from analyze_nvm_read_control import analyze as analyze_pairs

BANNER='PP nvmref: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)'
IDENTITY='device-fixture: DID=0x11060202 mask=0xFFFFFFFF revision=2'
COMPLETE='nvmref: 128 separate-clock observations complete; nominal agreement not checked'
KEYS={'op','method','rep','sys','tc','bracket','ref','ref-pre','ref-post','busy','progress','poll-reads','irq-hits','active','outside-nominal'}


def calibration(line, ident):
    match=re.fullmatch(r'ref-cal id=(\d+) ticks=(\d+) inner=(\d+) outer=(\d+) ok=1',line)
    if not match:
        raise ValueError('Missing reference calibration')
    n,ticks,inner,outer=map(int,match.groups())
    if n!=ident or not 1200<=ticks<=2200 or not 2400000<=inner<2500000 or not inner<=outer<4800000:
        raise ValueError('Reference calibration/control out of bounds')
    return dict(id=n,ticks=ticks,inner=inner,outer=outer)


def ratio_intervals(calibrations):
    lows=[Fraction(c['inner'],c['ticks']+1) for c in calibrations]
    highs=[Fraction(c['outer'],c['ticks']-1) for c in calibrations]
    return min(lows),max(highs),max(lows)<=min(highs)


def reference_interval(row, low, high):
    return max(Fraction(0),(row['ref']-1)*low-row['ref-pre']-row['ref-post']), (row['ref']+1)*high


def stream(serial):
    raw=base64.b64decode(serial['raw_base64'],validate=True)
    text=raw.decode('utf8').replace('\r\n','\n').replace('\r','\n')
    checks=serial.get('checks',{})
    if (base64.b64encode(raw).decode()!=serial['raw_base64'] or len(raw)!=serial['bytes'] or len(raw)>65536 or
        hashlib.sha256(raw).hexdigest()!=serial['raw_sha256'] or serial.get('startup_text') or
        text!=serial['text'] or not text.endswith('\n') or serial.get('synchronized') is not True or
        serial.get('reason')!='complete' or checks.get('passed') is not True or
        type(checks.get('firmware_exit_code')) is not int or checks['firmware_exit_code']!=0):
        raise ValueError('Reference capture integrity/completion failed')
    lines=text.splitlines()
    if (len(lines)!=143 or lines[:5]!=[BANNER,' did=0x11060202',IDENTITY,
        ' main-row-unlocked=0x1 cpu-div1=0x01 osc-div1=0x00 gclk0=0x00010106 initial-ctrlb=0x00000084',
        ' ref-gen=0x00010103 ref-route=0x00000041 ref-dbgrun=0x01 tc3-slave=0x1'] or
        lines[8:10]!=[' ready-irq-control=0x1',' ctrlb=0x00040084 row=0x0007FF00'] or
        lines[-3:]!=[' data-status-control-errors=0x0000 commands-not-busy=0x0000 observations=0x0080',COMPLETE,'PP:EXIT 0']):
        raise ValueError('Reference identity, clock route, matrix or restoration failed')
    vector=re.fullmatch(r' ram-vtor=0x([0-9A-F]{8}) ram-handler=0x1',lines[6])
    if not vector or not 0x20000000<=int(vector[1],16)<=0x20010000-192 or int(vector[1],16)%512:
        raise ValueError('Reference RAM vectors failed')
    timer=re.fullmatch(r' control-sys=(\d+) control-tc=(\d+) timer-rate-ok=0x1',lines[7])
    if not timer or not all(47000<=int(x)<=49000 for x in timer.groups()):
        raise ValueError('Reference fast-counter rate control failed')
    reset=re.fullmatch(r'ref-reset fast-disabled=1 ref-disabled=1 fast-debug=([01]) ref-debug=([01])',lines[-4])
    if not reset:
        raise ValueError('Missing software-reset debug-state observation')
    calibrations=[calibration(lines[5],0),calibration(lines[-5],1)]
    ratio_low,ratio_high,stable=ratio_intervals(calibrations)
    rows=[]
    expected=itertools.product(range(32),('poll','irq'),('erase','write'))
    for line,ident in zip(lines[10:-5],expected,strict=True):
        if not line.startswith('ref-observe '):
            raise ValueError('Missing reference observation')
        parts=line.split()[1:]
        if any(not re.fullmatch(r'[a-z-]+=[a-z0-9]+',p) for p in parts):
            raise ValueError('Malformed reference observation')
        pairs=[p.split('=') for p in parts]
        if len(pairs)!=len(KEYS) or {k for k,_ in pairs}!=KEYS:
            raise ValueError('Unexpected reference fields')
        row={k:v if k in ('op','method') else int(v) for k,v in pairs}
        if any(not 0<=v<2**32 for k,v in row.items() if k not in ('op','method')):
            raise ValueError('Unbounded reference field')
        if ((row['rep'],row['method'],row['op'])!=ident or row['busy']!=1 or not row['progress'] or
            not 0<row['sys']<4800000 or not 0<row['bracket']<4800000 or
            not 0<row['ref']<1000 or any(not 0<row[k]<4800000 for k in ('ref-pre','ref-post'))):
            raise ValueError('Invalid reference sample order or controls')
        if row['method']=='irq':
            if row['irq-hits']!=1 or row['active']!=22 or row['poll-reads']:
                raise ValueError('Reference IRQ path requires one correct vector without polling')
        elif row['irq-hits'] or row['active'] or not row['poll-reads']:
            raise ValueError('Reference polling path lacks reads or delivered an IRQ')
        low,high=(23520,24480) if row['op']=='erase' else (10320,11040)
        if row['outside-nominal']!=int(not low<=row['sys']<=high):
            raise ValueError('Reference original nominal classification changed')
        row['tc_minus_sys']=row['tc']-row['sys']
        row['counters_agree_within_bracket']=0<=row['tc_minus_sys']<=row['bracket']
        ref_low,ref_high=reference_interval(row,ratio_low,ratio_high)
        row['reference_min_cycles']=float(ref_low)
        row['reference_max_cycles']=float(ref_high)
        row['reference_consistent_with_fast']=ref_low<=row['sys']<=ref_high
        row['reference_resolves_above_nominal']=stable and ref_low>high
        rows.append(row)
    groups=[]
    for method,op in itertools.product(('poll','irq'),('erase','write')):
        selected=[r for r in rows if (r['method'],r['op'])==(method,op)]
        groups.append(dict(method=method,op=op,count=len(selected),sys_min=min(r['sys'] for r in selected),
            sys_max=max(r['sys'] for r in selected),ref_min=min(r['ref'] for r in selected),ref_max=max(r['ref'] for r in selected),
            nominal_outliers=sum(r['outside-nominal'] for r in selected),
            independently_long_intervals=sum(r['reference_resolves_above_nominal'] for r in selected)))
    return dict(raw_sha256=serial['raw_sha256'],calibrations=calibrations,
        software_reset_debug=dict(fast=int(reset[1]),reference=int(reset[2])),
        reference_ratio_cycles_per_tick=[float(ratio_low),float(ratio_high)],calibration_intervals_overlap=stable,
        samples=rows,groups=groups,nominal_outliers=sum(r['outside-nominal'] for r in rows),
        counter_disagreements=sum(not r['counters_agree_within_bracket'] for r in rows),
        reference_disagreements=sum(not r['reference_consistent_with_fast'] for r in rows),
        independently_long_intervals=sum(r['reference_resolves_above_nominal'] for r in rows))


def analyze(paths,frozen_path):
    frozen=json.loads(Path(frozen_path).read_text())
    if (frozen.get('guards',{}).get('timers_disabled_and_synchronized_before_reset') is not True or
        frozen.get('reference',{}).get('calibration_cycles')!=2400000):
        raise ValueError('Reference requires the reviewed disabled-reset fixture and50ms calibration')
    result=analyze_pairs(paths,frozen_path,parse_stream=stream,diagnostic='nvmref')
    result['limitations']=[
        'Separate OSCULP32K counter compared with OSC48M-based SysTick/TC0/1; no absolute clock calibration.',
        'Reference intervals include counter quantization, measured read spans and conservative pre/post ratio bounds.',
        'Pre/post ratio agreement does not prove frequency stability at every instant.',
        'Only reference lower bounds above the original maximum independently resolve a long interval; other cases remain uncertain.',
        'All disagreements/outliers remain evidence; no internal NVM pulse mechanism, timing correction or electrical/PVT qualification.']
    return result


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('reports',nargs='+',type=Path)
    ap.add_argument('--frozen',type=Path,required=True)
    ap.add_argument('--output',type=Path,required=True)
    args=ap.parse_args()
    result=analyze(args.reports,args.frozen)
    with args.output.open('x',encoding='utf8') as f:
        json.dump(result,f,indent=2);f.write('\n')
    print(json.dumps(dict(output=str(args.output),integrity=True,streams=[
        {e:{k:s[k] for k in ('nominal_outliers','counter_disagreements','reference_disagreements','independently_long_intervals')}
         for e,s in r['streams'].items()} for r in result['runs']])))


if __name__=='__main__':
    main()

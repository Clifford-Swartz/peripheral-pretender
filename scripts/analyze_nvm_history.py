"""Validate the frozen exact-C0 row-state / command-history experiment."""
import argparse
import base64
import hashlib
import itertools
import json
from pathlib import Path
import re
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

try:
    from scripts.analyze_nvm_reference import calibration, ratio_intervals, reference_interval
    from scripts.analyze_nvm_read_control import analyze as analyze_pairs
except ModuleNotFoundError:
    from analyze_nvm_reference import calibration, ratio_intervals, reference_interval
    from analyze_nvm_read_control import analyze as analyze_pairs

BANNER='PP nvmhist: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)'
IDENTITY='device-fixture: DID=0x11060202 mask=0xFFFFFFFF revision=2'
COMPLETE='nvmhist: 96 row-state observations complete; nominal agreement not checked'
STATES=('blank','ffpage','sparse','zeroword','zeropage','zerorow')
WORDS=(0,16,3,1,16,64)
ZERO_BITS=(0,0,64,32,512,2048)
KEYS={'state','method','id','rep','gap','gap-measured','words','zero-bits','prep-sys',
    'prep-tc','prep-bracket','prep-ref','prep-ref-pre','prep-ref-post','last-cmd','last-sys',
    'since-last','sys','tc','bracket','ref','ref-pre','ref-post','busy','progress','poll-reads',
    'irq-hits','active','outside-nominal'}


def schedule(interleave=False):
    if interleave:
        from tools.pp.nvm_row_fixture import ROWS
        for ident,(rep,slot,gi,mi,ri) in enumerate(itertools.product(range(2),range(6),range(2),range(2),range(2))):
            state=(slot+rep)%6;gap=(gi+rep)%2;method=(mi+rep)%2
            yield ident,rep,STATES[state],240000*gap,('poll','irq')[method],ROWS[(ri+rep+state+gap+method)%2]
        return
    for ident,(rep,slot,gi,mi) in enumerate(itertools.product(range(4),range(6),range(2),range(2))):
        state=(slot+rep)%6
        yield ident,rep,STATES[state],240000*((gi+rep)%2),('poll','irq')[(mi+rep)%2]


def stream(serial, *, row_plan=None):
    row=0x7FF00
    paired=False
    row_line=''
    extra_preconditions=''
    if row_plan is not None:
        from tools.pp.nvm_row_fixture import validate,interleaved
        row=validate(row_plan)['scratch_row']
        paired=interleaved(row_plan)
        extra_preconditions=' rows-initial-erased=0x1 row-plan=0x1' if paired else ' row-initial-erased=0x1 row-plan=0x1'
        if paired:row_line=f" ctrlb=0x00040084 row0=0x{row_plan['scratch_rows'][0]:08X} row1=0x{row_plan['scratch_rows'][1]:08X} interleave=0x1"
    if not paired:row_line=f' ctrlb=0x00040084 row=0x{row:08X}'
    raw=base64.b64decode(serial['raw_base64'],validate=True)
    text=raw.decode('utf8').replace('\r\n','\n').replace('\r','\n')
    checks=serial.get('checks',{})
    if (base64.b64encode(raw).decode()!=serial['raw_base64'] or len(raw)!=serial['bytes'] or len(raw)>65536 or
        hashlib.sha256(raw).hexdigest()!=serial['raw_sha256'] or serial.get('startup_text') or
        text!=serial['text'] or not text.endswith('\n') or serial.get('synchronized') is not True or
        serial.get('reason')!='complete' or checks.get('passed') is not True or
        type(checks.get('firmware_exit_code')) is not int or checks['firmware_exit_code']!=0):
        raise ValueError('History capture integrity/completion failed')
    lines=text.splitlines()
    if (len(lines)!=111 or lines[:5]!=[BANNER,' did=0x11060202',IDENTITY,
        ' main-row-unlocked=0x1 cpu-div1=0x01 osc-div1=0x00 gclk0=0x00010106 initial-ctrlb=0x00000084 fault-injection-disabled=0x00000000 ecc-disabled=0x0'+extra_preconditions,
        ' ref-gen=0x00010103 ref-route=0x00000041 ref-dbgrun=0x01 tc3-slave=0x1'] or
        lines[7:9]!=[' ready-irq-control=0x1',row_line] or
        lines[-3:]!=[' data-status-control-errors=0x0000 commands-not-busy=0x0000 observations=0x0060',COMPLETE,'PP:EXIT 0']):
        raise ValueError('History identity, clock, injection, matrix or restoration failed')
    vector=re.fullmatch(r' ram-vtor=0x([0-9A-F]{8}) ram-handler=0x1',lines[5])
    if not vector or not 0x20000000<=int(vector[1],16)<=0x20010000-192 or int(vector[1],16)%512:
        raise ValueError('History RAM vectors failed')
    timer=re.fullmatch(r' control-sys=(\d+) control-tc=(\d+) timer-rate-ok=0x1',lines[6])
    if not timer or not all(47000<=int(x)<=49000 for x in timer.groups()):
        raise ValueError('History fast-counter rate control failed')
    if lines[-4]!='ref-reset fast-disabled=1 ref-disabled=1 fast-debug=1 ref-debug=1':
        raise ValueError('History C0 disabled-reset debug observation failed')
    calibrations=[calibration(lines[9],0),calibration(lines[-5],1)]
    ratio_low,ratio_high,stable=ratio_intervals(calibrations)
    rows=[]
    keys=KEYS|{'row'} if paired else KEYS
    for line,ident in zip(lines[10:-5],schedule(paired),strict=True):
        if not line.startswith('history-observe '):raise ValueError('Missing history observation')
        parts=line.split()[1:]
        if any(not re.fullmatch(r'[a-z-]+=[a-z0-9]+',p) for p in parts):raise ValueError('Malformed history observation')
        pairs=[p.split('=') for p in parts]
        if len(pairs)!=len(keys) or {k for k,_ in pairs}!=keys:raise ValueError('Unexpected history fields')
        row={k:v if k in ('state','method') else int(v) for k,v in pairs}
        if any(not 0<=v<2**32 for k,v in row.items() if k not in ('state','method')):raise ValueError('Unbounded history field')
        if tuple(row[k] for k in (('id','rep','state','gap','method','row') if paired else ('id','rep','state','gap','method')))!=ident:raise ValueError('History schedule changed')
        state=STATES.index(row['state'])
        if ((row['words'],row['zero-bits'],row['last-cmd'])!=(WORDS[state],ZERO_BITS[state],4 if state else 68) or
            not row['gap']<=row['gap-measured']<row['gap']+1000 or
            not row['gap']<=row['since-last']<row['gap']+4800000 or
            row['busy']!=1 or not row['progress'] or not 0<=row['last-sys']<4800000):
            raise ValueError('History row state, command or quiet interval failed')
        for prefix in ('','prep-'):
            if (not 0<row[prefix+'sys']<4800000 or not 0<row[prefix+'bracket']<4800000 or
                not 0<row[prefix+'ref']<1000 or
                any(not 0<row[prefix+k]<4800000 for k in ('ref-pre','ref-post'))):
                raise ValueError('History timing bounds failed')
            row[prefix+'tc-minus-sys']=row[prefix+'tc']-row[prefix+'sys']
            row[prefix+'counters-agree']=0<=row[prefix+'tc-minus-sys']<=row[prefix+'bracket']
            values={k:row[prefix+k] for k in ('ref','ref-pre','ref-post')}
            low,high=reference_interval(values,ratio_low,ratio_high)
            row[prefix+'reference-min-cycles']=float(low);row[prefix+'reference-max-cycles']=float(high)
            row[prefix+'reference-consistent']=low<=row[prefix+'sys']<=high
            row[prefix+'independently-long']=stable and low>24480
        if row['method']=='irq':
            if row['irq-hits']!=1 or row['active']!=22 or row['poll-reads']:raise ValueError('History IRQ path polled or used wrong vector')
        elif row['irq-hits'] or row['active'] or not row['poll-reads']:raise ValueError('History polling path lacks reads or delivered an IRQ')
        if row['outside-nominal']!=int(not 23520<=row['sys']<=24480):raise ValueError('History original nominal classification changed')
        row['prep-outside-nominal']=not 23520<=row['prep-sys']<=24480
        rows.append(row)
    groups=[]
    for state,gap,method in itertools.product(STATES,(0,240000),('poll','irq')):
        selected=[r for r in rows if (r['state'],r['gap'],r['method'])==(state,gap,method)]
        groups.append(dict(state=state,gap_cycles=gap,method=method,count=len(selected),
            sys_min=min(r['sys'] for r in selected),sys_max=max(r['sys'] for r in selected),
            nominal_outliers=sum(r['outside-nominal'] for r in selected),
            independently_long_intervals=sum(r['independently-long'] for r in selected),
            prep_sys_min=min(r['prep-sys'] for r in selected),prep_sys_max=max(r['prep-sys'] for r in selected),
            prep_nominal_outliers=sum(r['prep-outside-nominal'] for r in selected)))
    result=dict(raw_sha256=serial['raw_sha256'],calibrations=calibrations,
        reference_ratio_cycles_per_tick=[float(ratio_low),float(ratio_high)],calibration_intervals_overlap=stable,
        samples=rows,groups=groups,nominal_outliers=sum(r['outside-nominal'] for r in rows),
        prep_nominal_outliers=sum(r['prep-outside-nominal'] for r in rows),
        counter_disagreements=sum(not r['counters-agree'] for r in rows),
        prep_counter_disagreements=sum(not r['prep-counters-agree'] for r in rows),
        reference_disagreements=sum(not r['reference-consistent'] for r in rows),
        prep_reference_disagreements=sum(not r['prep-reference-consistent'] for r in rows),
        independently_long_intervals=sum(r['independently-long'] for r in rows),
        prep_independently_long_intervals=sum(r['prep-independently-long'] for r in rows))
    if paired:
        totals={}
        for address in row_plan['scratch_rows']:
            selected=[r for r in rows if r['row']==address]
            totals[f'0x{address:08X}']=dict(target_erases=len(selected),preparation_erases=len(selected),
                nominal_outliers=sum(r['outside-nominal'] for r in selected),
                prep_nominal_outliers=sum(r['prep-outside-nominal'] for r in selected),
                counter_disagreements=sum(not r['counters-agree'] for r in selected),
                prep_counter_disagreements=sum(not r['prep-counters-agree'] for r in selected),
                reference_disagreements=sum(not r['reference-consistent'] for r in selected),
                prep_reference_disagreements=sum(not r['prep-reference-consistent'] for r in selected),
                independently_long_intervals=sum(r['independently-long'] for r in selected),
                prep_independently_long_intervals=sum(r['prep-independently-long'] for r in selected))
        result['by_row']=totals
        result['row_pairs']=[]
        for first,second in zip(rows[::2],rows[1::2],strict=True):
            by_address={r['row']:r for r in [first,second]}
            neighbor,last=[by_address[address] for address in row_plan['scratch_rows']]
            result['row_pairs'].append(dict(first_row=first['row'],rep=first['rep'],state=first['state'],
                gap=first['gap'],method=first['method'],neighbor_id=neighbor['id'],last_id=last['id'],
                last_minus_neighbor_cycles=last['sys']-neighbor['sys'],
                preparation_last_minus_neighbor_cycles=last['prep-sys']-neighbor['prep-sys']))
    return result


def analyze(paths,frozen_path):
    frozen=json.loads(Path(frozen_path).read_text())
    if (frozen.get('guards',{}).get('uart_deferred_until_collection_complete') is not True or
        frozen.get('guards',{}).get('timers_disabled_and_synchronized_before_reset') is not True or
        frozen.get('reference',{}).get('calibration_cycles')!=2400000 or
        frozen.get('matrix',{}).get('observations')!=96):
        raise ValueError('History requires the reviewed buffered96-case separate-clock fixture')
    result=analyze_pairs(paths,frozen_path,parse_stream=stream,diagnostic='nvmhist')
    result['nominal_agreement']=all(s['nominal_outliers']==0 and s['prep_nominal_outliers']==0
        for r in result['runs'] for s in r['streams'].values())
    result['limitations']=[
        'Four repeats per row-state/gap/method on one board do not establish a timing distribution or PVT limits.',
        'Six states distinguish visible raw contents and selected command histories, not every hidden controller/ECC state.',
        'Preparation ER starts from the previous verified erased row after the first case; its initial raw state is not asserted.',
        'The separate32k reference is uncalibrated; intervals retain quantization/read spans and pre/post ratio uncertainty.',
        'All outliers and counter/reference disagreements are retained; no internal pulse mechanism or timing repair is inferred.',
        'Completion is diagnostic integrity, not closure of historical timing failures or whole-board qualification.']
    return result


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('reports',nargs='+',type=Path)
    ap.add_argument('--frozen',type=Path,required=True);ap.add_argument('--output',type=Path,required=True);args=ap.parse_args()
    result=analyze(args.reports,args.frozen)
    with args.output.open('x',encoding='utf8') as f:json.dump(result,f,indent=2);f.write('\n')
    print(json.dumps(dict(output=str(args.output),integrity=True,nominal_agreement=result['nominal_agreement'],streams=[
        {e:{k:s[k] for k in ('nominal_outliers','prep_nominal_outliers','counter_disagreements','reference_disagreements','independently_long_intervals')}
         for e,s in r['streams'].items()} for r in result['runs']])))


if __name__=='__main__':main()

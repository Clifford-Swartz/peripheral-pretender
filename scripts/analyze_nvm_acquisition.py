"""Compare nonce-gated NVM history under attached/released saved acquisition.

Only the three declared startup challenge lines are removed for the existing
strict history parser. Original raw bytes and the derived parser input hashes
are retained; every timing sample/window and cleanup check is preserved.
"""
import argparse,base64,hashlib,json,re,zipfile
from pathlib import Path
try:
    from scripts.analyze_nvm_history import stream as history_stream
    from scripts.analyze_nvm_read_control import analyze as analyze_pairs
    from scripts.analyze_firmware_acquisition import empty,require,time
except ModuleNotFoundError:
    from analyze_nvm_history import stream as history_stream
    from analyze_nvm_read_control import analyze as analyze_pairs
    from analyze_firmware_acquisition import empty,require,time
READY='uart-challenge: awaiting 32 hex bytes and newline'
CONTROL=' challenge-errors=0x00 uart-errors=0x00 systick-restored=0x1'
PREFIX='nvmrelease-echo nonce='
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def ref(p):return dict(path=str(p),sha256=sha(p))
def read(p):return json.loads(Path(p).read_text(encoding='utf-8'))

def stream(serial,nonce,*,row_plan=None):
    require(isinstance(nonce,str) and re.fullmatch('[0-9a-f]{32}',nonce),'Invalid fresh challenge nonce')
    try:raw=base64.b64decode(serial['raw_base64'],validate=True)
    except (KeyError,ValueError,TypeError):raise ValueError('Missing gated raw UART') from None
    text=raw.decode('utf-8').replace('\r\n','\n').replace('\r','\n')
    require(base64.b64encode(raw).decode()==serial['raw_base64'] and len(raw)==serial['bytes'] and len(raw)<=65536 and hashlib.sha256(raw).hexdigest()==serial['raw_sha256'] and text==serial['text'] and not serial.get('startup_text'),'Gated raw UART integrity failed')
    lines=text.splitlines()
    require(len(lines)==114 and lines[3:6]==[READY,CONTROL,PREFIX+nonce],'Startup challenge position, echo or timer restoration changed')
    derived=('\n'.join(lines[:3]+lines[6:])+'\n').encode()
    canonical={**serial,'text':derived.decode(),'raw_base64':base64.b64encode(derived).decode(),'raw_sha256':hashlib.sha256(derived).hexdigest(),'bytes':len(derived)}
    result=history_stream(canonical,row_plan=row_plan)
    result['parser_input_sha256']=result.pop('raw_sha256');result['raw_sha256']=serial['raw_sha256']
    result['removed_startup_lines']=lines[3:6]
    return result

def analyze(native_path,frozen_path):
    frozen=read(frozen_path);native=read(native_path)
    row_plan=frozen.get('nvm_row_plan')
    diagnostic='nvmrowrelease' if row_plan is not None else 'nvmrelease'
    if row_plan is not None:
        from tools.pp.nvm_row_fixture import validate,interleaved
        validate(row_plan)
        if interleaved(row_plan):diagnostic='nvminterleaverelease'
    require(frozen.get('guards',{}).get('uart_deferred_until_collection_complete') is True and frozen['guards'].get('timers_disabled_and_synchronized_before_reset') is True and frozen.get('reference',{}).get('calibration_cycles')==2400000 and frozen.get('matrix',{}).get('observations')==96,'Requires reviewed buffered history/reference guards')
    require(sha(frozen['archive']['path'])==frozen['archive']['sha256'],'Frozen archive changed')
    with zipfile.ZipFile(frozen['archive']['path']) as z:
        cases=json.loads(z.read('workspace/.pp/peripheral-suite.json'))['cases']
        recipes={c['id']:json.loads(z.read('workspace/'+c['config_path'])) for c in cases}
        for path,digest in frozen['source_sha256'].items():require(hashlib.sha256(z.read('source/'+path)).hexdigest()==digest,'Frozen source changed')
    require(native.get('ok') is True and native.get('completed') is True and native.get('finished_at'),'Native history matrix did not complete')
    require(native.get('observed_builds')==len(cases) and native.get('observed_programs')==len(cases),'Need fresh builds/physical executions for every case')
    require([r['id'] for r in native['results']]==list(recipes),'Frozen case order changed')
    guard=native.get('external_process_guard',{});sort=lambda rows:sorted(rows,key=lambda r:r['ProcessId'])
    require(guard.get('passed') is True and guard.get('native_completed') is True and guard.get('owned_cleanup_completed') is True and sort(guard.get('before',[]))==sort(frozen['protected_processes']) and sort(guard.get('after',[]))==sort(guard['before']),'Protected identity or owned cleanup changed')
    runs=[];nonces=set();run_ids=set()
    for row in native['results']:
        path=Path(row['report_path']);child=read(path);recipe=recipes[row['id']];a=child.get('acquisition',{});policy=recipe['acquisition']
        programmed=[p['at'] for p in child.get('phases',[]) if p.get('phase')=='program']
        require(len(programmed)==1 and time(frozen.get('created_utc'))<time(programmed[0]),'Frozen snapshot must precede physical programming')
        require(row.get('status')=='passed' and child['plan'].get('acquisition')==policy and a.get('policy')==policy and policy['echo_prefix']==PREFIX,'Saved acquisition policy changed')
        nonce=a.get('nonce','');require(re.fullmatch('[0-9a-f]{32}',nonce) and nonce not in nonces,'Nonces must be fresh across runs');nonces.add(nonce)
        payload=(nonce+'\n').encode();stimulus=dict(bytes=33,sha256=hashlib.sha256(payload).hexdigest())
        require(a.get('stimulus')==stimulus and a.get('target_execution')=='verified_by_fresh_uart_challenge' and child['serial_identity']['usb_serial'].upper()==frozen['probe_serial'].upper(),'Physical acquisition identity/progress proof changed')
        for key,value in stimulus.items():
            require(child['serial'].get('start_transmission',{}).get(key)==value and child['simulation']['runner'].get('uart_stimulus',{}).get(key)==value,'Transmission receipts changed')
        receipt=child['simulation']['runner']['uart_stimulus'];require(receipt.get('delay_s')==policy['simulation_delay_ms']/1000 and receipt.get('transport')=='Renode console WriteChar queue','Model input schedule changed')
        require(time(a['resumed_at'])<=time(a['capture_started_at'])<=time(a['completed_at']),'Acquisition timestamps are unordered')
        if policy['debugger']=='released':
            detached=a.get('detach_result',{});require(detached.get('requested')=='detach' and detached.get('target_execution')=='not_verified','Detach cannot establish target-running state')
            empty(detached,child['hardware_host']['generation']);empty(a.get('release_status',{}),child['hardware_host']['generation'])
            require(time(a['resumed_at'])<=time(a['release_requested_at'])<=time(a['release_confirmed_at'])<=time(a['capture_started_at']),'Challenge preceded release confirmation')
        else:require(policy['debugger']=='attached','Unknown debugger acquisition mode')
        checked=analyze_pairs([path],frozen_path,parse_stream=lambda serial:stream(serial,nonce,row_plan=row_plan),diagnostic=diagnostic)['runs'][0]
        require(checked['run_id'] not in run_ids,'Duplicate physical run');run_ids.add(checked['run_id'])
        runs.append(dict(**checked,case=row['id'],acquisition=policy['debugger'],nonce=nonce))
    groups={}
    for mode in ['attached','released']:
        chosen=[r for r in runs if r['acquisition']==mode];require(bool(chosen),'Both acquisition modes are required')
        groups[mode]={engine:dict(runs=len(chosen),target_erases=sum(len(r['streams'][engine]['samples']) for r in chosen),
            preparation_erases=sum(len(r['streams'][engine]['samples']) for r in chosen),
            **{key:sum(r['streams'][engine][key] for r in chosen) for key in ['nominal_outliers','prep_nominal_outliers','counter_disagreements','prep_counter_disagreements','reference_disagreements','prep_reference_disagreements','independently_long_intervals','prep_independently_long_intervals']}) for engine in ['hardware','renode']}
    result=dict(schema_version=1,ok=True,analysis_integrity_verified=True,diagnostic=diagnostic,scratch_row=frozen['scratch_row'],board=frozen['board'],device=frozen['device'],silicon_revision=2,probe_serial=frozen['probe_serial'],
        firmware_sha256=frozen['elf']['sha256'],frozen=ref(frozen_path),native=ref(native_path),runs=runs,by_acquisition=groups,
        nominal_agreement=not any(v['nominal_outliers'] or v['prep_nominal_outliers'] for mode in groups.values() for v in mode.values()),
        limitations=['Selected runs on one exact C0 board are not a timing distribution/PVT qualification.',
            'PP-owned backend release does not attest physical probe removal or cleared core-debug state.',
            'The challenge changes startup history; both policies use one image and original ungated controls remain separate.',
            'Only three exact startup protocol lines are removed for the strict legacy parser; original raw bytes and derivative hashes are retained.',
            'Every original nominal window, outlier and independent-clock disagreement is retained. No causal mechanism or timing repair is inferred.'])
    if diagnostic=='nvminterleaverelease':
        result['scratch_rows']=row_plan['scratch_rows']
        result['by_row_and_acquisition']={}
        for mode in ['attached','released']:
            result['by_row_and_acquisition'][mode]={}
            for engine in ['hardware','renode']:
                streams=[r['streams'][engine]['by_row'] for r in runs if r['acquisition']==mode]
                result['by_row_and_acquisition'][mode][engine]={
                    address:{key:sum(s[address][key] for s in streams) for key in streams[0][address]}
                    for address in streams[0]}
        result['limitations'].append('Two balanced repeats per condition and row in one image; pairing removes different-image confounding but does not establish wear or an internal flash mechanism.')
    return result

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('native',type=Path);ap.add_argument('--frozen',required=True,type=Path);ap.add_argument('--output',required=True,type=Path);a=ap.parse_args()
    result=analyze(a.native,a.frozen)
    with a.output.open('x',encoding='utf-8') as f:json.dump(result,f,indent=2)
    print(json.dumps(dict(ok=result['ok'],nominal_agreement=result['nominal_agreement'],by_acquisition=result['by_acquisition'])))
if __name__=='__main__':main()

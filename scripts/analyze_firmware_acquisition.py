"""Audit saved attached/released acquisition and optional fresh-host resumption.

The frozen fixture binds source, ELF, exact target, and declared UART protocol.
This analyzes workflow evidence; it never qualifies NVM timing or core debug.
"""
import argparse,base64,datetime,hashlib,json,re,zipfile
from pathlib import Path

def sha(data):return hashlib.sha256(data).hexdigest()
def read(p):return json.loads(Path(p).read_text(encoding='utf-8'))
def ref(p):return dict(path=str(p),sha256=sha(Path(p).read_bytes()))
def require(condition,message):
    if not condition:raise ValueError(message)
def time(value):
    try:return datetime.datetime.fromisoformat(value.replace('Z','+00:00')).timestamp()
    except (TypeError,ValueError,AttributeError):raise ValueError('Missing acquisition timestamp') from None
def empty(state,generation):
    host=state.get('hardware_host',{})
    require(type(generation) is int and not state.get('active_session') and host.get('state')=='idle' and
            host.get('generation')==generation and host.get('process_guard',{}).get('stopped') is True and
            host['process_guard'].get('observed_processes')==0,'Owned debugger job is not verified empty')
def transcript(serial,nonce,prefix,expected):
    try:raw=base64.b64decode(serial['raw_base64'],validate=True)
    except (KeyError,TypeError,ValueError):raise ValueError('Missing raw UART evidence') from None
    require(base64.b64encode(raw).decode()==serial['raw_base64'] and sha(raw)==serial.get('raw_sha256') and len(raw)==serial.get('bytes'),'UART byte evidence changed')
    normalized=raw.decode('utf-8',errors='strict').replace('\r\n','\n').replace('\r','\n')
    require(normalized==(serial.get('startup_text','')+serial['text']) and serial.get('reason')=='complete','UART capture did not complete')
    lines=serial['text'].replace('\r\n','\n').replace('\r','\n').split('\n')
    require(lines.count(prefix+nonce)==1 and lines.count('PP:EXIT 0')==1 and lines[-2:] == ['PP:EXIT 0',''],'Fresh challenge echo/exit is incomplete')
    require(all(line in lines for line in expected),'Expected identity/protocol line is missing')
    require(serial.get('checks',{}).get('passed') is True and serial['checks'].get('firmware_exit_code')==0,'UART declared checks did not pass')
    progress=[re.fullmatch(r'release-progress sample=(\d+) delta=(\d+)',s) for s in lines if s.startswith('release-progress ')]
    require(len(progress)==3 and all(m and int(m[1])==i and int(m[2])>0 for i,m in enumerate(progress)),'Three ordered positive progress samples are required')
    return dict(bytes=len(raw),sha256=sha(raw),progress=[int(m[2]) for m in progress])

def analyze(native_path,frozen_path,resume_path=None):
    frozen=read(frozen_path);native=read(native_path)
    require(frozen.get('board')=='ev29g58a' and frozen.get('device')=='PIC32CM5164JH01048' and frozen.get('revision')==2,'This acceptance analyzer is reviewed only for EV29G58A C0')
    require(sha(Path(frozen['elf']['path']).read_bytes())==frozen['elf']['sha256'],'Frozen ELF changed')
    require(sha(Path(frozen['archive']['path']).read_bytes())==frozen['archive']['sha256'],'Frozen archive changed')
    with zipfile.ZipFile(frozen['archive']['path']) as z:
        fixture=json.loads(z.read('workspace/fixture.json'))
        cases=json.loads(z.read('workspace/.pp/peripheral-suite.json'))['cases']
        recipes={c['id']:json.loads(z.read('workspace/'+c['config_path'])) for c in cases}
        for path,digest in frozen['source_sha256'].items():require(sha(z.read('source/'+path))==digest,'Frozen execution source changed')
        for path,digest in frozen.get('workspace_sha256',{}).items():require(sha(z.read('workspace/'+path))==digest,'Frozen workspace source changed')
    require(fixture['board']==frozen['board'] and fixture['device']==frozen['device'] and fixture['serial']==frozen['probe_serial'] and fixture['silicon_revision']==frozen['revision'],'Frozen target mismatch')
    require([r['acquisition']['debugger'] for r in recipes.values()]==['attached','released'],'Need attached and released controls')
    def guard(report):
        require(report.get('ok') is True and report.get('finished_at') and report.get('completed') is True,'Native workflow did not complete')
        g=report.get('external_process_guard',{});sort=lambda rows:sorted(rows,key=lambda r:r['ProcessId'])
        require(g.get('passed') is True and g.get('native_completed') is True and g.get('owned_cleanup_completed') is True and sort(g.get('before',[]))==sort(frozen['protected_processes']) and sort(g.get('after',[]))==sort(g['before']),'External process identities/owned cleanup changed')
    guard(native)
    checked_freeze=bool(frozen.get('schema') or native.get('qualification_freeze_preflight'))
    if checked_freeze:
        require(frozen.get('schema')=='pp-qualification-freeze/1','Unsupported qualification freeze')
        receipt=native.get('qualification_freeze_preflight',{})
        require(receipt.get('snapshot_path')==str(frozen_path) and receipt.get('snapshot_sha256')==sha(Path(frozen_path).read_bytes()),'Native qualification preflight is missing or changed')
    require(native.get('observed_programs')==2 and native.get('observed_builds')==2,'Fresh workflow requires exactly two observed builds and physical executions')
    require([r['id'] for r in native['results']]==list(recipes),'Workflow cases changed')
    nonces=set();rows=[];child_refs={}
    for row in native['results']:
        child_path=Path(row['report_path']);child=read(child_path);recipe=recipes[row['id']];plan=child['plan'];a=child.get('acquisition',{});policy=recipe['acquisition']
        if checked_freeze:
            approved=plan.get('qualification_freeze',{});validated=child.get('qualification_freeze',{})
            require(recipe.get('qualification_freeze')=='.pp/qualification-freeze.json' and approved.get('snapshot_sha256')==sha(Path(frozen_path).read_bytes()) and
                    validated.get('snapshot_sha256')==approved['snapshot_sha256'] and approved.get('firmware_sha256')==frozen['elf']['sha256'],'PP qualification approval/validation is missing')
            program_times=[p['at'] for p in child.get('phases',[]) if p.get('phase')=='program']
            require(len(program_times)==1 and time(frozen['created_utc'])<=time(validated.get('validated_at'))<=time(program_times[0]),'Qualification check must precede programming')
        require(row['status']==child['status']=='passed' and child.get('hardware_status')=='passed' and child['simulation'].get('status')=='passed','Saved acquisition pair did not pass')
        require(child['firmware_sha256']==frozen['elf']['sha256'] and sha(Path(child['programmed_file']).read_bytes())==child['firmware_sha256'] and child['simulation']['firmware_sha256']==child['firmware_sha256'] and child.get('comparison',{}).get('same_elf') is True,'Paired firmware identity changed')
        require(plan['target']==recipe['target'] and plan['serial']==recipe['serial'] and plan.get('acquisition')==policy and a.get('policy')==policy,'Saved recipe target/protocol/policy changed')
        require(plan.get('simulation',{}).get('board')==frozen['board'] and plan['simulation'].get('engine')=='renode' and plan['simulation'].get('revision')==frozen['revision'],'Simulation target/revision changed')
        nonce=a.get('nonce','');require(re.fullmatch('[0-9a-f]{32}',nonce) and nonce not in nonces,'Nonce must be fresh per case');nonces.add(nonce)
        payload=(nonce+'\n').encode();stimulus=dict(bytes=33,sha256=sha(payload))
        require(a.get('stimulus')==stimulus and a.get('target_execution')=='verified_by_fresh_uart_challenge','Missing challenge-based target-running proof')
        require(child['serial_identity']['usb_serial'].upper()==frozen['probe_serial'].upper(),'Physical USB identity changed')
        physical=transcript(child['serial'],nonce,policy['echo_prefix'],recipe['serial']['expected_lines'])
        simulated=transcript(child['simulation']['serial'],nonce,policy['echo_prefix'],recipe['serial']['expected_lines'])
        for key,value in stimulus.items():
            require(child['serial'].get('start_transmission',{}).get(key)==value,'Physical transmission receipt changed')
            require(child['simulation']['runner'].get('uart_stimulus',{}).get(key)==value,'Simulation stimulus receipt changed')
        receipt=child['simulation']['runner']['uart_stimulus']
        require(receipt.get('delay_s')==policy['simulation_delay_ms']/1000 and receipt.get('transport')=='Renode console WriteChar queue','Simulation input schedule changed')
        require(child['simulation']['runner'].get('exit_code')==0 and child['simulation']['runner'].get('status')=='exit' and not child['simulation']['coverage']['gaps'],'Simulation completion/coverage changed')
        require(child['simulation']['runner'].get('diagnostics',{}).get('available') is True and not any(child['simulation']['runner'].get('unimplemented_summary',{}).get('counts',{}).values()),'Simulation diagnostics did not complete cleanly')
        require(time(a['resumed_at'])<=time(a['capture_started_at'])<=time(a['completed_at']),'Acquisition timestamps are unordered')
        if policy['debugger']=='released':
            detached=a.get('detach_result',{});require(detached.get('requested')=='detach' and detached.get('target_execution')=='not_verified','Detach alone must not claim target execution')
            empty(detached,child['hardware_host']['generation']);empty(a.get('release_status',{}),child['hardware_host']['generation'])
            require(time(a['resumed_at'])<=time(a['release_requested_at'])<=time(a['release_confirmed_at'])<=time(a['capture_started_at']),'Challenge preceded verified release')
        require(child.get('debugger_disconnected') is True,'Debugger cleanup missing')
        empty(dict(hardware_host=child['recovery_state']),child['hardware_host']['generation'])
        child_refs[row['id']]=ref(child_path)
        rows.append(dict(case=row['id'],mode=policy['debugger'],nonce=nonce,report=ref(child_path),physical=physical,simulation=simulated))
    resume=None
    if resume_path:
        saved=read(resume_path);guard(saved)
        require(saved.get('observed_programs')==0 and saved.get('observed_builds')==2,'Resumption must rebuild both cases without reprogramming')
        require(saved['matrix'].get('uniform_fresh_run') is False and [r['id'] for r in saved['results']]==list(recipes),'Resumption changed case selection or freshness semantics')
        for row in saved['results']:
            require(row['status']=='reused' and row.get('fresh_hardware_run') is False,'Retained cases must not count as fresh runs')
            old=child_refs[row['id']];source=row.get('reused_from',{})
            require(source.get('report_path')==old['path'] and source.get('report_sha256')==old['sha256'] and sha(Path(old['path']).read_bytes())==old['sha256'],'Retained source evidence changed')
        resume=dict(report=ref(resume_path),cases_reused=2,physical_executions=0)
    return dict(schema_version=1,ok=True,board=frozen['board'],device=frozen['device'],silicon_revision=frozen['revision'],probe_serial=frozen['probe_serial'],
        firmware_sha256=frozen['elf']['sha256'],frozen=ref(frozen_path),native=ref(native_path),runs=rows,fresh_host_resume=resume,
        scope='Production saved-recipe attached/released challenge acquisition on one exact C0 board, with same-ELF Renode checks.',
        limitations=['No NVM commands or NVM timing after-release evidence.','Physical probe removal and cleared core-debug state are not established.','Renode console input is queued; UART electrical/baud/throughput parity is not qualified.','One exact Windows board; no complete peripheral, core, board or electrical qualification.'])

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('native',type=Path);ap.add_argument('--frozen',required=True,type=Path);ap.add_argument('--resume',type=Path);ap.add_argument('--output',required=True,type=Path);a=ap.parse_args()
    result=analyze(a.native,a.frozen,a.resume)
    with a.output.open('x',encoding='utf-8') as f:json.dump(result,f,indent=2)
    print(json.dumps(dict(ok=result['ok'],cases=len(result['runs']),fresh_host_resume=bool(result['fresh_host_resume']))))
if __name__=='__main__':main()

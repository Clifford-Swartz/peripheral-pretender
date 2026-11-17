"""Validate the exact-C0 public detach / fresh-UART release workflow."""
import argparse,base64,datetime,hashlib,json,re,zipfile
from pathlib import Path

BANNER='PP releaseprobe: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)'
IDENTITY='device-fixture: DID=0x11060202 mask=0xFFFFFFFF revision=2'
COMPLETE='releaseprobe: fresh challenge and three progress intervals complete'


def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def ref(p):return dict(path=str(p),sha256=sha(p))
def instant(value):return datetime.datetime.fromisoformat(value.replace('Z','+00:00'))


def empty(host):
    g=host.get('process_guard',{})
    return (host.get('state')=='idle' and g.get('kind')=='windows-job' and g.get('protocol')==1 and
        g.get('stopped') is True and g.get('active') is False and g.get('observed_processes')==0 and bool(g.get('cleanup_verified_by')))


def stream(serial,nonce):
    if not re.fullmatch('[0-9a-f]{32}',nonce):raise ValueError('Fresh challenge must contain 32 hex bytes')
    raw=base64.b64decode(serial['raw_base64'],validate=True)
    text=raw.decode('utf8').replace('\r\n','\n').replace('\r','\n');checks=serial.get('checks',{})
    if (len(raw)!=serial['bytes'] or len(raw)>65536 or hashlib.sha256(raw).hexdigest()!=serial['raw_sha256'] or
        base64.b64encode(raw).decode()!=serial['raw_base64'] or text!=serial['text'] or serial.get('startup_text') or
        serial.get('synchronized') is not True or serial.get('reason')!='complete' or checks.get('passed') is not True or
        type(checks.get('firmware_exit_code')) is not int or checks['firmware_exit_code']!=0):
        raise ValueError('Release UART integrity/completion failed')
    lines=text.splitlines()
    if len(lines)!=11 or lines[:6]!=[BANNER,' did=0x11060202',IDENTITY,
        'release-ready: awaiting 32 hex bytes and newline',' challenge-errors=0x00 uart-errors=0x00',
        'release-echo nonce='+nonce] or lines[-2:]!=[COMPLETE,'PP:EXIT 0'] or not text.endswith('\n'):
        raise ValueError('Release identity, challenge echo or completion changed')
    progress=[]
    for i,line in enumerate(lines[6:9]):
        m=re.fullmatch(r'release-progress sample=(\d+) delta=(\d+)',line)
        if not m or int(m[1])!=i or not 0<int(m[2])<2**32:raise ValueError('Release progress evidence is incomplete')
        progress.append(int(m[2]))
    transmit=serial.get('start_transmission',{});payload=(nonce+'\n').encode()
    if transmit.get('bytes')!=33 or transmit.get('sha256')!=hashlib.sha256(payload).hexdigest():
        raise ValueError('Release stimulus is not bound to the fresh echoed nonce')
    return dict(raw_sha256=serial['raw_sha256'],nonce=nonce,stimulus_sha256=transmit['sha256'],progress=progress)


def analyze(paths,frozen_path,execution_path):
    frozen=json.loads(Path(frozen_path).read_text());execution=json.loads(Path(execution_path).read_text())
    if ((frozen['board'],frozen['device'],frozen['revision'])!=('ev29g58a','PIC32CM5164JH01048',2) or
        sha(frozen['elf']['path'])!=frozen['elf']['sha256'] or sha(frozen['archive']['path'])!=frozen['archive']['sha256'] or
        execution['firmware_sha256']!=frozen['elf']['sha256'] or execution['firmware_frozen']!=ref(frozen_path) or
        sha(execution['source_archive']['path'])!=execution['source_archive']['sha256']):
        raise ValueError('Release frozen firmware/source binding failed')
    with zipfile.ZipFile(execution['source_archive']['path']) as z:
        if any(hashlib.sha256(z.read(n)).hexdigest()!=h for n,h in execution['source_sha256'].items()):
            raise ValueError('Public release source archive changed')
    reference=json.loads(Path(frozen['reference']['path']).read_text())
    if sha(frozen['reference']['path'])!=frozen['reference']['sha256'] or not reference['ok'] or reference['firmware_sha256']!=frozen['elf']['sha256']:
        raise ValueError('Release Renode reference binding failed')
    simulated=reference['result'];nonce=reference['nonce'];raw=simulated['uart'].encode('utf8')
    if simulated.get('firmware_exit')!=0 or simulated.get('diagnostics',{}).get('available') is not True or simulated['diagnostics']['summary']['total']!=0:
        raise ValueError('Release Renode reference diagnostics/completion failed')
    sim_stream=stream(dict(text=simulated['uart'].replace('\r\n','\n').replace('\r','\n'),raw_base64=base64.b64encode(raw).decode(),
        raw_sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw),synchronized=True,reason='complete',
        checks=dict(passed=True,firmware_exit_code=0),start_transmission=simulated['uart_stimulus']),nonce)
    runs=[];nonces=set()
    for path in paths:
        r=json.loads(Path(path).read_text());guard=r.get('external_process_guard',{})
        if (r.get('ok') is not True or r.get('cleanup_completed') is not True or not r.get('finished_at') or
            r.get('firmware_sha256')!=frozen['elf']['sha256'] or sha(r['program'])!=frozen['elf']['sha256'] or
            r.get('reference')!=reference or guard.get('passed') is not True or guard.get('owned_cleanup_completed') is not True or
            not empty(r['final_debug']['hardware_host']) or r['final_debug'].get('active_session')):
            raise ValueError('Release workflow or external/owned cleanup incomplete')
        expected=sorted(frozen['protected_processes'],key=lambda p:p['ProcessId'])
        if any(sorted(guard.get(k,[]),key=lambda p:p['ProcessId'])!=expected for k in ['before','after']):
            raise ValueError('Protected process identity continuity changed')
        if [p['mode'] for p in r['phases']]!=['attached','released']:raise ValueError('Release requires the attached and released controls')
        rows=[]
        for p in r['phases']:
            if p.get('ok') is not True or not empty(p['final_debug']['hardware_host']) or p['final_debug'].get('active_session'):
                raise ValueError('Release phase cleanup incomplete')
            if p['serial_identity']['usb_serial']!=frozen['probe_serial'] or p['serial']['usb_serial']!=frozen['probe_serial']:
                raise ValueError('Release physical UART identity changed')
            if p['nonce'] in nonces:raise ValueError('Release needs distinct fresh challenges')
            nonces.add(p['nonce']);parsed=stream(p['serial'],p['nonce'])
            if p['stimulus']!={k:parsed['stimulus_sha256'] if k=='sha256' else 33 for k in ['bytes','sha256']}:
                raise ValueError('Release parent/transport stimulus changed')
            if p['mode']=='released':
                d=p.get('detach_result',{})
                if (d.get('requested')!='detach' or d.get('target_execution')!='not_verified' or not empty(d['hardware_host']) or
                    not empty(p['release_status']['hardware_host']) or p['release_status'].get('active_session') or
                    not instant(p['release_requested_at'])<=instant(p['release_confirmed_at'])<=instant(p['capture_started_at'])<=instant(p['completed_at'])):
                    raise ValueError('Fresh challenge did not follow verified public detach')
                events=[e for e in r['events'] if e.get('session')==p['session_id']]
                requests=[(i,e) for i,e in enumerate(events) if e.get('direction')=='request' and e.get('command') in ['disconnect','terminate']]
                if (p['capabilities'].get('supportTerminateDebuggee') is not True or not 1<=len(requests)<=2 or
                    any(e['command']!='disconnect' or e.get('arguments')!={'terminateDebuggee':False,'restart':False} for _,e in requests)):
                    raise ValueError('Release must request only supported non-terminating disconnects')
                success=[i for i,e in enumerate(events) if e.get('type')=='response' and e.get('command')=='disconnect' and e.get('success') is True]
                terminated=[i for i,e in enumerate(events) if e.get('event')=='terminated']
                if not success or not terminated or min(success)<=requests[0][0] or min(terminated)<=requests[0][0]:
                    raise ValueError('Release lacks the adapter termination/acknowledgement sequence')
                if len(requests)==2 and not max(min(success),min(terminated))<requests[1][0]:
                    raise ValueError('Client follow-up must occur after adapter termination and acknowledgement')
                parsed['nonterminating_disconnect_requests']=len(requests)
            rows.append(dict(mode=p['mode'],session_id=p['session_id'],**parsed))
        runs.append(dict(report=ref(path),phases=rows))
    if not runs or len({v['report']['sha256'] for v in runs})!=len(runs):raise ValueError('Use distinct completed release reports')
    return dict(schema_version=1,ok=True,board=frozen['board'],device=frozen['device'],silicon_revision=2,
        probe_serial=frozen['probe_serial'],firmware_sha256=frozen['elf']['sha256'],frozen=ref(frozen_path),execution=ref(execution_path),
        runs=runs,renode_reference=sim_stream,scope='Fresh UART challenge and progress after PP-owned hardware debugger release, through the public control API.',
        limitations=['One exact C0 board on Windows; no full UART/debug/core/electrical qualification.',
            'Physical probe removal and cleared C_DEBUGEN state are not attested; Cortex-M0+ firmware cannot read core debug registers.',
            'The protected unrelated user backend remains running; only the owned PP debugger job is proved released.',
            'This is an acquisition prerequisite. The NVM matrix has not yet been compared after release.'])


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('reports',nargs='+',type=Path)
    ap.add_argument('--frozen',required=True,type=Path);ap.add_argument('--execution',required=True,type=Path);ap.add_argument('--output',required=True,type=Path);a=ap.parse_args()
    r=analyze(a.reports,a.frozen,a.execution)
    with a.output.open('x',encoding='utf8') as f:json.dump(r,f,indent=2);f.write('\n')
    print(json.dumps(dict(ok=r['ok'],output=str(a.output),runs=len(r['runs']))))
if __name__=='__main__':main()

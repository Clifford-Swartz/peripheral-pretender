"""Check exact-C0 TC reset holdouts, including explained old-model failures."""
import argparse,base64,hashlib,itertools,json,re
from pathlib import Path

BANNER='PP tcrst: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)'
IDENTITY='device-fixture: DID=0x11060202 mask=0xFFFFFFFF revision=2'
COMPLETE='tcrst: 64 eight-instance disabled-reset cases checked; no NVM commands'
KEYS=('id','mode','debug','rep','disabled','before','after','ctrl','count','cc','enable','flags','ctrlb','busy','errors')
MATRIX=tuple(itertools.product(range(8),(16,8),range(2),range(2)))
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def stream(serial):
    raw=base64.b64decode(serial['raw_base64'],validate=True);text=raw.decode('utf8').replace('\r\n','\n').replace('\r','\n')
    if (base64.b64encode(raw).decode()!=serial['raw_base64'] or len(raw)!=serial['bytes'] or len(raw)>65536 or
        hashlib.sha256(raw).hexdigest()!=serial['raw_sha256'] or serial.get('startup_text') or text!=serial['text'] or
        not text.endswith('\n') or serial.get('synchronized') is not True):raise ValueError('TC reset capture integrity failed')
    lines=text.splitlines()
    if len(lines)!=69 or lines[:2]!=[BANNER,IDENTITY] or lines[-2]!=COMPLETE:raise ValueError('TC reset identity/complete matrix missing')
    rows=[];mismatches=[]
    for line,ident in zip(lines[2:-3],MATRIX,strict=True):
        if not line.startswith('tc-reset '):raise ValueError('Missing TC reset row')
        pairs=[p.split('=') for p in line.split()[1:]]
        if any(len(p)!=2 or not p[1].isdigit() for p in pairs) or tuple(p[0] for p in pairs)!=KEYS:raise ValueError('Malformed TC reset fields')
        row={k:int(v) for k,v in pairs}
        if any(not 0<=v<2**32 for v in row.values()) or tuple(row[k] for k in ('id','mode','debug','rep'))!=ident:raise ValueError('TC reset bounds/order failed')
        if row['disabled']!=1 or row['before']!=row['debug'] or row['after'] not in (0,1):raise ValueError('TC reset disabled/debug preconditions failed')
        expected={k:row['debug'] if k=='after' else 0 for k in ('after','ctrl','count','cc','enable','flags','ctrlb','busy')}
        wrong=[k for k,v in expected.items() if row[k]!=v]
        if row['errors']!=int(bool(wrong)):raise ValueError('TC reset failure accounting disagrees')
        mismatches.extend(dict(case=ident,field=k,expected=expected[k],observed=row[k]) for k in wrong)
        rows.append(row)
    failed=sum(r['errors'] for r in rows);exit_code=int(bool(failed))
    summary=f' reset-control-restore-errors=0x{failed:04X}'+('(expected 0x0000)' if failed else '')+' observations=0x0040'
    checks=serial.get('checks',{})
    if (lines[-3]!=summary or lines[-1]!=f'PP:EXIT {exit_code}' or
        type(checks.get('firmware_exit_code')) is not int or checks['firmware_exit_code']!=exit_code or
        checks.get('passed') is not (exit_code==0) or serial.get('reason')!=('firmware_exit' if exit_code else 'complete')):
        raise ValueError('TC reset restore/exit/completion accounting failed')
    return dict(raw_sha256=serial['raw_sha256'],samples=rows,case_failures=failed,exit_code=exit_code,
        field_mismatches=mismatches,field_mismatch_count=len(mismatches))

def analyze(report_path,frozen_path,model_version=None):
    frozen=json.loads(Path(frozen_path).read_text());report=json.loads(Path(report_path).read_text())
    if (frozen['board'],frozen['device'],frozen['revision'],frozen['probe_serial'])!=('ev29g58a','PIC32CM5164JH01048',2,'MC020093005RYN000804'):
        raise ValueError('TC reset frozen binding failed')
    if sha(frozen['elf']['path'])!=frozen['elf']['sha256'] or sha(frozen['archive']['path'])!=frozen['archive']['sha256']:raise ValueError('TC reset frozen image/archive changed')
    sim=report['simulation'];plan=report['plan'];expected_version=model_version or frozen['model_version']
    if (plan['target']['device'].lower()!=frozen['device'].lower() or plan['target']['serial']!=frozen['probe_serial'] or
        plan['simulation']['revision']!=2 or plan['simulation']['board']!='ev29g58a' or plan['simulation']['engine']!='renode' or
        plan['simulation']['coverage']['model_version']!=expected_version or report['comparison']['same_elf'] is not True or
        plan.get('comparison')!={'uart':'normalized-bytes'} or report['comparison'].get('coverage_gaps')!=[] or
        sim.get('coverage',{}).get('gaps')!=[] or any(h!=frozen['elf']['sha256'] for h in
        (sha(report['programmed_file']),report['firmware_sha256'],sim['firmware_sha256']))):raise ValueError('TC reset exact target/strict same-ELF plan required')
    streams={'hardware':stream(report['serial']),'renode':stream(sim['serial'])}
    if streams['hardware']['case_failures'] or report['hardware_status']!='passed':raise ValueError('TC reset physical holdout failed')
    agreed=not streams['renode']['case_failures']
    if (report['status']!=('passed' if agreed else 'diverged') or sim['status']!=('passed' if agreed else 'failed') or
        sim['runner']['exit_code']!=streams['renode']['exit_code']):raise ValueError('TC reset model failure is not fully explained')
    state=report['recovery_state'];guard=state['process_guard'];diagnostics=sim['runner']['diagnostics']
    if (not report['debugger_disconnected'] or state['state']!='idle' or guard.get('cleanup_verified_by')!='empty-kernel-job' or
        guard.get('observed_processes')!=0 or guard.get('stopped') is not True or guard.get('active') is not False or
        diagnostics.get('available') is not True or diagnostics['summary']['total']!=0):raise ValueError('TC reset cleanup/diagnostics incomplete')
    return dict(schema_version=1,ok=agreed,analysis_integrity_verified=True,report=dict(path=str(report_path),sha256=sha(report_path)),
        frozen=dict(path=str(frozen_path),sha256=sha(frozen_path)),firmware_sha256=frozen['elf']['sha256'],model_version=expected_version,
        run_id=report['run_id'],streams=streams,all_eight_instances_checked=True,whole_timer_mode_qualified=False,
        limitations=['Only the disabled software-reset DBGCTRL/touched-state subset is checked; no full timer/debug/clock/electrical qualification.'])
def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('report',type=Path);ap.add_argument('--frozen',type=Path,required=True);ap.add_argument('--model-version');ap.add_argument('--output',type=Path,required=True);a=ap.parse_args();r=analyze(a.report,a.frozen,a.model_version)
    with a.output.open('x',encoding='utf8') as f:json.dump(r,f,indent=2);f.write('\n')
    print(json.dumps(dict(output=str(a.output),ok=r['ok'],hardware_failures=r['streams']['hardware']['case_failures'],model_failures=r['streams']['renode']['case_failures'])))
if __name__=='__main__':main()

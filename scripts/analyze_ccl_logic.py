"""Strict full-table/two-pair CCL evidence from a frozen production suite."""
import argparse,base64,hashlib,json,re,zipfile
from pathlib import Path
try:
    from scripts.analyze_firmware_acquisition import require,time
except ModuleNotFoundError:
    from analyze_firmware_acquisition import require,time

SUMMARY='ccllogic: 8192 truth observations, 24 controls, 56 defined sequencer states and two JK pulse trains checked'
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def read(p):return json.loads(Path(p).read_text(encoding='utf8'))
def stream(serial,plan):
    raw=base64.b64decode(serial['raw_base64'],validate=True);text=raw.decode().replace('\r\n','\n').replace('\r','\n')
    require(len(raw)<=65536 and len(raw)==serial['bytes'] and sha_bytes(raw)==serial['raw_sha256'] and text==serial['text'] and not serial.get('startup_text') and
        serial.get('reason')=='complete' and serial.get('synchronized') is True and serial.get('checks',{}).get('passed') is True and
        type(serial['checks'].get('firmware_exit_code')) is int and serial['checks']['firmware_exit_code']==0,'CCL raw capture/integrity failed')
    lines=text.splitlines()
    require(len(lines)==85 and lines[:4]==[
        'PP ccllogic: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)',
        plan['identity']['expected_line'],plan['expected_line'],'ccllogic-setup bounded=0x1'],'CCL identity/setup changed')
    index=4;tables=[];seq=[];jk=[]
    for lut in range(4):
        values=b''
        for block in range(16):
            m=re.fullmatch(r'logic-table lut=0x([0-9A-F]) base=0x([0-9A-F]{2}) bytes=([0-9A-F]{32})',lines[index]);index+=1
            require(m and int(m[1],16)==lut and int(m[2],16)==block*16,'CCL table ordering changed');values+=bytes.fromhex(m[3])
        require(values==bytes(range(256)),'CCL truth table differs from independent input-index oracle')
        require(lines[index]==f'logic-truth lut=0x{lut:X} tables=0x100 errors=0x000 controls=0x0A','CCL table/control checks failed');index+=1
        tables.append(dict(lut=lut,observed_tables_sha256=sha_bytes(values),tables=256,input_vectors=8))
    for pair in range(2):
        for mode in range(1,5):
            expected=0xCE if mode in (1,3) else 0x26
            require(lines[index]==f'logic-seq pair=0x{pair:X} mode=0x{mode:X} bits=0x{expected:02X} set=0x1 feedback=0x0 restored=0x1 even-off=0x0','CCL sequencer state/feedback/disable check failed');index+=1
            seq.append(dict(pair=pair,mode=mode,states=8 if mode in (1,3) else 6,bits=expected))
    for pair in range(2):
        m=re.fullmatch(r'logic-jk pair=0x([01]) edges=(\d+) period-min=(\d+) period-max=(\d+)',lines[index]);index+=1
        require(m and int(m[1])==pair and 9<=int(m[2])<=12 and 877<=int(m[3])<=int(m[4])<=1077,'CCL JK pulse-count/period check failed')
        jk.append(dict(pair=pair,edges=int(m[2]),period_min_us=int(m[3]),period_max_us=int(m[4])))
    require(lines[index:]==['ccllogic-cleanup sync-errors=0x000 restore-errors=0x000',SUMMARY,'PP:EXIT 0'],'CCL restoration/completion failed')
    return dict(raw_sha256=serial['raw_sha256'],truth_observations=8192,masked_disabled_controls=24,
                tables=tables,sequencers=seq,defined_sequencer_states=56,jk=jk)

def sha_bytes(raw):return hashlib.sha256(raw).hexdigest()

def paired_run(native_path,frozen_path,case_id,plan_file,parse_stream,*,allow_failure=False):
    frozen=read(frozen_path);native=read(native_path)
    require(frozen['board']=='ev29g58a' and frozen['device']=='PIC32CM5164JH01048' and frozen['revision']==2,'CCL reviewed target required')
    require((allow_failure or native.get('ok') is True) and native.get('completed') is True and native.get('finished_at'),'CCL native suite did not complete')
    require(sha(frozen['archive']['path'])==frozen['archive']['sha256'],'CCL frozen archive changed')
    with zipfile.ZipFile(frozen['archive']['path']) as z:
        for prefix,mapping in [('source/',frozen['source_sha256']),('workspace/',{**frozen['workspace_sha256'],**frozen['program_sha256']})]:
            for path,digest in mapping.items():require(sha_bytes(z.read(prefix+path))==digest,'CCL frozen input changed')
        cases=json.loads(z.read('workspace/.pp/peripheral-suite.json'))['cases']
        plan=json.loads(z.read('workspace/'+plan_file))
        recipes={c['id']:json.loads(z.read('workspace/'+c['config_path'])) for c in cases}
    require([c['id'] for c in cases]==[case_id] and [r['id'] for r in native['results']]==[case_id],'CCL exact selected case required')
    require(native['observed_builds']==native['observed_programs']==1,'CCL requires a fresh physical pair')
    guard=native.get('external_process_guard',{});sort=lambda rows:sorted(rows,key=lambda r:r['ProcessId'])
    require(guard.get('passed') is True and guard.get('owned_cleanup_completed') is True and guard.get('native_completed') is True and sort(guard['before'])==sort(frozen['protected_processes'])==sort(guard['after']),'CCL protected process/cleanup attestation failed')
    row=native['results'][0];child=read(row['report_path']);recipe=recipes[case_id];digest=frozen['program_sha256'][recipe['program']]
    p=child['plan'];sim=child['simulation'];programmed=[v['at'] for v in child['phases'] if v['phase']=='program']
    require(len(programmed)==1 and time(frozen['created_utc'])<time(programmed[0]),'CCL snapshot must precede programming')
    require(p['target']['device']==frozen['device'] and p['target']['serial']==frozen['probe_serial'] and
        p['simulation']['board']==frozen['board'] and p['simulation']['revision']==2 and p['simulation']['engine']=='renode' and
        p['simulation']['coverage']['model_version']==frozen['model_version'],'CCL target/model binding changed')
    statuses=['passed','failed','diverged'] if allow_failure else ['passed']
    require(all(v in statuses for v in [row['status'],child['status'],child['hardware_status'],sim['status']]) and child['comparison']['same_elf'] is True and
        child['firmware_sha256']==sim['firmware_sha256']==digest==sha(child['programmed_file']),'CCL exact same-ELF pair required')
    exit_code=sim['runner']['exit_code']
    require(type(exit_code) is int and (0<=exit_code<=65535 if allow_failure else exit_code==0) and sim['runner']['diagnostics']['available'] is True and sim['runner']['diagnostics']['summary']['total']==0,'CCL model diagnostics failed')
    state=child['recovery_state'];job=state['process_guard']
    require(child['debugger_disconnected'] is True and state['state']=='idle' and job['stopped'] is True and job['observed_processes']==0 and job['cleanup_verified_by']=='empty-kernel-job','CCL owned hardware cleanup failed')
    streams={name:parse_stream(serial,plan) for name,serial in [('hardware',child['serial']),('renode',sim['serial'])]}
    passed=(native.get('ok') is True and exit_code==0 and
        all(v=='passed' for v in [row['status'],child['status'],child['hardware_status'],sim['status']]) and
        all(s.get('passed',True) is True for s in streams.values()))
    return dict(ok=passed,analysis_integrity_verified=True,diagnostic_only=allow_failure,schema_version=1,board=frozen['board'],device=frozen['device'],revision=2,model_version=frozen['model_version'],
                firmware_sha256=digest,streams=streams,native=dict(path=str(native_path),sha256=sha(native_path)),
                frozen=dict(path=str(frozen_path),sha256=sha(frozen_path)),child=dict(path=row['report_path'],sha256=sha(row['report_path'])),
                whole_board_qualified=False,whole_CCL_qualified=False)

def analyze(native_path,frozen_path):
    return paired_run(native_path,frozen_path,'ccllogic','.pp/ccl-logic-plan.json',stream)

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('native',type=Path);ap.add_argument('--frozen',required=True,type=Path);ap.add_argument('--output',required=True,type=Path);a=ap.parse_args()
    result=analyze(a.native,a.frozen)
    with a.output.open('x',encoding='utf8') as out:json.dump(result,out,indent=2)
    print(json.dumps(dict(ok=True,firmware_sha256=result['firmware_sha256'],observations=result['streams']['hardware']['truth_observations'])))
if __name__=='__main__':main()

"""Strict frozen same-ELF comparator-to-CCL source routing evidence."""
import argparse,json,re,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tools.pp.analog_fixture import validate_ccl_ac_plan
from tools.pp.observation_capture import capture_lines,frame_values,checked_fields
try:
    from scripts.analyze_ccl_logic import paired_run,require,sha_bytes
except ModuleNotFoundError:
    from analyze_ccl_logic import paired_run,require,sha_bytes


def decode(serial,plan):
    validate_ccl_ac_plan(plan);lines=capture_lines(serial);expected=[v for c in plan['cases'] for v in c['expected']];frames=(len(expected)+15)//16
    require(len(lines)==frames+11 and lines[:4]==[
        'PP cclac: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)',
        plan['identity']['expected_line'],plan['expected_line'],'cclac-setup bounded=0x1'],'CCL AC identity/setup changed')
    actual=frame_values(lines[4:4+frames],'ac-frame',len(expected));mismatches=[]
    for index,(got,want) in enumerate(zip(actual,expected,strict=True)):
        if got&want['mask']==want['value']:continue
        c=next(c for c in plan['cases'] if c['observation_start']<=index<c['observation_end']);field=index-c['observation_start']
        mismatches.append(dict(read_index=index,case=c['id'],kind=c['kind'],field=field,
            phase=('dac-midpoint' if field==0 else 'pattern-'+str(field-1)) if c['kind']==0 else plan['control_phases'][field],actual=got,expected=want))
    result=checked_fields(lines[4+frames],f'cclac-result values=0x{len(expected):04X}',[('errors',4)])
    clocks=[]
    for i,name in enumerate(['AC','DAC','CCL']):
        m=re.fullmatch(r'cclac_clock_restore channel=0x([0-9A-F]{2}) immediate=0x([0-9A-F]{8}) expected=0x([0-9A-F]{8}) bounded=0x([01])(\(expected 0x1\))?',lines[5+frames+i])
        require(m and int(m[1],16)==plan['bindings'][name]['gclk_core'] and bool(m[5])==(m[4]=='0'),'CCL AC clock restoration record changed')
        require(not (int(m[3],16)&~0x4F) and (m[4]=='0' or m[2]==m[3]),'CCL AC bounded clock readback disagrees')
        clocks.append(dict(channel=int(m[1],16),immediate=int(m[2],16),expected=int(m[3],16),bounded=int(m[4],16)))
    cleanup=checked_fields(lines[-3],'cclac-cleanup',[('sync-errors',3),('restore-errors',3),('pac-errors',3)])
    require(result['errors']==len(mismatches),'CCL AC self-check count disagrees with raw words')
    exit_code=sum(bool(v) for v in [*result.values(),*cleanup.values()])+sum(not c['bounded'] for c in clocks)
    require(lines[-2]==plan['summary'] and lines[-1]==f'PP:EXIT {exit_code}' and serial['checks']['firmware_exit_code']==exit_code,'CCL AC completion/self-check changed')
    require(serial['reason']==('complete' if exit_code==0 else 'firmware_exit'),'CCL AC termination reason changed')
    return dict(passed=exit_code==0 and serial['checks'].get('passed') is True,raw_sha256=serial['raw_sha256'],observations=len(actual),cases=len(plan['cases']),
        contract_sha256=plan['contract_sha256'],observed_words_sha256=sha_bytes(b''.join(v.to_bytes(4,'little') for v in actual)),values=actual,
        mismatches=mismatches,firmware_exit=exit_code,cleanup=cleanup,clocks=clocks,
        invalid_STATE_bits_excluded_only_while_not_READY=True)


def stream(serial,plan):
    result=decode(serial,plan);require(result['passed'],'CCL AC observations/restoration failed the reviewed contract');return result


def analyze(native,frozen,diagnostic=False):
    return paired_run(native,frozen,'cclac','.pp/ccl-ac-plan.json',decode if diagnostic else stream,allow_failure=diagnostic)


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('native',type=Path);ap.add_argument('--frozen',required=True,type=Path);ap.add_argument('--output',required=True,type=Path);ap.add_argument('--diagnostic',action='store_true');a=ap.parse_args()
    result=analyze(a.native,a.frozen,a.diagnostic)
    with a.output.open('x',encoding='utf8') as out:json.dump(result,out,indent=2)
    print(json.dumps(dict(ok=result['ok'],firmware_sha256=result['firmware_sha256'],mismatches={n:len(s['mismatches']) for n,s in result['streams'].items()})))
    if not result['ok']:raise SystemExit(1)
if __name__=='__main__':main()

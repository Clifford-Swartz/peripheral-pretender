"""Frozen same-ELF TCC waveform-extension routes into all CCL selectors."""
import argparse,json,re,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tools.pp.ccl_tcc_fixture import validate_ccl_tcc_plan
from tools.pp.observation_capture import capture_lines,frame_values,checked_fields
try:
    from scripts.analyze_ccl_logic import paired_run,require,sha_bytes
except ModuleNotFoundError:
    from analyze_ccl_logic import paired_run,require,sha_bytes


def decode(serial,plan):
    validate_ccl_tcc_plan(plan);lines=capture_lines(serial);expected=[v for c in plan['cases'] for v in c['expected']];frames=(len(expected)+15)//16
    require(len(lines)==frames+10 and lines[:4]==[
        'PP ccltcc: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)',
        plan['identity']['expected_line'],plan['expected_line'],'ccltcc-setup bounded=0x1'],'CCL TCC identity/setup changed')
    actual=frame_values(lines[4:4+frames],'tt-frame',len(expected));mismatches=[]
    for index,(got,want) in enumerate(zip(actual,expected,strict=True)):
        if got==want:continue
        c=next(c for c in plan['cases'] if c['observation_start']<=index<c['observation_end'])
        field=index-c['observation_start'];differences={}
        layout=plan['word_layout'][field] if field<2 else {phase:[4*k,4] for k,phase in enumerate(plan['control_phases'])}
        for name,(shift,width) in layout.items():
            actual_field=(got>>shift)&((1<<width)-1);expected_field=(want>>shift)&((1<<width)-1)
            if actual_field!=expected_field:differences[name]=dict(actual=actual_field,expected=expected_field)
        mismatches.append(dict(read_index=index,case=c['id'],group=plan['groups'][c['group']],field=field,actual=got,expected=want,differences=differences))
    footer=re.match(re.escape(f'ccltcc-result values=0x{len(expected):04X}')+r' access-observations=0x([0-9A-F]{8})',lines[-6]);require(footer,'CCL TCC result observation count changed')
    observed_accesses=int(footer[1],16)
    result=checked_fields(lines[-6],footer[0],[('errors',4),('access-errors',3)])
    access=re.fullmatch(r'tt-access counts=([0-9A-F]{360})',lines[-5]);states=re.fullmatch(r'tt-access first=([0-9A-F]{32}) before=([0-9A-F]{72}) after=([0-9A-F]{72})',lines[-4])
    require(access and states,'CCL TCC access trace changed')
    words=lambda text:[int(text[k:k+8],16) for k in range(0,len(text),8)]
    counts=words(access[1]);first=words(states[1]);before=words(states[2]);after=words(states[3])
    require(sum(counts)==observed_accesses,'CCL TCC access-observation count disagrees with raw trace')
    wanted_accesses=[v for row in plan['expected_access_counts'] for v in row];access_mismatches=[]
    for k,(got,want) in enumerate(zip(counts,wanted_accesses,strict=True)):
        if got!=want:access_mismatches.append(dict(source=k//15,stage=plan['access_stages'][k%15],actual=got,expected=want))
    require(len(access_mismatches)==result['access-errors'],'CCL TCC access self-check disagrees with raw trace')
    require((first==[0xFFFFFFFF]*4) if not sum(counts) else (first[0]<len(plan['cases']) and first[1]<3 and first[2]<15 and first[3]!=0),'CCL TCC first access trace disagrees')
    if not access_mismatches:
        require(first[:3]==plan['expected_first_access'][:3] and (first[3]&0xE00)==plan['expected_first_access'][3],'CCL TCC first absent access changed')
    cleanup=checked_fields(lines[-3],'ccltcc-cleanup',[('sync-errors',3),('restore-errors',3),('pac-errors',3)])
    require(cleanup['pac-errors']==sum(x!=y for x,y in zip(before,after,strict=True)),'CCL TCC PAC restoration count disagrees')
    require(result['errors']==len(mismatches),'CCL TCC self-check count disagrees with raw words')
    exit_code=sum(bool(v) for v in [*result.values(),*cleanup.values()])
    require(lines[-2]==plan['summary'] and lines[-1]==f'PP:EXIT {exit_code}' and serial['checks']['firmware_exit_code']==exit_code,'CCL TCC completion/self-check changed')
    require(serial['reason']==('complete' if exit_code==0 else 'firmware_exit'),'CCL TCC termination reason changed')
    return dict(passed=exit_code==0 and serial['checks'].get('passed') is True,raw_sha256=serial['raw_sha256'],observations=len(actual),cases=len(plan['cases']),
        contract_sha256=plan['contract_sha256'],observed_words_sha256=sha_bytes(b''.join(v.to_bytes(4,'little') for v in actual)),values=actual,
        mismatches=mismatches,firmware_exit=exit_code,cleanup=cleanup,access_errors=result['access-errors'],access_observations=observed_accesses,access_mismatches=access_mismatches,access_counts=[counts[k:k+15] for k in range(0,45,15)],first_access=first,pac_before=before,pac_after=after)


def stream(serial,plan):
    result=decode(serial,plan);require(result['passed'],'CCL TCC source/extension observations or restoration failed');return result


def analyze(native,frozen,diagnostic=False):
    return paired_run(native,frozen,'ccltcc','.pp/ccl-tcc-plan.json',decode if diagnostic else stream,allow_failure=diagnostic)


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('native',type=Path);ap.add_argument('--frozen',required=True,type=Path);ap.add_argument('--output',required=True,type=Path);ap.add_argument('--diagnostic',action='store_true');a=ap.parse_args()
    result=analyze(a.native,a.frozen,a.diagnostic)
    with a.output.open('x',encoding='utf8') as out:json.dump(result,out,indent=2)
    print(json.dumps(dict(ok=result['ok'],firmware_sha256=result['firmware_sha256'],mismatches={n:len(s['mismatches']) for n,s in result['streams'].items()},access_mismatches={n:len(s['access_mismatches']) for n,s in result['streams'].items()})))
    if not result['ok']:raise SystemExit(1)
if __name__=='__main__':main()

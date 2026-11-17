"""Strict frozen same-ELF CCL route/tap/forced-loop evidence, including failures."""
import argparse,base64,json,re,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tools.pp.ccl_fixture import validate_ccl_link_plan
try:
    from scripts.analyze_ccl_logic import paired_run,require,sha_bytes
except ModuleNotFoundError:
    from analyze_ccl_logic import paired_run,require,sha_bytes


def decode(serial,plan):
    validate_ccl_link_plan(plan)
    raw=base64.b64decode(serial['raw_base64'],validate=True);text=raw.decode().replace('\r\n','\n').replace('\r','\n')
    require(len(raw)<=65536 and len(raw)==serial['bytes'] and sha_bytes(raw)==serial['raw_sha256'] and text==serial['text'] and not serial.get('startup_text') and
        serial.get('reason') in ['complete','firmware_exit'] and serial.get('synchronized') is True and
        type(serial.get('checks',{}).get('firmware_exit_code')) is int,'CCL link raw capture/integrity failed')
    expected=[v for c in plan['cases'] for v in c['expected']];frames=(len(expected)+15)//16;lines=text.splitlines()
    require(len(lines)==frames+9 and lines[:5]==[
        'PP ccllink: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)',
        plan['identity']['expected_line'],plan['expected_line'],'ccllink-setup bounded=0x1',
        'link-guards primary=0x1 timeout=0x1'],'CCL link identity/setup/primary/deadman controls failed')
    actual=[]
    for frame in range(frames):
        m=re.fullmatch(r'link-frame base=0x([0-9A-F]{4}) words=([0-9A-F]+)',lines[5+frame]);count=min(16,len(expected)-16*frame)
        require(m and int(m[1],16)==16*frame and len(m[2])==count*8,'CCL link frame ordering/length changed')
        actual.extend(int(m[2][8*i:8*i+8],16) for i in range(count))
    mismatches=[]
    for index,(got,want) in enumerate(zip(actual,expected,strict=True)):
        if want['lo']<=got<=want['hi']:continue
        c=next(c for c in plan['cases'] if c['observation_start']<=index<c['observation_end'])
        mismatches.append(dict(read_index=index,case=c['id'],kind=c['kind'],field=index-c['observation_start'],actual=got,expected=want))
    def fields(line,prefix,spec):
        pattern=re.escape(prefix)
        for name,digits in spec:pattern+=re.escape(' '+name+'=0x')+r'([0-9A-F]{'+str(digits)+r'})(\(expected 0x'+('0'*digits)+r'\))?'
        m=re.fullmatch(pattern,line);require(m,'CCL link result/cleanup format changed')
        result={}
        for i,(name,digits) in enumerate(spec):
            value=int(m[1+2*i],16);require(bool(m[2+2*i])==bool(value),'CCL link error annotation changed');result[name]=value
        return result
    result_line=lines[-4];prefix=f'ccllink-result values=0x{len(expected):04X}'
    result=fields(result_line,prefix,[('errors',4),('wait-errors',3)])
    cleanup=fields(lines[-3],'ccllink-cleanup',[('sync-errors',3),('restore-errors',3),('irq-errors',3),('pac-errors',3)])
    require(result['errors']==len(mismatches),'CCL link self-check count disagrees with raw words')
    exit_code=sum(bool(v) for v in [*result.values(),*cleanup.values()])
    require(lines[-2]==plan['summary'] and lines[-1]==f'PP:EXIT {exit_code}' and serial['checks']['firmware_exit_code']==exit_code,'CCL link completion/self-check changed')
    require(serial['reason']==('complete' if exit_code==0 else 'firmware_exit'),'CCL link termination reason changed')
    return dict(passed=exit_code==0 and serial['checks'].get('passed') is True,raw_sha256=serial['raw_sha256'],
        observations=len(actual),cases=len(plan['cases']),contract_sha256=plan['contract_sha256'],
        observed_words_sha256=sha_bytes(b''.join(v.to_bytes(4,'little') for v in actual)),values=actual,
        mismatches=mismatches,firmware_exit=exit_code,wait_errors=result['wait-errors'],cleanup=cleanup)


def stream(serial,plan):
    result=decode(serial,plan);require(result['passed'],'CCL link observations/wait/restoration failed the reviewed contract');return result


def analyze(native,frozen,diagnostic=False):
    return paired_run(native,frozen,'ccllink','.pp/ccl-link-plan.json',decode if diagnostic else stream,allow_failure=diagnostic)


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('native',type=Path);ap.add_argument('--frozen',required=True,type=Path);ap.add_argument('--output',required=True,type=Path);ap.add_argument('--diagnostic',action='store_true');a=ap.parse_args()
    result=analyze(a.native,a.frozen,a.diagnostic)
    with a.output.open('x',encoding='utf8') as out:json.dump(result,out,indent=2)
    print(json.dumps(dict(ok=result['ok'],firmware_sha256=result['firmware_sha256'],mismatches={n:len(s['mismatches']) for n,s in result['streams'].items()})))
    if not result['ok']:raise SystemExit(1)
if __name__=='__main__':main()

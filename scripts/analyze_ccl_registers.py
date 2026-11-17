"""Verify every recorded CCL register value against the frozen reviewed contract."""
import argparse,base64,hashlib,json,re
from pathlib import Path
try:
    from scripts.analyze_ccl_logic import paired_run,require,sha_bytes
except ModuleNotFoundError:
    from analyze_ccl_logic import paired_run,require,sha_bytes


def decode(serial,plan):
    raw=base64.b64decode(serial['raw_base64'],validate=True);text=raw.decode().replace('\r\n','\n').replace('\r','\n')
    require(len(raw)<=65536 and len(raw)==serial['bytes'] and sha_bytes(raw)==serial['raw_sha256'] and text==serial['text'] and not serial.get('startup_text') and
        serial.get('reason') in ['complete','firmware_exit'] and serial.get('synchronized') is True and
        type(serial.get('checks',{}).get('firmware_exit_code')) is int,'CCL register raw capture/integrity failed')
    ops=plan['operations'];expected=[op['value'] for op in ops if op['kind'] in [1,4,5]]
    require(plan['schema']=='pp-ccl-register-plan/1' and len(expected)==plan['observations'] and expected==plan['expected_values'] and
        hashlib.sha256(json.dumps(ops,separators=(',',':')).encode()).hexdigest()==plan['contract_sha256'],'CCL frozen contract changed')
    app=plan.get('app','cclregs');require(app in ['cclregs','cclctrl'],'Unreviewed CCL register app')
    lines=text.splitlines();frames=(len(expected)+15)//16
    require(len(lines)==frames+7 and lines[:4]==[
        f'PP {app}: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)',
        plan['identity']['expected_line'],plan['expected_line'],f'{app}-setup bounded=0x1'],'CCL register identity/setup changed')
    actual=[]
    for frame in range(frames):
        m=re.fullmatch(r'reg-frame base=0x([0-9A-F]{4}) words=([0-9A-F]+)',lines[4+frame]);count=min(16,len(expected)-16*frame)
        require(m and int(m[1],16)==16*frame and len(m[2])==count*8,'CCL register frame ordering/length changed')
        actual.extend(int(m[2][8*i:8*i+8],16) for i in range(count))
    mismatches=[];read_ops=[(i,op) for i,op in enumerate(ops) if op['kind'] in [1,4,5]]
    for index,(got,want) in enumerate(zip(actual,expected,strict=True)):
        if got==want:continue
        operation_index,operation=read_ops[index]
        scenario=next((s for s in plan['scenarios'] if s['observation_start']<=index<s['observation_end']),None)
        start=scenario['operation_start'] if scenario else 0
        last_write=next((op for op in reversed(ops[start:operation_index]) if op['kind']==0),None)
        mismatches.append(dict(read_index=index,operation_index=operation_index,scenario=scenario['id'] if scenario else 'cleanup',
            operation=operation,last_write=last_write,expected=want,actual=got))
    footer=re.fullmatch(re.escape(f'{app}-result observations=0x{len(expected):04X}')+r' errors=0x([0-9A-F]{4})(\(expected 0x0000\))? restore-errors=0x([0-9A-F]{3})(\(expected 0x000\))?',lines[-3])
    require(footer and lines[-2]==plan['summary'],'CCL register result/summary changed')
    errors,restore=int(footer[1],16),int(footer[3],16)
    require(bool(footer[2])==bool(errors) and bool(footer[4])==bool(restore) and errors==len(mismatches),'CCL register self-check count disagrees with raw words')
    exit_code=int(bool(errors))+int(bool(restore))
    require(lines[-1]==f'PP:EXIT {exit_code}' and serial['checks']['firmware_exit_code']==exit_code,'CCL register completion/self-check changed')
    require(serial['reason']==('complete' if exit_code==0 else 'firmware_exit'),'CCL register termination reason changed')
    encoded=b''.join(v.to_bytes(4,'little') for v in actual)
    return dict(passed=not errors and not restore and serial['checks'].get('passed') is True,
        raw_sha256=serial['raw_sha256'],observations=len(actual),scenarios=len(plan['scenarios']),
        observed_words_sha256=sha_bytes(encoded),contract_sha256=plan['contract_sha256'],values=actual,
        mismatches=mismatches,firmware_exit=exit_code,restore_errors=restore)


def stream(serial,plan):
    result=decode(serial,plan)
    require(result['passed'],'CCL register observations/restoration failed the reviewed contract')
    return result


def analyze(native,frozen,case='cclregs',diagnostic=False):
    require(case in ['cclregs','cclctrl'],'Unreviewed CCL case')
    def parse(serial,plan):
        require(plan.get('app','cclregs')==case,'CCL case/profile changed');return (decode if diagnostic else stream)(serial,plan)
    return paired_run(native,frozen,case,'.pp/ccl-control-plan.json' if case=='cclctrl' else '.pp/ccl-register-plan.json',parse,allow_failure=diagnostic)

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('native',type=Path);ap.add_argument('--frozen',required=True,type=Path);ap.add_argument('--output',required=True,type=Path);ap.add_argument('--case',choices=['cclregs','cclctrl'],default='cclregs');ap.add_argument('--diagnostic',action='store_true',help='Explain completed failing same-ELF pairs; never return ok for a failed native suite');a=ap.parse_args()
    result=analyze(a.native,a.frozen,a.case,a.diagnostic)
    with a.output.open('x',encoding='utf8') as out:json.dump(result,out,indent=2)
    print(json.dumps(dict(ok=result['ok'],firmware_sha256=result['firmware_sha256'],observations=result['streams']['hardware']['observations'],mismatches={name:len(s['mismatches']) for name,s in result['streams'].items()})))
    if not result['ok']:raise SystemExit(1)
if __name__=='__main__':main()

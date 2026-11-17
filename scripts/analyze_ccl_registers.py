"""Verify every recorded CCL register value against the frozen reviewed contract."""
import argparse,base64,hashlib,json,re
from pathlib import Path
try:
    from scripts.analyze_ccl_logic import paired_run,require,sha_bytes
except ModuleNotFoundError:
    from analyze_ccl_logic import paired_run,require,sha_bytes


def stream(serial,plan):
    raw=base64.b64decode(serial['raw_base64'],validate=True);text=raw.decode().replace('\r\n','\n').replace('\r','\n')
    require(len(raw)<=65536 and len(raw)==serial['bytes'] and sha_bytes(raw)==serial['raw_sha256'] and text==serial['text'] and not serial.get('startup_text') and
        serial.get('reason')=='complete' and serial.get('synchronized') is True and serial.get('checks',{}).get('passed') is True and
        type(serial['checks'].get('firmware_exit_code')) is int and serial['checks']['firmware_exit_code']==0,'CCL register raw capture/integrity failed')
    ops=plan['operations'];expected=[op['value'] for op in ops if op['kind'] in [1,4,5]]
    require(plan['schema']=='pp-ccl-register-plan/1' and len(expected)==plan['observations'] and expected==plan['expected_values'] and
        hashlib.sha256(json.dumps(ops,separators=(',',':')).encode()).hexdigest()==plan['contract_sha256'],'CCL frozen contract changed')
    lines=text.splitlines();frames=(len(expected)+15)//16
    require(len(lines)==frames+7 and lines[:4]==[
        'PP cclregs: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)',
        plan['identity']['expected_line'],plan['expected_line'],'cclregs-setup bounded=0x1'],'CCL register identity/setup changed')
    actual=[]
    for frame in range(frames):
        m=re.fullmatch(r'reg-frame base=0x([0-9A-F]{4}) words=([0-9A-F]+)',lines[4+frame]);count=min(16,len(expected)-16*frame)
        require(m and int(m[1],16)==16*frame and len(m[2])==count*8,'CCL register frame ordering/length changed')
        actual.extend(int(m[2][8*i:8*i+8],16) for i in range(count))
    require(actual==expected,'CCL register observations differ from the reviewed contract')
    require(lines[-3:]==[f'cclregs-result observations=0x{len(expected):04X} errors=0x0000 restore-errors=0x000',plan['summary'],'PP:EXIT 0'],'CCL register restoration/completion failed')
    encoded=b''.join(v.to_bytes(4,'little') for v in actual)
    return dict(raw_sha256=serial['raw_sha256'],observations=len(actual),scenarios=len(plan['scenarios']),
        observed_words_sha256=sha_bytes(encoded),contract_sha256=plan['contract_sha256'],values=actual)


def analyze(native,frozen):return paired_run(native,frozen,'cclregs','.pp/ccl-register-plan.json',stream)

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('native',type=Path);ap.add_argument('--frozen',required=True,type=Path);ap.add_argument('--output',required=True,type=Path);a=ap.parse_args()
    result=analyze(a.native,a.frozen)
    with a.output.open('x',encoding='utf8') as out:json.dump(result,out,indent=2)
    print(json.dumps(dict(ok=True,firmware_sha256=result['firmware_sha256'],observations=result['streams']['hardware']['observations'])))
if __name__=='__main__':main()

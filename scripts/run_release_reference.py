"""Run the built release challenge fixture on Renode; no hardware operations."""
import argparse,dataclasses,hashlib,json,re,secrets,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.pp_renode.run import run


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('workspace',type=Path)
    ap.add_argument('--output',type=Path);a=ap.parse_args();work=a.workspace.resolve()
    fixture=json.loads((work/'fixture.json').read_text());assert fixture['scenario']=='board-release'
    elf=work/fixture['program'];digest=hashlib.sha256(elf.read_bytes()).hexdigest()
    if digest!=fixture['release_probe_sha256']:raise ValueError('Built probe ELF changed')
    nonce=secrets.token_hex(16);stimulus=(nonce+'\n').encode()
    result=run(elf,fixture['board'],seconds=1.0,timeout_s=120,revision=fixture['silicon_revision'],
        until_exit=True,diagnostics=True,uart_input=stimulus,uart_input_delay_s=0.01)
    text=result.uart.replace('\r\n','\n').replace('\r','\n');lines=text.splitlines()
    progress=[line for line in lines if line.startswith('release-progress ')]
    ok=(result.firmware_exit==0 and result.diagnostics['available'] and result.diagnostics['summary']['total']==0 and
        all(line in lines for line in fixture['release_expected_lines']) and 'release-echo nonce='+nonce in lines and len(progress)==3)
    for i,line in enumerate(progress):
        m=re.fullmatch(r'release-progress sample=(\d+) delta=(\d+)',line)
        ok=bool(ok and m and int(m[1])==i and int(m[2])>0)
    report=dict(ok=ok,board=fixture['board'],device=fixture['device'],revision=fixture['silicon_revision'],
        firmware_sha256=digest,nonce=nonce,result=dataclasses.asdict(result),physical_programming=False)
    output=a.output or work/'release-reference.json'
    with output.open('x',encoding='utf8') as f:json.dump(report,f,indent=2);f.write('\n')
    if ok and output.resolve().is_relative_to(work):
        fixture['release_reference_file']=output.resolve().relative_to(work).as_posix()
        fixture['release_reference_sha256']=hashlib.sha256(output.read_bytes()).hexdigest()
        (work/'fixture.json').write_text(json.dumps(fixture,indent=2)+'\n')
    print(json.dumps(dict(ok=ok,output=str(output),firmware_exit=result.firmware_exit,diagnostics=result.diagnostics['summary']['total'])))
    if not ok:raise SystemExit(1)
if __name__=='__main__':main()

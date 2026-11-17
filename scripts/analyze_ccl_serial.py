"""Decode frozen C0 SERCOM/CCL frame characterization without hiding failures."""
import argparse,hashlib,json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tools.pp.ccl_serial_fixture import validate
from tools.pp.observation_capture import capture_lines,frame_values,checked_fields
from scripts.analyze_ccl_logic import paired_run,require


def decode(serial,plan):
    validate(plan);capture_lines(serial);text=serial['text']
    begin='serial-stimulus-begin\n';end='\nserial-stimulus-end\n'
    require(text.count(begin)==text.count(end)==1,'Serial stimulus markers changed')
    prefix,rest=text.split(begin);payload,tail=rest.split(end)
    require(payload in ['',plan['logical_uart_payload']],'Unexpected bytes during unmuxed source collection')
    # Renode's UART interface is attached to the logical SERCOM. Physical VCOM
    # is deliberately unmuxed; retain and verify the exact logical payload.
    lines=(prefix+tail).splitlines();frames=(plan['observations']+15)//16
    require(len(lines)==frames+8 and lines[:4]==[
        'PP cclserial: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)',
        plan['identity']['expected_line'],plan['expected_line'],'cclserial-setup bounded=0x1'],'Serial CCL identity/setup/framing changed')
    words=frame_values(lines[4:4+frames],'ss-frame',plan['observations']);mismatches=[];errors=0
    for c in plan['cases']:
        sample,a,b=words[3*c['id']:3*c['id']+3];frame_bad=bool((sample^c['expected_bits'])&c['mask'])
        config_bad=a!=c['ctrla'] or b!=c['ctrlb'];baud_bad=(sample>>18)!=c['baud']
        require(sample&~(((1<<c['cells'])-1)|(3<<16)|(255<<18))==0,'Unexpected serial packed bits')
        errors+=frame_bad+config_bad+baud_bad
        if frame_bad or config_bad or baud_bad:
            mismatches.append(dict(case=c['id'],lut=c['lut'],input=c['input'],mode=c['mode'],pinout=c['pinout'],frame_bad=frame_bad,config_bad=config_bad,baud_bad=baud_bad,
                actual_cells=sample&((1<<c['cells'])-1),expected_cells=c['expected_bits'],mask=c['mask'],ctrla=a,ctrlb=b))
    result=checked_fields(lines[-4],f'cclserial-result values=0x{plan["observations"]:04X}',[('errors',4),('timeouts',4),('pin-errors',3)])
    cleanup=checked_fields(lines[-3],'cclserial-cleanup',[('restore-errors',3),('pac-errors',3)])
    require(result['errors']==errors,'Serial CCL self-check disagrees with raw words')
    exit_code=sum(bool(v) for v in [*result.values(),*cleanup.values()])
    require(lines[-2]==plan['summary'] and lines[-1]==f'PP:EXIT {exit_code}' and serial['checks']['firmware_exit_code']==exit_code,'Serial CCL completion changed')
    require(serial['reason']==('complete' if exit_code==0 else 'firmware_exit'),'Serial CCL completion reason changed')
    return dict(passed=exit_code==0 and serial['checks'].get('passed') is True,cases=len(plan['cases']),observations=len(words),mismatches=mismatches,
        raw_sha256=serial['raw_sha256'],observed_words_sha256=hashlib.sha256(b''.join(v.to_bytes(4,'little') for v in words)).hexdigest(),
        values=words,result=result,cleanup=cleanup,logical_uart_payload_observed=payload==plan['logical_uart_payload'],
        judged_frame_cells=sum(c['cells'] for c in plan['cases'] if c['pad0'] or c['mask']),
        judged_wrong_pad_cases=sum(not c['pad0'] and bool(c['mask']) for c in plan['cases']),
        unjudged_non_PAD0_cases=sum(not c['pad0'] and not c['mask'] for c in plan['cases']),
        full_SERCOM_source_qualified=False,whole_board_qualified=False)


def stream(serial,plan):
    result=decode(serial,plan);require(result['passed'],'Serial source frames/controls or cleanup failed');return result


def analyze(native,frozen,diagnostic=False):
    result=paired_run(native,frozen,'cclserial','.pp/ccl-serial-plan.json',decode if diagnostic else stream,allow_failure=diagnostic)
    require(not result['streams']['hardware']['logical_uart_payload_observed'] and result['streams']['renode']['logical_uart_payload_observed'],'Physical/logical serial transport boundary changed')
    return result


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('native',type=Path);ap.add_argument('--frozen',required=True,type=Path);ap.add_argument('--output',required=True,type=Path);ap.add_argument('--diagnostic',action='store_true');args=ap.parse_args()
    result=analyze(args.native,args.frozen,args.diagnostic)
    with args.output.open('x',encoding='utf8') as out:json.dump(result,out,indent=2)
    print(json.dumps(dict(ok=result['ok'],diagnostic_only=result['diagnostic_only'],mismatches={k:len(v['mismatches']) for k,v in result['streams'].items()})))
    if not result['ok']:raise SystemExit(1)
if __name__=='__main__':main()

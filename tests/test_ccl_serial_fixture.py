"""Frame-oracle and capture-integrity checks, without physical acquisition."""
from pathlib import Path
import copy,hashlib,json
import pytest
from tools.pp import ccl_serial_fixture as f
from scripts.analyze_ccl_serial import decode,stream
from tests.test_ccl_logic_analysis import capture
ROOT=Path(__file__).resolve().parents[1]


def fixture(logical=False):
    p=f.ccl_serial_plan('ev29g58a',2,ROOT);words=[]
    for c in p['cases']:words += [c['expected_bits']|(c['baud']<<18),c['ctrla'],c['ctrlb']]
    lines=['PP cclserial: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)',p['identity']['expected_line'],p['expected_line'],'cclserial-setup bounded=0x1','serial-stimulus-begin']
    text='\n'.join(lines)+'\n'+(p['logical_uart_payload'] if logical else '')+'\nserial-stimulus-end\n'
    for k in range(0,len(words),16):text+=f'ss-frame base=0x{k:04X} words='+''.join(f'{v:08X}' for v in words[k:k+16])+'\n'
    text+=f'cclserial-result values=0x{len(words):04X} errors=0x0000 timeouts=0x0000 pin-errors=0x000\ncclserial-cleanup restore-errors=0x000 pac-errors=0x000\n'+p['summary']+'\nPP:EXIT 0\n'
    return p,text


@pytest.mark.parametrize('logical',[False,True])
def test_complete_bounded_capture_and_exact_transport_payload(logical):
    p,text=fixture(logical);raw=capture(text);assert raw['bytes']<65536
    r=decode(raw,p);assert r['passed'] and not r['mismatches'] and r['observations']==5688
    assert r['logical_uart_payload_observed']==logical and r['unjudged_non_PAD0_cases']==0 and r['judged_wrong_pad_cases']==792
    assert not r['full_SERCOM_source_qualified']


def test_independent_wire_vectors_and_pinout_tables():
    p=f.ccl_serial_plan('ev29g58a',2,ROOT)
    for c in p['cases']:
        bits=f.frame(c)
        data=[int(v) for v in f'{c["value"]&((1<<c["bits"])-1):0{c["bits"]}b}']
        if c['order']:data=data[::-1]
        if c['mode']==1:
            expected=[0]+data
            if c['parity']:expected+=[(data.count(1)+(c['parity']==2))%2]
            expected+=[1]*(c['stop']+1)
            assert bits==expected and c['pad0']==([True,False,True,True][c['pinout']])
        else:
            assert bits==data and c['pad0']==([True,False,False,True][c['pinout']])
    assert f.frame(dict(mode=1,bits=8,value=0x55,order=1,parity=0,stop=0))==[0,1,0,1,0,1,0,1,0,1]
    assert len(p['logical_uart_payload'])==90


@pytest.mark.parametrize('field,value',[('period_cycles',1),('first_cycles',0),('baud',0),('pad0',False),('ctrla',0),('ctrlb',0)])
def test_bad_case_policy_is_rejected_even_with_rehashed_contract(field,value):
    p=f.ccl_serial_plan('ev29g58a',2,ROOT);p['cases'][0][field]=value
    p['contract_sha256']=hashlib.sha256(json.dumps(p['cases'],separators=(',',':')).encode()).hexdigest()
    with pytest.raises(ValueError):f.validate(p)


@pytest.mark.parametrize('old,new',[
    ('DID=0x11060202','DID=0x11060102'),('base=0x0010','base=0x0000'),
    ('serial-stimulus-begin\n','serial-stimulus-begin\nBOGUS'),
    ('restore-errors=0x000','restore-errors=0x001')])
def test_capture_cannot_hide_identity_framing_payload_or_cleanup(old,new):
    p,text=fixture();assert old in text
    with pytest.raises(ValueError):decode(capture(text.replace(old,new,1)),p)


def test_cell_mismatch_remains_a_failed_diagnostic():
    p,text=fixture();key='words=';where=text.index(key)+len(key);old=int(text[where:where+8],16)
    text=text[:where]+f'{old^1:08X}'+text[where+8:]
    text=text.replace('errors=0x0000','errors=0x0001(expected 0x0000)',1).replace('PP:EXIT 0','PP:EXIT 1')
    raw=capture(text);raw['reason']='firmware_exit';raw['checks'].update(passed=False,firmware_exit_code=1)
    result=decode(raw,p);assert not result['passed'] and len(result['mismatches'])==1
    raw['raw_sha256']='0'*64
    with pytest.raises(ValueError):decode(raw,p)


@pytest.mark.parametrize('bit',[0,16,17])
def test_wrong_pad_frame_and_both_idle_controls_cannot_disappear(bit):
    p,text=fixture();c=p['cases'][12];assert not c['pad0'] and c['mask']&(1<<bit)
    lines=text.splitlines();base=(3*c['id']//16)*16;word_index=3*c['id']-base
    i=next(i for i,line in enumerate(lines) if line.startswith(f'ss-frame base=0x{base:04X}'))
    before,data=lines[i].split('words=');offset=word_index*8;value=int(data[offset:offset+8],16)
    lines[i]=before+'words='+data[:offset]+f'{value^(1<<bit):08X}'+data[offset+8:]
    text='\n'.join(lines)+'\n';text=text.replace('errors=0x0000','errors=0x0001(expected 0x0000)',1).replace('PP:EXIT 0','PP:EXIT 1')
    raw=capture(text);raw['reason']='firmware_exit';raw['checks'].update(passed=False,firmware_exit_code=1)
    r=decode(raw,p);assert not r['passed'] and len(r['mismatches'])==1 and r['mismatches'][0]['case']==12
    with pytest.raises(ValueError):stream(raw,p)


def test_prior_v1_diagnostic_contract_remains_explicitly_unjudged():
    p=f.ccl_serial_plan('ev29g58a',2,ROOT);p['schema']='pp-ccl-serial-plan/1'
    for c in p['cases']:c['expected_bits'],c['mask']=f.expectation(c,False)
    p['contract_sha256']=hashlib.sha256(json.dumps(p['cases'],separators=(',',':')).encode()).hexdigest()
    f.validate(p);assert sum(not c['pad0'] and not c['mask'] for c in p['cases'])==792

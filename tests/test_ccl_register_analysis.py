import copy
from pathlib import Path
import pytest
from tools.pp.ccl_register_fixture import register_plan
from scripts.analyze_ccl_registers import stream
from tests.test_ccl_logic_analysis import capture
ROOT=Path(__file__).resolve().parents[1]

def fixture():
    p=register_plan('ev29g58a',2,ROOT);values=p['expected_values']
    lines=['PP cclregs: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)',p['identity']['expected_line'],p['expected_line'],'cclregs-setup bounded=0x1']
    for base in range(0,len(values),16):lines.append(f'reg-frame base=0x{base:04X} words='+''.join(f'{v:08X}' for v in values[base:base+16]))
    lines += [f'cclregs-result observations=0x{len(values):04X} errors=0x0000 restore-errors=0x000',p['summary'],'PP:EXIT 0']
    return p,'\n'.join(lines)+'\n'

def test_every_register_observation_and_frozen_contract_is_checked():
    p,text=fixture();result=stream(capture(text),p)
    assert result['observations']==6111 and result['values']==p['expected_values'] and result['scenarios']==612

@pytest.mark.parametrize('field,value',[('raw_sha256','0'*64),('startup_text','old boot'),('reason','timeout'),('bytes',1)])
def test_bad_raw_capture_is_rejected(field,value):
    p,text=fixture();c=capture(text);c[field]=value
    with pytest.raises(ValueError):stream(c,p)

@pytest.mark.parametrize('old,new',[
 ('DID=0x11060202','DID=0x11060102'),('bounded=0x1','bounded=0x0'),
 ('base=0x0010','base=0x0000'),('words=00000000','words=00000001'),
 ('errors=0x0000','errors=0x0001'),('restore-errors=0x000','restore-errors=0x001')])
def test_value_order_identity_and_cleanup_mutations_cannot_pass(old,new):
    p,text=fixture();assert old in text
    with pytest.raises(ValueError):stream(capture(text.replace(old,new,1)),p)

def test_changed_expected_contract_or_truncated_frame_cannot_pass():
    p,text=fixture();p['expected_values'][0]=1
    with pytest.raises(ValueError):stream(capture(text),p)
    p,text=fixture();p['operations'][0]['value']=0
    with pytest.raises(ValueError):stream(capture(text),p)
    p,text=fixture();lines=text.splitlines();lines[5]=lines[5][:-1]
    with pytest.raises(ValueError):stream(capture('\n'.join(lines)+'\n'),p)

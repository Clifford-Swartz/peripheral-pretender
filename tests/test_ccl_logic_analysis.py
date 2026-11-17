from pathlib import Path
import base64,hashlib
import pytest
from tools.pp.ccl_fixture import ccl_logic_plan
from scripts.analyze_ccl_logic import stream,SUMMARY

ROOT=Path(__file__).resolve().parents[1]
def capture(text):
    raw=text.replace('\n','\r\n').encode();return dict(raw_base64=base64.b64encode(raw).decode(),raw_sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw),text=text,startup_text='',reason='complete',synchronized=True,checks=dict(passed=True,firmware_exit_code=0))
def fixture():
    p=ccl_logic_plan('ev29g58a',2,ROOT)
    lines=['PP ccllogic: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)',p['identity']['expected_line'],p['expected_line'],'ccllogic-setup bounded=0x1']
    for n in range(4):
        for b in range(16):lines.append(f'logic-table lut=0x{n:X} base=0x{b*16:02X} bytes='+bytes(range(b*16,b*16+16)).hex().upper())
        lines.append(f'logic-truth lut=0x{n:X} tables=0x100 errors=0x000 controls=0x0A')
    for pair in range(2):
        for mode in range(1,5):lines.append(f'logic-seq pair=0x{pair:X} mode=0x{mode:X} bits=0x{0xCE if mode in (1,3) else 0x26:02X} set=0x1 feedback=0x0 restored=0x1 even-off=0x0')
    for pair in range(2):lines.append(f'logic-jk pair=0x{pair:X} edges=10 period-min=976 period-max=977')
    lines+=['ccllogic-cleanup sync-errors=0x000 restore-errors=0x000',SUMMARY,'PP:EXIT 0']
    return p,'\n'.join(lines)+'\n'

def test_every_table_bit_and_both_pairs_have_an_independent_oracle():
    p,text=fixture();r=stream(capture(text),p)
    assert r['truth_observations']==8192 and len(r['tables'])==4 and len(r['sequencers'])==8 and len(r['jk'])==2
    assert sum(v['states'] for v in r['sequencers'])==56

@pytest.mark.parametrize('old,new',[
    ('DID=0x11060202','DID=0x11060102'),('000102030405060708090A0B0C0D0E0F','000102030405060708090A0B0C0D0EFF'),
    ('base=0x10','base=0x00'),('controls=0x0A','controls=0x00'),('bits=0x26','bits=0x27'),
    ('feedback=0x0','feedback=0x1'),('even-off=0x0','even-off=0x1'),('restored=0x1','restored=0x0'),
    ('edges=10','edges=1'),('period-min=976','period-min=800'),('restore-errors=0x000','restore-errors=0x001'),
])
def test_changed_truth_feedback_timing_identity_or_cleanup_cannot_pass(old,new):
    p,text=fixture();assert old in text
    with pytest.raises(ValueError):stream(capture(text.replace(old,new,1)),p)

def test_missing_or_duplicate_frame_and_bad_raw_hash_are_rejected():
    p,text=fixture();lines=text.splitlines();lines[5]=lines[4]
    with pytest.raises(ValueError):stream(capture('\n'.join(lines)+'\n'),p)
    with pytest.raises(ValueError):stream(capture('\n'.join(lines[:-1])+'\n'),p)
    c=capture(text);c['raw_sha256']='0'*64
    with pytest.raises(ValueError):stream(c,p)

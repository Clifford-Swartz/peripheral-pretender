import hashlib,json
from pathlib import Path
import pytest
from tools.pp.ccl_register_fixture import register_plan,control_plan,write_header
from scripts.analyze_ccl_registers import stream,decode
from tests.test_ccl_logic_analysis import capture
ROOT=Path(__file__).resolve().parents[1]

def text_capture(plan):
    values=plan['expected_values'];app=plan['app']
    lines=[f'PP {app}: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)',plan['identity']['expected_line'],plan['expected_line'],f'{app}-setup bounded=0x1']
    for base in range(0,len(values),16):lines.append(f'reg-frame base=0x{base:04X} words='+''.join(f'{v:08X}' for v in values[base:base+16]))
    lines += [f'{app}-result observations=0x{len(values):04X} errors=0x0000 restore-errors=0x000',plan['summary'],'PP:EXIT 0']
    return '\n'.join(lines)+'\n'

def test_native_ctrl_masks_and_all_equal_lanes_have_independent_cases(tmp_path):
    p=control_plan('ev29g58a',2,ROOT);cases={c['id']:c for c in p['scenarios']}
    assert p['observations']==6535 and len(cases)==816
    assert sum(n.startswith('ctrl-mask-') for n in cases)==256
    assert sum(n.startswith('ctrl-enable-') for n in cases)==32
    assert sum(n.startswith('ctrl-holdout-') for n in cases)==16
    assert sum(n.startswith('ctrl-swrst-') for n in cases)==16
    assert sum(n.startswith('equal-seq-') for n in cases)==256
    assert sum(n.startswith('seq-holdout-') for n in cases)==80
    assert sum(n.startswith('equal-lut-') for n in cases)==160
    for value in range(256):
        c=cases[f'ctrl-mask-{value:02x}'];seen=p['expected_values'][c['observation_start']:c['observation_end']]
        assert seen[0]==(0 if value&1 else value&0x42) and seen[-1]==0
        assert seen[1:7]==([0]*6 if value&1 else [1,3,0x36000000,0x47000000,0x58000000,0x69000000])
    for profile,app in [(register_plan('ev29g58a',2,ROOT),'cclregs'),(p,'cclctrl')]:
        out=tmp_path/(app+'.h');write_header(profile,out)
        assert f'#define PP_CCL_REGISTER_APP "{app}"' in out.read_text()
    raw=capture(text_capture(p));assert raw['bytes']<65536
    assert stream(raw,p)['observations']==6535

@pytest.mark.parametrize('old,new',[
 ('PP cclctrl:','PP cclregs:'),('cclctrl-setup','cclregs-setup'),('base=0x0010','base=0x0000'),
 ('words=00000000','words=00000001'),('restore-errors=0x000','restore-errors=0x001')])
def test_control_capture_rejects_wrong_profile_value_order_and_cleanup(old,new):
    p=control_plan('ev29g58a',2,ROOT);text=text_capture(p);assert old in text
    with pytest.raises(ValueError):stream(capture(text.replace(old,new,1)),p)

def test_combined_standard_fixture_keeps_control_and_base_headers_separate(tmp_path):
    import subprocess,sys
    work=tmp_path/'fixture'
    result=subprocess.run([sys.executable,'scripts/prepare_firmware_peripheral_fixture.py',str(work),'--board','ev29g58a','--revision','2','--serial','NO-HARDWARE','--cases','cclregs,cclctrl'],cwd=ROOT,text=True,capture_output=True,timeout=60)
    assert result.returncode==0,result.stderr
    for app,header in [('cclregs','pp_ccl_register_plan.h'),('cclctrl','pp_ccl_control_plan.h')]:
        assert f'#define PP_CCL_REGISTER_APP "{app}"' in (work/'src'/header).read_text()
        recipe=json.loads((work/f'.pp/{app}.firmware-test.json').read_text())
        assert any(line.startswith(app+':') for line in recipe['serial']['expected_lines'])
        assert not any(line.startswith(('cclctrl' if app=='cclregs' else 'cclregs')+':') for line in recipe['serial']['expected_lines'])

def test_diagnostic_explains_failed_operation_without_accepting_it():
    p=control_plan('ev29g58a',2,ROOT);text=text_capture(p)
    text=text.replace('words=00000000','words=00000001',1).replace('errors=0x0000','errors=0x0001(expected 0x0000)',1).replace('PP:EXIT 0','PP:EXIT 1')
    c=capture(text);c['reason']='firmware_exit';c['checks'].update(passed=False,firmware_exit_code=1)
    result=decode(c,p)
    assert result['passed'] is False and len(result['mismatches'])==1
    m=result['mismatches'][0]
    assert m['scenario']=='ctrl-mask-00' and m['read_index']==0 and m['expected']==0 and m['actual']==1
    assert m['last_write']==dict(kind=0,offset=0,width=1,value=0,mask=0)
    with pytest.raises(ValueError):stream(c,p)
    c['raw_sha256']='0'*64
    with pytest.raises(ValueError):decode(c,p)

def test_diagnostic_cannot_accept_a_false_firmware_error_count_or_restore_failure():
    p=control_plan('ev29g58a',2,ROOT);text=text_capture(p)
    c=capture(text.replace('errors=0x0000','errors=0x0001(expected 0x0000)').replace('PP:EXIT 0','PP:EXIT 1'))
    c['reason']='firmware_exit';c['checks'].update(passed=False,firmware_exit_code=1)
    with pytest.raises(ValueError,match='self-check count'):decode(c,p)
    c=capture(text.replace('restore-errors=0x000','restore-errors=0x001(expected 0x000)').replace('PP:EXIT 0','PP:EXIT 1'))
    c['reason']='firmware_exit';c['checks'].update(passed=False,firmware_exit_code=1)
    result=decode(c,p)
    assert result['passed'] is False and result['restore_errors']==1 and not result['mismatches']
    with pytest.raises(ValueError):stream(c,p)

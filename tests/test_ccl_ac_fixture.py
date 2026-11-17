"""Synthetic contracts/captures only; physical evidence comes from native runs."""
from collections import Counter
from pathlib import Path
import json,subprocess,sys
import pytest
from tools.pp.analog_fixture import ccl_ac_plan,write_ccl_ac_header
from scripts.analyze_ccl_ac import decode,stream
from tests.test_ccl_logic_analysis import capture
ROOT=Path(__file__).resolve().parents[1]


def fixture():
    p=ccl_ac_plan('ev29g58a',2,ROOT);values=[e['value'] for c in p['cases'] for e in c['expected']]
    lines=['PP cclac: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)',p['identity']['expected_line'],p['expected_line'],'cclac-setup bounded=0x1']
    for base in range(0,len(values),16):lines.append(f'ac-frame base=0x{base:04X} words='+''.join(f'{v:08X}' for v in values[base:base+16]))
    lines.append('cclac-result values=0x14D0 errors=0x0000')
    for channel in [42,38,40]:lines.append(f'cclac_clock_restore channel=0x{channel:02X} immediate=0x00000000 expected=0x00000000 bounded=0x1')
    lines+=['cclac-cleanup sync-errors=0x000 restore-errors=0x000 pac-errors=0x000',p['summary'],'PP:EXIT 0']
    return p,'\n'.join(lines)+'\n'


def test_full_source_independence_and_out_modes_have_voltage_margin(tmp_path):
    p,text=fixture();assert Counter(c['kind'] for c in p['cases'])=={0:144,1:192} and p['observations']==5328
    assert [o['pad'] for o in p['outputs']]==['PA07','PA11','PA25'] and p['lut_observers']==[0,1,2,2]
    lo=(p['scaler_low']+1)/64;hi=(p['scaler_high']+1)/64
    for c in p['cases']:
        assert lo<c['code']/1024<hi
        for e in c['expected']:
            ready=e['value']>>4&15
            assert e['mask']==0xFFFFFFF0|ready and e['value']&~e['mask']==0
            assert e['value']>>16&255==0x42
        assert c['expected'][0]['value']&15==(15 if c['code']==320 else 0)
        if c['kind']==0:
            # Independent Boolean oracle: all neighbours vary, selected source
            # alone determines the output; no LUT number modulo two alias.
            for pattern,e in enumerate(c['expected'][1:]):
                assert e['value']&15==pattern and e['value']>>4&15==15
                want=int(bool(pattern&(1<<c['lut']))) if c['out'] else 0
                assert e['value']>>8&1==want^c['invert']
        else:
            byphase=dict(zip(p['control_phases'],c['expected'],strict=True))
            assert byphase['source-off']['mask']&15==15^(1<<c['lut'])
            assert byphase['ac-off']['mask']&15==0
            for phase in ['source-off','changed-while-off','ac-off']:
                want=c['initial'] if c['out']==2 else 0
                assert byphase[phase]['value']>>8&1==want^c['invert']
            assert byphase['out-off']['value']>>8&1==c['invert']
            assert byphase['source-on-changed']['value']>>8&1==(1-c['initial'])^c['invert']
            for phase in ['lut-off','ccl-off','ccl-reset']:assert byphase[phase]['value']>>8&1==0
    assert stream(capture(text),p)['observations']==5328 and capture(text)['bytes']<65536
    path=tmp_path/'cclac.h';write_ccl_ac_header(p,path)
    assert '#define PP_ANALOG_LOGIC_APP "cclac"' in path.read_text() and 'PP_CCL_AC_VALUES 5328U' in path.read_text()


@pytest.mark.parametrize('mutation',[
    lambda p:p.update(revision=1),lambda p:p['outputs'][0].update(pin=8),lambda p:p.update(scaler_low=63),
    lambda p:p['cases'][0].update(lut=4),lambda p:p['cases'][0]['expected'][0].update(mask=0),
    lambda p:p['cases'][0]['expected'][0].update(value=1),lambda p:p['cases'][0].update(observation_end=18)])
def test_changed_review_or_masks_cannot_generate_a_header(tmp_path,mutation):
    p=ccl_ac_plan('ev29g58a',2,ROOT);mutation(p)
    with pytest.raises(ValueError):write_ccl_ac_header(p,tmp_path/'bad.h')
    assert not (tmp_path/'bad.h').exists()


@pytest.mark.parametrize('old,new',[
    ('DID=0x11060202','DID=0x11060102'),('base=0x0010','base=0x0000'),('bounded=0x1','bounded=0x0'),
    ('values=0x14D0','values=0x14D1'),('pac-errors=0x000','pac-errors=0x001'),
    ('restore-errors=0x000','restore-errors=0x001'),('channel=0x2A','channel=0x2B'),
    ('immediate=0x00000000','immediate=0x00000001'),('expected=0x00000000','expected=0x00000080')])
def test_capture_cannot_hide_changed_identity_order_counts_or_cleanup(old,new):
    p,text=fixture();assert old in text
    with pytest.raises(ValueError):stream(capture(text.replace(old,new,1)),p)


def test_invalid_state_is_retained_but_cannot_mask_ready_output_or_other_sources():
    p,text=fixture();lines=text.splitlines();values=[e['value'] for c in p['cases'] for e in c['expected']]
    c=next(c for c in p['cases'] if c['kind']==1);index=c['observation_start']+2
    def altered(x):
        changed=values.copy();changed[index]^=x;new=lines.copy()
        frame=index//16;new[4+frame]=f'ac-frame base=0x{frame*16:04X} words='+''.join(f'{v:08X}' for v in changed[frame*16:frame*16+16])
        return '\n'.join(new)+'\n'
    assert stream(capture(altered(1<<c['lut'])),p)['passed']
    for bit in [1<<((c['lut']+1)%4),1<<4,1<<8,1<<9]:
        text=altered(bit).replace('errors=0x0000','errors=0x0001(expected 0x0000)',1).replace('PP:EXIT 0','PP:EXIT 1')
        raw=capture(text);raw['reason']='firmware_exit';raw['checks'].update(passed=False,firmware_exit_code=1)
        r=decode(raw,p);assert not r['passed'] and r['mismatches'][0]['phase']=='source-off'
        with pytest.raises(ValueError):stream(raw,p)


def test_raw_integrity_and_canonical_selfcheck_are_required():
    p,text=fixture();raw=capture(text);raw['raw_sha256']='0'*64
    with pytest.raises(ValueError):decode(raw,p)
    text=text.replace('errors=0x0000','errors=0x0001(expected 0x0000)').replace('PP:EXIT 0','PP:EXIT 1');raw=capture(text)
    raw['reason']='firmware_exit';raw['checks'].update(passed=False,firmware_exit_code=1)
    with pytest.raises(ValueError,match='self-check count'):decode(raw,p)


def test_combined_analog_and_route_profiles_keep_headers_and_recipes_separate(tmp_path):
    work=tmp_path/'p';r=subprocess.run([sys.executable,'scripts/prepare_firmware_peripheral_fixture.py',str(work),'--board','ev29g58a','--revision','2','--serial','NO-HARDWARE','--cases','aclogic,cclac'],cwd=ROOT,text=True,capture_output=True,timeout=60)
    assert r.returncode==0,r.stderr
    for app,header in [('aclogic','pp_analog_logic_plan.h'),('cclac','pp_ccl_ac_plan.h')]:
        assert f'#define PP_ANALOG_LOGIC_APP "{app}"' in (work/'src'/header).read_text()
        recipe=json.loads((work/f'.pp/{app}.firmware-test.json').read_text())
        assert any(line.startswith(app+':') for line in recipe['serial']['expected_lines'])

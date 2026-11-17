from collections import Counter
from copy import deepcopy
from pathlib import Path
import json,subprocess,sys
import pytest
from tools.pp.ccl_fixture import ccl_link_plan,write_ccl_link_header
from scripts.analyze_ccl_link import decode,stream
from tests.test_ccl_logic_analysis import capture
ROOT=Path(__file__).resolve().parents[1]


def fixture():
    p=ccl_link_plan('ev29g58a',2,ROOT);values=[(v['lo']+v['hi'])//2 for c in p['cases'] for v in c['expected']]
    lines=['PP ccllink: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)',p['identity']['expected_line'],p['expected_line'],'ccllink-setup bounded=0x1','link-guards primary=0x1 timeout=0x1']
    for base in range(0,len(values),16):lines.append(f'link-frame base=0x{base:04X} words='+''.join(f'{v:08X}' for v in values[base:base+16]))
    lines+=['ccllink-result values=0x01C5 errors=0x0000 wait-errors=0x000','ccllink-cleanup sync-errors=0x000 restore-errors=0x000 irq-errors=0x000 pac-errors=0x000',p['summary'],'PP:EXIT 0']
    return p,'\n'.join(lines)+'\n'


def test_routes_cover_all_selectors_rotations_wrap_and_both_pair_taps(tmp_path):
    p,text=fixture();assert Counter(c['kind'] for c in p['cases'])=={0:72,1:48,2:72,3:24,4:48,5:18,6:18}
    assert p['observations']==453 and len({c['id'] for c in p['cases']})==300
    assert [o['pad'] for o in p['outputs']]==['PA07','PA11','PA25'] and p['lut_observers']==[0,1,2,2]
    assert not {'TC5','TC6','TC7','EIC','EVSYS'}&p['bindings'].keys()
    cases={c['id']:c for c in p['cases']}
    # Independent broken-chain solution: only nodes reaching the driven node
    # without crossing the disabled LUT may be high.
    for drive in range(4):
        for broken in range(4):
            seen=0
            for n in range(3):
                for step in range(4):
                    node=(n+step)%4
                    if node==broken:break
                    if node==drive:seen|=1<<n;break
            for x in range(3):assert cases[f'forced-loop-d{drive}-off{broken}-x{x}']['expected'][0]['lo']==7|(seen<<3)|(7<<9)|(7<<15)
    assert stream(capture(text),p)['observations']==453 and capture(text)['bytes']<65536
    path=tmp_path/'link.h';write_ccl_link_header(p,path);assert '#define PP_CCL_LOGIC_APP "ccllink"' in path.read_text()


@pytest.mark.parametrize('mutate',[
    lambda p:p.update(revision=1),lambda p:p['outputs'][0].update(pad='PA08'),lambda p:p['outputs'][0].update(pin=8),
    lambda p:p['bindings']['TC4']['irq'].update(line=25),lambda p:p['cases'][0]['params'].__setitem__(0,4),
    lambda p:p['cases'][0]['expected'][0].update(lo=99),lambda p:p['cases'][0].update(observation_end=2)])
def test_unreviewed_routes_or_corrupted_contract_cannot_generate_header(tmp_path,mutate):
    p=ccl_link_plan('ev29g58a',2,ROOT);mutate(p)
    with pytest.raises(ValueError):write_ccl_link_header(p,tmp_path/'bad.h')
    assert not (tmp_path/'bad.h').exists()


@pytest.mark.parametrize('old,new',[
    ('DID=0x11060202','DID=0x11060102'),('base=0x0010','base=0x0000'),('primary=0x1','primary=0x0'),('timeout=0x1','timeout=0x0'),
    ('words=00000000','words=00000001'),('wait-errors=0x000','wait-errors=0x001'),
    ('irq-errors=0x000','irq-errors=0x001'),('pac-errors=0x000','pac-errors=0x001'),('values=0x01C5','values=0x01C4')])
def test_capture_cannot_hide_changed_identity_values_wait_or_cleanup(old,new):
    p,text=fixture();assert old in text
    with pytest.raises(ValueError):stream(capture(text.replace(old,new,1)),p)


def test_failed_capture_explains_case_without_becoming_acceptance():
    p,text=fixture();text=text.replace('words=00000000','words=00000001',1).replace('errors=0x0000','errors=0x0001(expected 0x0000)',1).replace('PP:EXIT 0','PP:EXIT 1')
    c=capture(text);c['reason']='firmware_exit';c['checks'].update(passed=False,firmware_exit_code=1)
    r=decode(c,p);assert not r['passed'] and r['mismatches'][0]['case']=='input-s0-n0-x0-i0'
    with pytest.raises(ValueError):stream(c,p)
    c['raw_sha256']='0'*64
    with pytest.raises(ValueError):decode(c,p)


def test_separate_profiles_generate_distinct_headers_and_recipes(tmp_path):
    work=tmp_path/'p'
    r=subprocess.run([sys.executable,'scripts/prepare_firmware_peripheral_fixture.py',str(work),'--board','ev29g58a','--revision','2','--serial','NO-HARDWARE','--cases','ccllogic,ccllink'],cwd=ROOT,capture_output=True,text=True,timeout=60)
    assert r.returncode==0,r.stderr
    for app,header in [('ccllogic','pp_ccl_logic_plan.h'),('ccllink','pp_ccl_link_plan.h')]:
        assert f'#define PP_CCL_LOGIC_APP "{app}"' in (work/'src'/header).read_text()
        recipe=json.loads((work/f'.pp/{app}.firmware-test.json').read_text())
        assert any(line.startswith(app+':') for line in recipe['serial']['expected_lines'])

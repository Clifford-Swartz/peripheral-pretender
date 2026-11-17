"""Independent static extension oracles; synthetic capture tests do not run hardware."""
from collections import Counter
from pathlib import Path
import json,subprocess,sys
import pytest
from tools.pp import ccl_tcc_fixture as f
from scripts.analyze_ccl_tcc import decode,stream
from tests.test_ccl_logic_analysis import capture
ROOT=Path(__file__).resolve().parents[1]


def fixture():
    p=f.ccl_tcc_plan('ev29g58a',2,ROOT);values=[v for c in p['cases'] for v in c['expected']]
    lines=['PP ccltcc: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)',p['identity']['expected_line'],p['expected_line'],'ccltcc-setup bounded=0x1']
    for base in range(0,len(values),16):lines.append(f'tt-frame base=0x{base:04X} words='+''.join(f'{v:08X}' for v in values[base:base+16]))
    accesses=[v for row in p['expected_access_counts'] for v in row]
    lines+=[f'ccltcc-result values=0x17A0 access-observations=0x{sum(accesses):08X} errors=0x0000 access-errors=0x000',
        'tt-access counts='+''.join(f'{v:08X}' for v in accesses),
        'tt-access first='+''.join(f'{v:08X}' for v in p['expected_first_access'])+' before='+'00000000'*9+' after='+'00000000'*9,
        'ccltcc-cleanup sync-errors=0x000 restore-errors=0x000 pac-errors=0x000',p['summary'],'PP:EXIT 0']
    return p,'\n'.join(lines)+'\n'


def test_all_input_paths_follow_explicit_matrix_tables_and_opposite_sources(tmp_path):
    p,text=fixture();assert Counter(c['group'] for c in p['cases'])=={0:960,1:552,2:456,3:792,4:96,5:96,6:48}
    tables=[[0,1,2,3,0,1,2,3],[0,1,0,1,0,1,0,1],[0]*8,[0,1,1,1,1,1,1,1]]
    for c in p['cases']:
        n=c['lut']%3;wo=c['input'] if n!=2 else [0,1,0][c['input']]
        if c['group'] in [0,1]:
            channel=tables[c['matrix']][wo] if n==0 else wo%2
            bit=int(bool((c['compare']^c['polarity'])&(1<<channel)))
            assert c['expected'][0]&1==bit^c['invert']
        elif c['group']==5:
            bit=int(bool(c['pgv']&(1<<wo)))^int(bool(c['inversion']&(1<<wo)))
            assert c['expected'][0]&1==bit^c['invert']
        bit=(c['expected'][0]&1)^c['invert']
        assert c['background']==1-bit
        plane=c['expected'][0]>>22&7
        assert all((plane>>s&1)==c['background'] for s in range(3) if s!=n)
        if n==2:
            assert c['expected'][1]&65535==0
            assert c['expected'][1]>>16&255==c['inversion']&3
        if n==1:assert c['expected'][0]>>8&3==0
    assert [o['pad'] for o in p['outputs']]==['PA07','PA11','PA25']
    raw=capture(text);assert raw['bytes']<65536 and stream(raw,p)['observations']==6048
    assert sum(v for row in p['expected_access_counts'] for v in row)==9972
    out=tmp_path/'tcc.h';f.write_ccl_tcc_header(p,out);assert 'PP_CCL_LOGIC_APP "ccltcc"' in out.read_text()


@pytest.mark.parametrize('mutation',[
    lambda p:p.update(revision=1),lambda p:p['geometry'][2].update(pattern=True),lambda p:p['outputs'][0].update(pin=8),
    lambda p:p.update(settle_us=0),lambda p:p['cases'][0].update(lut=4),lambda p:p['cases'][0]['expected'].__setitem__(0,0),
    lambda p:p['cases'][0].update(background=2),lambda p:p['cases'][0].update(observation_end=1),
    lambda p:p['expected_access_counts'][2].__setitem__(7,0)])
def test_corrupted_review_geometry_expectation_and_timing_are_rejected(tmp_path,mutation):
    p=f.ccl_tcc_plan('ev29g58a',2,ROOT);mutation(p)
    with pytest.raises(ValueError):f.write_ccl_tcc_header(p,tmp_path/'bad.h')
    assert not (tmp_path/'bad.h').exists()


def test_reduced_unit_binding_cannot_gain_optional_features_by_assumption(monkeypatch):
    original=f.ccl_logic_plan
    def altered(*args):
        p=original(*args);p['bindings']['TCC2']['params']['PG']='1';return p
    monkeypatch.setattr(f,'ccl_logic_plan',altered)
    with pytest.raises(ValueError,match='optional-unit'):f.ccl_tcc_plan('ev29g58a',2,ROOT)


@pytest.mark.parametrize('old,new',[
    ('DID=0x11060202','DID=0x11060102'),('base=0x0010','base=0x0000'),('bounded=0x1','bounded=0x0'),
    ('values=0x17A0','values=0x17A1'),('pac-errors=0x000','pac-errors=0x001'),('restore-errors=0x000','restore-errors=0x001')])
def test_capture_cannot_hide_changed_identity_order_counts_or_cleanup(old,new):
    p,text=fixture();assert old in text
    with pytest.raises(ValueError):stream(capture(text.replace(old,new,1)),p)


def test_bad_output_and_false_selfcheck_stay_nonpassing():
    p,text=fixture();lines=text.splitlines();frame=lines[4];start=frame.index('words=')+6
    first=int(frame[start:start+8],16);lines[4]=frame[:start]+f'{first^1:08X}'+frame[start+8:]
    text='\n'.join(lines)+'\n';text=text.replace('errors=0x0000','errors=0x0001(expected 0x0000)',1).replace('PP:EXIT 0','PP:EXIT 1')
    raw=capture(text);raw['reason']='firmware_exit';raw['checks'].update(passed=False,firmware_exit_code=1)
    result=decode(raw,p);assert not result['passed'] and result['mismatches'][0]['differences']['output']==dict(actual=1,expected=0)
    with pytest.raises(ValueError):stream(raw,p)
    raw['raw_sha256']='0'*64
    with pytest.raises(ValueError):decode(raw,p)


def test_missing_absent_register_responses_are_diagnostic_not_acceptance():
    p,text=fixture();text=text.replace('access-observations=0x000026F4','access-observations=0x00000000').replace('access-errors=0x000','access-errors=0x006(expected 0x000)')
    lines=text.splitlines();lines[-5]='tt-access counts='+'00000000'*45
    lines[-4]=lines[-4].replace('first='+''.join(f'{v:08X}' for v in p['expected_first_access']),'first='+'FFFFFFFF'*4)
    text=('\n'.join(lines)+'\n').replace('PP:EXIT 0','PP:EXIT 1');raw=capture(text);raw['reason']='firmware_exit';raw['checks'].update(passed=False,firmware_exit_code=1)
    result=decode(raw,p);assert not result['passed'] and not result['mismatches'] and len(result['access_mismatches'])==6
    with pytest.raises(ValueError):stream(raw,p)
    raw=capture(fixture()[1].replace('access-observations=0x000026F4','access-observations=0x000026F5'))
    with pytest.raises(ValueError):decode(raw,p)


def test_combined_logic_link_and_tcc_profiles_have_separate_headers(tmp_path):
    work=tmp_path/'p';r=subprocess.run([sys.executable,'scripts/prepare_firmware_peripheral_fixture.py',str(work),'--board','ev29g58a','--revision','2','--serial','NO-HARDWARE','--cases','ccllogic,ccllink,ccltcc'],cwd=ROOT,text=True,capture_output=True,timeout=60)
    assert r.returncode==0,r.stderr
    for app,header in [('ccllogic','pp_ccl_logic_plan.h'),('ccllink','pp_ccl_link_plan.h'),('ccltcc','pp_ccl_tcc_plan.h')]:
        assert f'PP_CCL_LOGIC_APP "{app}"' in (work/'src'/header).read_text()
        recipe=json.loads((work/f'.pp/{app}.firmware-test.json').read_text())
        assert any(line.startswith(app+':') for line in recipe['serial']['expected_lines'])


@pytest.mark.parametrize('board,revision,qualified',[
    ('ev29g58a',None,False),('ev29g58a',1,False),('ev29g58a',2,True),
    ('ev81x90a',None,False),('ev15n46a',None,False),('ev10n93a',None,False)])
def test_missing_register_pac_policy_requires_exact_device_and_revision(tmp_path,board,revision,qualified):
    from tools.pp_renode.platform import generate
    text=generate(board,tmp_path,revision=revision).repl.read_text()
    lines=[line.strip() for line in text.splitlines() if 'observedMissingRegisterPacId:' in line]
    assert lines==([f'observedMissingRegisterPacId: {n}' for n in (73,74,75)] if qualified else [])


@pytest.mark.parametrize('opt_in',[False,True])
def test_missing_units_raise_pac_only_for_observed_native_bus_widths(tmp_path,opt_in):
    """Backend isolation; the paired physical capture establishes C0 behavior."""
    from tools.pp_renode.host import Host,MONITOR_ERROR
    from tools.pp_renode.platform import generate
    from tools.pp_renode.run import find_renode,RenodeNotFound,_monitor_path
    try:find_renode()
    except RenodeNotFound as exc:pytest.skip(str(exc))
    platform=generate('ev29g58a',tmp_path/'platform',revision=2)
    if not opt_in:
        text=platform.repl.read_text()
        for n in (73,74,75):text=text.replace(f'    observedMissingRegisterPacId: {n}\n','')
        platform.repl.write_text(text,encoding='utf8')
    device=json.loads((ROOT/'devices/pic32cm5164jh01048.json').read_text())
    def registers(name):
        inst=next(i for i in device['instances'] if i['name']==name)
        return {r['name']:inst['base']+r['offset'] for r in device['ips'][inst['ip']]['views'][0]['registers']}
    host=Host()
    try:
        host.begin(tmp_path/'missing-register-widths.log')
        def command(value):
            said=host.execute(value);assert MONITOR_ERROR not in said,said;return said
        command('mach create "tcc-missing-registers"')
        command('machine LoadPlatformDescription @'+_monitor_path(platform.repl))
        flag=registers('PAC')['INTFLAGC']
        for n in range(3):
            r=registers('TCC'+str(n))
            for name,width in [('WEXCTRL','DoubleWord'),('PATT','Word'),
                               ('WEXCTRL','Byte'),('WEXCTRL','Word'),('PATT','Byte'),('PATT','DoubleWord')]:
                missing=(name=='WEXCTRL' and width=='DoubleWord' and n in (1,2) or
                         name=='PATT' and width=='Word' and n==2)
                expected=(1<<(9+n)) if opt_in and missing else 0
                for writing in (False,True):
                    command(f'sysbus WriteDoubleWord {flag} 0xFFFFFFFF')
                    if writing:command(f'sysbus Write{width} {r[name]} 0')
                    else:assert int(command(f'sysbus Read{width} {r[name]}').strip(),0)==0
                    assert int(command(f'sysbus ReadDoubleWord {flag}').strip(),0)==expected
    finally:host.close()

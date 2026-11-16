import base64,hashlib
from pathlib import Path
import pytest
from scripts.analyze_tc_reset import stream

def capture(text=None,failed=False):
    if text is None:text=(Path(__file__).parent/'fixtures/tcrst-c0.txt').read_text()
    raw=text.replace('\n','\r\n').encode()
    return dict(text=text,raw_base64=base64.b64encode(raw).decode(),raw_sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw),startup_text='',synchronized=True,reason='firmware_exit' if failed else 'complete',checks=dict(passed=not failed,firmware_exit_code=int(failed)))
def test_physical_all_eight_instance_trace_passes():
    result=stream(capture())
    assert len(result['samples'])==64 and result['case_failures']==result['field_mismatch_count']==0
    assert {r['id'] for r in result['samples']}==set(range(8))
def test_old_model_failure_is_completely_accounted_for():
    lines=capture()['text'].splitlines()
    for n,line in enumerate(lines):
        if line.startswith('tc-reset ') and ' debug=1 ' in line:
            lines[n]=line.replace('after=1','after=0').replace('errors=0','errors=1')
    lines[-3]=' reset-control-restore-errors=0x0020(expected 0x0000) observations=0x0040'
    lines[-1]='PP:EXIT 1'
    result=stream(capture('\n'.join(lines)+'\n',failed=True))
    assert result['case_failures']==result['field_mismatch_count']==32
    assert {r['field'] for r in result['field_mismatches']}=={'after'}
@pytest.mark.parametrize('old,new',[
    ('DID=0x11060202','DID=0x11060201'),('revision=2','revision=1'),
    ('id=0','id=8'),('mode=16','mode=32'),('debug=0','debug=2'),('rep=0','rep=2'),
    ('disabled=1','disabled=0'),('before=1','before=0'),('after=1','after=2'),
    ('ctrl=0','ctrl=4'),('count=0','count=1'),('cc=0','cc=1'),('enable=0','enable=16'),
    ('flags=0','flags=1'),('ctrlb=0','ctrlb=1'),('busy=0','busy=1'),('errors=0','errors=1'),
    ('observations=0x0040','observations=0x003F'),('PP:EXIT 0','PP:EXIT 1')])
def test_changed_identity_matrix_preconditions_or_failure_accounting_are_rejected(old,new):
    text=capture()['text'];assert old in text
    with pytest.raises(ValueError):stream(capture(text.replace(old,new,1)))
@pytest.mark.parametrize('field,value',[
    ('raw_sha256','0'*64),('bytes',1),('startup_text','boot\n'),('synchronized',False),
    ('reason','timeout'),('checks',dict(passed=True,firmware_exit_code=False))])
def test_raw_integrity_and_completion_are_required(field,value):
    serial=capture();serial[field]=value
    with pytest.raises(ValueError):stream(serial)
def test_duplicate_or_missing_case_cannot_pass():
    lines=capture()['text'].splitlines();lines[3]=lines[2]
    with pytest.raises(ValueError):stream(capture('\n'.join(lines)+'\n'))
    with pytest.raises(ValueError):stream(capture('\n'.join(lines[:-1])+'\n'))

import base64
import copy
import hashlib
import pytest
from scripts.analyze_nvm_busy import BANNER,COMPLETE,IDENTITY,MATRIX,FIELDS,compare,stream


def capture(text):
    raw=text.replace('\n','\r\n').encode()
    return dict(text=text,startup_text='',bytes=len(raw),raw_base64=base64.b64encode(raw).decode(),raw_sha256=hashlib.sha256(raw).hexdigest(),reason='complete',synchronized=True,checks=dict(passed=True,firmware_exit_code=0))


@pytest.fixture
def serial():
    lines=[BANNER,IDENTITY]
    for index,(array,op,second,clear,delay) in enumerate(MATRIX):
        lines.append(f'busy-group id={index} array={array} op={op} second={second} clear={clear} delay={delay} injected={int(second!=0)} controls=0')
        packet=[]
        for stage in range(5):
            error=second!=0 and (stage==2 or stage>=3 and not clear)
            words=[int(stage==4)|2*error,4*error,0x1A,0,0xFFFFFFFF,0xFFFFFFFF]
            packet.extend(f'{value:08X}' for value in words)
        lines.append('busy-data '+''.join(packet))
    lines.extend([' data-recovery-restore-errors=0x0000 observations=0x0040',COMPLETE,'PP:EXIT 0'])
    return capture('\n'.join(lines)+'\n')


def test_all_snapshots_and_tail_fields_are_compared(serial):
    parsed=stream(serial);assert len(parsed['rows'])==64
    assert compare(parsed,parsed)['snapshots_differing']==0
    changed=copy.deepcopy(parsed);changed['rows'][-1]['snapshots'][-1]['pbl1']^=1
    result=compare(parsed,changed)
    assert result['groups_compared']==64 and result['fields_compared']==1920
    assert result['snapshots_differing']==1 and result['field_mismatches']=={'pbl1':1}
    assert result['first_differences'][0]['id']==63 and result['first_differences'][0]['stage']=='drained'


@pytest.mark.parametrize('before,after',[
    ('DID=0x11060202','DID=0x11060102'),
    ('id=0 array=0','id=1 array=0'),
    ('second=0 clear=0 delay=0 injected=0','second=0 clear=0 delay=0 injected=1'),
    ('controls=0','controls=1'),
    ('busy-data ','busy-data 00'),
    ('observations=0x0040','observations=0x003F'),
    ('data-recovery-restore-errors=0x0000','data-recovery-restore-errors=0x0001'),
    ('PP:EXIT 0','PP:EXIT 1'),
])
def test_corrupt_matrix_and_controls_reject_after_raw_rehash(serial,before,after):
    with pytest.raises(ValueError):stream(capture(serial['text'].replace(before,after,1)))


@pytest.mark.parametrize('group,stage,field,value',[
    (0,0,0,1),    # no observed initial busy state
    (0,4,0,0),    # no completed original operation
    (8,2,1,0),    # missing PROGE after a busy PBC attempt
    (8,4,0,1),    # sticky ERROR disappears without W1C
    (10,3,1,4),   # early status clear ignored
    (0,0,2,65536),# malformed16-bit CTRLA
])
def test_unexplained_register_semantics_cannot_be_hidden_by_completion(serial,group,stage,field,value):
    lines=serial['text'].splitlines();index=3+2*group;offset=10+(stage*6+field)*8
    lines[index]=lines[index][:offset]+f'{value:08X}'+lines[index][offset+8:]
    with pytest.raises(ValueError):stream(capture('\n'.join(lines)+'\n'))


def test_raw_integrity_complete_matrix_and_typed_exit_are_required(serial):
    lines=serial['text'].splitlines(True)
    with pytest.raises(ValueError):stream(capture(''.join(lines[:2]+lines[4:])))
    serial['checks']['firmware_exit_code']=False
    with pytest.raises(ValueError):stream(serial)
    serial['checks']['firmware_exit_code']=0;serial['raw_sha256']='0'*64
    with pytest.raises(ValueError):stream(serial)

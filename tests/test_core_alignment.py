import base64
import hashlib
import pytest
from scripts.analyze_core_alignment import stream,MATRIX,HEADER,IDENTITY,COMPLETE


def capture(text):
    raw=text.replace('\n','\r\n').encode()
    return dict(text=text,startup_text='',synchronized=True,reason='complete',bytes=len(raw),raw_base64=base64.b64encode(raw).decode(),raw_sha256=hashlib.sha256(raw).hexdigest(),checks=dict(passed=True,firmware_exit_code=0))


@pytest.fixture
def controls():
    pcs={'align_'+op+str(width*8):0x100+index*4 for index,(op,width) in enumerate((op,width) for op in ('r','w') for width in (1,2,4))}
    lines=[HEADER,IDENTITY]
    for n,(region,phase,write,width,offset) in enumerate(MATRIX):
        if n==192:lines.append(' sram-errors=0x00')
        trap=bool(offset&(width-1));pc=pcs['align_'+('w' if write else 'r')+str(width*8)] if trap else 0
        expected=0xDEADFA17 if trap else sum(((((offset+i)*13+0x31)^((offset+i)>>3))&255)<<(8*i) for i in range(width)) if region==0 else 0
        value=0 if write else expected
        lines.append(f'align-case region={region} phase={phase} write={write} width={width} offset={offset} faults={int(trap)} active={3 if trap else 0} canary=0 errors=0 pc=0x{pc:08X} value=0x{value:08X} expected=0x{expected:08X}')
    lines.extend([' port-dir-restore=0x00080000 port-out-restore=0x00000000 ram-ctrl-restore=0x02 ccr-align-trap=0x8 bad-cases=0x0000 cases=0x00D8',COMPLETE,'PP:EXIT 0'])
    return capture('\n'.join(lines)+'\n'),pcs


def test_complete_alignment_controls_include_both_ram_paths_and_port(controls):
    serial,pcs=controls;result=stream(serial,pcs)
    assert result['cases']==216 and result['observed_faults']==90 and result['firmware_exit']==0
    assert result['bad_by_region']=={'startup-sram':0,'decoder-accessed-sram':0,'port':0}


@pytest.mark.parametrize('before,after',[
    ('DID=0x11060202','DID=0x11060102'),
    ('offset=1027','offset=1026'),
    ('pc=0x00000104','pc=0x00000106'),
    ('errors=0','errors=1'),
    ('expected=0x00000031','expected=0x00000032'),
    ('sram-errors=0x00','sram-errors=0x01'),
    ('port-dir-restore=0x00080000','port-dir-restore=0x00080010'),
    ('ram-ctrl-restore=0x02','ram-ctrl-restore=0x00'),
    ('cases=0x00D8','cases=0x00D7'),
    ('PP:EXIT 0','PP:EXIT 1'),
])
def test_control_changes_reject_even_after_raw_hash_is_recomputed(controls,before,after):
    serial,pcs=controls;assert before in serial['text']
    with pytest.raises(ValueError):stream(capture(serial['text'].replace(before,after,1)),pcs)


def test_omitted_case_hidden_output_and_boolean_exit_cannot_pass(controls):
    serial,pcs=controls;text=serial['text'];line=next(x for x in text.splitlines(True) if x.startswith('align-case'))
    with pytest.raises(ValueError):stream(capture(text.replace(line,'',1)),pcs)
    serial['checks']['firmware_exit_code']=False
    with pytest.raises(ValueError):stream(serial,pcs)
    serial['checks']['firmware_exit_code']=0;serial['reason']='output_limit'
    with pytest.raises(ValueError):stream(serial,pcs)

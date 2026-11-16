import base64
from fractions import Fraction
import hashlib
from pathlib import Path

import pytest

from scripts.analyze_nvm_reference import ratio_intervals, reference_interval, stream


def capture(text=None):
    if text is None:
        text=(Path(__file__).parent/'fixtures/nvmref-c0.txt').read_text()
    raw=text.replace('\n','\r\n').encode()
    return dict(text=text,raw_base64=base64.b64encode(raw).decode(),raw_sha256=hashlib.sha256(raw).hexdigest(),
        bytes=len(raw),startup_text='',synchronized=True,reason='complete',checks=dict(passed=True,firmware_exit_code=0))


def test_reference_interval_subtracts_both_read_spans_and_includes_tick_uncertainty():
    low,high=reference_interval({'ref':36,'ref-pre':13000,'ref-post':13000},Fraction(1460),Fraction(1470))
    assert (low,high)==(25100,54390) and low>24480
    low,high=reference_interval({'ref':25,'ref-pre':13000,'ref-post':13000},Fraction(1460),Fraction(1470))
    assert low<24480<high


def test_ratio_hull_and_instability_remain_visible():
    a={'inner':2400000,'outer':2424000,'ticks':1640}
    b={'inner':2400000,'outer':2424000,'ticks':1641}
    low,high,stable=ratio_intervals([a,b])
    assert low==Fraction(2400000,1642) and high==Fraction(2424000,1639) and stable
    assert ratio_intervals([a,{**b,'ticks':2000}])[2] is False


def test_physical_trace_preserves_every_sample_and_uses_the_separate_reference():
    result=stream(capture())
    assert len(result['samples'])==128 and len(result['groups'])==4
    assert result['calibration_intervals_overlap'] and not result['counter_disagreements']
    assert result['nominal_outliers']>0 and result['independently_long_intervals']>0
    assert result['software_reset_debug']=={'fast':1,'reference':1}


@pytest.mark.parametrize('old,new',[
    ('DID=0x11060202','DID=0x11060201'),('gclk0=0x00010106','gclk0=0x00010103'),
    ('ref-gen=0x00010103','ref-gen=0x00010106'),('ref-route=0x00000041','ref-route=0x00000040'),
    ('ref-dbgrun=0x01','ref-dbgrun=0x00'),('tc3-slave=0x1','tc3-slave=0x0'),
    ('ram-handler=0x1','ram-handler=0x0'),('ready-irq-control=0x1','ready-irq-control=0x0'),
    ('row=0x0007FF00','row=0x0007FE00'),('fast-disabled=1','fast-disabled=0'),
    ('ref-disabled=1','ref-disabled=0'),('fast-debug=1','fast-debug=2'),
    ('ref-cal id=0','ref-cal id=2'),('ref-cal id=1','ref-cal id=0'),
    ('op=erase','op=write'),('rep=0','rep=32'),('method=poll','method=irq'),
    ('busy=1','busy=0'),('active=22','active=23'),('outside-nominal=1','outside-nominal=0'),
    ('observations=0x0080','observations=0x007F'),('PP:EXIT 0','PP:EXIT 1'),
])
def test_changed_controls_and_missing_preconditions_are_rejected(old,new):
    text=capture()['text']
    assert old in text
    with pytest.raises(ValueError):
        stream(capture(text.replace(old,new,1)))


@pytest.mark.parametrize('field,value',[
    ('raw_sha256','0'*64),('bytes',1),('startup_text','boot\n'),('synchronized',False),('reason','timeout'),
    ('checks',dict(passed=True,firmware_exit_code=False)),
])
def test_raw_integrity_is_required(field,value):
    serial=capture();serial[field]=value
    with pytest.raises(ValueError):
        stream(serial)


def test_unstable_calibration_cannot_resolve_a_long_interval():
    lines=capture()['text'].splitlines()
    parts=lines[-5].split()
    lines[-5]=' '.join('ticks=2000' if p.startswith('ticks=') else p for p in parts)
    result=stream(capture('\n'.join(lines)+'\n'))
    assert result['calibration_intervals_overlap'] is False and result['independently_long_intervals']==0
    assert len(result['samples'])==128 and result['nominal_outliers']>0


def test_reference_disagreement_is_retained_instead_of_discarded():
    lines=capture()['text'].splitlines()
    parts=lines[10].split()
    lines[10]=' '.join('ref=1' if p.startswith('ref=') else p for p in parts)
    result=stream(capture('\n'.join(lines)+'\n'))
    assert result['reference_disagreements']>0 and len(result['samples'])==128


def test_missing_or_duplicated_sample_cannot_pass():
    lines=capture()['text'].splitlines()
    lines[11]=lines[10]
    with pytest.raises(ValueError):
        stream(capture('\n'.join(lines)+'\n'))
    with pytest.raises(ValueError):
        stream(capture('\n'.join(lines[:-1])+'\n'))

"""Mutate the physical C0 capture; parser expectations stay source-defined.

Capture: f4c98e13-dd4a-4394-88fb-bfa49b00c13b, MC020093005RYN000804.
ELF:375507ddc27d5cfbd69584212b579a90e519280500b9e15f0d5b8c90ac383fb9.
"""
import base64
import copy
import hashlib
import json
from pathlib import Path
import pytest
from scripts.analyze_nvm_irq import analyze,compare,stream

def capture(text):
    raw=text.replace('\n','\r\n').encode()
    return dict(text=text,startup_text='',bytes=len(raw),raw_base64=base64.b64encode(raw).decode(),raw_sha256=hashlib.sha256(raw).hexdigest(),reason='complete',synchronized=True,checks=dict(passed=True,firmware_exit_code=0))

@pytest.fixture
def serial():return capture((Path(__file__).parent/'fixtures/nvmirq-c0.txt').read_text())

def test_complete_physical_trace_and_last_handler_field_are_compared(serial):
    actual=stream(serial);assert len(actual['rows'])==32
    assert compare(actual,actual)['fields_compared']==1536
    changed=copy.deepcopy(actual);changed['rows'][-1]['events'][-1]=(1,1,23)
    result=compare(actual,changed)
    assert result['field_mismatches']==1 and result['first_differences']==[dict(id=31,category='events',index=1,field=2,hardware=22,renode=23)]

@pytest.mark.parametrize('before,after',[
    ('DID=0x11060202','DID=0x11060102'),('id=0 array=0','id=1 array=0'),
    ('sequence=0 early=0','sequence=0 early=1'),('controls=0','controls=1'),
    ('irq-data ','irq-data 00'),('observations=0x0020','observations=0x001F'),
    ('data-recovery-restore-errors=0x0000','data-recovery-restore-errors=0x0001'),('PP:EXIT 0','PP:EXIT 1'),
])
def test_identity_matrix_and_data_controls_reject_after_raw_rehash(serial,before,after):
    with pytest.raises(ValueError):stream(capture(serial['text'].replace(before,after,1)))

@pytest.mark.parametrize('group,word,value',[
    (3,2*6+4,0),  # source W1C cannot silently erase latched NVIC pending
    (4,2*6+4,1),  # explicit pending clear must suppress stale delivery
    (5,2*6+4,0),  # disabling the source must retain the pending CPU request
    (6,3*6+5,1),  # masked source plus explicit pending clear: no early ISR
    (4,3*6+3,0),  # INTENCLR readback must mirror INTENSET
    (1,42+2,23),  # wrong handler vector
    (3,42,2),     # stale delivery sees the already-cleared peripheral flag
    (5,42+1,2),   # stale delivery sees the already-masked source
    (0,42+1,0),   # positive READY ISR must have READY enabled
    (0,45+2,22),  # unused handler slot cannot hide a second interrupt
    (7,6*6+5,3),  # spurious extra final interrupt
    (0,3*6,3),    # operation must still be busy at the early checkpoint
    (1,1*6+1,0),  # missing PROGE from busy PBC
    (1,4*6,1),    # ERROR must remain sticky through completion
])
def test_pending_mask_flag_and_handler_failures_cannot_hide_behind_completion(serial,group,word,value):
    lines=serial['text'].splitlines();index=3+2*group;offset=9+word*8
    lines[index]=lines[index][:offset]+f'{value:08X}'+lines[index][offset+8:]
    with pytest.raises(ValueError):stream(capture('\n'.join(lines)+'\n'))

def test_missing_group_raw_integrity_and_typed_exit(serial):
    lines=serial['text'].splitlines(True)
    with pytest.raises(ValueError):stream(capture(''.join(lines[:2]+lines[4:])))
    serial['checks']['firmware_exit_code']=False
    with pytest.raises(ValueError):stream(serial)
    serial['checks']['firmware_exit_code']=0;serial['raw_sha256']='0'*64
    with pytest.raises(ValueError):stream(serial)

@pytest.fixture
def paired(tmp_path,serial):
    elf=tmp_path/'test.elf';elf.write_bytes(b'test-image-binding')
    source=tmp_path/'test.c';source.write_text('test-source-binding')
    digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    pre=dict(probe_serial='test-probe',elf=dict(sha256=digest(elf)),source=dict(path=str(source),sha256=digest(source)))
    frozen=tmp_path/'frozen.json';frozen.write_text(json.dumps(pre))
    report=dict(plan=dict(target=dict(device='PIC32CM5164JH01048',serial='test-probe'),simulation=dict(board='ev29g58a',engine='renode',revision=2),comparison=dict(uart='normalized-bytes')),programmed_file=str(elf),firmware_sha256=digest(elf),simulation=dict(firmware_sha256=digest(elf),runner=dict(exit_code=0,diagnostics=dict(available=True)),coverage=dict(gaps=[]),serial=copy.deepcopy(serial)),serial=serial,comparison=dict(same_elf=True,uart_comparison=dict(equal=True)),hardware_status='passed',status='passed',debugger_disconnected=True,recovery_state=dict(state='idle',process_guard=dict(cleanup_verified_by='empty-kernel-job',observed_processes=0,stopped=True,active=False)))
    return tmp_path/'report.json',frozen,report

def test_pair_checks_frozen_image_complete_trace_and_cleanup(paired):
    path,frozen,report=paired;path.write_text(json.dumps(report))
    result=analyze(path,frozen)
    assert result['analysis_integrity_verified'] and result['protocol']['handler_entries']==52 and result['comparison']['field_mismatches']==0

@pytest.mark.parametrize('category,field,value',[
    ('target','serial','different-probe'),('simulation','revision',True),
    ('simulation','engine','qemu'),('comparison','uart','checks-only'),
    ('guard','cleanup_verified_by','process-name-search'),('guard','observed_processes',1),
    ('runner','exit_code',False),('runner','diagnostics',{'available':False}),
])
def test_changed_target_policy_and_incomplete_cleanup_cannot_pass(paired,category,field,value):
    path,frozen,report=paired
    target=report['plan'][category] if category in ('target','simulation','comparison') else report['recovery_state']['process_guard'] if category=='guard' else report['simulation']['runner']
    target[field]=value;path.write_text(json.dumps(report))
    with pytest.raises(ValueError):analyze(path,frozen)

"""Mutate the C0 physical trace collected before the model repair.

Capture28ff284f-2874-4cbb-bf2e-cd27bcd6a036, MC020093005RYN000804.
ELF54bdf397a2ac9c813d4be9b48978cb2fdc5757222f802908c157746eac105179.
"""
import base64
import copy
import hashlib
import json
from pathlib import Path
import struct
import pytest
from scripts.analyze_nvm_ecc_irq import analyze,compare,stream

def capture(text):
    raw=text.replace('\n','\r\n').encode()
    return dict(text=text,startup_text='',bytes=len(raw),raw_base64=base64.b64encode(raw).decode(),raw_sha256=hashlib.sha256(raw).hexdigest(),reason='complete',synchronized=True,checks=dict(passed=True,firmware_exit_code=0))

@pytest.fixture
def serial():return capture((Path(__file__).parent/'fixtures/nvmeccirq-c0.txt').read_text())

def test_complete_physical_matrix_and_both_final_field_types_are_compared(serial):
    parsed=stream(serial);assert len(parsed['rows'])==320 and len(parsed['counters'])==256
    assert sum(row['snapshots'][-1][4] for row in parsed['rows'])==1212
    assert compare(parsed,parsed)['fields_compared']==32256
    changed=copy.deepcopy(parsed);last=list(changed['rows'][-1]['snapshots'][-1]);last[-1]^=1;changed['rows'][-1]['snapshots'][-1]=tuple(last)
    count=list(changed['counters'][-1]);count[-1]=0;changed['counters'][-1]=tuple(count)
    result=compare(parsed,changed)
    assert result['field_mismatches']==2 and result['first_differences'][0]['id']==319 and result['first_differences'][1]['counter']==255

@pytest.mark.parametrize('before,after',[
    ('DID=0x11060202','DID=0x11060102'),('id=0 stimulus=0','id=1 stimulus=0'),
    ('stimulus=0 mask=0','stimulus=0 mask=1'),('controls=0 faults=0','controls=1 faults=0'),
    ('eccirq-data64 ','eccirq-data64 !'),('counter-reads=33152','counter-reads=33151'),
    ('recovered-faults=352','recovered-faults=351'),('PP:EXIT 0','PP:EXIT 1'),
])
def test_identity_completeness_and_aggregate_guards_reject_after_raw_rehash(serial,before,after):
    with pytest.raises(ValueError):stream(capture(serial['text'].replace(before,after,1)))

@pytest.mark.parametrize('group,stage,field,value',[
    (100,0,0,0x301),     # C0 nonzero-counter DED must not generate SERR
    (100,1,3,1),         # SERR-only mask must not pend on DERR alone
    (272,0,7,0x10023),   # capture-only SEC at positive pre-count has kind0
    (292,0,7,0x10023),   # injected SEC at positive pre-count has kind0 too
    (292,0,6,0),         # address still captures while SERR is suppressed
    (272,0,5,0),         # one SEC decrements2 to1
    (144,7,6,0),         # flag W1C retains capture-register values
    (1,7,0,0),           # READY is read-only
    (100,2,2,0),         # masked-no-source path retains its enable bits
    (255,7,4,0),         # accumulated interrupt count cannot disappear
    (31,2,11,23),        # wrong dedicated vector
    (31,2,10,0),         # ISR must see the actual five-source enable mask
    (319,7,8,0),         # final snapshot parity is independently checked
])
def test_counter_gating_capture_w1c_and_handler_state_cannot_hide_in_valid_packets(serial,group,stage,field,value):
    lines=serial['text'].splitlines();index=3+2*group
    words=list(struct.unpack('<96I',base64.b64decode(lines[index][14:],validate=True)))
    words[stage*12+field]=value
    lines[index]='eccirq-data64 '+base64.b64encode(struct.pack('<96I',*words)).decode()
    with pytest.raises(ValueError):stream(capture('\n'.join(lines)+'\n'))

@pytest.mark.parametrize('before,after',[
    ('initial=255 transitions=257','initial=254 transitions=257'),
    ('initial=255 transitions=257','initial=255 transitions=256'),
    ('initial=255 transitions=257 controls=0','initial=255 transitions=257 controls=1'),
    ('remaining=252 flags=1','remaining=251 flags=1'),
    ('remaining=252 flags=1','remaining=252 flags=257'),
    ('remaining=252 flags=1 faults=1','remaining=252 flags=1 faults=0'),
])
def test_every_counter_sequence_and_its_terminal_controls_are_required(serial,before,after):
    with pytest.raises(ValueError):stream(capture(serial['text'].replace(before,after,1)))

def test_missing_group_raw_integrity_and_typed_exit(serial):
    lines=serial['text'].splitlines(True)
    with pytest.raises(ValueError):stream(capture(''.join(lines[:2]+lines[4:])))
    serial['checks']['firmware_exit_code']=False
    with pytest.raises(ValueError):stream(serial)
    serial['checks']['firmware_exit_code']=0;serial['raw_sha256']='0'*64
    with pytest.raises(ValueError):stream(serial)

@pytest.fixture
def paired(tmp_path,serial):
    elf=tmp_path/'test.elf';elf.write_bytes(b'image-binding')
    source=tmp_path/'test.c';source.write_text('source-binding')
    digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    frozen=tmp_path/'frozen.json';frozen.write_text(json.dumps(dict(probe_serial='test-probe',elf=dict(sha256=digest(elf)),source=dict(path=str(source),sha256=digest(source)))))
    report=dict(plan=dict(target=dict(device='PIC32CM5164JH01048',serial='test-probe'),serial=dict(max_bytes=262144),simulation=dict(board='ev29g58a',engine='renode',revision=2),comparison=dict(uart='normalized-bytes')),programmed_file=str(elf),firmware_sha256=digest(elf),simulation=dict(firmware_sha256=digest(elf),runner=dict(exit_code=0,diagnostics=dict(available=True)),coverage=dict(gaps=[]),serial=copy.deepcopy(serial)),serial=serial,comparison=dict(same_elf=True,uart_comparison=dict(equal=True)),hardware_status='passed',status='passed',debugger_disconnected=True,recovery_state=dict(state='idle',process_guard=dict(cleanup_verified_by='empty-kernel-job',observed_processes=0,stopped=True,active=False)))
    return tmp_path/'report.json',frozen,report

def test_complete_same_elf_pair_and_owned_cleanup_are_bound(paired):
    path,frozen,report=paired;path.write_text(json.dumps(report));result=analyze(path,frozen)
    assert result['analysis_integrity_verified'] and result['protocol']['handler_entries']==1212 and result['comparison']['field_mismatches']==0

@pytest.mark.parametrize('category,field,value',[
    ('target','serial','different-probe'),('simulation','revision',True),('simulation','engine','qemu'),
    ('comparison','uart','checks-only'),('serial','max_bytes',65536),
    ('guard','cleanup_verified_by','name-search'),('guard','observed_processes',1),
    ('runner','exit_code',False),('runner','diagnostics',{'available':False}),
])
def test_wrong_target_policy_capture_limit_or_cleanup_rejects(paired,category,field,value):
    path,frozen,report=paired
    target=report['plan'][category] if category in ('target','simulation','comparison','serial') else report['recovery_state']['process_guard'] if category=='guard' else report['simulation']['runner']
    target[field]=value;path.write_text(json.dumps(report))
    with pytest.raises(ValueError):analyze(path,frozen)


@pytest.mark.parametrize('array',[None,True,2,'main ','other'])
def test_unreviewed_array_bindings_are_rejected(serial,array):
    with pytest.raises(ValueError):stream(serial,array=array)

def test_data_banner_or_array_metadata_cannot_masquerade_as_main(serial):
    with pytest.raises(ValueError):stream(serial,array='main')
    disguised=capture(serial['text'].replace('nvmeccirq:','nvmmainirq:'))
    with pytest.raises(ValueError):stream(disguised,array='main')
    data=stream(serial);wrong=copy.deepcopy(data);wrong['array']='main'
    with pytest.raises(ValueError):compare(data,wrong)

@pytest.fixture
def shared_pair(paired):
    path,frozen,report=paired;pre=json.loads(frozen.read_text());home=path.parent
    app=home/'nvmeccirq.c';app.write_text('wrapper source')
    header=home/'nvm_ecc_irq_probe.h';header.write_text('shared implementation')
    plan=home/'pp_device_plan.h';plan.write_text('exact identity')
    ref=lambda p:dict(path=str(p),sha256=hashlib.sha256(p.read_bytes()).hexdigest())
    pre.update(array='data',scratch_row=0x400C00,source=ref(app),source_inputs=[ref(p) for p in (app,header,plan)])
    frozen.write_text(json.dumps(pre));path.write_text(json.dumps(report))
    return path,frozen,report,header

def test_shared_source_and_exact_scratch_geometry_are_bound(shared_pair):
    path,frozen,report,header=shared_pair;result=analyze(path,frozen)
    assert result['array']=='data' and result['scratch_row']==0x400C00
    header.write_text('changed implementation')
    with pytest.raises(ValueError):analyze(path,frozen)

@pytest.mark.parametrize('change',['row','missing-header','duplicate-input','main-without-inputs'])
def test_incomplete_shared_source_binding_cannot_pass(shared_pair,change):
    path,frozen,report,header=shared_pair;pre=json.loads(frozen.read_text())
    if change=='row':pre['scratch_row']=0x7FF00
    elif change=='missing-header':
        other=header.with_name('other.h');other.write_text(header.read_text())
        pre['source_inputs'][1]['path']=str(other)
    elif change=='duplicate-input':pre['source_inputs'][1]=pre['source_inputs'][0]
    else:pre.update(array='main',scratch_row=0x7FF00);pre.pop('source_inputs')
    frozen.write_text(json.dumps(pre))
    with pytest.raises(ValueError):analyze(path,frozen)


@pytest.fixture
def main_serial():
    # Independent main holdout19fdd0f4-0077-41e8-84f9-71cf1dd2f180;
    # model29 still used its original main-array rules during this capture.
    return capture((Path(__file__).parent/'fixtures/nvmmainirq-c0.txt').read_text())

def test_independent_main_trace_is_bound_to_its_own_array(main_serial,serial):
    main=stream(main_serial,array='main');data=stream(serial)
    assert len(main['rows'])==320 and compare(main,main)['fields_compared']==32256
    assert main['rows'][-1]['snapshots'][-1][6]==0x7FF00
    with pytest.raises(ValueError):stream(main_serial)
    with pytest.raises(ValueError):compare(main,data)

@pytest.mark.parametrize('field,value',[(6,0x400C00),(7,0x10023),(11,23)])
def test_main_location_counter_kind_and_handler_cannot_reuse_data_evidence(main_serial,field,value):
    lines=main_serial['text'].splitlines();index=3+2*319
    words=list(struct.unpack('<96I',base64.b64decode(lines[index][14:],validate=True)));words[7*12+field]=value
    lines[index]='eccirq-data64 '+base64.b64encode(struct.pack('<96I',*words)).decode()
    with pytest.raises(ValueError):stream(capture('\n'.join(lines)+'\n'),array='main')

from collections import Counter,defaultdict
from copy import deepcopy
import json
import pytest
from tools.pp.nvm_row_fixture import prepare,validate,elf_row,ROWS,RESERVED_START
from scripts.analyze_nvm_history import schedule,stream
from tests.test_nvm_history import capture
from tests.test_nvm_row_fixture import Image


def plan(tmp_path):
    (tmp_path/'.pp').mkdir(exist_ok=True);(tmp_path/'src').mkdir(exist_ok=True)
    return prepare(tmp_path,interleave=True)


def paired_capture():
    old=capture()['text'].splitlines();indexed={}
    for line in old[10:-5]:
        fields=dict(p.split('=') for p in line.split()[1:])
        indexed[(int(fields['rep']),fields['state'],int(fields['gap']),fields['method'])]=line
    lines=old[:10]
    lines[3]+=' rows-initial-erased=0x1 row-plan=0x1'
    lines[8]=' ctrlb=0x00040084 row0=0x0007FE00 row1=0x0007FF00 interleave=0x1'
    for ident,rep,state,gap,method,row in schedule(True):
        parts=indexed[(rep,state,gap,method)].split()
        parts=[f'id={ident}' if p.startswith('id=') else p for p in parts]
        lines.append(' '.join(parts)+f' row={row}')
    return capture('\n'.join(lines+old[-5:])+'\n')


def test_schedule_pairs_same_conditions_and_balances_each_row_first():
    rows=list(schedule(True));assert len(rows)==96
    counts=Counter();first=defaultdict(Counter)
    for a,b in zip(rows[::2],rows[1::2]):
        assert b[0]==a[0]+1 and a[1:5]==b[1:5] and {a[5],b[5]}==set(ROWS)
        first[a[2:5]][a[5]]+=1
        for s in [a,b]:counts[s[2:]]+=1
    assert len(first)==24 and all(c=={ROWS[0]:1,ROWS[1]:1} for c in first.values())
    assert len(counts)==48 and set(counts.values())=={2}
    assert Counter(r[5] for r in rows)=={r:48 for r in ROWS}


@pytest.mark.parametrize('field,value',[
    ('scratch_rows',[ROWS[1],ROWS[0]]),('scratch_rows',[ROWS[0],ROWS[0]]),
    ('scratch_rows',[ROWS[0],0x7FD00]),('repeats',4),('observations_per_row',96),
    ('schedule','blocked by row'),('scratch_row',ROWS[1]),
])
def test_changed_row_set_repeat_count_or_order_is_not_reviewed(tmp_path,field,value):
    p=plan(tmp_path);p[field]=value
    with pytest.raises(ValueError):validate(p)


def test_strict_stream_separates_rows_and_keeps_all_original_timing_checks(tmp_path):
    p=plan(tmp_path);s=paired_capture();result=stream(s,row_plan=p)
    assert len(result['samples'])==96 and len(result['row_pairs'])==48
    assert set(result['by_row'])=={'0x0007FE00','0x0007FF00'}
    assert all(v['target_erases']==48 and v['nominal_outliers']==0 for v in result['by_row'].values())
    assert all(v['last_minus_neighbor_cycles']==0 for v in result['row_pairs'])
    with pytest.raises(ValueError):stream(s)
    with pytest.raises(ValueError):stream(s,row_plan={**p,'schema':'pp-nvm-row-plan/1'})
    lines=s['text'].splitlines();parts=lines[10].split();parts=['sys=30000' if x.startswith('sys=') else 'outside-nominal=1' if x.startswith('outside-nominal=') else x for x in parts];lines[10]=' '.join(parts)
    changed=stream(capture('\n'.join(lines)+'\n'),row_plan=p)
    assert changed['nominal_outliers']==1 and changed['reference_disagreements']==1
    assert sum(v['nominal_outliers'] for v in changed['by_row'].values())==1


@pytest.mark.parametrize('old,new',[
    ('rows-initial-erased=0x1','rows-initial-erased=0x0'),('row-plan=0x1','row-plan=0x0'),
    ('interleave=0x1','interleave=0x0'),('row1=0x0007FF00','row1=0x0007FE00'),
    ('row=523776','row=524032'),('outside-nominal=0','outside-nominal=1'),
])
def test_missing_two_row_preconditions_or_forged_schedule_cannot_pass(tmp_path,old,new):
    p=plan(tmp_path);s=paired_capture();assert old in s['text']
    with pytest.raises(ValueError):stream(capture(s['text'].replace(old,new,1)),row_plan=p)


def test_elf_freeze_requires_the_full_ordered_row_manifest(tmp_path):
    p=plan(tmp_path);image=Image(ROWS[0])
    image.symbols[0].name='pp_nvm_history_rows';image.symbols[0]['st_size']=8
    image.section['sh_size']=8;image.section.raw=b''.join(r.to_bytes(4,'little') for r in ROWS)
    assert elf_row(image,p)['scratch_rows']==list(ROWS)
    image.section.raw=image.section.raw[:4]*2
    with pytest.raises(ValueError,match='compiled row'):elf_row(image,p)


def test_complete_acquisition_requires_interleaved_freeze_and_reports_each_row(tmp_path):
    from tests.test_nvm_acquisition import acquisition_pair,gated,NONCE
    from scripts.analyze_nvm_acquisition import analyze
    n,f,reports=acquisition_pair(tmp_path);p=plan(tmp_path)
    frozen=json.loads(f.read_text());frozen.update(nvm_row_plan=p,scratch_row=ROWS[0],scratch_rows=list(ROWS),
        reserved_start=RESERVED_START,reserved_bytes=512,linked_rom_length=RESERVED_START,initial_erased_required=True)
    frozen['matrix'].update(rows=list(ROWS),repeats=2,observations_per_row=48,row_schedule=p['schedule'])
    frozen['guards'].update(WP_bounded_to_selected_main_rows=True,initial_row_erased_before_commands=True,
        linker_reserves_both_rows=True,balanced_row_interleaving=True,both_rows_erased_and_readback_at_cleanup=True)
    f.write_text(json.dumps(frozen))
    for path in reports:
        child=json.loads(path.read_text());nonce=child['acquisition']['nonce']
        serial=capture(gated(paired_capture()['text'])['text'].replace(NONCE,nonce))
        child['serial'].update(serial);child['simulation']['serial'].update(deepcopy(serial));path.write_text(json.dumps(child))
    result=analyze(n,f)
    assert result['diagnostic']=='nvminterleaverelease' and result['scratch_rows']==list(ROWS)
    assert all(v['target_erases']==48 for mode in result['by_row_and_acquisition'].values() for engine in mode.values() for v in engine.values())
    for key in ['balanced_row_interleaving','both_rows_erased_and_readback_at_cleanup']:
        changed=deepcopy(frozen);changed['guards'][key]=False;f.write_text(json.dumps(changed))
        with pytest.raises(ValueError,match='frozen target'):analyze(n,f)

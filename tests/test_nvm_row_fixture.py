from copy import deepcopy
import json
import pytest
from tools.pp.nvm_row_fixture import prepare, validate, elf_row, ROWS, RESERVED_START
from scripts.analyze_nvm_history import stream
from tests.test_nvm_history import capture


def plan(tmp_path, row=ROWS[0]):
    (tmp_path/'.pp').mkdir(exist_ok=True)
    (tmp_path/'src').mkdir(exist_ok=True)
    return prepare(tmp_path,row)


@pytest.mark.parametrize('row',ROWS)
def test_explicit_row_plan_and_header_are_identical_and_portable(tmp_path,row):
    p=plan(tmp_path,row)
    assert validate(p)==json.loads((tmp_path/'.pp/nvm-row.json').read_text())
    assert f'0x{row:08X}U' in (tmp_path/'src/pp_nvm_row_plan.h').read_text()
    assert p['reserved_start']+p['reserved_bytes']==p['flash_size']
    assert row//(p['flash_size']//16)==p['lock_region']


@pytest.mark.parametrize('key,value',[
    ('scratch_row',0x7FD00),('scratch_row',0x7FE01),('scratch_row',True),
    ('scratch_row',0x400000),('scratch_row',0x804000),('flash_size',0x40000),
    ('reserved_start',0x7FF00),('row_bytes',64),('revision',1),
    ('initial_erased_required',False),('initial_erased_required',1),
    ('commands',['ER2','WP4','PBC44','LR40']),('lock_region',14),
])
def test_unreviewed_address_geometry_identity_or_lock_command_is_refused(tmp_path,key,value):
    p=plan(tmp_path);p[key]=value
    with pytest.raises(ValueError,match='Unreviewed'):validate(p)


def row_capture(row):
    return capture(capture()['text'].replace('row=0x0007FF00',f'row=0x{row:08X}').replace(
        'ecc-disabled=0x0','ecc-disabled=0x0 row-initial-erased=0x1 row-plan=0x1'))


@pytest.mark.parametrize('row',ROWS)
def test_explicit_parser_preserves_original_windows_and_requires_erased_and_exact_row(tmp_path,row):
    p=plan(tmp_path,row);raw=row_capture(row)
    checked=stream(raw,row_plan=p)
    old=stream(capture())
    assert checked['samples']==old['samples'] and checked['groups']==old['groups']
    with pytest.raises(ValueError):stream(raw)
    for before,after in [('row-initial-erased=0x1','row-initial-erased=0x0'),
                         ('row-plan=0x1','row-plan=0x0'),(f'row=0x{row:08X}','row=0x0007FD00')]:
        with pytest.raises(ValueError):stream(capture(raw['text'].replace(before,after)),row_plan=p)


class Symbol(dict):
    def __init__(self,name,**kw): super().__init__(**kw);self.name=name


class Section(dict):
    def data(self): return self.raw
    def iter_symbols(self): return iter(self.symbols)


class Image:
    def __init__(self,row):
        self.symbols=[Symbol('pp_nvm_history_row',st_size=4,st_shndx=1,st_value=0x20000000),
                      Symbol('ROM_LENGTH',st_shndx='SHN_ABS',st_value=RESERVED_START),
                      Symbol('ROM_ORIGIN',st_shndx='SHN_ABS',st_value=0)]
        self.table=Section();self.table.symbols=self.symbols
        self.section=Section(sh_addr=0x20000000,sh_size=4);self.section.raw=row.to_bytes(4,'little')
        self.segments=[dict(p_type='PT_LOAD',p_paddr=0,p_filesz=0x3000)]
    def get_section_by_name(self,_): return self.table
    def get_section(self,_): return self.section
    def iter_segments(self): return iter(self.segments)


@pytest.mark.parametrize('row',ROWS)
def test_elf_selector_is_independent_of_plan_and_both_rows_are_linker_excluded(tmp_path,row):
    p=plan(tmp_path,row);i=Image(row)
    assert elf_row(i,p)['scratch_row']==row
    i.section.raw=(ROWS[0] if row==ROWS[1] else ROWS[1]).to_bytes(4,'little')
    with pytest.raises(ValueError,match='compiled row'):elf_row(i,p)


@pytest.mark.parametrize('change',['length','origin','overlap','short','outside','selector-size'])
def test_missing_reservation_or_invalid_selector_cannot_freeze(tmp_path,change):
    p=plan(tmp_path);i=Image(p['scratch_row'])
    if change=='length':i.symbols[1]['st_value']=0x80000
    if change=='origin':i.symbols[2]['st_value']=1
    if change=='overlap':i.segments[0]['p_filesz']=RESERVED_START+1
    if change=='short':i.section.raw=b'bad'
    if change=='outside':i.symbols[0]['st_value']+=4
    if change=='selector-size':i.symbols[0]['st_size']=8
    with pytest.raises(ValueError):elf_row(i,p)


def test_full_acquisition_parser_requires_matching_frozen_row_guards(tmp_path):
    from tests.test_nvm_acquisition import acquisition_pair
    from scripts.analyze_nvm_acquisition import analyze
    n,f,reports=acquisition_pair(tmp_path)
    p=plan(tmp_path)
    frozen=json.loads(f.read_text());frozen.update(nvm_row_plan=p,scratch_row=p['scratch_row'],
        reserved_start=RESERVED_START,reserved_bytes=512,linked_rom_length=RESERVED_START,initial_erased_required=True)
    frozen['guards'].update(WP_bounded_to_selected_main_row=True,initial_row_erased_before_commands=True,linker_reserves_both_rows=True)
    f.write_text(json.dumps(frozen))
    for path in reports:
        report=json.loads(path.read_text())
        for serial in [report['serial'],report['simulation']['serial']]:
            text=serial['text'].replace('row=0x0007FF00','row=0x0007FE00').replace(
                'ecc-disabled=0x0','ecc-disabled=0x0 row-initial-erased=0x1 row-plan=0x1')
            serial.update(capture(text))
        path.write_text(json.dumps(report))
    result=analyze(n,f)
    assert result['diagnostic']=='nvmrowrelease' and result['scratch_row']==ROWS[0]
    assert result['nominal_agreement']
    for key in ['WP_bounded_to_selected_main_row','initial_row_erased_before_commands','linker_reserves_both_rows']:
        altered=deepcopy(frozen);altered['guards'][key]=False;f.write_text(json.dumps(altered))
        with pytest.raises(ValueError,match='frozen target'):analyze(n,f)

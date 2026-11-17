"""Immutable source/image snapshots for prepared saved-acquisition fixtures.

Snapshot/pointer creation and validation perform no physical probe operations.
The mutable pointer is excluded from the immutable archive to avoid hash cycles.
"""
import datetime,hashlib,importlib.util,json,os,re,subprocess,uuid,zipfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
SCHEMA='pp-qualification-freeze/1'
POINTER='.pp/qualification-freeze.json'
FOLDER='.pp/qualification-freezes'

def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def read(path,limit=1024*1024):
    if Path(path).stat().st_size>limit:raise ValueError('Qualification freeze exceeds its size limit')
    return json.loads(Path(path).read_text(encoding='utf-8'))
def contained(root,relative):
    if not isinstance(relative,str) or not relative or Path(relative).is_absolute():raise ValueError('Freeze inputs must be relative paths')
    path=(root/relative).resolve()
    if not path.is_relative_to(root.resolve()):raise ValueError('Freeze input escapes its root')
    return path
def write(path,value,mode='x'):
    with Path(path).open(mode,encoding='utf-8',newline='\n') as stream:json.dump(value,stream,indent=1);stream.write('\n')
def workspace_files(root):
    for path in sorted(root.rglob('*')):
        rel=path.relative_to(root).as_posix();parts=path.relative_to(root).parts
        if (not path.is_file() or any(p in {'build','__pycache__','.git','node_modules'} for p in parts) or
            rel==POINTER or rel.startswith((POINTER+'.','.pp/runs/',FOLDER+'/')) or path.suffix=='.log' or path.name.endswith('-disassembly.txt')):continue
        contained(root,rel)
        yield rel
def source_files(root):
    files=['tools/pp/qualification_freeze.py','scripts/freeze_firmware_acquisition.py',
        'scripts/run_hardware_recovery_test.py','scripts/prepare_firmware_acquisition_fixture.py',
        'scripts/prepare_firmware_peripheral_fixture.py',
        'scripts/analyze_ccl_logic.py',
        'scripts/analyze_ccl_registers.py',
        'scripts/analyze_ccl_link.py',
        'scripts/analyze_ccl_ac.py',
        'scripts/analyze_ccl_tcc.py',
        'scripts/analyze_ccl_serial.py',
        'vscode/src/agent/firmware.ts','vscode/src/agent/firmware-freeze.ts','vscode/src/agent/firmware-acquisition.ts',
        'vscode/out/agent/firmware.js','vscode/out/agent/firmware-freeze.js','vscode/out/agent/firmware-acquisition.js',
        'vscode/src/agent/debugger.ts','vscode/out/agent/debugger.js','vscode/src/agent/serial-capture.ts',
        'vscode/out/agent/serial-capture.js','vscode/hardware-worker/firmware_simulation.py',
        'vscode/hardware-worker/serial_capture.py','vscode/test/firmware-peripheral-suite.js',
        'tools/pp/runner.py','models/registry.json']
    files += [p.relative_to(root).as_posix() for pattern in ['*.py','models/*.cs'] for p in (root/'tools/pp_renode').glob(pattern)]
    for directory in ['vscode/src','vscode/out','vscode/hardware-worker','tools/pp']:
        files += [p.relative_to(root).as_posix() for p in (root/directory).rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.suffix in {'.ts','.js','.py','.json','.ps1','.java','.class','.cs'}]
    files += [p.relative_to(root).as_posix() for p in (root/'profiles').glob('*.json')]
    files += [p for p in ['tools/store.py','tools/model_registry.py','tools/__init__.py'] if (root/p).is_file()]
    return sorted(set(files))
def plan_simulation(config,root):
    spec=importlib.util.spec_from_file_location('qualification_simulation',root/'vscode/hardware-worker/firmware_simulation.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module.plan(config)
def nvm_history_profile(elf,command,row_plan=None):
    from elftools.elf.elffile import ELFFile
    with elf.open('rb') as stream:
        image=ELFFile(stream)
        functions={s.name:int(s['st_value'])&~1 for s in image.get_section_by_name('.symtab').iter_symbols() if s['st_info']['type']=='STT_FUNC' and 0x20000000<=(int(s['st_value'])&~1)<0x20010000}
        end=max(int(s['p_paddr'])+int(s['p_filesz']) for s in image.iter_segments() if s['p_type']=='PT_LOAD' and s['p_filesz'] and s['p_paddr']<0x80000)
        row_metadata={}
        if row_plan is not None:
            from .nvm_row_fixture import elf_row
            row_metadata=elf_row(image,row_plan)
    if end>=0x7FF00 or not {'timed','counter','ref_counter','NVMCTRL_Handler','HardFault_Handler'}<=set(functions):raise ValueError('NVM scratch geometry/RAM routines are unconfirmed')
    cross=[arg[6:] for arg in command if arg.startswith('CROSS=')]
    if len(cross)!=1:raise ValueError('A reviewed compiler prefix is required for NVM RAM-call validation')
    dump=subprocess.check_output([cross[0]+'objdump','-d',str(elf)],text=True,timeout=30)
    calls=[]
    for line in dump.splitlines():
        m=re.match(r'^\s*([0-9a-f]+):.*?\s(?:bl|blx)\s+(\S+)',line)
        if m and 0x20000000<=int(m[1],16)<0x20010000:
            if not re.fullmatch('[0-9a-f]+',m[2]) or not 0x20000000<=int(m[2],16)<0x20010000:raise ValueError('NVM busy-time call leaves RAM')
            calls.append(dict(at=m[1],target=m[2]))
    result=dict(scratch_row=0x7FF00,flash_loaded_end=end,functions=functions,ram_direct_calls=calls,
        all_RAM_direct_calls_remain_in_RAM=True,
        guards=dict(commands=['ER2','WP4','PBC44'],full_DID_and_geometry=True,row_lock_read_only=True,
            ER_exact_row_base=True,WP_bounded_to_last_main_row=True,uart_deferred_until_collection_complete=True,
            clock0_unchanged=True,no_oscillator_register_writes=True,never_security_lock_UserRow_fuse=True,
            timeout_and_hardfault_remain_in_RAM=True,final_erase_readback_and_ctrlb_vector_irq_clock_restore=True,
            timers_disabled_and_synchronized_before_reset=True),
        reference=dict(source='OSCULP32K',generator=1,timer_pair=[2,3],cpu_source='OSC48M',cpu_clock_changes=False,
            calibration_cycles=2400000,before_and_after=True),
        matrix=dict(observations=96,repeats=4,states=['blank','ffpage','sparse','zeroword','zeropage','zerorow'],
            gap_cycles=[0,240000],methods=['poll','irq'],preparation_erases_also_recorded=96))
    if row_plan is not None:
        result.update(row_metadata,nvm_row_plan=row_plan)
        result['guards'].pop('WP_bounded_to_last_main_row')
        result['guards'].update(WP_bounded_to_selected_main_row=True,initial_row_erased_before_commands=True,
                                linker_reserves_both_rows=True)
        from .nvm_row_fixture import interleaved
        if interleaved(row_plan):
            result['guards'].pop('WP_bounded_to_selected_main_row')
            result['guards'].update(WP_bounded_to_selected_main_rows=True,balanced_row_interleaving=True,
                                    both_rows_erased_and_readback_at_cleanup=True)
            result['matrix'].update(repeats=2,rows=row_plan['scratch_rows'],observations_per_row=48,
                                    row_schedule=row_plan['schedule'])
    return result

def create(workspace,*,root=ROOT,protected_processes=None,protected_endpoints=None,planner=plan_simulation):
    workspace=Path(workspace).resolve();root=Path(root).resolve();fixture=read(workspace/'fixture.json')
    marker=workspace.parent/'PP-HARDWARE-FIXTURE'
    generic=fixture.get('qualification_freeze_profile')=='peripheral-suite/1'
    if (not marker.is_file() or marker.read_text().strip()!='isolated firmware board acceptance' or
        fixture.get('scenario')!='peripheral-matrix' or not (fixture.get('acquisition_acceptance') is True or generic)):raise ValueError('Use a prepared isolated acquisition/peripheral fixture')
    suite=read(contained(workspace,fixture['matrix']));programs={};policies=[];runtime=None;model=None
    for case in suite['cases']:
        recipe=read(contained(workspace,case['config_path']))
        if recipe.get('qualification_freeze')!=POINTER:raise ValueError('Regenerate this fixture with the qualification-freeze recipe field')
        if recipe['target']['device']!=fixture['device'] or recipe['target']['serial']!=fixture['serial']:raise ValueError('Frozen recipe target mismatch')
        if generic and (recipe['simulation'].get('board')!=fixture['board'] or recipe['simulation'].get('revision')!=fixture['silicon_revision']):raise ValueError('Frozen peripheral board/revision mismatch')
        program=contained(workspace,recipe['program']);programs[recipe['program']]=sha(program)
        planned=planner({**recipe['simulation'],'device':fixture['device']},root)
        if not planned.get('runtime'):raise ValueError('A verified simulator runtime is required before freezing')
        if runtime is not None and runtime!=planned['runtime']:raise ValueError('All frozen acquisition cases must share a runtime')
        runtime=planned['runtime'];model=planned['coverage']['model_version'];policies.append(recipe.get('acquisition',{}).get('debugger','paired-default'))
    elf=contained(workspace,fixture['program'])
    if programs.get(fixture['program'])!=fixture.get('prepared_firmware_sha256'):raise ValueError('Prepared image changed; prepare a new reviewed fixture')
    if generic and (not programs or fixture.get('prepared_program_sha256')!=programs):raise ValueError('Prepared peripheral images changed')
    selected=list(workspace_files(workspace));sources=source_files(root)
    for p in [f"devices/{fixture['device'].lower()}.json",f"tools/pp_web/boards/{fixture['board']}/board.json"]:
        if contained(root,p).is_file():sources.append(p)
    if generic:
        for p in [f"acceptance/selftests/{fixture['board']}.json",f"tools/pp_web/boards/{fixture['board']}/mode-plan.json",f"tools/pp_web/boards/{fixture['board']}/qualification.json"]:
            if contained(root,p).is_file():sources.append(p)
    sources=sorted(set(sources))
    inputs={p:sha(contained(workspace,p)) for p in selected};source_hashes={p:sha(contained(root,p)) for p in sources}
    folder=workspace/FOLDER;folder.mkdir(parents=True,exist_ok=True);token=uuid.uuid4().hex
    snapshot=folder/(token+'.json');archive=folder/(token+'.zip')
    record=dict(schema=SCHEMA,board=fixture['board'],device=fixture['device'],revision=fixture['silicon_revision'],probe_serial=fixture['serial'],
        workspace=str(workspace),repository_root=str(root),program_sha256=programs,workspace_sha256=inputs,source_sha256=source_hashes,
        elf=dict(path=str(elf),sha256=sha(elf)),runtime=runtime,model_version=model,protected_processes=protected_processes or [],
        protected_endpoints=protected_endpoints or [],acquisition_order=policies)
    if fixture.get('acquisition_app') in ('nvmrelease','nvmrowrelease','nvminterleaverelease'):
        if (fixture['board'],fixture['device'],fixture['silicon_revision'])!=('ev29g58a','PIC32CM5164JH01048',2):raise ValueError('NVM history is reviewed only for exact C0')
        row_plan=None
        if fixture['acquisition_app'] in ('nvmrowrelease','nvminterleaverelease'):
            from .nvm_row_fixture import validate,interleaved
            row_plan=validate(read(workspace/'.pp/nvm-row.json'))
            if fixture.get('nvm_row_plan')!=row_plan:raise ValueError('NVM fixture row plan changed')
            if interleaved(row_plan)!=(fixture['acquisition_app']=='nvminterleaverelease'):raise ValueError('NVM application/row schedule mismatch')
        record.update(nvm_history_profile(elf,fixture['build_command'],row_plan))
    with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED) as z:
        for p in selected:z.write(contained(workspace,p),'workspace/'+p)
        for p in programs:z.write(contained(workspace,p),'workspace/'+p)
        for p in sources:z.write(contained(root,p),'source/'+p)
    record['archive']=dict(path=str(archive),sha256=sha(archive))
    record['created_utc']=datetime.datetime.now(datetime.timezone.utc).isoformat()
    # Recheck every captured input after archive creation; never publish a mixed snapshot.
    for p,digest in inputs.items():
        if sha(contained(workspace,p))!=digest:raise ValueError('Workspace changed during freeze')
    for p,digest in source_hashes.items():
        if sha(contained(root,p))!=digest:raise ValueError('Implementation changed during freeze')
    for p,digest in programs.items():
        if sha(contained(workspace,p))!=digest:raise ValueError('ELF changed during freeze')
    write(snapshot,record)
    pointer=dict(schema=SCHEMA,snapshot_path=snapshot.relative_to(workspace).as_posix(),snapshot_sha256=sha(snapshot))
    target=workspace/POINTER;temp=target.with_name(target.name+'.'+token+'.tmp');write(temp,pointer);os.replace(temp,target)
    return verify(workspace,root=root)

def verify(workspace,*,root=ROOT):
    workspace=Path(workspace).resolve();root=Path(root).resolve();pointer=read(workspace/POINTER,8192)
    if pointer.get('schema')!=SCHEMA:raise ValueError('Unsupported qualification-freeze pointer')
    path=contained(workspace,pointer['snapshot_path'])
    if not path.is_relative_to(workspace/FOLDER) or sha(path)!=pointer.get('snapshot_sha256'):raise ValueError('Qualification snapshot changed')
    record=read(path)
    if record.get('schema')!=SCHEMA or Path(record['workspace']).resolve()!=workspace or Path(record['repository_root']).resolve()!=root:raise ValueError('Qualification freeze belongs to another workspace/source checkout')
    instant=datetime.datetime.fromisoformat(record['created_utc']).timestamp()
    if instant>datetime.datetime.now(datetime.timezone.utc).timestamp():raise ValueError('Qualification snapshot is in the future')
    for prefix,folder,mapping in [('Workspace',workspace,record['workspace_sha256']),('Implementation',root,record['source_sha256']),('ELF',workspace,record['program_sha256'])]:
        if not mapping:raise ValueError('Empty qualification input map')
        for name,digest in mapping.items():
            if sha(contained(folder,name))!=digest:raise ValueError(prefix+' changed after freeze: '+name)
    runtime=record['runtime']
    if sha(runtime['binary'])!=runtime['sha256']:raise ValueError('Simulator executable changed after freeze')
    if runtime.get('native_core') and sha(runtime['native_core']['path'])!=runtime['native_core']['sha256']:raise ValueError('Simulator native core changed after freeze')
    archive=Path(record['archive']['path']).resolve()
    if not archive.is_relative_to(workspace/FOLDER) or sha(archive)!=record['archive']['sha256']:raise ValueError('Qualification archive changed')
    with zipfile.ZipFile(archive) as z:
        for prefix,mapping in [('workspace/',{**record['workspace_sha256'],**record['program_sha256']}),('source/',record['source_sha256'])]:
            for name,digest in mapping.items():
                if hashlib.sha256(z.read(prefix+name)).hexdigest()!=digest:raise ValueError('Qualification archive input mismatch')
    return dict(schema=SCHEMA,pointer_path=str(workspace/POINTER),pointer_sha256=sha(workspace/POINTER),snapshot_path=str(path),snapshot_sha256=sha(path),
        created_utc=record['created_utc'],board=record['board'],device=record['device'],revision=record['revision'],probe_serial=record['probe_serial'],
        program_sha256=record['program_sha256'],runtime=record['runtime'],model_version=record['model_version'])

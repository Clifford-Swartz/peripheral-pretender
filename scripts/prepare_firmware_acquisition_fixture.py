"""Save attached/released UART challenge recipes for the reviewed C0 board.

Preparation builds an image but never accesses a physical probe. Both recipes
use the production firmware suite; no special native execution controller.
"""
import argparse,hashlib,json,os,subprocess,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('workspace',type=Path);ap.add_argument('--board',required=True)
    ap.add_argument('--serial',required=True);ap.add_argument('--revision',required=True,type=int)
    ap.add_argument('--packs-dir',type=Path)
    ap.add_argument('--app',choices=['releaseprobe','nvmrelease','nvmrowrelease','nvminterleaverelease'],default='releaseprobe')
    ap.add_argument('--scratch-row',type=lambda v:int(v,0),choices=[0x7FE00,0x7FF00],
                    help='explicit reviewed row; required only for nvmrowrelease')
    ap.add_argument('--first-acquisition',choices=['attached','released'],default='attached')
    ap.add_argument('--repeats',type=int,choices=range(1,5),default=1,
                    help='pairs per policy, with alternating acquisition order')
    a=ap.parse_args()
    if (a.app=='nvmrowrelease') != (a.scratch_row is not None):ap.error('Use --scratch-row only with nvmrowrelease, and always select it explicitly')
    command=[sys.executable,str(ROOT/'scripts/prepare_firmware_release_fixture.py'),str(a.workspace),
             '--board',a.board,'--serial',a.serial,'--revision',str(a.revision)]
    if a.packs_dir:command+=['--packs-dir',str(a.packs_dir)]
    subprocess.run(command,check=True)
    work=a.workspace.resolve();fixture=json.loads((work/'fixture.json').read_text())
    (work/'.pp').mkdir(exist_ok=True)
    nvm=a.app in ('nvmrelease','nvmrowrelease','nvminterleaverelease')
    if nvm:
        fixture['release_probe_control']=dict(program=fixture['program'],sha256=fixture['release_probe_sha256'])
        fixture['program']=f"build/{fixture['target']}/{a.app}.elf"
        fixture['build_command']=['APP='+a.app if x=='APP=releaseprobe' else x for x in fixture['build_command']]
        if a.app in ('nvmrowrelease','nvminterleaverelease'):
            sys.path.insert(0,str(ROOT))
            from tools.pp.nvm_row_fixture import prepare
            fixture['nvm_row_plan']=prepare(work,a.scratch_row,interleave=a.app=='nvminterleaverelease')
            fixture['build_command'].append('BOARD_LDFLAGS=-Wl,--defsym=ROM_LENGTH=0x7FE00')
        env=os.environ.copy()
        for k,v in fixture['build_environment'].items():env[k]=v.replace('${env:PATH}',env.get('PATH',''))
        # Also retain the default ungated control for load-image comparison.
        for app in (['nvminterleavehist','nvminterleaverelease'] if a.app=='nvminterleaverelease' else ['nvmrowhist','nvmrowrelease'] if a.app=='nvmrowrelease' else ['nvmhist','nvmrelease']):
            cmd=['APP='+app if x=='APP='+a.app else x for x in fixture['build_command']]
            result=subprocess.run(cmd,cwd=work,env=env,capture_output=True,timeout=180)
            (work/(app+'-build.log')).write_bytes(result.stdout+result.stderr)
            if result.returncode:raise RuntimeError('Acquisition build failed: '+app)
    fixture['prepared_firmware_sha256']=hashlib.sha256((work/fixture['program']).read_bytes()).hexdigest()
    task_label='PP peripheral acquisition build'
    tasks=json.loads((work/'.vscode/tasks.json').read_text());tasks['tasks'][0].update(label=task_label,command=fixture['build_command'][0],args=fixture['build_command'][1:])
    tasks['tasks'].append(dict(label='PP qualification freeze',type='process',command=sys.executable,
        args=[str(ROOT/'scripts/freeze_firmware_acquisition.py'),str(work)],options=dict(cwd='${workspaceFolder}'),problemMatcher=[]))
    (work/'.vscode/tasks.json').write_text(json.dumps(tasks,indent=2)+'\n')
    launch=json.loads((work/'.vscode/launch.json').read_text());launch['configurations'][0].update(preLaunchTask=task_label,program='${workspaceFolder}/'+fixture['program'])
    (work/'.vscode/launch.json').write_text(json.dumps(launch,indent=2)+'\n')
    serial=fixture['release_serial'];prefix='release-echo nonce='
    if nvm:
        prefix='nvmrelease-echo nonce='
        serial=dict(usb_serial=a.serial,baud=115200,timeout_ms=60000,max_bytes=65536,
            start_line='PP nvmhist: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)',
            completion_line='PP:EXIT 0',forbidden_lines=[],expected_lines=[
                'PP nvmhist: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)',
                fixture['identity_plan']['expected_line'],' challenge-errors=0x00 uart-errors=0x00 systick-restored=0x1',
                ' data-status-control-errors=0x0000 commands-not-busy=0x0000 observations=0x0060',
                'nvmhist: 96 row-state observations complete; nominal agreement not checked'])
    cases=[]
    first=[a.first_acquisition,'released' if a.first_acquisition=='attached' else 'attached']
    order=[(rep,mode) for rep in range(a.repeats) for mode in (first if rep%2==0 else first[::-1])]
    for rep,mode in order:
        recipe=dict(version=1,build_task=task_label,program=fixture['program'],
            qualification_freeze='.pp/qualification-freeze.json',
            target={k:launch['configurations'][0][k] for k in ['device','tool','serial','interface']},
            serial=serial,simulation=dict(board=a.board,engine='renode',revision=a.revision,
                timeout_ms=serial['timeout_ms'],required_features=['firmware']),
            acquisition=dict(debugger=mode,echo_prefix=prefix,delay_ms=200,simulation_delay_ms=10))
        suffix='' if rep==0 else '-'+str(rep+1)
        name=f'.pp/acquisition-{mode}{suffix}.json';(work/name).write_text(json.dumps(recipe,indent=2)+'\n')
        ident=(a.app+'-' if nvm else 'release-')+mode+suffix
        scope=('96 paired interleaved ER history observations, 48 per reserved row, balanced per-condition row order; both initially erased required' if a.app=='nvminterleaverelease' else f'96 buffered ER history observations at reviewed reserved row 0x{a.scratch_row:08X}; initially erased required' if a.app=='nvmrowrelease' else '96 buffered last-row ER history observations with separate-clock controls and unchanged timing windows' if nvm else 'Fresh UART challenge/progress, no NVM commands')
        cases.append(dict(id=ident,peripheral='NVMCTRL' if nvm else 'DEBUG',scope=scope+f'; {mode} PP-owned debugger. No core-debug-state claim.',config_path=name))
    suite=dict(version=1,board=a.board,device=fixture['device'],serial=a.serial,engine='renode',cases=cases,gaps=[])
    (work/'.pp/peripheral-suite.json').write_text(json.dumps(suite,indent=2)+'\n')
    fixture.update(scenario='peripheral-matrix',matrix='.pp/peripheral-suite.json',acquisition_acceptance=True,acquisition_app=a.app,acquisition_repeats=a.repeats,qualification_freeze_required=True)
    (work/'fixture.json').write_text(json.dumps(fixture,indent=2)+'\n')
    (work/'README.md').write_text('# Saved UART acquisition acceptance\n\n'
        'Before planning or running, use scripts/freeze_firmware_acquisition.py on this workspace. It performs no probe operations.\n'
        'Use firmware_suite_plan / firmware_suite_verify on .pp/peripheral-suite.json, or the native peripherals acceptance suite.\n'
        'Each recipe rebuilds once and runs the same snapshot on Renode and the exact physical target.\n'
        'The released recipe transmits its fresh challenge only after verified PP-owned debugger release.\n'
        'The selected application is '+a.app+'. Its saved scopes and firmware guards remain authoritative.\n'
        'Probe absence, cleared core debug, full electrical behavior and NVM timing conformance are not qualified.\n')
    print(work/'.pp/peripheral-suite.json')
if __name__=='__main__':main()

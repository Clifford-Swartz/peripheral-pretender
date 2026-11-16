"""Read-only setup check for a qualification checkout on another computer.

python scripts/check_qualification_setup.py --board ev29g58a --revision 2 --code PATH
This does not discover/program probes, install software, or read provider credentials.
"""
from __future__ import annotations
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
SOURCE_FILES=('scripts/prepare_board_goal.py','scripts/prepare_firmware_peripheral_fixture.py',
    'scripts/run_hardware_recovery_test.py','scripts/build_armv6m_core.py',
    'tools/pp_renode/platform.py','tools/pp_renode/assembly.py','models/registry.json')

def executable(name,extra=()):
    found=shutil.which(name)
    if found:return str(Path(found).resolve())
    return next((str(p.resolve()) for p in extra if p.is_file()),None)

def check(board,revision=None,code=None,*,root=ROOT,home=None,packs_dir=None):
    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]*',board):raise ValueError('Use an exact board catalog ID')
    if revision is not None and (type(revision) is not int or not 0<=revision<=15):raise ValueError('Use the observed integer revision')
    root=Path(root);home=Path(home) if home else Path.home();checks=[]
    def add(group,name,path,action):
        ok=bool(path)
        checks.append(dict(group=group,name=name,ok=ok,path=str(path) if path else None,next_action=None if ok else action))
    for name in SOURCE_FILES:
        path=root/name;add('source',name,path if path.is_file() else None,'Obtain the complete tested source checkpoint.')
    board_path=root/'tools/pp_web/boards'/board/'board.json'
    if not board_path.is_file():raise ValueError('Board is absent from this checkout; add/review its exact descriptor and board facts first')
    spec=json.loads(board_path.read_text(encoding='utf8'));device=spec['device']
    descriptor=root/'devices'/f'{device}.json';add('source','exact device descriptor',descriptor if descriptor.is_file() else None,'Generate/review the exact device descriptor.')
    for key in ('qualification_facts','qualification_mode_plan'):
        path=board_path.parent/spec[key] if spec.get(key) else None
        add('source',key,path if path and path.is_file() else None,'Review and register this board\'s wiring facts and per-mode qualification plan.')
    manifest=root/'acceptance/selftests'/f'{board}.json';add('source','reviewed self-test manifest',manifest if manifest.is_file() else None,'Review and register the board\'s supported self-test recipes and explicit gaps.')
    modules=('yaml','serial','pytest','mcp','aiohttp')+(('truststore',) if os.name=='nt' else ())
    for name in modules:
        add('python',name,name if importlib.util.find_spec(name) is not None else None,'python -m pip install -r requirements.txt')
    add('python','Python 3.12 or newer',sys.executable if sys.version_info>=(3,12) else None,'Install Python 3.12 and create a fresh virtual environment.')
    msys=Path(os.environ.get('MSYS2_ROOT',r'C:\msys64'))
    make=executable('mingw32-make', [msys/'ucrt64/bin/mingw32-make.exe']) if os.name=='nt' else executable('make')
    compiler=executable('arm-none-eabi-gcc',[msys/'ucrt64/bin/arm-none-eabi-gcc.exe'])
    add('build','make',make,'Install MSYS2 UCRT64 make and use its toolchain paths.')
    add('build','Arm GCC',compiler,'Install the Arm GNU embedded toolchain used by the reviewed board recipe.')
    if os.name=='nt':
        for name in ('sh','mkdir','grep'):
            path=msys/'usr/bin'/(name+'.exe')
            add('build','MSYS2 '+name,path if path.is_file() else None,'Install MSYS2 base-devel; the build needs usr/bin as well as ucrt64/bin.')
    add('tools','Git',executable('git'),'Install Git for Windows.')
    add('tools','Node.js',executable('node'),'Install Node.js 22 and reopen the terminal.')
    for name in ('vscode/out/extension.js','vscode/out/agent/firmware.js'):
        path=root/name;add('extension',name,path if path.is_file() else None,'Run npm ci and npm run compile from vscode/.')
    worker=root/'vscode/hardware-worker/firmware_simulation.py'
    add('extension','firmware simulation worker',worker if worker.is_file() else None,'Obtain the complete source checkpoint.')
    target=Path(spec.get('demo_elf','')).parent.name
    mk=root/'firmware/hello/boards'/target/'board.mk'
    add('build','board make configuration',mk if mk.is_file() else None,'Add the exact supported board build configuration.')
    text=mk.read_text(encoding='utf8') if mk.is_file() else ''
    match=re.search(r'^DFP_DIR\s*:?=\s*(.+?)\s*$',text,re.M)
    packs=Path(packs_dir) if packs_dir else home/'.mchp_packs'
    dfp=packs/'Microchip'/match[1]/'include' if match else None
    add('build','pinned DFP headers',dfp if dfp and dfp.is_dir() else None,'python scripts/fetch_packs.py')
    cmsis=packs/'ARM/CMSIS/6.1.0/CMSIS/Core/Include'
    add('build','pinned CMSIS headers',cmsis if cmsis.is_dir() else None,'python scripts/fetch_packs.py')
    renode=None;native=None;runtime_error=None
    try:
        from tools.pp_renode.run import find_renode
        from tools.pp_renode.assembly import find
        from tools.pp_renode.native_contract import artifact
        renode=find_renode();add('simulation','Renode',renode,'Install Renode 1.17.0 and set PP_RENODE to its executable.')
        dll=find(renode);add('simulation','compiled model assembly',dll,'python -m tools.pp_renode.assembly')
        native=artifact(renode,device,revision)
    except (ImportError,RuntimeError,FileNotFoundError,OSError) as exc:
        runtime_error=str(exc)
        if not renode:add('simulation','Renode',None,'Install Renode 1.17.0 and set PP_RENODE to its executable.')
        add('simulation','model runtime resolution',None,'Install requirements.txt, resolve PP_RENODE, then run python -m tools.pp_renode.assembly.')
    if device.lower()=='pic32cm5164jh01048' and revision==2:
        add('simulation','C0 native ARMv6-M contract v2',native['path'] if native else None,
            'python scripts/build_armv6m_core.py <new-build-folder> --contract 2 --install <Renode-folder>')
    candidates=[]
    if code:candidates=[Path(code)]
    else:
        base=Path(os.environ.get('LOCALAPPDATA',str(home/'AppData/Local')))
        candidates=[base/'Programs/Microsoft VS Code/Code.exe']
        candidates+=list((root/'vscode/.vscode-test').glob('vscode-win32-x64-*/Code.exe'))
    code_path=next((p for p in candidates if p.is_file()),None)
    add('hardware_software','native VS Code',code_path,'Install VS Code, or supply --code with its native Code.exe path.')
    supervisor_python=root/'vscode/engine/python/python.exe'
    if os.name=='nt':add('hardware_software','embedded hardware supervisor Python',supervisor_python if supervisor_python.is_file() else None,'python scripts/bootstrap_qualification_windows.py')
    extensions=home/'.vscode/extensions'
    mplab=next(iter(sorted(extensions.glob('microchip.mplab*'))),None) if extensions.is_dir() else None
    cpp=next(iter(sorted(extensions.glob('ms-vscode.cpptools-*'))),None) if extensions.is_dir() else None
    add('hardware_software','Microchip MPLAB extensions',mplab,'Install the Microchip MPLAB extension pack in VS Code.')
    add('hardware_software','C/C++ debug adapter',cpp,'Install the Microsoft C/C++ extension in VS Code.')
    groups={g:all(c['ok'] for c in checks if c['group']==g) for g in ('source','python','build','tools','extension','simulation','hardware_software')}
    return dict(schema='pp-qualification-setup/1',scope='Source and Arm firmware/hello qualification prerequisites; other toolchains require their reviewed build checks.',board=board,device=device,silicon_revision=revision,
        checkout=str(root.resolve()),checks=checks,groups=groups,software_prerequisites_available=all(groups.values()),
        native_contract=native,runtime_error=runtime_error,hardware_tested=False,credentials_checked=False,
        development_settings={'peripheralPretender.engineRoot':str(root.resolve()),'peripheralPretender.python':sys.executable},
        next_steps=['Select the actual probe and read its exact DID/revision before preparing physical tests.',
            'Generate a new goal/workspace for that board; dated evidence from another probe does not qualify it.',
            'Apply development_settings to the PP VS Code development profile; installed extension packs have their own runtime setup.',
            'Configure the PP provider locally for AI chat; the CLI recipe workflow needs no model API key.'])

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--board',required=True);ap.add_argument('--revision',type=int);ap.add_argument('--code',type=Path);ap.add_argument('--packs-dir',type=Path);ap.add_argument('--output',type=Path);a=ap.parse_args()
    try:r=check(a.board,a.revision,a.code,packs_dir=a.packs_dir)
    except ValueError as exc:ap.error(str(exc))
    if a.output:
        with a.output.open('x',encoding='utf8') as f:json.dump(r,f,indent=2);f.write('\n')
    print(json.dumps(r,indent=2));raise SystemExit(0 if r['software_prerequisites_available'] else 1)
if __name__=='__main__':main()

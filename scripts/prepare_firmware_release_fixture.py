"""Build an isolated UART challenge fixture; no probe operations.

Native Windows / exact reviewed EV29G58A C0 only for the initial acceptance.
"""
import argparse,hashlib,json,os,subprocess,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.pp.identity_fixture import dsu_identity_plan,write_dsu_identity_header


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('workspace',type=Path)
    ap.add_argument('--board',required=True);ap.add_argument('--serial',required=True)
    ap.add_argument('--revision',required=True,type=int);ap.add_argument('--packs-dir',type=Path);a=ap.parse_args()
    if a.board!='ev29g58a' or a.revision!=2:ap.error('Initial release acceptance is reviewed only for EV29G58A revision2')
    plan=dsu_identity_plan(a.board,a.revision,ROOT)
    work=a.workspace.resolve()
    subprocess.run([sys.executable,str(ROOT/'scripts/prepare_firmware_board_fixture.py'),str(work),'--board',a.board,'--serial',a.serial],check=True)
    write_dsu_identity_header(plan,work/'src/pp_device_plan.h')
    f=json.loads((work/'fixture.json').read_text());f['scenario']='board-release';f['silicon_revision']=a.revision
    f['program']=f"build/{f['target']}/releaseprobe.elf"
    f['build_command']=['APP=releaseprobe' if x=='APP=hello' else x for x in f['build_command']]
    if a.packs_dir:
        f['vendor_packs_root']=str(a.packs_dir.resolve());f['build_command'].append('PACKS='+a.packs_dir.resolve().as_posix())
    env=os.environ.copy()
    for k,v in f['build_environment'].items():env[k]=v.replace('${env:PATH}',env.get('PATH',''))
    result=subprocess.run(f['build_command'],cwd=work,env=env,capture_output=True,timeout=180)
    (work/'release-build.log').write_bytes(result.stdout+result.stderr)
    if result.returncode:raise RuntimeError('Release probe build failed; see '+str(work/'release-build.log'))
    f['release_probe_sha256']=hashlib.sha256((work/f['program']).read_bytes()).hexdigest()
    f['identity_plan']=plan;f['release_expected_lines']=[
        'PP releaseprobe: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)',
        plan['expected_line'],'release-ready: awaiting 32 hex bytes and newline',
        ' challenge-errors=0x00 uart-errors=0x00','releaseprobe: fresh challenge and three progress intervals complete']
    f['release_serial']=dict(usb_serial=a.serial,baud=115200,timeout_ms=30000,completion_line='PP:EXIT 0',
        expected_lines=f['release_expected_lines'],forbidden_lines=[],max_bytes=65536)
    f['scope']='Fresh nonce response and progress after PP-owned debugger job release; physical disconnection and C_DEBUGEN state are not attested.'
    task=dict(label='PP release probe build',type='process',command=f['build_command'][0],args=f['build_command'][1:],
        options=dict(cwd='${workspaceFolder}',env=f['build_environment']),problemMatcher=['$gcc'])
    (work/'.vscode/tasks.json').write_text(json.dumps(dict(version='2.0.0',tasks=[task]),indent=2)+'\n')
    launch=json.loads((work/'.vscode/launch.json').read_text())
    launch['configurations'][0].update(name='Release challenge probe',program='${workspaceFolder}/'+f['program'],preLaunchTask=task['label'],stopOnEntry=True)
    (work/'.vscode/launch.json').write_text(json.dumps(launch,indent=2)+'\n')
    (work/'README.md').write_text('# UART release acceptance\n\nRun scripts/run_release_reference.py on this workspace, then scripts/run_hardware_recovery_test.py --suite board-release with the exact device/probe.\n'
        'The harness runs an attached control and the production debug_control detach action, and only then sends a fresh 32-hex-byte challenge.\n'
        'This proves progress after PP-owned backend release, not physical probe absence or C_DEBUGEN state. No NVM commands occur.\n'
        'Changing the firmware invalidates this prepared image hash; generate a new isolated fixture for new source.\n')
    (work/'fixture.json').write_text(json.dumps(f,indent=2)+'\n')
    print(json.dumps(dict(workspace=str(work),program=f['program'],sha256=f['release_probe_sha256'],physical_programming=False)))
if __name__=='__main__':main()

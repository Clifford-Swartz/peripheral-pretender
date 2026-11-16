"""Create an isolated real-matrix cancel/resume fixture from reviewed board data."""
import argparse
import copy
import json
from pathlib import Path
import re
import subprocess
import sys


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('workspace',type=Path)
    ap.add_argument('--board',required=True)
    ap.add_argument('--serial',required=True)
    ap.add_argument('--revision',type=int)
    ap.add_argument('--mips',type=int)
    ap.add_argument('--max-block-size',type=int)
    ap.add_argument('--first-case',default='tc')
    args=ap.parse_args()
    repo=Path(__file__).resolve().parents[1]
    command=[sys.executable,str(repo/'scripts/prepare_firmware_peripheral_fixture.py'),str(args.workspace),'--board',args.board,'--serial',args.serial]
    for flag,value in [('--revision',args.revision),('--mips',args.mips),('--max-block-size',args.max_block_size)]:
        if value is not None:command += [flag,str(value)]
    subprocess.run(command,check=True)
    root=args.workspace.resolve();fixture=json.loads((root/'fixture.json').read_text());suite=json.loads((root/'.pp/peripheral-suite.json').read_text())
    selected=next((c for c in suite['cases'] if c['id']==args.first_case),None)
    if not selected:ap.error('Choose an existing reviewed first case')
    recipe=json.loads((root/selected['config_path']).read_text());tasks=json.loads((root/'.vscode/tasks.json').read_text())
    task=copy.deepcopy(next(t for t in tasks['tasks'] if t['label']==recipe['build_task']))
    task['label']='PP peripheral matrixwait build';task['args']=['APP=matrixwait' if v.startswith('APP=') else v for v in task['args']]
    tasks['tasks'].append(task)
    recipe['build_task']=task['label'];recipe['program']=f"build/{fixture['target']}/matrixwait.elf"
    header=(root/'boards'/fixture['target']/'board.h').read_text();banner=re.search(r'^#define\s+BOARD_BANNER\s+"([^"]+)"',header,re.M)[1]
    recipe['serial']['expected_lines']=['PP matrixwait: '+banner]
    recipe['serial']['completion_line']='PP:EXIT 0'
    source=root/'tests/matrixwait.c'
    source.write_text('#include "check.h"\n#define PP_CANCEL_WAIT 1\nint main(void) {\n sys_initialize();console_puts("PP matrixwait: " BOARD_BANNER "\\r\\n");console_flush();\n while(PP_CANCEL_WAIT) { __asm volatile("nop"); }\n test_exit();\n}\n',encoding='utf8')
    config='.pp/matrixwait.firmware-test.json'
    (root/config).write_text(json.dumps(recipe,indent=2)+'\n',encoding='utf8')
    suite['cases']=[selected,dict(id='matrixwait',peripheral='workflow control',scope='Intentional simulator wait for cancellation; release the test macro before the fresh-host resume',config_path=config)]
    fixture['matrix_resume_acceptance']=dict(first_case=selected['id'],cancel_case='matrixwait',control_source='tests/matrixwait.c',wait_define='#define PP_CANCEL_WAIT 1')
    for file,value in [(root/'fixture.json',fixture),(root/'.pp/peripheral-suite.json',suite),(root/'.vscode/tasks.json',tasks)]:file.write_text(json.dumps(value,indent=2)+'\n',encoding='utf8')
    (root/'README-resume.md').write_text('This two-case suite tests production matrix cancellation/resumption.\nThe first case is a reviewed board test. matrixwait waits in simulation, so cancel before it reaches hardware.\nAfter cancellation replace PP_CANCEL_WAIT 1 with 0, then resume from the saved workspace suite report.\nRebuilds with identical ELF/plan may reuse the earlier pair; retained evidence is explicitly marked.\nThis is workflow evidence, not complete peripheral qualification.\n',encoding='utf8')
    print(root/'.pp/peripheral-suite.json')


if __name__=='__main__':main()

"""Verify the packaged agent refuses unreviewed classes without any hardware.

No proprietary vendor class is copied into this test. Tiny, deliberately
different classes use the reviewed names and must receive rejection receipts;
an unrelated class must run without a receipt.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--java',required=True)
    ap.add_argument('--ecj',type=Path,required=True)
    ap.add_argument('--report',type=Path,required=True)
    args=ap.parse_args()
    if args.report.exists():ap.error('Use a fresh report path')
    root=Path(__file__).resolve().parents[1]
    agent=root/'vscode/hardware-worker/instruction-breakpoint-fix.jar'
    names=['com.microchip.mplab.backend.mdbcore.debugger.Debugger',
           'com.microchip.mplab.backend.mdbcore.handlers.SetDataBreakpointsRequestHandler',
           'com.microchip.mplab.mdbcore.program.SubProgramInfo',
           'com.microchip.mplab.mdbcore.objectfileparsing.section.DwarfArangesSection',
           'com.microchip.mplab.mdbcore.objectfileparsing.dwarf.DwarfStateMachine',
           'com.microchip.mplab.mdbcore.RI4Tool.RunLoopHandler',
           'com.microchip.mplab.mdbcore.debugger.MCDebugger',
           'com.microchip.mplab.mdbcore.RI4Tool.DebugHandler',
           'com.microchip.mplab.backend.mdbcore.da.DebugAdapterDebugger',
           'pp.guard.Unrelated']
    creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0
    rows=[]
    with tempfile.TemporaryDirectory(prefix='pp-mplab-guard-') as folder:
        build=Path(folder).resolve()
        assert build.parent==Path(tempfile.gettempdir()).resolve() and build.name.startswith('pp-mplab-guard-')
        sources=[]
        for name in names:
            package,short=name.rsplit('.',1);source=build/(name.replace('.','/')+'.java');source.parent.mkdir(parents=True,exist_ok=True)
            source.write_text('package '+package+'; public class '+short+' { public static void main(String[] a) { System.out.print("guard-original"); } }',encoding='utf8');sources.append(str(source))
        subprocess.run([args.java,'-jar',str(args.ecj),'-source','21','-target','21','-d',str(build/'classes'),*sources],check=True,timeout=30,creationflags=creationflags)
        for index,name in enumerate(names):
            receipt=build/f'receipt-{index}.json'
            env=dict(os.environ,PP_MPLAB_BP_FIX_RECEIPT=str(receipt))
            # The isolated test's fixed agent is supplied explicitly, without
            # inheriting a second agent or unrelated JVM options from a host.
            env.pop('JAVA_TOOL_OPTIONS',None)
            result=subprocess.run([args.java,'--add-exports=java.base/jdk.internal.org.objectweb.asm=ALL-UNNAMED','-javaagent:'+str(agent),'-cp',str(build/'classes'),name],env=env,capture_output=True,text=True,encoding='utf8',timeout=15,creationflags=creationflags)
            assert result.returncode==0 and result.stdout=='guard-original',(name,result.stderr)
            data=json.loads(receipt.read_text(encoding='utf8')) if receipt.exists() else None
            if name==names[-1]:assert data is None
            else:
                assert data['status']=='rejected' and data['id']=='mplab-debugger-fixes-5'
                assert data['classes'][name.replace('.','/')]['status']=='rejected-unreviewed-class'
            rows.append(dict(class_name=name,exit_code=result.returncode,receipt=data,unchanged_class_executed=True))
    report=dict(ok=True,scope='Hardware-free rejection and class-scope checks; native acceptance is required for positive transformations',
                agent_sha256=hashlib.sha256(agent.read_bytes()).hexdigest(),cases=rows)
    args.report.write_text(json.dumps(report,indent=2)+'\n',encoding='utf8')
    print(json.dumps(dict(ok=True,cases=len(rows),report=str(args.report))))


if __name__=='__main__':main()

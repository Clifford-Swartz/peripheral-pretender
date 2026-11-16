"""Check qualification-only controller status reads with strict no-I/O proxies."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

SOURCE = r'''
import java.lang.reflect.*;import java.util.*;
public class MplabDebugStatusProbe {
 public static class Wrapper { public String sessionState="HALTED";public Mdb mdb=new Mdb(); }
 public static class Mdb {public String state="READY";public Object readTargetMemSync=new Object(),statechange=new Object();public Tool dbgtool=new Tool();}
 public static class Tool {public Handler DebugHndlr=new Handler();}
 public static class Handler {public Object DebugInt,DbgrModule="strict-proxy-module";}
 static Method probe;static int reads,writes;static String fail="";static final List<String> cases=new ArrayList<>();
 static void check(boolean b){if(!b)throw new AssertionError(cases.toString());}
 static final Set<Long> addresses=Set.of(0xe000edf0L,0xe000ed30L,0xe0001000L,0xe0001020L,0xe0001024L,0xe0001028L,0xe0001030L,0xe0001034L,0xe0001038L);
 static void rejected(Wrapper w,String action)throws Exception {int before=reads+writes;try{probe.invoke(null,w,action);throw new AssertionError("Accepted invalid request");}catch(InvocationTargetException e){check(e.getCause() instanceof IllegalArgumentException||e.getCause() instanceof IllegalStateException);}check(before==reads+writes);}
 public static void main(String[] args)throws Exception {
  Class<?> api=Class.forName("com.microchip.mplab.libs.RI4ToolsController.interfaces.RI4DebugInterface");
  Object controller=Proxy.newProxyInstance(api.getClassLoader(),new Class<?>[]{api},(p,m,a)->{
   String method=m.getName();check(method.equals("DebugReadTargetMemory")||method.equals("DebugWriteTargetMemory"));
   long start=(Long)a[1],end=(Long)a[2];byte[] bytes=(byte[])a[3];check(a[0].toString().equals("Emulation")&&end==start+3&&bytes.length==4);
   if(method.equals("DebugWriteTargetMemory")){writes++;check(start==0xe000ed30L&&Arrays.equals(bytes,new byte[]{31,0,0,0}));return true;}
   reads++;check(addresses.contains(start));if(fail.equals("false"))return false;if(fail.equals("throw"))throw new IllegalStateException("strict simulated read failure");bytes[0]=4;bytes[3]=(byte)0x80;return true;
  });
  probe=Class.forName("pp.mplab.InstructionBreakpointFix").getDeclaredMethod("debugStatus",Object.class,String.class);probe.setAccessible(true);
  Wrapper w=new Wrapper();w.mdb.dbgtool.DebugHndlr.DebugInt=controller;
  rejected(w,"write-anything");cases.add("unknown action refused without controller call");
  rejected(null,"read");cases.add("missing session refused without controller call");
  w.sessionState="RUNNING";rejected(w,"read");cases.add("running adapter refused without controller call");w.sessionState="HALTED";
  w.mdb.state="READING";rejected(w,"read");cases.add("non-READY core refused without controller call");w.mdb.state="READY";
  String read=(String)probe.invoke(null,w,"read");check(read.startsWith("{\"ok\":true")&&read.contains("2147483652")&&reads==9&&writes==0);cases.add("only nine aligned whitelisted controller reads and unsigned values");
  String clear=(String)probe.invoke(null,w,"clear-dfsr");check(clear.startsWith("{\"ok\":true")&&writes==1&&reads==18);cases.add("only fixed DFSR low-five-bit clear followed by status reads");
  fail="false";check(((String)probe.invoke(null,w,"read")).startsWith("{\"ok\":false"));cases.add("controller read rejection retained as failure");
  fail="throw";check(((String)probe.invoke(null,w,"read")).startsWith("{\"ok\":false"));cases.add("controller read exception retained as failure");
  check(w.sessionState.equals("HALTED")&&w.mdb.state.equals("READY")&&writes==1);cases.add("state unchanged and no additional writes");
  System.out.print("{\"ok\":true,\"cases\":9,\"reads\":"+reads+",\"writes\":"+writes+"}");
 }
}
'''


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--java', required=True)
    ap.add_argument('--ecj', type=Path, required=True)
    ap.add_argument('--backend', type=Path, required=True)
    ap.add_argument('--report', type=Path, required=True)
    args = ap.parse_args()
    if args.report.exists():
        ap.error('Use a fresh report path')
    root = Path(__file__).resolve().parents[1]
    agent = root / 'vscode/hardware-worker/instruction-breakpoint-fix.jar'
    flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    with tempfile.TemporaryDirectory(prefix='pp-mplab-status-') as folder:
        build = Path(folder).resolve()
        assert build.parent == Path(tempfile.gettempdir()).resolve() and build.name.startswith('pp-mplab-status-')
        source = build / 'MplabDebugStatusProbe.java'
        source.write_text(SOURCE, encoding='utf8')
        subprocess.run([args.java, '-jar', str(args.ecj), '-source', '21', '-target', '21', '-d', str(build/'classes'), str(source)], check=True, timeout=30, creationflags=flags)
        classpath = os.pathsep.join(p.as_posix() for p in [build/'classes', agent, *sorted(args.backend.rglob('*.jar'))])
        arguments = build/'runtime.args'
        arguments.write_text('--class-path\n"'+classpath+'"\nMplabDebugStatusProbe\n', encoding='utf8')
        env = dict(os.environ)
        env.pop('JAVA_TOOL_OPTIONS', None)
        env.pop('PP_HARDWARE_BACKEND_TRACE', None)
        result = subprocess.run([args.java, '@'+str(arguments)], capture_output=True, text=True, encoding='utf8', env=env, timeout=20, creationflags=flags)
        assert result.returncode == 0, (result.stdout, result.stderr)
        checks = json.loads(result.stdout)
        assert checks['ok'] and checks['cases'] == 9
    report = dict(ok=True, scope='Strict proxy controller only; no hardware connection or controller I/O',
                  cases=checks['cases'], checks=checks, agent_sha256=hashlib.sha256(agent.read_bytes()).hexdigest())
    args.report.write_text(json.dumps(report, indent=2)+'\n', encoding='utf8')
    print(json.dumps(dict(ok=True, cases=checks['cases'], report=str(args.report))))


if __name__ == '__main__':
    main()

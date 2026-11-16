"""Test installed native debugger state interleavings without hardware calls.

Uninitialized metadata objects, empty memory ranges and proxy controllers stop
before controller I/O. The tests call the original memory-read/event methods;
an ordered callback supplies a newer run/halt state during an active read.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

SOURCE=r'''
import java.lang.reflect.*;import java.util.*;import java.util.concurrent.atomic.*;
public class MplabDebugStateProbe {
 static Class<?> core,state,model,memtype,tool,tool2,event,eventType;
 static boolean fixed;
 static final Map<String,Object> seen=new LinkedHashMap<>();
 static class StopProbe extends Error {}
 static void check(boolean b){if(!b)throw new AssertionError(seen.toString());}
 static Field f(Object o,String n)throws Exception { for(Class<?> c=o.getClass();c!=null;c=c.getSuperclass())try{Field f=c.getDeclaredField(n);f.setAccessible(true);return f;}catch(NoSuchFieldException e){}throw new NoSuchFieldException(n); }
 static Object raw(Class<?> t)throws Exception {Class<?> u=Class.forName("sun.misc.Unsafe");Field f=u.getDeclaredField("theUnsafe");f.setAccessible(true);return u.getMethod("allocateInstance",Class.class).invoke(f.get(null),t);}
 static Object constant(Class<?> t,String n){for(Object v:t.getEnumConstants())if(((Enum<?>)v).name().equals(n))return v;throw new AssertionError(n);}
 static Object fresh(String s)throws Exception {Object o=raw(core);f(o,"state").set(o,constant(state,s));f(o,"statechange").set(o,new Object());f(o,"readTargetMemSync").set(o,new Object());return o;}
 static Object change(Object o,String s)throws Exception {Method m=core.getDeclaredMethod("SetState",state);m.setAccessible(true);return m.invoke(o,constant(state,s));}
 static String current(Object o)throws Exception{return ((Enum<?>)f(o,"state").get(o)).name();}
 static void read(String before,String newer,boolean exceptional)throws Exception {
  Object o=fresh(before),memory=Proxy.newProxyInstance(model.getClassLoader(),new Class<?>[]{model},(p,m,a)->{if(m.getName().equals("GetPhysicalMemory")||m.getName().equals("GetVirtualMemory"))return null;throw new AssertionError("Unexpected memory call: "+m.getName());});AtomicBoolean reached=new AtomicBoolean();
  Collection<Object> ranges=new AbstractCollection<>() {public int size(){return 0;}public Iterator<Object> iterator(){try{reached.set(true);change(o,newer);}catch(Exception e){throw new RuntimeException(e);}if(exceptional)throw new IllegalArgumentException("controlled empty-range failure");return Collections.emptyIterator();}};
  Method m=core.getDeclaredMethod("ReadTargetMemory",model,Collection.class);m.setAccessible(true);m.invoke(o,memory,ranges);check(reached.get());
  String key="read_"+before+"_then_"+newer+(exceptional?"_exception":""),value=current(o);seen.put(key,value);check(value.equals(fixed?newer:before));
 }
 static void explicit()throws Exception {
  Object o=fresh("READY");AtomicBoolean reached=new AtomicBoolean();
  Object stub=Proxy.newProxyInstance(tool.getClassLoader(),new Class<?>[]{tool,tool2},(p,m,a)->{if(m.getName().equals("ReadTargetExplicit")){reached.set(true);change(o,"RUNNING");return true;}throw new AssertionError("Unexpected controller call: "+m.getName());});
  f(o,"dbgtool").set(o,stub);Method m=core.getMethod("ReadTargetMemoryExplicit",memtype,Optional.class,Optional.class);m.invoke(o,constant(memtype,"PERIPHERAL_MEMORY"),Optional.empty(),Optional.empty());check(reached.get());
  seen.put("explicit_read_then_run",current(o));check(current(o).equals(fixed?"RUNNING":"READY"));
 }
 static void halt(String initial,boolean objectEvent)throws Exception {
  Object o=fresh(initial);AtomicBoolean reached=new AtomicBoolean();
  Object stub=Proxy.newProxyInstance(tool.getClassLoader(),new Class<?>[]{tool},(p,m,a)->{if(m.getName().equals("GetPC")){reached.set(true);throw new StopProbe();}throw new AssertionError("Unexpected controller call: "+m.getName());});
  f(o,"dbgtool").set(o,stub);Object e=constant(eventType,"HALT");if(objectEvent)e=event.getConstructor(eventType).newInstance(e);
  try{core.getMethod("Update",Object.class).invoke(o,e);}catch(InvocationTargetException x){if(!(x.getCause() instanceof StopProbe))throw x;}
  boolean expected=initial.equals("RUNNING")||initial.equals("HALTING")||fixed&&initial.equals("READING");seen.put("halt_"+initial+(objectEvent?"_object":"_enum"),reached.get());check(reached.get()==expected);
 }
 public static void main(String[] a)throws Exception {
  fixed=a[0].equals("fixed");String p="com.microchip.mplab.mdbcore.";
  core=Class.forName(p+"debugger.MCDebugger");state=Class.forName(p+"debugger.MCDebugger$STATE");model=Class.forName(p+"memory.MemoryModel");memtype=Class.forName(p+"debugger.MDBDebugTool$MEMTYPE");tool=Class.forName(p+"debugger.MDBDebugTool");tool2=Class.forName(p+"debugger.internal.MDBDebugTool2");event=Class.forName(p+"debugger.ToolEvent");eventType=Class.forName(p+"debugger.ToolEvent$EVENTS");
  boolean visible=Modifier.isVolatile(core.getDeclaredField("state").getModifiers());seen.put("state_field_volatile",visible);check(visible);
  read("READY","RUNNING",false);read("RUNNING","READY",false);read("READY","RUNNING",true);explicit();
  for(String initial:new String[]{"READING","RUNNING","HALTING","READY"})for(boolean objectEvent:new boolean[]{true,false})halt(initial,objectEvent);
  StringBuilder out=new StringBuilder("{\"ok\":true,\"observations\":{");for(Map.Entry<String,Object> e:seen.entrySet()){if(out.charAt(out.length()-1)!='{')out.append(',');out.append('"').append(e.getKey()).append("\":");if(e.getValue() instanceof String)out.append('"').append(e.getValue()).append('"');else out.append(e.getValue());}System.out.print(out.append("}}"));
 }
}
'''


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--java',required=True)
    ap.add_argument('--ecj',type=Path,required=True)
    ap.add_argument('--backend',type=Path,required=True)
    ap.add_argument('--report',type=Path,required=True)
    ap.add_argument('--observe-only',action='store_true',help='Record original defects before implementing a correction')
    args=ap.parse_args()
    if args.report.exists():ap.error('Use a fresh report path')
    root=Path(__file__).resolve().parents[1];agent=root/'vscode/hardware-worker/instruction-breakpoint-fix.jar'
    jar=args.backend/'mdbcore/modules/com-microchip-mplab-mdbcore-debugger.jar'
    classname='com/microchip/mplab/mdbcore/debugger/MCDebugger'
    with zipfile.ZipFile(jar) as z:original=hashlib.sha256(z.read(classname+'.class')).hexdigest()
    assert original=='6be655c7e1e6cac51ba26d705f83d0a7b959bd6aabecf4c628a1e1564d8bcf72'
    flags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0
    with tempfile.TemporaryDirectory(prefix='pp-mplab-state-') as folder:
        build=Path(folder).resolve();assert build.parent==Path(tempfile.gettempdir()).resolve() and build.name.startswith('pp-mplab-state-')
        source=build/'MplabDebugStateProbe.java';source.write_text(SOURCE,encoding='utf8')
        compiled=subprocess.run([args.java,'-jar',str(args.ecj),'-source','21','-target','21','-d',str(build/'classes'),str(source)],capture_output=True,text=True,encoding='utf8',timeout=30,creationflags=flags)
        assert compiled.returncode==0,(compiled.stdout,compiled.stderr)
        classpath=os.pathsep.join(p.as_posix() for p in [build/'classes',*sorted(args.backend.rglob('*.jar'))])
        arguments=build/'runtime.args';arguments.write_text('--class-path\n"'+classpath+'"\nMplabDebugStateProbe\n',encoding='utf8')
        receipt=build/'receipt.json';env=dict(os.environ,PP_MPLAB_BP_FIX_RECEIPT=str(receipt));env.pop('JAVA_TOOL_OPTIONS',None);env.pop('PP_HARDWARE_BACKEND_TRACE',None)
        def run(mode,patched=False):
            command=[args.java,'--add-opens=java.base/java.net=ALL-UNNAMED','-Dnetbeans.user='+str(build/'netbeans-profile'),'-Dmplablogger.dir='+str(build/'logs')]
            if patched:command+=['--add-exports=java.base/jdk.internal.org.objectweb.asm=ALL-UNNAMED','-javaagent:'+str(agent)]
            result=subprocess.run([*command,'@'+str(arguments),mode],capture_output=True,text=True,encoding='utf8',env=env,timeout=20,creationflags=flags)
            assert result.returncode==0,(mode,result.stdout,result.stderr)
            data=json.loads(result.stdout);assert data['ok'] and len(data['observations'])==13
            if patched and not receipt.exists():
                raise AssertionError(dict(scope='Missing transformation receipt',files=[str(p.relative_to(build)) for p in build.rglob('*') if p.is_file()][:30],stderr=result.stderr))
            return data
        baseline=run('original');assert not receipt.exists()
        corrected=run('fixed',True) if not args.observe_only else None
        attested=json.loads(receipt.read_text(encoding='utf8')) if corrected else None
        if attested:assert attested['status']=='applied' and attested['classes'][classname]['status']=='applied'
    report=dict(ok=True,scope='Deterministic installed-class read/event interleavings, no hardware connection or controller I/O',original_defects_reproduced=True,
                fixed_acceptance=not args.observe_only,original_class_sha256=original,agent_sha256=hashlib.sha256(agent.read_bytes()).hexdigest(),baseline=baseline,corrected=corrected,receipt=attested)
    args.report.write_text(json.dumps(report,indent=2)+'\n',encoding='utf8')
    print(json.dumps(dict(ok=True,fixed_acceptance=not args.observe_only,cases=13,report=str(args.report))))


if __name__=='__main__':main()

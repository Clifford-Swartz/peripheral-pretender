"""Exercise fresh native watchpoint attribution with strict controller proxies."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

SOURCE = r'''
import java.lang.reflect.*;import java.util.*;import java.util.concurrent.atomic.*;
public class NativeCauseProbe {
 public enum Memory {Emulation} public enum Query {All}
 public static class Cph {public List<Object> points=new ArrayList<>();public Collection<Object> GetBPsInfo(Query q,long a,Object store){check(q==Query.All&&a==Long.MAX_VALUE&&store==null);return points;}}
 public static class Controller {
  final Map<Long,Long> registers=new HashMap<>();int reads,writes;boolean reject;
  Controller(){registers.put(0xe000edf0L,1L<<17);registers.put(0xe0001000L,2L<<28);registers.put(0xe000ed30L,15L);for(int n=0;n<2;n++){registers.put(0xe0001020L+16*n,0xffffffffL);registers.put(0xe0001024L+16*n,0L);registers.put(0xe0001028L+16*n,0L);}}
  public boolean DebugReadTargetMemory(Memory m,long a,long end,byte[] out){check(m==Memory.Emulation&&end==a+3&&out.length==4&&registers.containsKey(a));reads++;if(reject)return false;long v=registers.get(a);for(int i=0;i<4;i++)out[i]=(byte)(v>>>(8*i));if(a==0xe0001028L||a==0xe0001038L)registers.put(a,v&~(1L<<24));return true;}
  public boolean DebugWriteTargetMemory(Memory m,long a,long end,byte[] in){check(m==Memory.Emulation&&a==0xe000ed30L&&end==a+3&&Arrays.equals(in,new byte[]{31,0,0,0}));writes++;registers.put(a,0L);return true;}
  void slot(int n,long a,int f){registers.put(0xe0001020L+n*16,a);registers.put(0xe0001028L+n*16,(long)f);}
  void halt(int bits,int... slots){registers.put(0xe000ed30L,(long)bits);for(int n:slots)registers.put(0xe0001028L+n*16,registers.get(0xe0001028L+n*16)|(1L<<24));}
 }
 public static class Handler {public Cph CPHndlr=new Cph();public Controller DebugInt=new Controller();}
 public static class Tool {public Object DebugHndlr;Tool(Object h){DebugHndlr=h;}}
 public static class Mdb {public Tool dbgtool;Mdb(Object h){dbgtool=new Tool(h);}}
 public static class Adapter {public Mdb mdb;Adapter(Object h){mdb=new Mdb(h);}}
 public static class Bp {public Long id;Bp(long n){id=n;}}
 static Class<?> helper,cpType;static final List<String> cases=new ArrayList<>();
 static void check(boolean b){if(!b)throw new AssertionError(cases.toString());}
 static Object call(String n,Object... a)throws Exception{for(Method m:helper.getMethods())if(m.getName().equals(n))return m.invoke(null,a);throw new NoSuchMethodException(n);}
 static Field f(Object o,String n)throws Exception{for(Class<?> t=o.getClass();t!=null;t=t.getSuperclass())try{Field f=t.getDeclaredField(n);f.setAccessible(true);return f;}catch(NoSuchFieldException e){}throw new NoSuchFieldException(n);}
 static Object unsafe()throws Exception {Class<?> u=Class.forName("sun.misc.Unsafe");Field f=u.getDeclaredField("theUnsafe");f.setAccessible(true);return f.get(null);}
 static Object raw(Class<?> t)throws Exception {Object u=unsafe();return u.getClass().getMethod("allocateInstance",Class.class).invoke(u,t);}
 static void put(Object o,String n,Object value)throws Exception{f(o,n).set(o,value);}
 static Object constant(Class<?> t,String name){for(Object v:t.getEnumConstants())if(((Enum<?>)v).name().equals(name))return v;throw new AssertionError(name);}
 static Object point(long address,String access)throws Exception{
  UUID id=UUID.randomUUID();return Proxy.newProxyInstance(cpType.getClassLoader(),new Class<?>[]{cpType},(p,m,a)->switch(m.getName()){
   case "getUUID"->id;case "getBreakAddress"->address;case "getEnabled"->true;case "getIsSoftwareBreakpoint"->false;
   case "getBreakType"->constant(m.getReturnType(),"DATA");case "getAccessType"->constant(m.getReturnType(),access);
   case "addObserver"->null;case "equals"->p==a[0];case "hashCode"->System.identityHashCode(p);case "toString"->id.toString();default->throw new AssertionError("Unexpected control-point call: "+m.getName());});
 }
 static void refusal(Handler h)throws Exception{try{call("beforeRun",h);throw new AssertionError("Arming should fail");}catch(InvocationTargetException e){check(e.getCause() instanceof IllegalStateException);}check(call("firstCause",h)==null);}
 public static void main(String[] a)throws Exception{
  helper=Class.forName("pp.mplab.NativeWatchpointCause");check(helper.getClassLoader()==null);cpType=Class.forName("com.microchip.mplab.mdbcore.ControlPointMediator.WritableControlPoint");
  Handler empty=new Handler();call("beforeRun",empty);call("afterHalt",empty);check(empty.DebugInt.reads==0&&empty.DebugInt.writes==0);cases.add("no data watches add no controller operations");
  Handler h=new Handler();Object one=point(0x20000004L,"WRITE"),two=point(0x20000000L,"READ");h.CPHndlr.points.add(one);h.DebugInt.slot(0,0x20000004L,6);
  Adapter adapter=new Adapter(h);Bp bp=new Bp(1000000001);call("registerData",adapter,one,bp,new Object());call("beforeRun",h);check(h.DebugInt.registers.get(0xe000ed30L)==0&&h.DebugInt.writes==1);check(call("firstCause",h)==null);cases.add("programmed correspondence and fresh DFSR clear before run");
  h.DebugInt.halt(4,0);call("afterHalt",h);check(call("firstCause",h)==one);check(call("dataIds",adapter,one).equals(List.of(bp.id.intValue())));int readCount=h.DebugInt.reads;call("afterHalt",h);check(h.DebugInt.reads==readCount);cases.add("single native cause and ID captured once despite repeated inspection");
  call("beforeRun",h);h.DebugInt.halt(1);call("afterHalt",h);check(call("firstCause",h)==null);cases.add("manual pause with an installed watch does not inherit a hit");
  call("beforeRun",h);h.DebugInt.halt(0,0);call("afterHalt",h);check(call("firstCause",h)==null);cases.add("MATCHED without fresh DWTTRAP is not a cause");
  call("beforeRun",h);h.DebugInt.halt(4);call("afterHalt",h);check(call("firstCause",h)==null);cases.add("fresh DWTTRAP without comparator evidence is not guessed");
  h.CPHndlr.points.add(two);h.DebugInt.slot(1,0x20000000L,5);Bp second=new Bp(1000000002);call("registerData",adapter,two,second,new Object());call("beforeRun",h);h.DebugInt.halt(4,0,1);call("afterHalt",h);check(call("dataIds",adapter,one).equals(List.of(bp.id.intValue(),second.id.intValue())));cases.add("multiple actual comparator matches preserve distinct data IDs");
  call("unregisterData",adapter,bp);check(call("dataIds",adapter,one).equals(List.of(second.id.intValue())));cases.add("removed DAP identity is not retained");
  h.CPHndlr.points.remove(one);h.DebugInt.slot(0,0x20000000L,5);h.DebugInt.slot(1,0xffffffffL,6);call("beforeRun",h);h.DebugInt.halt(4,0);call("afterHalt",h);check(call("firstCause",h)==two&&call("dataIds",adapter,two).equals(List.of(second.id.intValue())));cases.add("retired comparator sentinel with retained function permits exact live-watch remapping");
  call("beforeRun",h);h.DebugInt.halt(4,1);call("afterHalt",h);check(call("firstCause",h)==null);cases.add("unexpected retired-comparator match is never assigned to a live watch");
  h.CPHndlr.points.clear();call("beforeRun",h);check(call("firstCause",h)==null);cases.add("next run discards old control-point correspondence");
  Handler bad=new Handler();bad.CPHndlr.points.add(one);bad.DebugInt.slot(0,0x20000008L,6);refusal(bad);cases.add("unmapped comparator refuses arming");
  bad.DebugInt.slot(0,0x20000004L,6);bad.CPHndlr.points.add(point(0x20000004L,"WRITE"));refusal(bad);cases.add("ambiguous correspondence refuses arming");
  bad.CPHndlr.points.remove(1);bad.DebugInt.reject=true;refusal(bad);cases.add("controller failure refuses arming");
  Class<?> nativeHandler=Class.forName("com.microchip.mplab.mdbcore.RI4Tool.DebugHandler");Object actual=raw(nativeHandler);Controller controller=new Controller();controller.slot(0,0x20000004L,6);
  Object cph=raw(f(actual,"CPHndlr").getType());Class<?> cpmType=f(cph,"CPM").getType(),storeType=cpmType.getMethod("getControlPointStore").getReturnType();
  Object store=Proxy.newProxyInstance(storeType.getClassLoader(),new Class<?>[]{storeType},(p,m,x)->{check(m.getName().equals("query"));return List.of(one);});Object cpm=Proxy.newProxyInstance(cpmType.getClassLoader(),new Class<?>[]{cpmType},(p,m,x)->{check(m.getName().equals("getControlPointStore"));return store;});put(cph,"CPM",cpm);put(actual,"CPHndlr",cph);
  Class<?> controllerType=f(actual,"DebugInt").getType();Object nativeController=Proxy.newProxyInstance(controllerType.getClassLoader(),new Class<?>[]{controllerType},(p,m,x)->{check(x[0].toString().equals("Emulation"));return switch(m.getName()){case "DebugReadTargetMemory"->controller.DebugReadTargetMemory(Memory.Emulation,(Long)x[1],(Long)x[2],(byte[])x[3]);case "DebugWriteTargetMemory"->controller.DebugWriteTargetMemory(Memory.Emulation,(Long)x[1],(Long)x[2],(byte[])x[3]);default->throw new AssertionError(m.getName());};});put(actual,"DebugInt",nativeController);
  call("beforeRun",actual);controller.halt(4,0);call("afterHalt",actual);Method reason=nativeHandler.getDeclaredMethod("setBreakReason");reason.setAccessible(true);reason.invoke(actual);check(f(actual,"breakCP").get(actual)==one);cases.add("actual rewritten native cause method selects the proven control point");
  Class<?> da=Class.forName("com.microchip.mplab.backend.mdbcore.da.DebugAdapterDebugger");Object live=raw(da);put(live,"breakpoints",new ArrayList<>());put(live,"dataBreakpointObservers",new IdentityHashMap<>());
  Method attach=Arrays.stream(da.getMethods()).filter(m->m.getName().equals("attachDataBreakpointObserver")).findFirst().orElseThrow();Object nativeBp=raw(attach.getParameterTypes()[1]);f(nativeBp,"id").set(nativeBp,1234567890L);Object ctx=raw(attach.getParameterTypes()[2]);attach.invoke(live,one,nativeBp,ctx);check(call("dataIds",live,one).equals(List.of(1234567890)));cases.add("actual rewritten observer registration preserves UUID and DAP ID");
  Class<?> sender=f(live,"event").getType();check(sender.isInterface());AtomicReference<Object> emitted=new AtomicReference<>();Object sink=Proxy.newProxyInstance(sender.getClassLoader(),new Class<?>[]{sender},(p,m,x)->{check(m.getName().equals("sendEvent"));emitted.set(x[0]);return null;});put(live,"event",sink);
  Class<?> nextType=f(live,"nextStopEvent").getType();put(live,"nextStopEvent",constant(nextType,"ENTRY"));put(live,"lastStopReason",constant(nextType,"ENTRY"));
  Method stop=da.getDeclaredMethod("stoppedOnControlPoint",Class.forName("com.microchip.mplab.mdbcore.ControlPointMediator.ControlPoint"));stop.setAccessible(true);stop.invoke(live,one);Object body=f(emitted.get(),"body").get(emitted.get());check(f(body,"reason").get(body).equals("data breakpoint"));check(f(body,"hitBreakpointIds").get(body).equals(List.of(1234567890)));cases.add("actual rewritten adapter emits data breakpoint with the registered ID");
  Class<?> mapper=Class.forName("com.fasterxml.jackson.databind.ObjectMapper");String json=(String)mapper.getMethod("writeValueAsString",Object.class).invoke(mapper.getConstructor().newInstance(),emitted.get());check(json.contains("\"hitBreakpointIds\":[1234567890]"));cases.add("actual native event serializes with protocol integer IDs");
  check(f(live,"nextStopEvent").get(live)==constant(nextType,"PAUSE")&&f(live,"lastStopReason").get(live)==constant(nextType,"PAUSE"));cases.add("observed control-point stop consumes pending entry state");
  da.getMethod("sendStoppedEvent",nextType).invoke(live,f(live,"nextStopEvent").get(live));body=f(emitted.get(),"body").get(emitted.get());check(f(body,"reason").get(body).equals("pause"));Object ids=f(body,"hitBreakpointIds").get(body);check(ids==null||((List<?>)ids).isEmpty());cases.add("following generic pause has no stale entry reason or watch IDs");
  da.getMethod("detachDataBreakpointObserver",attach.getParameterTypes()[1]).invoke(live,nativeBp);check(call("dataIds",live,one).equals(List.of()));cases.add("actual rewritten observer removal discards the DAP ID");
  System.out.print("{\"ok\":true,\"cases\":"+cases.size()+"}");
 }
}
'''


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--java',required=True)
    ap.add_argument('--ecj',type=Path,required=True)
    ap.add_argument('--backend',type=Path,required=True)
    ap.add_argument('--report',type=Path,required=True)
    args=ap.parse_args()
    if args.report.exists():ap.error('Use a fresh report path')
    root=Path(__file__).resolve().parents[1];agent=root/'vscode/hardware-worker/instruction-breakpoint-fix.jar'
    flags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0
    with tempfile.TemporaryDirectory(prefix='pp-native-cause-') as folder:
        build=Path(folder).resolve();assert build.parent==Path(tempfile.gettempdir()).resolve() and build.name.startswith('pp-native-cause-')
        source=build/'NativeCauseProbe.java';source.write_text(SOURCE,encoding='utf8')
        subprocess.run([args.java,'-jar',str(args.ecj),'-source','21','-target','21','-d',str(build/'classes'),str(source)],check=True,timeout=30,creationflags=flags)
        classpath=os.pathsep.join(p.as_posix() for p in [build/'classes',*sorted(args.backend.rglob('*.jar'))])
        arguments=build/'runtime.args';arguments.write_text('--class-path\n"'+classpath+'"\nNativeCauseProbe\n',encoding='utf8')
        receipt=build/'receipt.json';env=dict(os.environ,PP_MPLAB_BP_FIX_RECEIPT=str(receipt));env.pop('JAVA_TOOL_OPTIONS',None);env.pop('PP_HARDWARE_BACKEND_TRACE',None)
        command=[args.java,'--add-opens=java.base/java.net=ALL-UNNAMED','--add-exports=java.base/jdk.internal.org.objectweb.asm=ALL-UNNAMED','-Dnetbeans.user='+str(build/'profile'),'-Dmplablogger.dir='+str(build/'logs'),'-javaagent:'+str(agent),'@'+str(arguments)]
        result=subprocess.run(command,capture_output=True,text=True,encoding='utf8',env=env,timeout=30,creationflags=flags)
        assert result.returncode==0,(result.stdout,result.stderr)
        checks=json.loads(result.stdout);assert checks['ok'] and checks['cases']==21
        attested=json.loads(receipt.read_text(encoding='utf8'));assert attested['status']=='applied'
        for name in ['com/microchip/mplab/mdbcore/RI4Tool/DebugHandler','com/microchip/mplab/backend/mdbcore/da/DebugAdapterDebugger']:assert attested['classes'][name]['status']=='applied'
    report=dict(ok=True,scope='Strict no-I/O controller proxies and actual installed native cause/adapter bytecode; no hardware connection',cases=checks['cases'],receipt=attested,agent_sha256=hashlib.sha256(agent.read_bytes()).hexdigest())
    args.report.write_text(json.dumps(report,indent=2)+'\n',encoding='utf8');print(json.dumps(dict(ok=True,cases=checks['cases'],report=str(args.report))))


if __name__=='__main__':main()

"""Exercise the reviewed run-loop transform without connecting any hardware.

Loads the installed vendor class, calls only its reviewed constructor/PreRun,
and substitutes synthetic helper threads. No vendor binary is copied or shipped.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

SOURCE = r'''
import java.lang.reflect.*;
import java.nio.file.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.*;
import java.util.concurrent.locks.LockSupport;
public class MplabRunLoopProbe {
 static Class<?> type;
 static Field field(Object obj,String name) throws Exception { Field f=obj.getClass().getDeclaredField(name);f.setAccessible(true);return f; }
 static void check(boolean value) { if(!value)throw new AssertionError(); }
 static Object fresh() throws Exception { Object o=type.getConstructors()[0].newInstance(null,null);pre(o);return o; }
 static void pre(Object o) throws Exception { type.getMethod("PreRun").invoke(o); }
 static void failure(Object o,String text) throws Exception {
  try { pre(o);throw new AssertionError("Expected lifecycle rejection"); }
  catch(InvocationTargetException ex) { check(ex.getCause() instanceof IllegalStateException);check(ex.getCause().getMessage().contains(text)); }
 }
 static void worker(boolean late,boolean stubborn) throws Exception {
  Object o=fresh(),interrupt=field(o,"InterruptThread").get(o);
  Field keep=field(interrupt,"keepRunning");keep.setBoolean(interrupt,true);
  CountDownLatch ready=new CountDownLatch(1);AtomicBoolean release=new AtomicBoolean(),reset=new AtomicBoolean();
  Thread old=new Thread(()->{
   ready.countDown();
   try {
    if(late) { while(keep.getBoolean(interrupt)) { LockSupport.parkNanos(100000);Thread.interrupted(); } keep.setBoolean(interrupt,true);reset.set(true); }
    while(!release.get()&&(stubborn||keep.getBoolean(interrupt))) { LockSupport.parkNanos(100000);Thread.interrupted(); }
   } catch(Exception e) { throw new RuntimeException(e); }
  });
  field(o,"RunThread").set(o,old);old.start();check(ready.await(1,TimeUnit.SECONDS));
  try {
   if(stubborn) { long before=System.nanoTime();failure(o,"1000 ms");long elapsed=(System.nanoTime()-before)/1000000;check(elapsed>=900&&elapsed<3000);check(old.isAlive()); }
   else { pre(o);check(!old.isAlive());check(field(o,"RunThread").get(o)!=old);if(late)check(reset.get()); }
  } finally { release.set(true);keep.setBoolean(interrupt,false);old.interrupt();old.join(1000);check(!old.isAlive()); }
 }
 static String snapshot(Path file,String nonce) throws Exception {
  long end=System.nanoTime()+3000000000L;
  while(System.nanoTime()<end) { if(Files.exists(file)) { String s=Files.readString(file);if(s.contains("\"nonce\":\""+nonce+"\""))return s; }Thread.sleep(10); }
  throw new AssertionError("Missing diagnostic response");
 }
 static void diagnostics() throws Exception {
  Path root=Path.of(System.getenv("PP_MPLAB_BP_FIX_RECEIPT")).getParent(),request=root.resolve("pp-thread-dump.request"),response=root.resolve("pp-thread-dump.json");
  CountDownLatch ready=new CountDownLatch(1),release=new CountDownLatch(1);
  Thread thread=new Thread(()->{ready.countDown();try{release.await();}catch(InterruptedException e){Thread.currentThread().interrupt();}},"MPLAB_Debugger Run - synthetic");thread.start();check(ready.await(1,TimeUnit.SECONDS));
  try {
   Files.writeString(request,"invalid-request");Thread.sleep(350);check(!Files.exists(response));
   String one="11111111111111111111111111111111",two="22222222222222222222222222222222";
   Files.writeString(request,one);String first=snapshot(response,one);check(first.contains(thread.getName()));check(first.contains("\"pid\":"+ProcessHandle.current().pid()));
   Files.writeString(request,one);Thread.sleep(350);check(Files.readString(response).equals(first));
   Files.writeString(request,two);check(!snapshot(response,two).equals(first));
   Path statusRequest=root.resolve("pp-debug-status.request"),statusResponse=root.resolve("pp-debug-status.json");
   Files.writeString(statusRequest,one+" arbitrary-write");Thread.sleep(350);check(!Files.exists(statusResponse));
   Files.writeString(statusRequest,one+" read");String status=snapshot(statusResponse,one);check(status.contains("\"pid\":"+ProcessHandle.current().pid()));check(status.contains("\"ok\":false"));check(status.contains("No reviewed debugger instance"));
   Files.writeString(statusRequest,one+" clear-dfsr");Thread.sleep(350);check(Files.readString(statusResponse).equals(status));
   Files.writeString(statusRequest,two+" read");check(!snapshot(statusResponse,two).equals(status));
  } finally {release.countDown();thread.join(1000);check(!thread.isAlive());}
 }
 public static void main(String[] args) throws Exception {
  type=Class.forName("com.microchip.mplab.mdbcore.RI4Tool.RunLoopHandler");
  Object empty=fresh();pre(empty); // no prior helper, and a never-started helper
  worker(false,false);worker(true,false);worker(false,true);
  Object self=fresh();field(self,"RunThread").set(self,Thread.currentThread());failure(self,"active run-loop");
  diagnostics();System.out.print("{\"ok\":true,\"cases\":13}");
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
    root=Path(__file__).resolve().parents[1]
    agent=root/'vscode/hardware-worker/instruction-breakpoint-fix.jar'
    manifest=json.loads(agent.with_suffix('.json').read_text(encoding='utf8'))
    jar=args.backend/'mdbcore/modules/com-microchip-mplab-mdbcore-RI4Tool.jar'
    name='com/microchip/mplab/mdbcore/RI4Tool/RunLoopHandler'
    with zipfile.ZipFile(jar) as archive:
        original_sha=hashlib.sha256(archive.read(name+'.class')).hexdigest()
    assert original_sha==manifest['run_loop_sha256']
    flags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0
    with tempfile.TemporaryDirectory(prefix='pp-mplab-runloop-') as folder:
        build=Path(folder).resolve()
        assert build.parent==Path(tempfile.gettempdir()).resolve() and build.name.startswith('pp-mplab-runloop-')
        source=build/'MplabRunLoopProbe.java';source.write_text(SOURCE,encoding='utf8')
        subprocess.run([args.java,'-jar',str(args.ecj),'-source','21','-target','21','-d',str(build/'classes'),str(source)],check=True,timeout=30,creationflags=flags)
        jars=sorted(args.backend.rglob('*.jar'))
        classpath=os.pathsep.join(p.as_posix() for p in [build/'classes',*jars])
        arguments=build/'runtime.args';arguments.write_text('--class-path\n"'+classpath+'"\nMplabRunLoopProbe\n',encoding='utf8')
        receipt=build/'receipt.json';env=dict(os.environ,PP_MPLAB_BP_FIX_RECEIPT=str(receipt),PP_HARDWARE_BACKEND_TRACE='1');env.pop('JAVA_TOOL_OPTIONS',None)
        baseline=subprocess.run([args.java,'@'+str(arguments)],capture_output=True,text=True,encoding='utf8',env=env,timeout=20,creationflags=flags)
        assert baseline.returncode!=0 and 'AssertionError' in baseline.stderr and not receipt.exists()
        result=subprocess.run([args.java,'--add-exports=java.base/jdk.internal.org.objectweb.asm=ALL-UNNAMED','-javaagent:'+str(agent),'@'+str(arguments)],capture_output=True,text=True,encoding='utf8',env=env,timeout=20,creationflags=flags)
        assert result.returncode==0,(result.stdout,result.stderr)
        checks=json.loads(result.stdout);assert checks['ok'] and checks['cases']==13
        attested=json.loads(receipt.read_text(encoding='utf8'));assert attested['status']=='applied'
        assert attested['classes'][name]['status']=='applied'
        snapshot=json.loads((build/'pp-thread-dump.json').read_text());assert snapshot['pid']==attested['pid']
    report=dict(ok=True,scope='Actual reviewed class transformed; constructor/PreRun and synthetic thread lifecycle only, no hardware API calls',
                cases=['no previous/never-started helper','stop and join active old helper','late helper startup resets flag','bounded stubborn-helper rejection','self-join rejection'],
                diagnostic_cases=['invalid nonce refused','matching fresh snapshot and JVM PID','duplicate request ignored','new nonce replaces prior response',
                                  'unknown controller command refused','controller probe attests PID and refuses missing session',
                                  'same nonce cannot change read into clear','fresh controller nonce replaces prior response'],
                baseline_without_agent=dict(exit_code=baseline.returncode,unjoined_old_helper_reproduced=True),
                original_class_sha256=original_sha,agent_sha256=hashlib.sha256(agent.read_bytes()).hexdigest(),receipt=attested)
    args.report.write_text(json.dumps(report,indent=2)+'\n',encoding='utf8')
    print(json.dumps(dict(ok=True,cases=13,report=str(args.report))))


if __name__=='__main__':main()

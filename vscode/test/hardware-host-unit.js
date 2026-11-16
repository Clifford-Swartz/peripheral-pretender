/* Real loopback IPC, fake external worker; no device or vendor installation. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),net=require('node:net'),os=require('node:os'),path=require('node:path'),Module=require('node:module'),{EventEmitter}=require('node:events');
async function run(){
 const root=await fs.mkdtemp(path.join(os.tmpdir(),'pp-host-test-')),ext=path.join(root,'microchip.mplab-core-da');
 await fs.mkdir(ext);await fs.writeFile(path.join(ext,'package.json'),JSON.stringify({publisher:'microchip',name:'mplab-core-da'}));
 const other=path.join(root,'unrelated');await fs.mkdir(other);await fs.writeFile(path.join(other,'package.json'),JSON.stringify({publisher:'unrelated',name:'extension'}));
 let descriptor,provider,terminate,cleanupGate,failCleanup=false,frozen=false,holdHello=false,holdPrepare=false,host,connections=[],profiles=[],commands=[];
 const disposable=()=>({dispose(){}});
 const vscode={workspace:{isTrusted:true},env:{appRoot:root},extensions:{getExtension:()=>({extensionPath:ext})},DebugAdapterServer:class{constructor(port,host){this.port=port;this.host=host;}},debug:{
  registerDebugConfigurationProvider:(_type,f)=>{provider=f;return disposable();},
  registerDebugAdapterDescriptorFactory:(_type,f)=>{descriptor=f;return disposable();},
  onDidTerminateDebugSession:f=>{terminate=f;return disposable();},registerDebugAdapterTrackerFactory:()=>disposable(),
 }};
 const child={spawn:(_exe,args,{env})=>{
  assert(args.includes('--disable-extension'));assert(args.includes('unrelated.extension'));
  profiles.push(args[args.indexOf('--user-data-dir')+1]);
  const socket=net.connect({host:'127.0.0.1',port:Number(env.PP_HW_ENDPOINT)});connections.push(socket);
  socket.on('error',()=>{});socket.on('connect',()=>{if(!holdHello)socket.write(JSON.stringify({token:env.PP_HW_TOKEN,event:'hello',pid:9000+profiles.length})+'\n');});
  let input='';socket.on('data',data=>{input+=data;let end;while((end=input.indexOf('\n'))>=0){const m=JSON.parse(input.slice(0,end));commands.push(m.command);input=input.slice(end+1);if(holdPrepare&&m.command==='prepare')continue;socket.write(JSON.stringify({id:m.id,result:m.command==='discover'?{tools:[],kits:[]}:{port:12345,mdfpPath:root}})+'\n');}});
  const timer=setInterval(()=>{if(!frozen)socket.write(JSON.stringify({event:'heartbeat'})+'\n');},50);socket.on('close',()=>clearInterval(timer));
  return new EventEmitter();
 }};
 class FakeJob{
  constructor(_python,_script,env){this.env=env;this.child=new EventEmitter();this.stopped=false;}
  async launch(argv){child.spawn(argv[0],argv.slice(1),{env:this.env});}
  async snapshot(pid){assert.equal(pid,9000+profiles.length);return {processes:[{pid,birth:'638999999991234567',name:'Code.exe'}]};}
  status(){return {kind:'windows-job',active:!this.stopped,stopped:this.stopped,observed_processes:this.stopped?0:1};}
  async stop(){if(cleanupGate)await cleanupGate;if(failCleanup)throw Error('injected cleanup failure');this.stopped=true;this.child.emit('exit',0);}
 }
 const load=Module._load;Module._load=function(id,...args){return id==='vscode'?vscode:id==='child_process'?child:id==='fs/promises'?{...fs,access:async()=>{}}:id==='./debug'?{elfArch:()=> 'avr'}:id==='./windows-hardware-job'?{WindowsHardwareJob:FakeJob}:load.call(this,id,...args);};
 const {HardwareHost,hardwareProperties}=require('../out/hardware');Module._load=load;
 assert.equal(hardwareProperties('arm')['programoptions.smart.program'],'Never');
 assert.equal(hardwareProperties('arm',{'programoptions.smart.program':'Always'})['programoptions.smart.program'],'Always');
 assert.equal(hardwareProperties('avr'),undefined);
 assert.equal(hardwareProperties('arm',{keep:'yes'},'On-demand').useOnDemandDebugStrategy,'true');
 assert.equal(hardwareProperties('arm',{useOnDemandDebugStrategy:'true'},'Preprocess').useOnDemandDebugStrategy,'false');
 assert.equal(hardwareProperties('arm',{keep:'yes'},'Preprocess').keep,'yes');
 assert.throws(()=>hardwareProperties('arm',{},'guess'),/symbolLoadStrategy/);
 try{
  host=new HardwareHost();const config={serial:'dedicated-test-probe',interface:'UPDI',device:'AVR64EA48'};
  await assert.rejects(()=>provider.resolveDebugConfigurationWithSubstitutedVariables(undefined,{}),/literal program/);
  const first=await host.prepare(config);assert.equal(host.status().state,'ready');
  const initialSettings=JSON.parse(await fs.readFile(path.join(profiles.at(-1),'User/settings.json'),'utf8'));
  assert.equal(initialSettings['mplab.platforms.mplabBackend.userDir'],path.join(profiles.at(-1),'mplab-userdir'));
  assert.equal(initialSettings['mplab.platforms.mplabBackend.cacheDir'],path.join(profiles.at(-1),'mplab-cachedir'));
  assert.equal(await provider.resolveDebugConfigurationWithSubstitutedVariables(undefined,first),first);
  await assert.rejects(()=>host.prepare(config),/reserved/);
  const session={id:'one',configuration:first};const adapter=descriptor.createDebugAdapterDescriptor(session);assert.equal(adapter.host,'127.0.0.1');assert.equal(host.status().state,'connected');
  let release;cleanupGate=new Promise(resolve=>release=resolve);terminate(session);
  let reconnected=false;const reconnect=host.prepare(config).then(value=>{reconnected=true;return value;});
  await new Promise(resolve=>setTimeout(resolve,30));assert(!reconnected);assert.equal(host.status().state,'releasing');
  release();const second=await reconnect;cleanupGate=undefined;assert.equal(second.ppHardware.generation,first.ppHardware.generation+1);
  assert.throws(()=>descriptor.createDebugAdapterDescriptor(session),/no longer ready/);
  descriptor.createDebugAdapterDescriptor({id:'two',configuration:second});
  // Freeze the helper heartbeat while PP's own event loop continues to run.
  frozen=true;const now=Date.now;let ticks=0;const clock=setInterval(()=>ticks++,10);
  Date.now=()=>now()+30000;
  try{await new Promise(resolve=>setTimeout(resolve,1200));}finally{Date.now=now;clearInterval(clock);}
  assert(ticks>20);assert.equal(host.status().state,'lost');assert.match(host.status().last_error,/stopped responding/);
  frozen=false;const third=await host.prepare(config);assert(third.ppHardware.generation>second.ppHardware.generation);
  failCleanup=true;await host.stop();assert.equal(host.status().state,'blocked');await assert.rejects(()=>host.prepare(config),/cleanup failed/);
  failCleanup=false;await host.stop();assert.equal(host.status().state,'idle');
  const program=path.join(root,'firmware.elf');await fs.writeFile(program,'fake ELF, arch parser mocked');
  const manual=await provider.resolveDebugConfigurationWithSubstitutedVariables(undefined,{...config,program,tool:'PKOB nano',request:'launch',debugServer:9999});
  assert.equal(manual.type,'pp-hardware');assert.equal(manual.debugServer,undefined);assert.equal(manual.stopOnEntry,true);await host.stop();
  const found=await host.discover();assert.deepEqual(found,{tools:[],kits:[]});assert.equal(host.status().state,'idle');assert.equal(commands.at(-1),'discover');
  const until=async fn=>{const deadline=Date.now()+3000;while(!fn()){assert(Date.now()<deadline);await new Promise(r=>setTimeout(r,5));}};
  holdHello=true;let controller=new AbortController(),count=connections.length;
  let preparing=host.prepare(config,controller.signal);const cancelled=assert.rejects(preparing,/cancel|abort/i);
  await until(()=>connections.length>count);controller.abort();await cancelled;assert.equal(host.status().state,'idle');holdHello=false;
  holdPrepare=true;controller=new AbortController();count=commands.length;
  preparing=host.prepare(config,controller.signal);const cancelledRpc=assert.rejects(preparing,/cancel|abort|stopped/i);
  await until(()=>commands.length>count);controller.abort();await cancelledRpc;assert.equal(host.status().state,'idle');holdPrepare=false;
  const recovered=await host.prepare(config);await host.stop(false,recovered.ppHardware.generation-1);assert.equal(host.status().state,'ready');await host.stop();
  holdHello=true;count=connections.length;let cancelManual,disposed=false;
  const manualPending=provider.resolveDebugConfigurationWithSubstitutedVariables(undefined,{...config,program,tool:'PKOB nano',request:'launch'},
   {isCancellationRequested:false,onCancellationRequested:f=>{cancelManual=f;return {dispose(){disposed=true;}};}});
  const manualCancelled=assert.rejects(manualPending,/cancel|abort/i);
  await until(()=>connections.length>count);cancelManual();await manualCancelled;assert(disposed);assert.equal(host.status().state,'idle');holdHello=false;
  const priorTrace=process.env.PP_HARDWARE_BACKEND_TRACE,priorLevel=process.env.PP_HARDWARE_BACKEND_LOG_LEVEL;
  try{
   process.env.PP_HARDWARE_BACKEND_TRACE='1';delete process.env.PP_HARDWARE_BACKEND_LOG_LEVEL;await host.prepare(config);
   const traced=host.status().diagnostics;assert.equal(traced.log_level,'INFO');assert.equal(traced.profile,profiles.at(-1));
   assert.equal(JSON.parse(await fs.readFile(path.join(traced.profile,'User/settings.json'),'utf8'))['mplab.platforms.logLevel'],'INFO');await host.stop();
   process.env.PP_HARDWARE_BACKEND_LOG_LEVEL='WARNING';await host.prepare(config);assert.equal(host.status().diagnostics.log_level,'WARNING');
   const quiet=JSON.parse(await fs.readFile(path.join(profiles.at(-1),'User/settings.json'),'utf8'));assert.equal(quiet['mplab.platforms.logLevel'],'WARNING');assert(quiet['mplab.platforms.mplabBackend.extraArgs'].every(a=>a.endsWith('level=WARNING')));await host.stop();
   delete process.env.PP_HARDWARE_BACKEND_TRACE;await host.prepare(config);assert.equal(host.status().diagnostics,undefined);
   assert.equal(JSON.parse(await fs.readFile(path.join(profiles.at(-1),'User/settings.json'),'utf8'))['mplab.platforms.logLevel'],undefined);await host.stop();
  }finally{if(priorTrace===undefined)delete process.env.PP_HARDWARE_BACKEND_TRACE;else process.env.PP_HARDWARE_BACKEND_TRACE=priorTrace;if(priorLevel===undefined)delete process.env.PP_HARDWARE_BACKEND_LOG_LEVEL;else process.env.PP_HARDWARE_BACKEND_LOG_LEVEL=priorLevel;}
  console.log('PASS: isolated worker IPC, exclusive probe lease, awaited release/reconnect, stale generations, heartbeat loss, responsive parent and failed-cleanup quarantine.');
 }finally{
  for(const socket of connections)socket.destroy();if(host){await host.stop();host.dispose();}
  for(const dir of [...profiles,root]){assert(path.resolve(dir).startsWith(path.resolve(os.tmpdir())+path.sep));await fs.rm(dir,{recursive:true,force:true});}
 }
}
run().catch(error=>{console.error(error);process.exitCode=1;});

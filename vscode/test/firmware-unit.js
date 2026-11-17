'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),os=require('node:os'),Module=require('node:module');
const load=Module._load;Module._load=function(id,...args){return id==='vscode'?{}:load.call(this,id,...args);};
const {FirmwareWorkflow}=require('../out/agent/firmware'),{checkTranscript}=require('../out/agent/serial-capture');Module._load=load;
async function run(){
 const root=await fs.mkdtemp(path.join(os.tmpdir(),'pp-firmware-test-'));let writes=0,mode='pass',order=[],taskVersion=1,dirty=false,active=false,busy=false,buildWait;
 const config={version:1,build_task:'build',program:'main.elf',target:{device:'AVR64EA48',tool:'PKOB nano',serial:'dedicated',interface:'UPDI'},serial:{completion_line:'DONE',expected_lines:['case1 PASS']},debug_expressions:['observed']};
 const recipe=path.join(root,'.pp/firmware-test.json');await fs.mkdir(path.dirname(recipe));await fs.writeFile(recipe,JSON.stringify(config));
 const resolve=async input=>{const p=path.resolve(root,input);assert(p.startsWith(root+path.sep));return p;};
 const deps={resolve,task:async()=>({version:taskVersion}),dirty:()=>dirty,busy:()=>busy,
  build:async(_label,signal)=>{
   order.push('build');await assert.rejects(()=>fs.stat(path.join(root,'main.elf')),e=>e.code==='ENOENT','An incremental builder must see a missing output so it relinks');
   if(mode==='build_cancel')await new Promise((r,j)=>{buildWait=true;signal.addEventListener('abort',()=>j(Error('cancelled')),{once:true});});
   if(mode==='missing_exit')return {running:false};if(mode==='stale')return {running:false,exit_code:0};
   await fs.writeFile(path.join(root,'main.elf'),Buffer.alloc(32,++writes));await fs.utimes(path.join(root,'main.elf'),new Date(),new Date(Date.now()+writes*1000));
   return {exit_code:0,running:false};
  },debug:async(name,args)=>{
   order.push(name);
   if(name==='status')return active?{active_session:'manual'}:mode==='quarantine'&&order.includes('start_hardware')?{hardware_host:{state:'blocked'}}:{};
   if(name==='start_hardware'){assert(args.program.includes(path.join('runs','')));assert.notEqual(args.program,path.join(root,'main.elf'));return {started:true,active_session:'owned',sessions:[{target:'physical',session_id:'owned'}]};}
   if(name==='wait')return {current_stop:{session_id:'owned',stop_id:1}};
   if(name==='resume'){assert(order.includes('capture_ready'));assert(order.includes('capture_start'));return {};}
   if(name==='snapshot')return {expressions:[{expression:'observed',result:'42'}],frames:[{name:'main'}]};
   if(name==='control'){assert.equal(args.session_id,'owned');if(args.action==='stop'&&mode==='cleanup_fail')throw Error('injected transport failure');return {};}
   throw Error(name);
  },capture:()=>({ready:Promise.resolve().then(()=>{if(mode==='serial_identity_failure')throw Error('Exact physical USB serial not found');order.push('capture_ready');return {port:'physical',usb_serial:'dedicated'};}),result:Promise.resolve({text:mode==='fail'?'case1 FAIL\nPP:EXIT 1\n':'case1 PASS\nDONE\n',reason:mode==='fail'?'firmware_exit':mode==='capture_timeout'?'timeout':'complete',bytes:16,duration_ms:1}),start(){order.push('capture_start');},async stop(){order.push('capture_closed');}}),
 };
 const workflow=new FirmwareWorkflow(deps);
 const verify=async()=>{order=[];const p=await workflow.plan();return workflow.verify(undefined,p.plan_id);};
 try{
  const defaultCapture=await workflow.plan();assert.equal(defaultCapture.serial.max_bytes,undefined);
  config.serial.max_bytes=262144;await fs.writeFile(recipe,JSON.stringify(config));const largerCapture=await workflow.plan();assert.equal(largerCapture.serial.max_bytes,262144);assert.notEqual(largerCapture.plan_id,defaultCapture.plan_id);
  config.serial.max_bytes=131072;await fs.writeFile(recipe,JSON.stringify(config));const changedCapture=await workflow.verify(undefined,largerCapture.plan_id);assert.equal(changedCapture.status,'incomplete');assert.match(changedCapture.error,/changed/);assert.equal(writes,0);
  for(const bound of [null,true,0,1023,262145,'131072',1.5]){config.serial.max_bytes=bound;await fs.writeFile(recipe,JSON.stringify(config));await assert.rejects(()=>workflow.plan(),/max_bytes/);}
  delete config.serial.max_bytes;await fs.writeFile(recipe,JSON.stringify(config));
  let r=await verify();assert.equal(r.status,'passed');assert(r.debugger_disconnected);assert(r.firmware_sha256);assert.equal(JSON.parse(await fs.readFile(r.report_path)).status,'passed');assert(order.indexOf('capture_closed')<order.lastIndexOf('control'));
  mode='fail';r=await verify();assert.equal(r.status,'failed');assert.equal(r.serial.checks.firmware_exit_code,1);assert.equal(r.debug_snapshot.target,'physical');assert(r.debugger_disconnected);
  mode='missing_exit';r=await verify();assert.equal(r.status,'incomplete');assert(!order.includes('start_hardware'));
  mode='stale';r=await verify();assert.equal(r.status,'incomplete');assert.match(r.error,/fresh ELF/);assert(r.previous_artifact_restored);assert(!order.includes('start_hardware'));
  mode='pass';dirty=true;r=await verify();assert.equal(r.status,'incomplete');assert(!order.includes('build'));dirty=false;
  busy=true;const beforeBusy=await fs.readFile(path.join(root,'main.elf'));r=await verify();assert.equal(r.status,'incomplete');assert(!order.includes('build'));assert.deepEqual(await fs.readFile(path.join(root,'main.elf')),beforeBusy);busy=false;
  deps.waitForIdle=async()=>{order.push('wait_idle');busy=false;};busy=true;r=await verify();assert.equal(r.status,'passed');assert(order.indexOf('wait_idle')<order.indexOf('build'));delete deps.waitForIdle;
  active=true;r=await verify();assert.equal(r.status,'incomplete');assert(!order.includes('build'));active=false;
  let p=await workflow.plan();taskVersion++;order=[];r=await workflow.verify(undefined,p.plan_id);assert.match(r.error,/changed/);assert(!order.includes('build'));
  mode='cleanup_fail';r=await verify();assert.equal(r.status,'incomplete');assert(r.cleanup_error);
  mode='serial_identity_failure';r=await verify();assert.equal(r.status,'incomplete');assert(r.debugger_disconnected);assert(!order.includes('resume'));
  mode='capture_timeout';r=await verify();assert.equal(r.status,'incomplete');assert(r.debugger_disconnected);
  mode='quarantine';r=await verify();assert.equal(r.status,'incomplete');assert(r.cleanup_error);
  mode='build_cancel';p=await workflow.plan();const pending=workflow.verify(undefined,p.plan_id);while(!buildWait)await new Promise(r=>setImmediate(r));await assert.rejects(()=>workflow.verify(undefined,p.plan_id),/already running/);workflow.stop();r=await pending;assert.equal(r.status,'cancelled');assert(!workflow.running);
  const serial={completion_line:'DONE',expected_lines:['PASS'],forbidden_lines:['BAD']};
  assert(!checkTranscript(serial,{text:'NOT PASS\nDONE\n',reason:'complete'}).passed);
  assert(!checkTranscript(serial,{text:'PASS\nDONE',reason:'complete'}).passed);
  assert(!checkTranscript(serial,{text:'PASS\nBAD\nDONE\n',reason:'complete'}).passed);
  assert(!checkTranscript(serial,{text:'PASS\nDONE\n',reason:'timeout'}).passed);
  assert(!checkTranscript(serial,{text:'PASS\nPP:EXIT 1\nDONE\n',reason:'complete'}).passed);
  assert(!checkTranscript(serial,{startup_text:'BAD\n',text:'PASS\nDONE\n',reason:'complete'}).passed);
  assert(!checkTranscript(serial,{startup_text:'PP:EXIT 1\n',text:'PASS\nDONE\n',reason:'complete'}).passed);
  console.log('PASS: firmware workflow ordering, immutable ELF/evidence, failing UART, unknown build exit, stale artifact, dirty files, manual session isolation, changed approval, cleanup failure and cancellation.');
 }finally{assert(path.resolve(root).startsWith(path.resolve(os.tmpdir())+path.sep));await fs.rm(root,{recursive:true,force:true});}
}
run().catch(e=>{console.error(e);process.exitCode=1;});

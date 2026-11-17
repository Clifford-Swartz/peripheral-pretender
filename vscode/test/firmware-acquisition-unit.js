'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),os=require('node:os'),crypto=require('node:crypto'),Module=require('node:module');
const load=Module._load;Module._load=function(id,...args){return id==='vscode'?{}:load.call(this,id,...args);};
const {FirmwareWorkflow}=require('../out/agent/firmware'),{validateAcquisitionEvidence}=require('../out/agent/firmware-acquisition');Module._load=load;
const sha=b=>crypto.createHash('sha256').update(b).digest('hex');
async function run(){
 const root=await fs.mkdtemp(path.join(os.tmpdir(),'pp-acquisition-')),file=path.join(root,'recipe.json');
 const policy={debugger:'released',echo_prefix:'echo=',delay_ms:5,simulation_delay_ms:10};
 const recipe={version:1,build_task:'build',program:'main.elf',target:{device:'test',tool:'dedicated',serial:'dedicated',interface:'SWD'},serial:{completion_line:'PP:EXIT 0',expected_lines:['PASS']},simulation:{board:'test',engine:'renode'},acquisition:policy};
 let mode='',active=false,sent=[],commands=[],starts=0,builds=0,generation=0,resolveCapture,signal;
 const host=()=>({state:active?'connected':'idle',generation,process_guard:{stopped:!active,observed_processes:active?2:0}});
 const text=nonce=>`echo=${nonce}\nPASS\nPP:EXIT 0\n`;
 const serial=(nonce,physical)=>{const raw=Buffer.from(text(nonce));return {text:raw.toString(),reason:'complete',bytes:raw.length,duration_ms:1,raw_base64:raw.toString('base64'),raw_sha256:sha(raw),...(physical?{start_transmission:{bytes:33,sha256:sha(Buffer.from(nonce+'\n')),duration_ms:1}}:{})};};
 const deps={resolve:async p=>{const v=path.resolve(root,p);assert(v.startsWith(root+path.sep));return v;},task:async()=>({name:'build'}),dirty:()=>false,
  build:async()=>{builds++;await fs.writeFile(path.join(root,'main.elf'),Buffer.alloc(32,1));return {exit_code:0};},
  simulationPlan:async c=>({...c,runtime:{sha256:'model'},coverage:{gaps:[]}}),
  simulate:async r=>{const input=Buffer.from(r.uart_stimulus.base64,'base64'),nonce=input.toString().trim();return {firmware_sha256:r.firmware_sha256,serial:serial(nonce,false),runner:{status:'exit',exit_code:0,uart_stimulus:{bytes:33,sha256:sha(input),delay_s:r.uart_stimulus.delay_ms/1000,transport:'Renode console WriteChar queue'}},coverage:{gaps:[]}};},
  debug:async(name,args)=>{
   commands.push([name,args]);if(name==='status')return {active_session:active?'owned':undefined,hardware_host:host()};
   if(name==='start_hardware'){starts++;generation++;active=true;return {started:true,active_session:'owned',sessions:[{target:'physical',session_id:'owned'}],hardware_host:host()};}
   if(name==='wait')return {current_stop:{session_id:'owned',stop_id:1}};
   if(name==='resume'&&mode==='cancel-delay')setImmediate(()=>workflow.stop());
   if(name==='control'){
    assert.equal(args.session_id,'owned');
    if(args.action==='detach'){
     if(mode==='unsupported')throw Error('Adapter does not advertise terminateDebuggee selection');
     active=false;if(mode==='cancel-release')workflow.stop();
     return {requested:'detach',target_execution:'not_verified',hardware_host:mode==='nonempty'?{...host(),process_guard:{stopped:false,observed_processes:1}}:mode==='generation'?{...host(),generation:generation-1}:host()};
    }
    active=false;
   }return {};
  },capture:(_c,s)=>{
   signal=s;let reject;const result=new Promise((r,j)=>{resolveCapture=r;reject=j;});void result.catch(()=>{});
   const abort=()=>reject(Error('cancelled'));s.addEventListener('abort',abort,{once:true});
   return {ready:Promise.resolve({port:'physical',usb_serial:'dedicated'}),result,start(payload){
    sent.push(Buffer.from(payload));const nonce=payload.toString().trim();if(policy.debugger==='released')assert.equal(active,false);
    const observed=serial(nonce,true);if(mode==='bad-echo')observed.text=observed.text.replace(nonce,'0'.repeat(32));
    if(mode==='bad-receipt')observed.start_transmission.sha256='0'.repeat(64);resolveCapture(observed);
   },async stop(){s.removeEventListener('abort',abort);}};
  }};
 const workflow=new FirmwareWorkflow(deps);
 async function save(v=recipe){await fs.writeFile(file,JSON.stringify(v));}
 async function verify(){sent=[];commands=[];const p=await workflow.plan(file);return workflow.verify(file,p.plan_id);}
 try{
  await save();let r=await verify();assert.equal(r.status,'passed');assert.equal(sent.length,1);assert.equal(r.acquisition.target_execution,'verified_by_fresh_uart_challenge');assert.equal(commands.filter(([n,a])=>n==='control'&&a.action==='stop').length,0);
  let full=JSON.parse(await fs.readFile(r.report_path));validateAcquisitionEvidence(full.plan,full);const first=r.acquisition.nonce;
  r=await verify();assert.equal(r.status,'passed');assert.notEqual(r.acquisition.nonce,first);
  for(const mutate of [r=>r.acquisition.stimulus.sha256='0'.repeat(64),r=>r.acquisition.nonce='0'.repeat(32),r=>r.acquisition.target_execution='running',r=>r.acquisition.release_status.hardware_host.process_guard.observed_processes=1,r=>r.acquisition.release_confirmed_at='2099-01-01T00:00:00Z',r=>r.simulation.runner.uart_stimulus.sha256='0'.repeat(64)]){const altered=structuredClone(full);mutate(altered);assert.throws(()=>validateAcquisitionEvidence(altered.plan,altered));}
  for(mode of ['unsupported','nonempty','generation']){r=await verify();assert.equal(r.status,'incomplete');assert.equal(sent.length,0);assert.equal(active,false);}
  for(mode of ['cancel-delay','cancel-release']){r=await verify();assert.equal(r.status,'cancelled');assert.equal(sent.length,0);assert.equal(active,false);assert(signal.aborted);}
  for(mode of ['bad-echo','bad-receipt']){r=await verify();assert.equal(r.status,'diverged');assert.equal(r.serial.checks.challenge.passed,false);}
  mode='';policy.debugger='attached';await save();r=await verify();assert.equal(r.status,'passed');assert(commands.some(([n,a])=>n==='control'&&a.action==='stop'));assert(!commands.some(([n,a])=>n==='control'&&a.action==='detach'));
  const before=await workflow.plan(file);policy.debugger='released';await save();const count=builds;r=await workflow.verify(file,before.plan_id);assert.equal(r.status,'incomplete');assert.equal(builds,count);
  for(const acquisition of [null,[],{}, {...policy,debugger:'terminate'},{...policy,delay_ms:0},{...policy,simulation_delay_ms:true},{...policy,echo_prefix:'bad\n'}, {...policy,extra:1}]){await save({...recipe,acquisition});await assert.rejects(()=>workflow.plan(file));}
  await save({...recipe,simulation:{board:'test',engine:'qemu'}});await assert.rejects(()=>workflow.plan(file),/requires Renode/);
  await save({...recipe,debug_expressions:['x']});await assert.rejects(()=>workflow.plan(file),/cannot run after/);
  assert(starts>0);console.log('PASS: saved challenge/release ordering, independent receipts, fresh nonces, failed release blocks transmission, cancellation, changed plans and retained-proof tampering.');
 }finally{assert(root.startsWith(path.resolve(os.tmpdir())+path.sep));await fs.rm(root,{recursive:true,force:true});}
}
run().catch(e=>{console.error(e);process.exitCode=1;});

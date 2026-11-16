'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),os=require('node:os'),Module=require('node:module'),crypto=require('node:crypto'),cp=require('node:child_process');
const load=Module._load;Module._load=function(id,...args){return id==='vscode'?{}:load.call(this,id,...args);};
const {FirmwareWorkflow}=require('../out/agent/firmware');Module._load=load;
const digest=bytes=>crypto.createHash('sha256').update(bytes).digest('hex');
async function main(){
 const root=await fs.mkdtemp(path.join(os.tmpdir(),'pp-resume-unit-')),suitePath=path.join(root,'suite.json');
 const target={device:'PIC32CM5164JH01048',tool:'nano',serial:'dedicated',interface:'SWD'},execution={mips:48,max_block_size:1};
 const recipe=id=>({version:1,build_task:id,program:id+'.elf',target,serial:{completion_line:'PP:EXIT 0',expected_lines:['PASS']},simulation:{board:'ev29g58a',revision:2,execution}});
 const suite={version:1,board:'ev29g58a',device:target.device,serial:target.serial,cases:['one','two'].map(id=>({id,peripheral:id,scope:'behavior',config_path:id+'.json'})),gaps:[]};
 let builds=[],programs=0,simulations=0,current,waiting=false,mode='cancel-two',runtime=1,generation={one:1,two:2};
 const serial=()=>{const raw=Buffer.from('PASS\nPP:EXIT 0\n');return {text:raw.toString(),startup_text:'',synchronized:true,reason:'complete',bytes:raw.length,duration_ms:1,raw_base64:raw.toString('base64'),raw_sha256:digest(raw)};};
 const deps={resolve:async p=>{const result=path.resolve(root,p);assert(result.startsWith(root+path.sep));return result;},dirty:()=>false,task:async id=>({name:id}),
  simulationPlan:async c=>({...c,runtime:{sha256:'runtime-'+runtime},coverage:{gaps:[]}}),
  build:async id=>{current=id;builds.push(id);await fs.writeFile(path.join(root,id+'.elf'),Buffer.alloc(32,generation[id]));return {exit_code:0};},
  simulate:async(req,signal)=>{simulations++;if(mode==='cancel-two'&&current==='two'){waiting=true;await new Promise((_,reject)=>signal.addEventListener('abort',()=>reject(Error('cancelled')),{once:true}));}
   return {serial:serial(),status:'passed',firmware_sha256:req.firmware_sha256,runner:{status:'exit',exit_code:0,execution:{verified:true,before:execution,after:execution}},coverage:{gaps:[]}};},
  debug:async name=>{if(name==='status')return {hardware_host:{state:'idle'}};if(name==='start_hardware'){programs++;return {started:true,active_session:'owned',sessions:[{session_id:'owned',target:'physical'}]};}if(name==='wait')return {current_stop:{session_id:'owned',stop_id:1}};return {};},
  capture:()=>({ready:Promise.resolve({port:'test'}),result:Promise.resolve(serial()),start(){},async stop(){}})};
 const counters=()=>{builds=[];programs=0;simulations=0;};
 const verify=async(workflow,resume)=>{const p=await workflow.suitePlan(suitePath,undefined,resume);return workflow.verifySuite(suitePath,p.plan_id,undefined,resume);};
 try{
  for(const id of ['one','two'])await fs.writeFile(path.join(root,id+'.json'),JSON.stringify(recipe(id)));await fs.writeFile(suitePath,JSON.stringify(suite));
  let workflow=new FirmwareWorkflow(deps),plan=await workflow.suitePlan(suitePath),pending=workflow.verifySuite(suitePath,plan.plan_id);
  while(!waiting)await new Promise(r=>setImmediate(r));workflow.stop();const cancelled=await pending;
  assert.equal(cancelled.status,'cancelled');assert.deepEqual(cancelled.results.map(r=>r.status),['passed','cancelled']);assert.equal(programs,1);
  const sourceBytes=await fs.readFile(cancelled.report_path),sourceHash=digest(sourceBytes),source=JSON.parse(sourceBytes);
  counters();mode='pass';workflow=new FirmwareWorkflow(deps);plan=await workflow.suitePlan(suitePath,undefined,cancelled.report_path);
  assert.deepEqual(plan.resume.candidates.map(c=>c.id),['one']);let result=await workflow.verifySuite(suitePath,plan.plan_id,undefined,cancelled.report_path);
  assert.equal(result.status,'passed');assert(result.completed);assert.deepEqual(result.results.map(r=>r.status),['reused','passed']);assert.equal(result.counts.reused,1);assert.equal(result.uniform_fresh_run,false);
  assert.deepEqual(builds,['one','two']);assert.equal(programs,1);assert.equal(simulations,1);assert.equal(digest(await fs.readFile(cancelled.report_path)),sourceHash);
  const reused=JSON.parse(await fs.readFile(result.results[0].report_path));assert.equal(reused.fresh_hardware_run,false);assert.equal(reused.hardware_status,'retained');assert.equal(reused.reused_from.report_path,cancelled.results[0].report_path);
  counters();workflow=new FirmwareWorkflow(deps);const repeated=await verify(workflow,result.report_path);
  assert.deepEqual(repeated.results.map(r=>r.status),['reused','reused']);assert.equal(programs,0);assert.equal(simulations,0);assert.deepEqual(builds,['one','two']);
  counters();generation.one=9;workflow=new FirmwareWorkflow(deps);const changed=await verify(workflow,result.report_path);
  assert.deepEqual(changed.results.map(r=>r.status),['passed','reused']);assert.equal(programs,1);assert.equal(simulations,1);generation.one=1;
  counters();runtime++;workflow=new FirmwareWorkflow(deps);plan=await workflow.suitePlan(suitePath,undefined,cancelled.report_path);assert.equal(plan.resume.candidates.length,0);const fresh=await workflow.verifySuite(suitePath,plan.plan_id,undefined,cancelled.report_path);assert(fresh.uniform_fresh_run);assert.equal(programs,2);runtime--;
  counters();workflow=new FirmwareWorkflow(deps);plan=await workflow.suitePlan(suitePath,undefined,cancelled.report_path);const childPath=cancelled.results[0].report_path,childBytes=await fs.readFile(childPath),child=JSON.parse(childBytes);child.extra='changed-after-plan';await fs.writeFile(childPath,JSON.stringify(child));
  result=await workflow.verifySuite(suitePath,plan.plan_id,undefined,cancelled.report_path);assert.equal(result.status,'incomplete');assert.equal(programs,0);assert.equal(builds.length,0);await fs.writeFile(childPath,childBytes);
  const snapshot=child.programmed_file,elfBytes=await fs.readFile(snapshot);await fs.writeFile(snapshot,Buffer.alloc(32,99));await assert.rejects(()=>workflow.suitePlan(suitePath,undefined,cancelled.report_path),/ELF snapshot changed/);await fs.writeFile(snapshot,elfBytes);
  child.serial.raw_sha256='0'.repeat(64);await fs.writeFile(childPath,JSON.stringify(child));await assert.rejects(()=>workflow.suitePlan(suitePath,undefined,cancelled.report_path),/transcript evidence/);await fs.writeFile(childPath,childBytes);
  source.status='running';source.owner_pid=process.pid;await fs.writeFile(cancelled.report_path,JSON.stringify(source));await assert.rejects(()=>workflow.suitePlan(suitePath,undefined,cancelled.report_path),/owner still exists/);
  const dead=cp.spawn(process.execPath,['-e','process.exit(0)'],{windowsHide:true});await new Promise((resolve,reject)=>{dead.on('error',reject);dead.on('exit',resolve);});source.owner_pid=dead.pid;await fs.writeFile(cancelled.report_path,JSON.stringify(source));
  plan=await workflow.suitePlan(suitePath,undefined,cancelled.report_path);assert.equal(plan.resume.owner_confirmed_stopped,true);assert.equal(plan.resume.candidates.length,1);await fs.writeFile(cancelled.report_path,sourceBytes);
  const other={...source,plan:{...source.plan,serial:'other'}};await fs.writeFile(cancelled.report_path,JSON.stringify(other));await assert.rejects(()=>workflow.suitePlan(suitePath,undefined,cancelled.report_path),/different suite or exact target/);await fs.writeFile(cancelled.report_path,sourceBytes);
  for(const id of ['one','two'])await fs.writeFile(path.join(root,id+'.json'),JSON.stringify({...recipe(id),comparison:{uart:'normalized-bytes'}}));
  counters();workflow=new FirmwareWorkflow(deps);const strict=await verify(workflow);assert.equal(strict.status,'passed');
  workflow=new FirmwareWorkflow(deps);plan=await workflow.suitePlan(suitePath,undefined,strict.report_path);assert.equal(plan.resume.candidates.length,2);
  const strictChildPath=strict.results[0].report_path,strictChild=JSON.parse(await fs.readFile(strictChildPath)),raw=Buffer.from('additional observation\nPASS\nPP:EXIT 0\n');
  strictChild.simulation.serial={...strictChild.simulation.serial,text:raw.toString(),bytes:raw.length,raw_base64:raw.toString('base64'),raw_sha256:digest(raw)};
  await fs.writeFile(strictChildPath,JSON.stringify(strictChild));await assert.rejects(()=>workflow.suitePlan(suitePath,undefined,strict.report_path),/strict UART comparison/);
  console.log('PASS: partial cancellation, fresh-host rebuild/reuse, changed ELF/runtime rechecks, repeated resumes, immutable source evidence, transcript integrity, strict comparison, exact target and owner liveness.');
 }finally{assert(root.startsWith(path.resolve(os.tmpdir())+path.sep));await fs.rm(root,{recursive:true,force:true});}
}
main().catch(e=>{console.error(e);process.exitCode=1;});

'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),os=require('node:os'),Module=require('node:module');
const load=Module._load;Module._load=function(id,...args){return id==='vscode'?{}:load.call(this,id,...args);};
const {FirmwareWorkflow,MAX_FIRMWARE_CASES}=require('../out/agent/firmware');Module._load=load;
async function run(){
 const root=await fs.mkdtemp(path.join(os.tmpdir(),'pp-matrix-unit-')),suitePath=path.join(root,'suite.json');
 const target={device:'PIC32CM5164JH01048',tool:'nano',serial:'dedicated',interface:'SWD'};
 const recipe=id=>({version:1,build_task:id,program:id+'.elf',target,serial:{completion_line:'PP:EXIT 0',expected_lines:['PASS']},simulation:{board:'ev29g58a'}});
 const suite={version:1,board:'ev29g58a',device:target.device,serial:target.serial,cases:['one','two'].map(id=>({id,peripheral:id,scope:'behavior',config_path:id+'.json'})),gaps:[]};
 let builds=[],programs=0,mode='pass',current,waiting=false;
 const transcript=fail=>({text:fail?'FAIL\nPP:EXIT 1\n':'PASS\nPP:EXIT 0\n',reason:fail?'firmware_exit':'complete',bytes:20,duration_ms:1});
 const deps={resolve:async p=>{const f=path.resolve(root,p);assert(f.startsWith(root+path.sep));return f;},dirty:()=>false,task:async id=>({name:id}),
  simulationPlan:async c=>({...c,runtime:{sha256:'fixed'},coverage:{gaps:[]}}),
  build:async(id,signal)=>{current=id;builds.push(id);assert(workflow.running);await assert.rejects(()=>workflow.verify('one.json','stale'),/already running/);
   await fs.writeFile(path.join(root,id+'.elf'),Buffer.alloc(32,builds.length));
   if(mode==='edit_future'&&id==='one')await fs.writeFile(path.join(root,'two.json'),JSON.stringify({...recipe('two'),build_timeout_ms:10000}));
   return {exit_code:0};},
  simulate:async(req,signal)=>{if(mode==='cancel'){waiting=true;await new Promise((_,reject)=>signal.addEventListener('abort',()=>reject(Error('cancelled')),{once:true}));}
   return {serial:transcript(mode==='fail'&&current==='one'),firmware_sha256:req.firmware_sha256,runner:{status:'exit',exit_code:mode==='fail'&&current==='one'?1:0},coverage:{gaps:[]}};},
  debug:async(name)=>{if(name==='status')return {hardware_host:{state:mode==='cleanup'&&programs?'quarantined':'idle'}};
   if(name==='start_hardware'){programs++;return {started:true,active_session:'own',sessions:[{session_id:'own',target:'physical'}]};}
   if(name==='wait')return {current_stop:{session_id:'own',stop_id:1}};return {};},
  capture:()=>({ready:Promise.resolve({port:'test'}),result:Promise.resolve(transcript(mode==='fail'&&current==='one')),start(){},async stop(){}})};
 const workflow=new FirmwareWorkflow(deps);
 const reset=async()=>{builds=[];programs=0;mode='pass';waiting=false;for(const id of ['one','two'])await fs.writeFile(path.join(root,id+'.json'),JSON.stringify(recipe(id)));await fs.writeFile(suitePath,JSON.stringify(suite));};
 const verify=async()=>{const p=await workflow.suitePlan(suitePath);return workflow.verifySuite(suitePath,p.plan_id);};
 try{
  await reset();let p=await workflow.suitePlan(suitePath);assert.equal(p.engine,'renode');assert.equal(p.cases.length,2);
  let r=await workflow.verifySuite(suitePath,p.plan_id);assert.equal(r.status,'passed');assert(r.completed);assert.deepEqual(builds,['one','two']);assert.equal(programs,2);assert.equal(r.counts.passed,2);assert.equal(JSON.parse(await fs.readFile(r.report_path)).status,'passed');
  await reset();mode='fail';r=await verify();assert(r.completed);assert.equal(r.status,'failed');assert.deepEqual(builds,['one','two']);assert.equal(r.counts.failed,1);
  await reset();await fs.writeFile(suitePath,JSON.stringify({...suite,gaps:[{peripheral:'FREQM',kind:'fixture',detail:'external clock required'}]}));r=await verify();assert.equal(r.status,'coverage_gap');assert.equal(r.counts.passed,2);assert.equal(r.gaps.length,1);
  await reset();await fs.writeFile(path.join(root,'two.json'),JSON.stringify({...recipe('two'),target:{...target,serial:'other'}}));await assert.rejects(()=>workflow.suitePlan(suitePath),/mismatch/);assert.equal(builds.length,0);
  await reset();await fs.writeFile(path.join(root,'two.json'),JSON.stringify({...recipe('two'),simulation:{board:'ev29g58a',revision:2}}));await assert.rejects(()=>workflow.suitePlan(suitePath),/simulation revision/);assert.equal(builds.length,0);
  await reset();const execution={mips:48,max_block_size:1};await fs.writeFile(path.join(root,'two.json'),JSON.stringify({...recipe('two'),simulation:{board:'ev29g58a',execution}}));await assert.rejects(()=>workflow.suitePlan(suitePath),/execution settings/);assert.equal(builds.length,0);
  await fs.writeFile(path.join(root,'one.json'),JSON.stringify({...recipe('one'),simulation:{board:'ev29g58a',execution}}));p=await workflow.suitePlan(suitePath);assert.deepEqual(p.simulation_execution,execution);
  await fs.writeFile(path.join(root,'two.json'),JSON.stringify({...recipe('two'),simulation:{board:'ev29g58a',execution:{...execution,max_block_size:2}}}));r=await workflow.verifySuite(suitePath,p.plan_id);assert.equal(r.status,'incomplete');assert.equal(builds.length,0);assert.equal(programs,0);
  await reset();p=await workflow.suitePlan(suitePath);await fs.writeFile(path.join(root,'two.json'),JSON.stringify({...recipe('two'),build_timeout_ms:10000}));r=await workflow.verifySuite(suitePath,p.plan_id);assert.equal(r.status,'incomplete');assert.equal(programs,0);assert.equal(builds.length,0);
  await reset();mode='edit_future';r=await verify();assert.equal(r.status,'incomplete');assert.equal(programs,1);assert.deepEqual(builds,['one']);assert.equal(r.results.length,2);assert.equal(r.results[0].status,'passed');assert.equal(r.results[1].status,'incomplete');
  await reset();mode='cleanup';r=await verify();assert.equal(r.status,'incomplete');assert.equal(programs,1);assert.deepEqual(builds,['one']);
  await reset();mode='cancel';p=await workflow.suitePlan(suitePath);const pending=workflow.verifySuite(suitePath,p.plan_id);while(!waiting)await new Promise(r=>setImmediate(r));
  await assert.rejects(()=>workflow.verifySuite(suitePath,p.plan_id),/already running/);workflow.stop();r=await pending;assert.equal(r.status,'cancelled');assert.equal(programs,0);assert.equal(r.results.length,1);assert(!r.completed);assert(!workflow.running);assert.equal(JSON.parse(await fs.readFile(r.report_path)).status,'cancelled');
  await reset();assert.equal((await workflow.suitePlan(suitePath,['two'])).cases.length,1);await assert.rejects(()=>workflow.suitePlan(suitePath,['two','two']),/unique/);await assert.rejects(()=>workflow.suitePlan(suitePath,['unknown']),/existing/);
  // A growing catalog must permit a subset beyond the old32-case boundary,
  // while retaining an explicit upper bound before any build/program action.
  await reset();const expanded=n=>({...suite,cases:Array.from({length:n},(_,i)=>({id:'case'+i,peripheral:'core',scope:'bounded probe',config_path:'case'+i+'.json'}))});
  for(let i=0;i<=MAX_FIRMWARE_CASES;i++)await fs.writeFile(path.join(root,'case'+i+'.json'),JSON.stringify(recipe('case'+i)));
  await fs.writeFile(suitePath,JSON.stringify(expanded(33)));p=await workflow.suitePlan(suitePath,['case32']);assert.deepEqual(p.cases.map(c=>c.id),['case32']);
  await fs.writeFile(suitePath,JSON.stringify(expanded(MAX_FIRMWARE_CASES)));assert.equal((await workflow.suitePlan(suitePath)).cases.length,MAX_FIRMWARE_CASES);
  await fs.writeFile(suitePath,JSON.stringify(expanded(MAX_FIRMWARE_CASES+1)));await assert.rejects(()=>workflow.suitePlan(suitePath),new RegExp('1..'+MAX_FIRMWARE_CASES+' cases'));
  assert.equal(builds.length,0);assert.equal(programs,0);
  console.log('PASS: matrix preflight, immutable approval, per-case evidence, failure continuation, explicit gaps, future edits, exclusive lease, cleanup stop and cancellation.');
 }finally{assert(root.startsWith(path.resolve(os.tmpdir())+path.sep));await fs.rm(root,{recursive:true,force:true});}
}
run().catch(e=>{console.error(e);process.exitCode=1;});

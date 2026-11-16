/* Real isolated Python helper transport; no firmware or physical board runs. */
'use strict';
const assert=require('node:assert/strict'),Module=require('node:module'),cp=require('node:child_process'),{EventEmitter}=require('node:events'),{PassThrough}=require('node:stream');
const originalLoad=Module._load;
Module._load=function(id,...args){return id==='vscode'?{workspace:{getConfiguration:()=>({get:(_key,fallback)=>fallback})}}:originalLoad.call(this,id,...args);};
const {simulationRequest,MAX_SIMULATION_REQUEST_BYTES}=require('../out/agent/firmware-simulation');Module._load=originalLoad;
async function responseBounds(){
 const savedSpawn=cp.spawn;let killed=0,closed=0,spawns=0,payload;
 cp.spawn=()=>{
  spawns++;const child=new EventEmitter();child.stdin=new PassThrough();child.stdout=new PassThrough();child.stderr=new PassThrough();
  let ended=false;const close=()=>{if(!ended){ended=true;closed++;child.emit('close',0);}};
  child.kill=()=>{killed++;setImmediate(close);return true;};
  child.stdin.once('data',()=>setImmediate(()=>{child.stdout.write(payload);setImmediate(close);}));return child;
 };
 try{
  const request={action:'run',simulation:{timeout_ms:1000},serial:{}},padding='x'.repeat(3*1024*1024);
  payload=JSON.stringify({result:{padding}});
  await assert.rejects(simulationRequest(request),/exceeded its configured limit/);assert.equal(killed,1);assert.equal(closed,1);
  const larger=await simulationRequest({...request,serial:{max_bytes:262144}});assert.equal(larger.padding,padding);assert.equal(killed,1);assert.equal(closed,2);
  payload=JSON.stringify({result:{padding:'x'.repeat(4*1024*1024)}});
  await assert.rejects(simulationRequest({...request,serial:{max_bytes:262144}}),/exceeded its configured limit/);assert.equal(killed,2);assert.equal(closed,3);
  for(const max_bytes of [null,true,0,1023,262145,'131072',1.5])await assert.rejects(simulationRequest({...request,serial:{max_bytes}}),/max_bytes/);
  assert.equal(spawns,3,'Invalid capture bounds must not spawn a helper');
 }finally{cp.spawn=savedSpawn;}
}
async function run(){
 const originalSpawn=cp.spawn;let spawns=0;
 cp.spawn=function(...args){spawns++;return originalSpawn.apply(this,args);};
 try{
  const padding='\u03bc'.repeat(20000),request={action:'plan',config:{board:'ev29g58a',device:'PIC32CM5164JH01048',engine:'renode',revision:2,timeout_ms:1000,required_features:['firmware'],transport_padding:padding}};
  assert(Buffer.byteLength(JSON.stringify(request)+'\n','utf8')>32769);
  const result=await simulationRequest(request);assert.equal(result.transport_padding,padding);assert.equal(result.revision,2);assert(result.runtime);assert.equal(spawns,1);
  for(const id of ['observed-nominal','published-max']){
   const planned=await simulationRequest({...request,config:{...request.config,nvm_timing_profile:id}});
   assert.equal(planned.nvm_timing.id,id);assert.equal(planned.nvm_timing.is_stress_scenario,id==='published-max');
   assert.equal(planned.coverage.gaps.some(g=>g.kind==='simulation_scenario'),id==='published-max');
  }
  const beforeOversize=spawns;await assert.rejects(simulationRequest({...request,transport_padding:'\u03bc'.repeat(MAX_SIMULATION_REQUEST_BYTES/2)}),/exceeds 1 MiB/);assert.equal(spawns,beforeOversize,'Reject an oversized UTF-8 frame before spawning a helper');
  await responseBounds();
  console.log('PASS: large UTF-8 framing, real named NVM scenario plans and pre-spawn oversize rejection preserve the open parent pipe.');
 }finally{cp.spawn=originalSpawn;}
}
run().catch(e=>{console.error(e);process.exitCode=1;});

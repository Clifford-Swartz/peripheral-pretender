'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),os=require('node:os'),Module=require('node:module');
const load=Module._load;Module._load=function(id,...args){return id==='vscode'?{}:load.call(this,id,...args);};
const {FirmwareWorkflow}=require('../out/agent/firmware');Module._load=load;
async function run(){
 const root=await fs.mkdtemp(path.join(os.tmpdir(),'pp-paired-unit-'));const recipe=path.join(root,'firmware-test.json');
 const config={version:1,build_task:'build',program:'main.elf',target:{device:'AVR64EA48',tool:'nano',serial:'dedicated',interface:'UPDI'},serial:{completion_line:'PP:EXIT 0',expected_lines:['test PASS'],forbidden_lines:['BAD']},simulation:{board:'ev66e56a',required_features:['firmware']}};
 let mode='pass',runtime=1,builds=0,programs=0,order=[],simulationWaiting;
 const evidence=raw=>({raw_base64:raw.toString('base64'),raw_sha256:require('crypto').createHash('sha256').update(raw).digest('hex'),bytes:raw.length});
 const serial=(failed=false)=>{const text=failed?'test FAIL\nPP:EXIT 1\n':'test PASS\nPP:EXIT 0\n',raw=Buffer.from(text);return {text,reason:failed?'firmware_exit':'complete',duration_ms:1,...evidence(mode==='strict_invalid_utf8'?Buffer.concat([Buffer.from([0x81]),raw]):raw)};};
 const workflow=new FirmwareWorkflow({resolve:async p=>{const target=path.resolve(root,p);assert(target.startsWith(root+path.sep));return target;},task:async()=>({name:'build'}),dirty:()=>false,
  build:async()=>{builds++;order.push('build');await fs.writeFile(path.join(root,'main.elf'),Buffer.alloc(32,builds));return {exit_code:mode==='build_fail'?1:0};},
  simulationPlan:async c=>({...c,runtime:{sha256:runtime},coverage:{gaps:c.nvm_timing_profile==='published-max'?[{kind:'simulation_scenario'}]:[]}}),
  simulate:async(request,signal)=>{
   order.push('simulation');assert(request.elf.includes(path.join('runs','')));assert.equal(require('crypto').createHash('sha256').update(await fs.readFile(request.elf)).digest('hex'),request.firmware_sha256);
   if(mode==='cancel')await new Promise((_,reject)=>{simulationWaiting=true;signal.addEventListener('abort',()=>reject(Error('cancelled')),{once:true});});
   if(mode==='error')throw Error('simulator crashed');
   if(mode==='tamper')await fs.writeFile(request.elf,Buffer.alloc(32,99));
   const gaps=[...(request.simulation.coverage?.gaps??[]),...(mode.includes('gap')?[{kind:'observed_unimplemented',count:1}]:[])];
   if(mode==='unavailable')return {status:'coverage_gap',coverage:{gaps:[{kind:'runtime_unavailable'}]}};
   const failed=['both_fail','sim_fail','both_fail_gap','sim_fail_gap'].includes(mode);
   let observed={...serial(failed),raw_sha256:'simulation'};
   if(mode.startsWith('strict_')){
    const raw=Buffer.from(serial(failed).text.replace(/\n/g,'\r\n'));
    observed={...serial(failed),...evidence(mode==='strict_different'?Buffer.concat([Buffer.from('data differs\r\n'),raw]):mode==='strict_invalid_utf8'?Buffer.concat([Buffer.from([0x80]),raw]):raw)};
    if(mode==='strict_missing')delete observed.raw_base64;
   }
   return {serial:observed,firmware_sha256:mode==='wrong_hash'?'wrong':request.firmware_sha256,runner:{status:mode==='sim_timeout'?'timeout':'exit',exit_code:mode==='sim_timeout'?124:failed?1:0},coverage:{gaps}};
  },debug:async(name,args)=>{
   order.push(name);if(name==='status')return {hardware_host:{state:'idle'}};
   if(name==='start_hardware'){programs++;assert(order.indexOf('simulation')<order.indexOf('start_hardware'));return {started:true,active_session:'owned',sessions:[{target:'physical',session_id:'owned'}]};}
   if(name==='wait')return {current_stop:{session_id:'owned',stop_id:1}};return {};
  },capture:()=>({ready:Promise.resolve({port:'physical',usb_serial:'dedicated'}),result:Promise.resolve(serial(['both_fail','hardware_fail','both_fail_gap','hardware_fail_gap'].includes(mode))),start(){},async stop(){}})});
 const verify=async()=>{order=[];const p=await workflow.plan(recipe);const before=builds,r=await workflow.verify(recipe,p.plan_id);assert.equal(builds-before,1);return r;};
 try{
  await fs.writeFile(recipe,JSON.stringify(config));assert.equal((await workflow.plan(recipe)).simulation.engine,'renode');
  await fs.writeFile(recipe,JSON.stringify({...config,simulation:{...config.simulation,revision:2}}));assert.equal((await workflow.plan(recipe)).simulation.revision,2);
  await fs.writeFile(recipe,JSON.stringify({...config,simulation:{...config.simulation,revision:1.5}}));await assert.rejects(()=>workflow.plan(recipe),/integer/);
  await fs.writeFile(recipe,JSON.stringify({...config,simulation:{...config.simulation,engine:'qemu',revision:2}}));await assert.rejects(()=>workflow.plan(recipe),/requires Renode/);
  await fs.writeFile(recipe,JSON.stringify({...config,simulation:{...config.simulation,engine:'qemu'}}));assert.equal((await workflow.plan(recipe)).simulation.engine,'qemu');
  await fs.writeFile(recipe,JSON.stringify(config));const legacy=await workflow.plan(recipe);assert.equal(legacy.simulation.execution,undefined);
  const execution={mips:48,max_block_size:1};
  await fs.writeFile(recipe,JSON.stringify({...config,simulation:{...config.simulation,execution}}));const precise=await workflow.plan(recipe);assert.deepEqual(precise.simulation.execution,execution);assert.notEqual(precise.plan_id,legacy.plan_id);
  await fs.writeFile(recipe,JSON.stringify({...config,simulation:{...config.simulation,execution:{...execution,mips:96}}}));const refused=await workflow.verify(recipe,precise.plan_id);assert.equal(refused.status,'incomplete');assert.equal(builds,0);assert.equal(programs,0);
  for(const execution of [null,{},[],{mips:48},{mips:true,max_block_size:1},{mips:48,max_block_size:2048},{mips:48,max_block_size:1,extra:1}]){
   await fs.writeFile(recipe,JSON.stringify({...config,simulation:{...config.simulation,execution}}));await assert.rejects(()=>workflow.plan(recipe));
  }
  await fs.writeFile(recipe,JSON.stringify({...config,simulation:{...config.simulation,engine:'qemu',execution}}));await assert.rejects(()=>workflow.plan(recipe),/require Renode/);
  await fs.writeFile(recipe,JSON.stringify(config));let r=await verify();assert.equal(r.status,'passed');assert(r.comparison.same_elf);assert(r.comparison.declared_checks_agree);assert.equal(r.comparison.uart_bytes_equal,false);
  const strict={...config,comparison:{uart:'normalized-bytes'}};
  await fs.writeFile(recipe,JSON.stringify(strict));const strictPlan=await workflow.plan(recipe);assert.deepEqual(strictPlan.comparison,strict.comparison);
  await fs.writeFile(recipe,JSON.stringify(config));const beforePolicyChange=programs,stale=await workflow.verify(recipe,strictPlan.plan_id);assert.equal(stale.status,'incomplete');assert.equal(programs,beforePolicyChange);
  for(const comparison of [null,[],{},true,{uart:'exact'},{uart:'normalized-bytes',extra:1}]){await fs.writeFile(recipe,JSON.stringify({...config,comparison}));await assert.rejects(()=>workflow.plan(recipe),/Comparison/);}
  await fs.writeFile(recipe,JSON.stringify({...strict,simulation:undefined}));await assert.rejects(()=>workflow.plan(recipe),/Comparison/);
  await fs.writeFile(recipe,JSON.stringify(strict));
  mode='strict_equal';r=await verify();assert.equal(r.status,'passed');assert.equal(r.comparison.uart_comparison.equal,true);assert.equal(r.comparison.uart_bytes_equal,false,'CRLF normalization is explicit');
  for(mode of ['strict_different','strict_invalid_utf8']){r=await verify();assert.equal(r.status,'diverged');assert(r.comparison.declared_checks_agree);assert.equal(r.comparison.uart_comparison.equal,false);}
  mode='strict_missing';r=await verify();assert.equal(r.status,'incomplete');assert.equal(r.comparison.uart_comparison.available,false);
  mode='pass';await fs.writeFile(recipe,JSON.stringify(config));
  const nvmConfig={...config,target:{...config.target,device:'PIC32CM5164JH01048',interface:'SWD'},simulation:{...config.simulation,board:'ev29g58a',revision:2,nvm_timing_profile:'published-max'}};
  await fs.writeFile(recipe,JSON.stringify(nvmConfig));const maximum=await workflow.plan(recipe);assert.equal(maximum.simulation.nvm_timing_profile,'published-max');
  await fs.writeFile(recipe,JSON.stringify({...nvmConfig,simulation:{...nvmConfig.simulation,nvm_timing_profile:'observed-nominal'}}));const nominal=await workflow.plan(recipe);assert.notEqual(maximum.plan_id,nominal.plan_id);
  const countBefore=programs;assert.equal((await workflow.verify(recipe,maximum.plan_id)).status,'incomplete');assert.equal(programs,countBefore);
  for(const changed of [{target:config.target},{simulation:{...nvmConfig.simulation,revision:1}},{simulation:{...nvmConfig.simulation,engine:'qemu'}},{simulation:{...nvmConfig.simulation,nvm_timing_profile:'custom'}}]){
   await fs.writeFile(recipe,JSON.stringify({...nvmConfig,...changed}));await assert.rejects(()=>workflow.plan(recipe));
  }
  await fs.writeFile(recipe,JSON.stringify(nvmConfig));r=await verify();assert.equal(r.status,'coverage_gap');assert(r.comparison.same_elf);assert(r.comparison.declared_checks_agree);assert.equal(r.comparison.coverage_gaps[0].kind,'simulation_scenario');
  await fs.writeFile(recipe,JSON.stringify(config));
  mode='both_fail';r=await verify();assert.equal(r.status,'failed');assert(r.comparison.declared_checks_agree);
  for(mode of ['sim_fail','hardware_fail']){r=await verify();assert.equal(r.status,'diverged');assert.equal(r.comparison.declared_checks_agree,false);}
  mode='gap';r=await verify();assert.equal(r.status,'coverage_gap');assert.equal(r.hardware_status,'passed');assert.equal(r.simulation.status,'passed');
  for(mode of ['sim_fail_gap','hardware_fail_gap']){r=await verify();assert.equal(r.status,'diverged');assert.equal(r.comparison.coverage_gaps.length,1);}
  mode='both_fail_gap';r=await verify();assert.equal(r.status,'failed');assert.equal(r.comparison.coverage_gaps.length,1);
  mode='unavailable';r=await verify();assert.equal(r.status,'coverage_gap');assert.equal(r.hardware_status,'passed');assert.equal(r.comparison.same_elf,false);
  mode='build_fail';r=await verify();assert.equal(r.status,'incomplete');assert.equal(r.comparison.same_elf,false);assert(!order.includes('simulation'));assert(!order.includes('start_hardware'));
  for(mode of ['error','wrong_hash','sim_timeout']){const before=programs;r=await verify();assert.equal(r.status,'incomplete');assert.equal(programs-before,1,'Simulation failures still permit the hardware test');}
  mode='tamper';const before=programs;r=await verify();assert.equal(r.status,'incomplete');assert.match(r.error,/changed before programming/);assert.equal(programs,before);
  mode='pass';let p=await workflow.plan(recipe);runtime++;r=await workflow.verify(recipe,p.plan_id);assert.match(r.error,/changed/);
  mode='cancel';p=await workflow.plan(recipe);const pending=workflow.verify(recipe,p.plan_id);while(!simulationWaiting)await new Promise(r=>setImmediate(r));workflow.stop();r=await pending;assert.equal(r.status,'cancelled');assert(!workflow.running);
  for(const simulation of [{board:'../escape'},{board:'ev66e56a',engine:'invented'},{board:'ev66e56a',required_features:['not a feature']},{board:'ev66e56a',extra_args:['-M','wrong']}]){await fs.writeFile(recipe,JSON.stringify({...config,simulation}));await assert.rejects(()=>workflow.plan(recipe));}
  console.log('PASS: paired build-once checks, divergence, matching failures, coverage gaps, physical follow-through, artifact/runtime identity, cancellation and recipe bounds.');
 }finally{assert(root.startsWith(path.resolve(os.tmpdir())+path.sep));await fs.rm(root,{recursive:true,force:true});}
}
run().catch(e=>{console.error(e);process.exitCode=1;});

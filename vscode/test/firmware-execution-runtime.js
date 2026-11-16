/* Opt-in: real isolated Renode worker, attested execution and legacy defaults. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),os=require('node:os'),path=require('node:path'),Module=require('node:module'),crypto=require('node:crypto');
const load=Module._load;Module._load=function(id,...args){return id==='vscode'?{workspace:{getConfiguration:()=>({get:(_k,v)=>v})}}:load.call(this,id,...args);};
const {planSimulation,simulationRequest}=require('../out/agent/firmware-simulation');Module._load=load;
async function main(){
 assert(process.env.PP_EXECUTION_TEST_ELF,'Set an existing EV29G58A C0 self-test ELF');
 const root=await fs.mkdtemp(path.join(os.tmpdir(),'pp-execution-runtime-'));
 try{
  const elf=path.join(root,'firmware.elf'),bytes=await fs.readFile(process.env.PP_EXECUTION_TEST_ELF);await fs.writeFile(elf,bytes);
  const firmware_sha256=crypto.createHash('sha256').update(bytes).digest('hex'),execution={mips:48,max_block_size:1};
  const config={board:'ev29g58a',engine:'renode',device:'pic32cm5164jh01048',revision:2,timeout_ms:60000,required_features:['firmware']};
  const run=async p=>simulationRequest({action:'run',simulation:p,elf,firmware_sha256,serial:{completion_line:'PP:EXIT 0'}});
  const plan=await planSimulation({...config,execution});assert.deepEqual(plan.runtime.execution,execution);
  const result=await run(plan);assert.equal(result.runner.firmware_exit,0);assert.equal(result.serial.reason,'complete');assert(result.runner.diagnostics.available);assert.equal(result.runner.unimplemented_summary.total,0);
  assert.deepEqual(result.runner.execution.before,execution);assert.deepEqual(result.runner.execution.after,execution);assert(result.runner.execution.verified);
  assert.equal(result.runner.command[result.runner.command.indexOf('--mips')+1],'48');assert.equal(result.runner.command[result.runner.command.indexOf('--max-block-size')+1],'1');
  const legacyPlan=await planSimulation(config);assert.equal(legacyPlan.execution,undefined);assert.equal(legacyPlan.runtime.execution,undefined);
  const legacy=await run(legacyPlan);assert.equal(legacy.runner.firmware_exit,0);assert.equal(legacy.runner.execution,null);
  const changed=structuredClone(plan);changed.execution.mips=96;
  await assert.rejects(()=>run(changed),/changed/);
  const report={ok:true,firmware_sha256,plan,result,legacy_plan:legacyPlan,legacy,tampered_plan_refused:true};
  if(process.env.PP_EXECUTION_TEST_REPORT)await fs.writeFile(process.env.PP_EXECUTION_TEST_REPORT,JSON.stringify(report,null,2));
  console.log(JSON.stringify({ok:true,execution:result.runner.execution,legacy_status:legacy.runner.status,tampered_plan_refused:true,report:process.env.PP_EXECUTION_TEST_REPORT}));
 }finally{assert(root.startsWith(path.resolve(os.tmpdir())+path.sep));await fs.rm(root,{recursive:true,force:true});}
}
main().catch(e=>{console.error(e);process.exitCode=1;});

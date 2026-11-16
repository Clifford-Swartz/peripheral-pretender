/* Replay saved paired ELFs through fresh production simulation helpers.
 * node vscode/test/diagnostics-runtime.js FRESH_OUTPUT CHILD_REPORT...
 * No physical programming; reference hashes and incomplete old logs survive. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),crypto=require('node:crypto'),Module=require('node:module');
const originalLoad=Module._load;
Module._load=function(id,...args){return id==='vscode'?{workspace:{getConfiguration:()=>({get:(_key,fallback)=>fallback})}}:originalLoad.call(this,id,...args);};
const {planSimulation,simulationRequest}=require('../out/agent/firmware-simulation');
const {checkTranscript}=require('../out/agent/serial-capture');
Module._load=originalLoad;
const digest=bytes=>crypto.createHash('sha256').update(bytes).digest('hex');
async function main(){
 const [output,...inputs]=process.argv.slice(2);assert(output&&inputs.length,'Supply a fresh output and saved paired child reports');
 const result={ok:false,scope:'Fresh simulation-only replays of unchanged previously paired firmware; no new physical qualification.',new_physical_runs:0,repeats_per_reference:4,references:[],runs:[]};
 try{
  for(const input of inputs){
   const bytes=await fs.readFile(input),reference=JSON.parse(bytes),plan=reference.plan,selected=plan.simulation;
   assert.equal(reference.hardware_status,'passed');assert(reference.debugger_disconnected);assert.equal(reference.recovery_state.state,'idle');
   assert.equal(selected.engine,'renode');assert.equal(selected.device.toLowerCase(),plan.target.device.toLowerCase());
   const expected=reference.firmware_sha256;assert.equal(digest(await fs.readFile(reference.programmed_file)),expected);
   result.references.push({path:input,sha256:digest(bytes),firmware_sha256:expected,original_status:reference.status,original_diagnostics:reference.simulation?.runner?.diagnostics});
   for(let repeat=0;repeat<result.repeats_per_reference;repeat++){
    const simulationPlan=await planSimulation({board:selected.board,device:plan.target.device,engine:'renode',revision:selected.revision,timeout_ms:60000,required_features:['firmware'],...(selected.execution?{execution:selected.execution}:{}),...(selected.nvm_timing_profile?{nvm_timing_profile:selected.nvm_timing_profile}:{})});
    const simulation=await simulationRequest({action:'run',simulation:simulationPlan,elf:reference.programmed_file,firmware_sha256:expected,serial:plan.serial});
    const checks=checkTranscript(plan.serial,simulation.serial);
    result.runs.push({reference:input,repeat,plan:simulationPlan,simulation,checks});
    assert(checks.passed);assert.equal(simulation.runner.exit_code,0);assert.equal(simulation.firmware_sha256,expected);
    assert(simulation.runner.diagnostics?.available,'Both markers must be present');
    assert.equal(simulation.runner.unimplemented_summary.total,0);
    assert.deepEqual(simulation.coverage.gaps.map(g=>g.kind),selected.nvm_timing_profile==='published-max'?['simulation_scenario']:[]);
    assert.equal(digest(await fs.readFile(reference.programmed_file)),expected);
   }
   assert.equal(digest(await fs.readFile(input)),digest(bytes),'The historical report must remain unchanged');
  }
  result.ok=true;
 }catch(error){result.error=String(error?.stack||error);process.exitCode=1;}
 finally{await fs.writeFile(output,JSON.stringify(result,null,2)+'\n',{flag:'wx'});}
 console.log(JSON.stringify({ok:result.ok,runs:result.runs.length,references:result.references.length,new_physical_runs:0,output}));
}
main().catch(error=>{console.error(error);process.exitCode=1;});

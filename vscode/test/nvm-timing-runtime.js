/* Run one unchanged, previously paired C0 ELF through both named scenarios.
 * Uses the production Node/Python transport. Never programs a physical board. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),crypto=require('node:crypto'),Module=require('node:module');
const originalLoad=Module._load;
Module._load=function(id,...args){return id==='vscode'?{workspace:{getConfiguration:()=>({get:(_key,fallback)=>fallback})}}:originalLoad.call(this,id,...args);};
const {planSimulation,simulationRequest}=require('../out/agent/firmware-simulation');
const {checkTranscript}=require('../out/agent/serial-capture');Module._load=originalLoad;
const digest=bytes=>crypto.createHash('sha256').update(bytes).digest('hex');
async function main(){
 const [input,output]=process.argv.slice(2);assert(input&&output,'Supply saved C0 child report.json and a fresh output path');
 const bytes=await fs.readFile(input),reference=JSON.parse(bytes),plan=reference.plan;
 assert.equal(plan.target.device.toLowerCase(),'pic32cm5164jh01048');assert.equal(plan.simulation.revision,2);
 assert.equal(reference.hardware_status,'passed');assert(reference.debugger_disconnected);assert.equal(reference.recovery_state.state,'idle');
 assert.equal(digest(await fs.readFile(reference.programmed_file)),reference.firmware_sha256);
 const robust=plan.serial.expected_lines.some(line=>line.startsWith('PP nvmrobust:'));
 const result={ok:false,scope:'Two explicit simulation-only firmware scenarios, not a new physical pair or electrical qualification.',physical_timing_equivalence:false,new_physical_runs:0,
  reference:{path:input,sha256:digest(bytes),firmware_sha256:reference.firmware_sha256},runs:[]};
 for(const id of ['observed-nominal','published-max']){
  const selected=await planSimulation({board:'ev29g58a',device:'PIC32CM5164JH01048',engine:'renode',revision:2,timeout_ms:60000,required_features:['firmware'],nvm_timing_profile:id});
  assert(selected.runtime);assert.equal(selected.nvm_timing.id,id);
  const simulation=await simulationRequest({action:'run',simulation:selected,elf:reference.programmed_file,firmware_sha256:reference.firmware_sha256,serial:plan.serial});
  const checks=checkTranscript(plan.serial,simulation.serial);assert(checks.passed);assert.equal(simulation.runner.exit_code,0);
  assert.equal(simulation.firmware_sha256,reference.firmware_sha256);assert(simulation.runner.nvm_timing.configuration_verified);
  assert.deepEqual(simulation.runner.nvm_timing.profile,selected.nvm_timing);
  assert(simulation.runner.diagnostics?.available,'Both log markers must be observed before accepting scenario coverage');
  assert.deepEqual(simulation.coverage.gaps.map(g=>g.kind).sort(),id==='published-max'?['simulation_scenario']:[]);
  const samples=simulation.serial.text.split('\n').filter(l=>l.startsWith(robust?'robust-observe ':'ready-observe ')).map(line=>Object.fromEntries(line.split(' ').slice(1).map(f=>f.split('='))));
  assert.equal(samples.length,robust?48:128);
  for(const sample of samples){
   const nominal=robust?(sample.op==='erase'?(sample.array==='df'?22944:23952):(sample.array==='df'?(sample.mode==='payload'?10320:900):(sample.mode==='payload'?10560:1140))):(sample.op==='erase'?23952:10560);
   const expected=id==='published-max'?(sample.op==='erase'?504000:120000):nominal;
   assert(Math.abs(Number(sample.sys)-expected)<512,'Independent firmware timer must observe the selected command durations');
   assert(Number(sample.tc)>=Number(sample.sys)&&Number(sample.tc)-Number(sample.sys)<=Number(sample.bracket));
   if(robust){
    const enabled=sample.op==='erase'||sample.mode==='payload';assert.equal(Number(sample['deadline-enabled']),Number(enabled));
    if(enabled){assert.equal(sample.expired,'1');assert.equal(sample['early-ready'],'0');assert(Number(sample['early-cyc'])>=48&&Number(sample['early-cyc'])<Number(sample.sys));}
   }
  }
  result.runs.push({profile:id,plan:selected,simulation,checks,samples:samples.length,timer_observation_verified:true});
 }
 assert.equal(digest(await fs.readFile(reference.programmed_file)),reference.firmware_sha256);
 result.ok=true;await fs.writeFile(output,JSON.stringify(result,null,2)+'\n',{flag:'wx'});
 console.log('PASS: one unchanged ELF completes both real helper scenarios; firmware timers verify nominal/maximum inputs and stress remains explicitly non-equivalent.');
}
main().catch(e=>{console.error(e);process.exitCode=1;});

/* Opt-in: actual bundled QEMU cancellation must leave no owned descendants. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),os=require('node:os'),path=require('node:path'),cp=require('node:child_process'),Module=require('node:module'),crypto=require('node:crypto');
const load=Module._load;Module._load=function(id,...args){return id==='vscode'?{workspace:{getConfiguration:()=>({get:(_k,v)=>v})}}:load.call(this,id,...args);};
const {planSimulation,simulationRequest}=require('../out/agent/firmware-simulation');Module._load=load;
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
const powershell=script=>new Promise((r,j)=>cp.execFile('powershell.exe',['-NoProfile','-NonInteractive','-Command',script],{windowsHide:true},(e,out)=>e?j(e):r(JSON.parse(out||'[]'))));
const processes=()=>powershell("@(Get-CimInstance Win32_Process | Where-Object {$_.Name -in @('qemu-system-avr.exe','Renode.exe','python.exe')} | Select-Object Name,ProcessId,ParentProcessId,@{Name='birth';Expression={$_.CreationDate.Ticks}}) | ConvertTo-Json -Compress");
async function run(){
 assert.equal(process.platform,'win32');assert(process.env.PP_SIMULATION_TEST_ELF,'Set the existing ADC ELF for this opt-in native test');
 const root=await fs.mkdtemp(path.join(os.tmpdir(),'pp-simulation-cancel-')),elf=path.join(root,'no-exit.elf');
 try{
  const bytes=await fs.readFile(process.env.PP_SIMULATION_TEST_ELF),needle=Buffer.from('PP:EXIT ');let edits=0;
  for(let pos=bytes.indexOf(needle);pos>=0;pos=bytes.indexOf(needle,pos+1)){bytes.write('PP:WAIT ',pos,'ascii');edits++;}assert(edits);await fs.writeFile(elf,bytes);
  const engine=process.env.PP_SIMULATION_TEST_ENGINE||'qemu';assert(['renode','qemu'].includes(engine));
  const execution=process.env.PP_SIMULATION_TEST_EXECUTION?JSON.parse(process.env.PP_SIMULATION_TEST_EXECUTION):undefined;if(execution)assert.equal(engine,'renode');
  const p=await planSimulation({board:engine==='renode'?'ev29g58a':'ev66e56a',engine,device:engine==='renode'?'pic32cm5164jh01048':'avr64ea48',timeout_ms:60000,required_features:['firmware'],...(execution?{execution}:{}),...(engine==='renode'?{revision:2}:{})});
  const before=await processes(),controller=new AbortController();
  const pending=simulationRequest({action:'run',simulation:p,elf,firmware_sha256:crypto.createHash('sha256').update(bytes).digest('hex'),serial:{completion_line:'PP:EXIT 00'}},controller.signal);void pending.catch(()=>{});
  let owned,helper;const deadline=Date.now()+15000;
  while(Date.now()<deadline){const current=await processes();helper=current.find(p=>p.ParentProcessId===process.pid);owned=helper&&current.find(p=>p.ParentProcessId===helper.ProcessId&&p.Name.toLowerCase()===(engine==='renode'?'renode.exe':'qemu-system-avr.exe'));if(owned)break;await sleep(100);}
  assert(helper&&owned,'Observe the actual owned simulator before cancellation');controller.abort();await assert.rejects(()=>pending,/cancelled/);
  const after=await processes();assert(!after.some(p=>[helper,owned].some(old=>p.ProcessId===old.ProcessId&&p.birth===old.birth)),'Helper and QEMU must both be gone');
  for(const old of before)assert(after.some(p=>p.ProcessId===old.ProcessId&&p.birth===old.birth),'Unrelated existing runtimes must remain alive');
  console.log(JSON.stringify({ok:true,engine,execution:p.execution,helper:helper.ProcessId,simulator:owned.ProcessId,unrelated_preserved:before.length}));
 }finally{assert(root.startsWith(path.resolve(os.tmpdir())+path.sep));await fs.rm(root,{recursive:true,force:true});}
}
run().catch(e=>{console.error(e);process.exitCode=1;});

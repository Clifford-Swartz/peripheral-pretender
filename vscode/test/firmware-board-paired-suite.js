/* Exact fixture identity; reusable production workflow on a second MCU family. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),vscode=require('vscode');
const {WorkspaceTools}=require('../out/agent/workspace');
async function run(){
 const root=vscode.workspace.workspaceFolders[0].uri.fsPath,fixture=JSON.parse(await fs.readFile(path.join(root,'fixture.json'),'utf8')),report={fixture,checks:{},dap_events:[]};let tools,listener,dap;
 assert.equal((await fs.readFile(path.resolve(root,'../PP-HARDWARE-FIXTURE'),'utf8')).trim(),'isolated firmware board acceptance');
 assert.equal(fixture.device,process.env.PP_HARDWARE_ALLOW_PROGRAM);assert.equal(fixture.serial,process.env.PP_HARDWARE_SERIAL);assert.equal(fixture.engine,'renode');
 try{
  dap=vscode.debug.registerDebugAdapterTrackerFactory('pp-hardware',{createDebugAdapterTracker:()=>({onDidSendMessage:m=>{
   if(m.type==='response'&&m.success===false||m.type==='event'&&['stopped','exited','terminated','output'].includes(m.event)){
    report.dap_events.push({type:m.type,event:m.event,command:m.command,success:m.success,message:m.message,body:m.event==='output'?{category:m.body?.category,output:String(m.body?.output||'').slice(-2048)}:m.body});
    report.dap_events=report.dap_events.slice(-80);
   }
  }})});
  tools=new WorkspaceTools();
  const call=async(name,args={})=>{const v=await tools.call('workspace_'+name,args);assert(!v.isError,v.text);return JSON.parse(v.text);};
  const reuse=process.env.PP_BOARD_REUSE_RECIPE==='1';
  if(!reuse){
  report.discovery=await call('firmware_discover');
  const config=report.discovery.configurations.find(c=>c.device===fixture.device);assert(config?.task_ids.length);
  const probe=report.discovery.probes.find(p=>p.serial===fixture.serial);assert(probe&&probe.device===fixture.device,JSON.stringify(probe));
  report.preview=await call('firmware_setup_preview',{discovery_id:report.discovery.discovery_id,configuration_id:config.configuration_id,task_id:config.task_ids[0],probe_serial:fixture.serial,
   expected_lines:fixture.expected_lines,completion_line:fixture.completion_line,timeout_ms:60000,debug_expressions:['failures'],simulation:{board:fixture.board,timeout_ms:60000,required_features:['firmware'],...(fixture.silicon_revision===undefined?{}:{revision:fixture.silicon_revision})}});
  assert.equal(report.preview.recipe.simulation.engine,'renode');assert(report.preview.simulation.runtime);await call('firmware_setup_apply',{setup_id:report.preview.setup_id});await call('save_file',{path:report.preview.config_path});
  }
  let builds=0;listener=vscode.tasks.onDidStartTask(e=>{if(e.execution.task.name==='PP board self-test build')builds++;});
  async function verify(){
   const p=await call('firmware_plan');assert.equal(p.target.device,fixture.device);assert.equal(p.target.serial,fixture.serial);assert.equal(p.simulation.engine,'renode');assert.equal(p.simulation.board,fixture.board);assert.deepEqual(p.serial.expected_lines,fixture.expected_lines);assert.equal(p.serial.completion_line,fixture.completion_line);
   if(fixture.silicon_revision!==undefined)assert.equal(p.simulation.revision,fixture.silicon_revision,'Preserve the exact fixture revision');
   const before=builds,r=await call('firmware_verify',{plan_id:p.plan_id});r.observed_builds=builds-before;
   report.current=r;await fs.writeFile(process.env.PP_HARDWARE_RESULT,JSON.stringify(report,null,2));
   assert.equal(r.observed_builds,1);assert(r.comparison.same_elf);assert.equal(r.simulation.runner.engine,'renode');assert(r.simulation.runner.diagnostics.available);
   assert(r.debugger_disconnected);assert(!vscode.debug.activeDebugSession);
   if(process.platform==='win32'){assert.equal(r.hardware_host.process_guard.kind,'windows-job');assert(r.hardware_host.process_guard.active);assert(r.recovery_state.process_guard.stopped);assert.equal(r.recovery_state.process_guard.observed_processes,0);assert(r.recovery_state.process_guard.cleanup_verified_by);report.checks.kernel_job_owned_cleanup=true;}return r;
  }
  if(!reuse){
  report.broken=await verify();assert.equal(report.broken.simulation.status,'failed');assert.equal(report.broken.hardware_status,'failed');assert.equal(report.broken.status,'failed');report.checks.fault_on_both=true;
  const source=await call('read_file',{path:'src/main.c'});await call('replace_text',{path:'src/main.c',version:source.version,old_text:'#define BLINK_COUNT             2U',new_text:'#define BLINK_COUNT             3U'});await call('save_file',{path:'src/main.c'});
  }
  report.fixed=await verify();if(!reuse)report.repeat=await verify();
  for(const r of [report.fixed,report.repeat].filter(Boolean)){assert.equal(r.hardware_status,'passed');assert.equal(r.simulation.status,'passed');assert(r.comparison.declared_checks_agree);assert(['passed','coverage_gap'].includes(r.status));
   assert(!r.comparison.coverage_gaps.some(g=>g.kind==='diagnostics_unavailable'));}
  report.checks.same_elf_one_build=true;report.checks.fixed_and_repeated=!reuse;report.checks.saved_recipe_reused_in_fresh_host=reuse;report.checks.renode_logging_verified=true;report.ok=true;
 }catch(e){report.ok=false;report.error=String(e.stack);throw e;}
 finally{listener?.dispose();dap?.dispose();tools?.dispose();await fs.writeFile(process.env.PP_HARDWARE_RESULT,JSON.stringify(report,null,2));}
}
module.exports={run};

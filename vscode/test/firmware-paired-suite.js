/* Opt-in build-once twin/silicon acceptance using the native MPLAB ADC task. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),vscode=require('vscode'),{createHash}=require('node:crypto');
const {WorkspaceTools}=require('../out/agent/workspace');
async function run(){
 const root=vscode.workspace.workspaceFolders[0].uri.fsPath,report={checks:{}};let tools,listener;
 assert.equal(process.env.PP_HARDWARE_ALLOW_PROGRAM,'AVR64EA48');assert(process.env.PP_HARDWARE_SERIAL);
 assert.equal((await fs.readFile(path.resolve(root,'../PP-HARDWARE-FIXTURE'),'utf8')).trim(),'isolated AVR hardware AI acceptance');
 try{
  await vscode.workspace.getConfiguration('peripheralPretender').update('watch',false,vscode.ConfigurationTarget.Global);
  tools=new WorkspaceTools();
  const call=async(name,args={})=>{const value=await tools.call('workspace_'+name,args);assert(!value.isError,value.text);return JSON.parse(value.text);};
  report.discovery=await call('firmware_discover');const config=report.discovery.configurations.find(c=>c.device==='AVR64EA48');assert(config?.task_ids.length);
  report.preview=await call('firmware_setup_preview',{discovery_id:report.discovery.discovery_id,configuration_id:config.configuration_id,task_id:config.task_ids[0],
   expected_lines:['resrdy before=0x01 after_read=0x00 ok'],completion_line:'PP:EXIT 00',timeout_ms:20000,debug_expressions:['fails'],
   simulation:{board:'ev66e56a',engine:'qemu',timeout_ms:20000,required_features:['firmware']}});
  assert.equal(report.preview.recipe.target.serial,process.env.PP_HARDWARE_SERIAL);assert(report.preview.simulation.runtime.sha256);
  await call('firmware_setup_apply',{setup_id:report.preview.setup_id});await call('save_file',{path:report.preview.config_path});
  let builds=0;listener=vscode.tasks.onDidStartTask(e=>{if(e.execution.task.name===report.preview.recipe.build_task||e.execution.task.definition.type==='MPLAB-CMake')builds++;});
  async function verify(){
   const plan=await call('firmware_plan'),before=builds,r=await call('firmware_verify',{plan_id:plan.plan_id});r.observed_builds=builds-before;
   assert.equal(r.observed_builds,1,'The pair must use exactly one build');assert(r.comparison.same_elf);assert(r.debugger_disconnected);assert(!vscode.debug.activeDebugSession);
   const saved=JSON.parse(await fs.readFile(r.report_path,'utf8'));assert.equal(saved.status,r.status);assert(saved.serial.raw_base64&&saved.simulation.serial.raw_base64);
   assert.equal(createHash('sha256').update(await fs.readFile(r.programmed_file)).digest('hex'),r.firmware_sha256);return r;
  }
  report.broken=await verify();await fs.writeFile(process.env.PP_HARDWARE_RESULT,JSON.stringify(report,null,2));
  assert.equal(report.broken.status,'failed');assert.equal(report.broken.simulation.status,'failed');assert.equal(report.broken.hardware_status,'failed');assert(report.broken.comparison.declared_checks_agree);
  report.checks.matching_failure_is_failure=true;
  const source=await call('read_file',{path:'adc.c'});
  await call('replace_text',{path:'adc.c',version:source.version,old_text:'ADC0.CTRLF = ADC_LEFTADJ_bm;\n    ADC0.MUXNEG',new_text:'ADC0.CTRLF = 0;\n    ADC0.MUXNEG'});await call('save_file',{path:'adc.c'});
  report.fixed=await verify();assert.equal(report.fixed.status,'passed',JSON.stringify(report.fixed));assert(report.fixed.comparison.declared_checks_agree);assert.equal(report.fixed.comparison.uart_bytes_equal,false);
  report.checks.analog_differences_do_not_fail_declared_checks=true;
  report.repeat=await verify();assert.equal(report.repeat.status,'passed');report.checks.saved_recipe_reused=true;
  const recipe=await call('read_file',{path:'.pp/firmware-test.json'});
  await call('replace_text',{path:'.pp/firmware-test.json',version:recipe.version,old_text:'"firmware"',new_text:'"firmware", "analog-cosimulation"'});await call('save_file',{path:'.pp/firmware-test.json'});
  report.coverage=await verify();assert.equal(report.coverage.status,'coverage_gap');assert.equal(report.coverage.hardware_status,'passed');assert.equal(report.coverage.simulation.status,'passed');
  assert(report.coverage.comparison.coverage_gaps.some(g=>g.id==='analog-cosimulation'&&g.status==='unsupported'));report.checks.coverage_gap_not_silently_verified=true;
  report.checks.same_elf_one_build_per_pair=true;report.ok=true;
 }catch(e){report.ok=false;report.error=String(e.stack);throw e;}
 finally{listener?.dispose();tools?.dispose();await fs.writeFile(process.env.PP_HARDWARE_RESULT,JSON.stringify(report,null,2));}
}
module.exports={run};

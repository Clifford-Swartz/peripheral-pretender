/* Native discovery and setup on MPLAB metadata, with real probe enumeration. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),vscode=require('vscode');
const {WorkspaceTools}=require('../out/agent/workspace');
async function run(){
 const root=vscode.workspace.workspaceFolders[0].uri.fsPath,report={checks:{}};let tools;
 const marker=await fs.readFile(path.resolve(root,'../PP-HARDWARE-FIXTURE'),'utf8').catch(()=>fs.readFile(path.resolve(root,'../PP-TEST-FIXTURE'),'utf8'));
 assert(['isolated AVR hardware AI acceptance','isolated MPLAB bridge test'].includes(marker.trim()));
 try{
  await vscode.workspace.getConfiguration('peripheralPretender').update('watch',false,vscode.ConfigurationTarget.Global);tools=new WorkspaceTools();
  async function call(name,args={}){const r=await tools.call('workspace_'+name,args);assert(!r.isError,r.text);return JSON.parse(r.text);}
  report.discovery=await call('firmware_discover');await fs.writeFile(process.env.PP_HARDWARE_RESULT,JSON.stringify(report,null,2));
  assert(report.discovery.configurations.length);assert(report.discovery.tasks.some(t=>t.type==='MPLAB-CMake'));
  assert(report.discovery.probes.some(p=>p.serial===process.env.PP_HARDWARE_SERIAL));report.checks.project_and_probe_discovered=true;
  if(marker.trim()==='isolated MPLAB bridge test'){
   const config=report.discovery.configurations.find(c=>c.configuration==='pic32cm_mc00_curiosity_pro');assert(config);assert(config.task_ids.length);assert.equal(config.device,'PIC32CM1216MC00048');
   const rejected=await tools.call('workspace_firmware_setup_preview',{discovery_id:report.discovery.discovery_id,configuration_id:config.configuration_id,task_id:config.task_ids[0],probe_serial:process.env.PP_HARDWARE_SERIAL,expected_lines:['app PASS'],completion_line:'PP:EXIT 0'});
   assert(rejected.isError&&/compatible connected probe/.test(rejected.text),rejected.text);report.checks.wrong_device_refused=true;report.ok=true;return;
  }
  assert.equal(process.env.PP_HARDWARE_ALLOW_PROGRAM,'AVR64EA48');
  const config=report.discovery.configurations.find(c=>c.device==='AVR64EA48');assert(config&&config.task_ids.length,'No native ADC build task matched');
  report.preview=await call('firmware_setup_preview',{discovery_id:report.discovery.discovery_id,configuration_id:config.configuration_id,task_id:config.task_ids[0],
   expected_lines:['resrdy before=0x01 after_read=0x00 ok'],completion_line:'PP:EXIT 00',timeout_ms:20000,debug_expressions:['fails']});
  assert.equal(report.preview.recipe.target.serial,process.env.PP_HARDWARE_SERIAL);assert.equal(report.preview.recipe.serial.usb_serial,process.env.PP_HARDWARE_SERIAL);
  await assert.rejects(()=>fs.stat(report.preview.config_path),e=>e.code==='ENOENT');report.checks.preview_wrote_nothing=true;
  report.applied=await call('firmware_setup_apply',{setup_id:report.preview.setup_id});assert.equal(report.applied.saved,false);
  const doc=await vscode.workspace.openTextDocument(report.applied.config_path);assert(doc.isDirty);assert((await call('save_file',{path:report.applied.config_path})).saved);report.checks.recipe_saved=true;
  let plan=await call('firmware_plan');report.broken=await call('firmware_verify',{plan_id:plan.plan_id});await fs.writeFile(process.env.PP_HARDWARE_RESULT,JSON.stringify(report,null,2));
  assert.equal(report.broken.status,'failed',JSON.stringify(report.broken));assert(report.broken.serial.checks.firmware_exit_code>0);report.checks.peripheral_fault_observed=true;
  const source=await call('read_file',{path:'adc.c'}),sourceDoc=await vscode.workspace.openTextDocument(vscode.Uri.file(path.join(root,'adc.c'))),eol=sourceDoc.eol===2?'\r\n':'\n';
  await call('replace_text',{path:'adc.c',version:source.version,old_text:'ADC0.CTRLF = ADC_LEFTADJ_bm;'+eol+'    ADC0.MUXNEG',new_text:'ADC0.CTRLF = 0;'+eol+'    ADC0.MUXNEG'});
  assert((await call('save_file',{path:'adc.c'})).saved);
  plan=await call('firmware_plan');report.fixed=await call('firmware_verify',{plan_id:plan.plan_id});assert.equal(report.fixed.status,'passed',JSON.stringify(report.fixed));report.checks.peripheral_fault_fixed=true;
  report.repeat=await call('firmware_verify',{plan_id:plan.plan_id});assert.equal(report.repeat.status,'passed',JSON.stringify(report.repeat));report.checks.saved_recipe_reused=true;
  assert(!vscode.debug.activeDebugSession);report.ok=true;
 }catch(e){report.ok=false;report.error=String(e.stack);throw e;}
 finally{tools?.dispose();await fs.writeFile(process.env.PP_HARDWARE_RESULT,JSON.stringify(report,null,2));}
}
module.exports={run};

/* Opt-in deterministic acceptance before the live-model acceptance. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),vscode=require('vscode');
const {WorkspaceTools}=require('../out/agent/workspace'),{debuggerInteger}=require('./hardware-values');
async function run(){
 assert.equal(process.env.PP_HARDWARE_ALLOW_PROGRAM,'AVR64EA48');assert(process.env.PP_HARDWARE_SERIAL);assert(process.env.PP_HARDWARE_RESULT);
 const root=vscode.workspace.workspaceFolders[0].uri.fsPath;
 assert.equal((await fs.readFile(path.resolve(root,'../PP-HARDWARE-FIXTURE'),'utf8')).trim(),'isolated AVR hardware AI acceptance');
 const fixture=JSON.parse(await fs.readFile(path.join(root,'fixture.json'),'utf8'));assert.equal(fixture.scenario,'adc-average');assert.equal(fixture.serial,process.env.PP_HARDWARE_SERIAL);
 const report={checks:{}};let tools;
 try{
  await vscode.workspace.getConfiguration('peripheralPretender').update('watch',false,vscode.ConfigurationTarget.Global);
  tools=new WorkspaceTools();
  async function call(name,args={}){const value=await tools.call('workspace_'+name,args);assert(!value.isError,value.text);return JSON.parse(value.text);}
  const plan=await call('firmware_plan');assert.equal(plan.target.serial,process.env.PP_HARDWARE_SERIAL);report.plan=plan;
  report.broken=await call('firmware_verify',{plan_id:plan.plan_id});assert.equal(report.broken.status,'failed',JSON.stringify(report.broken));
  assert(report.broken.serial.text.includes(' FAIL'));assert.equal(report.broken.serial.checks.firmware_exit_code,1);assert(report.broken.debugger_disconnected);assert(!vscode.debug.activeDebugSession);
  const values=Object.fromEntries(report.broken.debug_snapshot.expressions.map(v=>[v.expression,debuggerInteger(v.result)]));assert.equal(values.observed,952);assert.equal(values.expected,3000);report.checks.broken_debugger_and_uart=true;
  const source=await call('read_file',{path:'main.c'});await call('replace_text',{path:'main.c',version:source.version,old_text:'uint16_t total = 0;',new_text:'uint32_t total = 0;'});assert((await call('save_file',{path:'main.c'})).saved);
  const next=await call('firmware_plan');assert.equal(next.plan_id,plan.plan_id,'Source edits should not require rewriting the reusable recipe');
  report.fixed=await call('firmware_verify',{plan_id:next.plan_id});assert.equal(report.fixed.status,'passed',JSON.stringify(report.fixed));assert(report.fixed.debugger_disconnected);assert(!vscode.debug.activeDebugSession);
  const fixed=Object.fromEntries(report.fixed.debug_snapshot.expressions.map(v=>[v.expression,debuggerInteger(v.result)]));assert.equal(fixed.observed,3000);assert.equal(fixed.expected,3000);report.checks.fixed_debugger_and_uart=true;
  report.repeat=await call('firmware_verify',{plan_id:next.plan_id});assert.equal(report.repeat.status,'passed',JSON.stringify(report.repeat));assert(report.repeat.debugger_disconnected);report.checks.reused_without_setup=true;
  for(const run of [report.broken,report.fixed,report.repeat]){
   assert(run.firmware_sha256&&run.report_path);assert.equal(run.serial.usb_serial.toUpperCase(),process.env.PP_HARDWARE_SERIAL.toUpperCase());
   const saved=JSON.parse(await fs.readFile(run.report_path,'utf8'));assert.equal(saved.status,run.status);
  }
  report.checks.immutable_elf_and_reports=true;report.ok=true;
 }catch(e){report.ok=false;report.error=String(e.stack);throw e;}
 finally{tools?.dispose();await fs.writeFile(process.env.PP_HARDWARE_RESULT,JSON.stringify(report,null,2));}
}
module.exports={run};

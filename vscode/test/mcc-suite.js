// Official MCC service/MCP verification in an isolated copied Harmony project.
'use strict';
const fs=require('node:fs/promises'),path=require('node:path'),assert=require('node:assert/strict'),vscode=require('vscode');
const {McpManager}=require('../out/mcp/manager');
async function run(){
 const report={},manager=new McpManager();
 const rawCall=manager.callTool.bind(manager);
 manager.callTool=(name,args)=>require('../out/agent/mcc').callMcc(name,args,rawCall);
 const save=()=>fs.writeFile(process.env.PP_MCC_TEST_RESULT,JSON.stringify(report,null,2));
 try{
  if(process.env.PP_MCC_TEST_MUTATE==='1')assert.equal((await fs.readFile(path.resolve(vscode.workspace.workspaceFolders[0].uri.fsPath,'../PP-TEST-FIXTURE'),'utf8')).trim(),'isolated MCC bridge test');
  const ext=vscode.extensions.getExtension('microchip.mplab-mcp-tools');await ext.activate();
  await vscode.commands.executeCommand('mplab_mcp_tools.start');
  await manager.reload({mplab:{url:'http://127.0.0.1:7777/mcp'}});
  const end=Date.now()+20000;while(manager.status()[0].status==='connecting'&&Date.now()<end)await new Promise(r=>setTimeout(r,100));
  assert.equal(manager.status()[0].status,'ready');
  const until=Date.now()+60000;
  do{report.project=await manager.callTool('mcp__mplab__mplab_project_info',{});if(!report.project.isError&&!report.project.text.includes('No toolchain configured'))break;await new Promise(r=>setTimeout(r,1000));}while(Date.now()<until);
  assert(!report.project.isError,report.project.text);
  report.stage='launching MCC and inspecting components';await save();
  report.components=await manager.callTool('mcp__mplab__mcc_config_get_components',{timeout_ms:120000});await save();
  assert(!report.components.isError,report.components.text);
  report.stage='inspecting port symbols';await save();
  report.symbols=await manager.callTool('mcp__mplab__mcc_config_get_symbols_info',{component:'port',timeout_ms:60000});
  assert(!report.symbols.isError,report.symbols.text);
  if(process.env.PP_MCC_TEST_MUTATE==='1'){
   const pinMap=JSON.parse(report.symbols.text).pinMap;
   assert.equal(pinMap['1'].pin,'PA00');assert(pinMap['1'].possible_value_for_PIN_1_FUNCTION_TYPE.includes('GPIO'));
   const symbols=['PIN_1_FUNCTION_TYPE','PIN_1_DIR','PIN_1_FUNCTION_NAME'];
   report.before=await manager.callTool('mcp__mplab__mcc_symbol_values',{action:'get',component:'core',symbols});
   report.stage='setting PA00 GPIO';await save();
   const pinName=process.env.PP_MCC_TEST_PIN_NAME||'PP_MCC_TEST_PIN';
   const assignments=['PIN_1_FUNCTION_TYPE=GPIO','PIN_1_DIR=Out','PIN_1_FUNCTION_NAME='+pinName];
   if(process.env.PP_MCC_TEST_INTEGRATE==='1'){
    assert.equal(pinMap['24'].pin,'PA15');assignments.push('PIN_24_FUNCTION_TYPE=GPIO','PIN_24_DIR=Out','PIN_24_FUNCTION_NAME=LED');
   }
   report.set=await manager.callTool('mcp__mplab__mcc_symbol_values',{action:'set',component:'core',symbols:assignments,timeout_ms:60000});
   assert(!report.set.isError,report.set.text);
   report.readback=await manager.callTool('mcp__mplab__mcc_symbol_values',{action:'get',component:'core',symbols});
   assert(!report.readback.isError,report.readback.text);assert(report.readback.text.includes(pinName));
   report.stage='generating code';await save();
   report.generation=await manager.callTool('mcp__mplab__mcc_generate_code',{timeout_ms:120000});await save();
   assert(!report.generation.isError,report.generation.text);
   const root=vscode.workspace.workspaceFolders[0].uri.fsPath;
   const generatedDeadline=Date.now()+60000;report.generated=[];
   do{
    const files=await fs.readdir(path.resolve(root,'..'),{recursive:true});
    for(const file of files.filter(f=>/\.[ch]$/.test(f))){const full=path.resolve(root,'..',file);if((await fs.readFile(full,'utf8')).includes(pinName)&&!report.generated.includes(full))report.generated.push(full);}
    if(report.generated.length)break;
    await new Promise(r=>setTimeout(r,500));
   }while(Date.now()<generatedDeadline);
   assert(report.generated.length,'Generated sources must contain the configured GPIO name');
   report.stage='building generated configuration';await save();
   report.build=await new (require('../out/agent/mplab').MplabBuild)().run({projectName:'rotary',configurationName:process.env.PP_MCC_TEST_BUILD_CONFIGURATION||'pic32cm_mc00_curiosity_pro'});
   assert(!report.build.isError,report.build.text);
   if(process.env.PP_MCC_TEST_INTEGRATE==='1')report.integration=await require('./mcc-integration-run').run(root);
  }
  report.ok=true;
 }catch(e){report.ok=false;report.error=String(e.stack);throw e;}
 finally{manager.stopAll();await save();}
}
module.exports={run};

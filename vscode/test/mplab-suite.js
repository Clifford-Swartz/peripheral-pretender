// Live official extension verification. Optional builds use an isolated firmware copy; no hardware writes.
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),vscode=require('vscode');
const {McpManager}=require('../out/mcp/manager');
async function run(){
 const report={};const manager=new McpManager();
 if(process.env.PP_MPLAB_TEST_OWNED==='1'){
  const bridge=new (require('../out/agent/mplab').MplabBuild)(),original=manager.callTool.bind(manager);
  manager.callTool=(name,args)=>name==='mcp__mplab__mplab_build_project'?bridge.run(args):original(name,args);
  report.build_backend='PP exact TaskExecution tracking with official MPLAB task provider';
 }
 try{
  const extension=vscode.extensions.getExtension('microchip.mplab-mcp-tools');assert(extension,'Install official MPLAB MCP Tools');
  await extension.activate();report.extension_version=extension.packageJSON.version;
  await vscode.commands.executeCommand('mplab_mcp_tools.start');
  await manager.reload({mplab:{url:'http://127.0.0.1:7777/mcp'}});
  const end=Date.now()+20000;
  while(manager.status()[0].status==='connecting'&&Date.now()<end)await new Promise(r=>setTimeout(r,100));
  report.status=manager.status();assert.equal(report.status[0].status,'ready',JSON.stringify(report.status));
  report.tools=manager.getTools();assert(report.tools.some(t=>t.name==='mplab_build_project'));
  const info=report.tools.find(t=>t.name==='mplab_project_info');assert(info);
  report.project_info=await manager.callTool(info.qualifiedName,{});
  if(process.env.PP_MPLAB_TEST_BUILD==='1'){
   const deadline=Date.now()+120000;
   while((report.project_info.isError||report.project_info.text.includes('No toolchain configured'))&&Date.now()<deadline){
    await new Promise(r=>setTimeout(r,1000));
    report.project_info=await manager.callTool(info.qualifiedName,{include_diagnostics:true});
   }
   assert(!report.project_info.isError,report.project_info.text);
   assert(!report.project_info.text.includes('No toolchain configured'),'Wait for official compiler registration before building');
   let quietSince=Date.now();
   while(Date.now()-quietSince<3000){if(vscode.tasks.taskExecutions.length)quietSince=Date.now();await new Promise(r=>setTimeout(r,100));if(Date.now()>deadline)throw new Error('Background tasks did not settle');}
   report.tasks=[];
   const taskListener=vscode.tasks.onDidEndTaskProcess(e=>report.tasks.push({name:e.execution.task.name,exitCode:e.exitCode,execution:e.execution.task.execution}));
   if(process.env.PP_MPLAB_TEST_RESULT)await fs.writeFile(process.env.PP_MPLAB_TEST_RESULT,JSON.stringify({...report,stage:'building'},null,2));
   report.build=await manager.callTool('mcp__mplab__mplab_build_project',{timeout_ms:90000});
   taskListener.dispose();
   assert(!report.build.isError,report.build.text);
   assert.match(report.build.text,/SUCCESS/);
   report.chat=await require('./mplab-agent-run').run(manager);
   if(process.env.PP_MPLAB_TEST_NEGATIVE==='1'){
    const workspace=process.env.PP_MPLAB_TEST_PROJECT_DIR||vscode.workspace.workspaceFolders[0].uri.fsPath;
    const marker=await fs.readFile(path.resolve(workspace,'../PP-TEST-FIXTURE'),'utf8');
    assert.equal(marker.trim(),'isolated MPLAB bridge test');
    const source=process.env.PP_MPLAB_TEST_SOURCE||path.resolve(workspace,'../src/main.c'),original=await fs.readFile(source);
    try{
     await fs.appendFile(source,'\n#error PP_BRIDGE_EXPECTED_COMPILER_FAILURE\n');
     report.expected_failure=await manager.callTool('mcp__mplab__mplab_build_project',{timeout_ms:90000});
     assert(report.expected_failure.isError,report.expected_failure.text);
     assert.match(report.expected_failure.text,/FAILED/);
     report.failure_chat=await require('./mplab-agent-run').run(manager,true);
     report.failure_diagnostics=await manager.callTool(info.qualifiedName,{include_diagnostics:true});
     report.compiler_diagnostic_available=report.failure_diagnostics.text.includes('PP_BRIDGE_EXPECTED_COMPILER_FAILURE');
    }finally{await fs.writeFile(source,original);}
    report.restored_build=await manager.callTool('mcp__mplab__mplab_build_project',{timeout_ms:90000});
    assert(!report.restored_build.isError,report.restored_build.text);
   }
   const workspace=process.env.PP_MPLAB_TEST_PROJECT_DIR||vscode.workspace.workspaceFolders[0].uri.fsPath;
   const match=/output: (.+\.elf)/.exec(report.project_info.text);assert(match);
   const elfPath=path.resolve(workspace,match[1]),elf=await fs.readFile(elfPath);
   assert.equal(elf.readUInt32BE(0),0x7f454c46);assert.equal(elf.readUInt16LE(18),40);
   report.artifact={path:elfPath,bytes:elf.length,machine:'Arm',modified:(await fs.stat(elfPath)).mtime.toISOString()};
   if(process.env.PP_MPLAB_TEST_LOOP==='1'){
    assert.equal((await fs.readFile(path.resolve(workspace,'../PP-TEST-FIXTURE'),'utf8')).trim(),'isolated MPLAB bridge test');
    const cfg=vscode.workspace.getConfiguration('peripheralPretender');
    await cfg.update('engineRoot',path.resolve(__dirname,'../..'),vscode.ConfigurationTarget.Global);
    await cfg.update('python',process.env.PP_DEBUG_TEST_PYTHON,vscode.ConfigurationTarget.Global);
    await cfg.update('gdbPath',process.env.PP_DEBUG_TEST_GDB,vscode.ConfigurationTarget.Global);
    await cfg.update('watch',false,vscode.ConfigurationTarget.Global);
    await vscode.extensions.getExtension('cliffordswartz.peripheral-pretender').activate();
    report.firmware_loop=await require('./mplab-firmware-loop').run(manager,process.env.PP_MPLAB_TEST_SOURCE||path.resolve(workspace,'../src/main.c'),elfPath);
   }
  }
  // A blank fixture is expected to have no MPLAB project; preserve the actual backend result.
  report.ok=true;
 }catch(e){report.ok=false;report.error=String(e.stack);throw e;}
 finally{manager.stopAll();if(process.env.PP_MPLAB_TEST_RESULT)await fs.writeFile(process.env.PP_MPLAB_TEST_RESULT,JSON.stringify(report,null,2));}
}
module.exports={run};

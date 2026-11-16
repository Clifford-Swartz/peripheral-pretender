'use strict';
const vscode=require('vscode'),fs=require('node:fs/promises'),path=require('node:path'),assert=require('node:assert/strict');
async function run(){
 const report={};
 try{
  const root=vscode.workspace.workspaceFolders[0].uri.fsPath;
  assert.equal((await fs.readFile(path.resolve(root,'../PP-TEST-FIXTURE'),'utf8')).trim(),'isolated MCC bridge test');
  await vscode.extensions.getExtension('microchip.runcmake').activate();
  const end=Date.now()+60000;
  while(Date.now()<end){const tasks=await vscode.tasks.fetchTasks({type:'MPLAB-CMake'});if(tasks.some(t=>t.definition.configName==='pic32cm_mc00_curiosity_pro'))break;await new Promise(r=>setTimeout(r,500));}
  report.integration=await require('./mcc-integration-run').run(root);report.ok=true;
 }catch(e){report.ok=false;report.error=String(e.stack);throw e;}
 finally{await fs.writeFile(process.env.PP_MCC_TEST_RESULT,JSON.stringify(report,null,2));}
}
module.exports={run};

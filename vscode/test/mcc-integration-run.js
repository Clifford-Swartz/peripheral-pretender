'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),vscode=require('vscode');
const {WorkspaceTools}=require('../out/agent/workspace'),{MplabBuild}=require('../out/agent/mplab');
async function run(root){
 const tools=new WorkspaceTools(),project=path.join(root,'.vscode/rotary.mplab.json'),app=path.join(root,'application/main.c');
 const original=await fs.readFile(project,'utf8'),originalApp=await fs.readFile(app),source=JSON.parse(original).configurations.find(c=>c.name==='pic32cm_mc00_curiosity_pro');
 try{
  async function call(name,args){const r=await tools.call(name,args);assert(!r.isError,r.text);return JSON.parse(r.text);}
  const target=process.env.PP_MCC_TEST_TARGET_CONFIGURATION||'mcc_rotary';
  const args={path:project,generated_configuration:path.join(root,'config/src/config/default'),application_files:[app],source_configuration:'pic32cm_mc00_curiosity_pro',target_configuration:target};
  const preview=await call('workspace_mcc_preview',args);assert.equal(await fs.readFile(project,'utf8'),original);
  const applied=await call('workspace_mcc_apply',{...args,version:preview.version,plan_id:preview.plan_id});
  assert.equal(applied.saved,false);assert.equal(await fs.readFile(project,'utf8'),original,'integration never implicitly saves');
  const doc=await vscode.workspace.openTextDocument(project),tasksDoc=await vscode.workspace.openTextDocument(preview.tasks_path);assert(doc.isDirty||tasksDoc.isDirty||doc.getText()===original);
  const savedProject=await call('workspace_save_file',{path:project});
  await call('workspace_save_file',{path:preview.tasks_path});
  const saved=JSON.parse(await fs.readFile(project,'utf8'));assert.deepEqual(saved.configurations.find(c=>c.name===source.name),source);
  assert((await fs.readFile(app)).equals(originalApp));
  const build=await new MplabBuild().run({projectName:'rotary',configurationName:target});assert(!build.isError,build.text);
  return {ok:true,preview,applied,build,saved_project:savedProject,target_existed_before:JSON.parse(original).configurations.some(c=>c.name===target),application_unchanged:true,source_configuration_unchanged:true};
 }finally{tools.dispose();}
}
module.exports={run};

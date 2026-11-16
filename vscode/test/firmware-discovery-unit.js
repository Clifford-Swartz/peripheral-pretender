'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),os=require('node:os'),Module=require('node:module');
async function run(){
 const root=await fs.mkdtemp(path.join(os.tmpdir(),'pp-discovery-test-'));await fs.mkdir(path.join(root,'.vscode'));
 const filename=path.join(root,'.vscode','board.mplab.json'),uri={fsPath:filename},folder={name:'board',uri:{fsPath:root}};
 const project={version:'1.9',configurations:[{name:'debug',device:'AVR64EA48',imagePath:'./out/board.elf',tool:'nEdbgTool',toolProperties:'nano'}],propertyGroups:[{name:'nano',type:'tool',properties:{'communication.interface':'updi'}}]};
 let definition={type:'MPLAB-CMake',configName:'debug',configPath:'${workspaceFolder}/.vscode/board.mplab.json',buildType:'debug'};
 let launches=[];
 const vscode={workspace:{findFiles:async()=>[uri],getWorkspaceFolder:()=>folder,textDocuments:[],workspaceFolders:[folder],getConfiguration:()=>({get:()=>launches})},extensions:{getExtension:()=>undefined},tasks:{fetchTasks:async()=>[{name:'debug - Build',source:'board',scope:folder,definition}]}};
 const load=Module._load;Module._load=function(id,...args){return id==='vscode'?vscode:load.call(this,id,...args);};
 const {discoverProjects}=require('../out/agent/firmware-discovery');Module._load=load;
 const resolve=async input=>{const p=path.resolve(root,input),rel=path.relative(root,p);if(rel==='..'||rel.startsWith('..'+path.sep))throw Error('outside workspace');return p;};
 try{
  await fs.writeFile(filename,JSON.stringify(project));let facts=await discoverProjects(resolve);
  assert.equal(facts.configurations[0].program,path.join(root,'out/board.elf'));assert.equal(facts.configurations[0].interface,'UPDI');assert.equal(facts.configurations[0].task_ids.length,1);
  const snapshot=facts.snapshot_id;definition={...definition,buildType:'release'};facts=await discoverProjects(resolve);assert.equal(facts.configurations[0].task_ids.length,0);assert.notEqual(facts.snapshot_id,snapshot);
  definition={...definition,buildType:'debug'};project.configurations[0].imagePath='../outside.elf';await fs.writeFile(filename,JSON.stringify(project));facts=await discoverProjects(resolve);assert.equal(facts.configurations.length,0);assert(facts.issues.some(s=>s.includes('outside workspace')));
  project.configurations[0].imagePath='./out/board.elf';await fs.writeFile(filename,JSON.stringify(project));vscode.workspace.textDocuments=[{uri,isDirty:true}];facts=await discoverProjects(resolve);assert(facts.metadata[0].dirty);
  launches=[{type:'mplab-core-da',device:'AVR64EA48',program:'${workspaceFolder}/out/manual.elf',name:'Manual',interface:'UPDI',preLaunchTask:'debug - Build'}];facts=await discoverProjects(resolve);assert(facts.configurations.some(c=>c.kind==='launch'&&c.program===path.join(root,'out/manual.elf')));
  console.log('PASS: native MPLAB image/interface/task association, release-task exclusion, snapshots, workspace containment, unsaved metadata and declared hardware launches.');
 }finally{assert(root.startsWith(path.resolve(os.tmpdir())+path.sep));await fs.rm(root,{recursive:true,force:true});}
}
run().catch(e=>{console.error(e);process.exitCode=1;});

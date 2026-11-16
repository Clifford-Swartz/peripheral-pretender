'use strict';
const assert=require('node:assert/strict'),Module=require('node:module'),path=require('node:path');
let installed=true,dirty=false,refreshes=0;const filename=path.resolve('fixture/.vscode/rotary.mplab.json');
const project={name:'rotary',exportProject:async()=>filename,refresh:async()=>{refreshes++;}};
const service={getProjects:()=>['a'],getProject:()=>project};
const vscode={Uri:{file:p=>({fsPath:p})},workspace:{getWorkspaceFolder:()=>({}),get textDocuments(){return dirty?[{isDirty:true,uri:{fsPath:filename}}]:[];}},extensions:{getExtension:()=>installed?{activate:async()=>({getService:async name=>{assert.equal(name,'Project Service');return service;}})}:undefined}};
const original=Module._load;Module._load=function(id,...args){return id==='vscode'?vscode:original.call(this,id,...args);};
const {refreshMplabProject}=require('../out/agent/mplab-refresh');Module._load=original;
(async()=>{
 assert.deepEqual(await refreshMplabProject({path:filename}),{supported:true,refreshed:['rotary']});assert.equal(refreshes,1);
 assert.deepEqual((await refreshMplabProject({name:'different'})).refreshed,[]);assert.equal(refreshes,1);
 assert.deepEqual((await refreshMplabProject({path:path.resolve('other.mplab.json')})).refreshed,[]);assert.equal(refreshes,1);
 dirty=true;await assert.rejects(refreshMplabProject({name:'rotary'}),/Save/);assert.equal(refreshes,1);dirty=false;
 vscode.workspace.getWorkspaceFolder=()=>undefined;assert.deepEqual((await refreshMplabProject({name:'rotary'})).refreshed,[]);assert.equal(refreshes,1);
 installed=false;assert.equal((await refreshMplabProject({name:'rotary'})).supported,false);
 console.log('PASS: MPLAB refresh uses the exported service, selects the exact saved workspace project, refuses dirty projects and handles missing support.');
})().catch(e=>{console.error(e);process.exitCode=1;});

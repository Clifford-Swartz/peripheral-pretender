'use strict';
const assert=require('node:assert/strict'),Module=require('node:module');
let listeners=[],dirty=false,dirtyPath='C:/fixture/main.c',mode='normal',diagnostics=[],finishLaunch,duplicate,launched;
const task={name:'Build',source:'rotary',scope:{uri:{toString:()=> 'file:///fixture'}},definition:{type:'MPLAB-CMake',buildType:'debug',configName:'mc00'}};
const owned={task,terminate(){this.terminated=true;}},other={task:{name:'background'}};
const vscode={DiagnosticSeverity:{Error:0},extensions:{getExtension:()=>({activate:async()=>{}})},workspace:{isTrusted:true,get textDocuments(){return dirty?[{isDirty:true,isUntitled:false,uri:{fsPath:dirtyPath}}]:[];},getWorkspaceFolder:()=>({})},languages:{getDiagnostics:()=>diagnostics},tasks:{
 fetchTasks:async()=>mode==='duplicate'?[task,duplicate]:[task],onDidEndTaskProcess:fn=>{listeners.push(fn);return{dispose(){listeners=listeners.filter(x=>x!==fn);}};},
 executeTask:async t=>{launched=t;if(mode==='late')return new Promise(r=>finishLaunch=r);if(mode==='pending')return owned;for(const fn of listeners)fn({execution:other,exitCode:99});for(const fn of listeners)fn({execution:owned,exitCode:mode==='fail'?1:0});return owned;}
}};
const original=Module._load;Module._load=function(id,...args){return id==='vscode'?vscode:original.call(this,id,...args);};
const {MplabBuild}=require('../out/agent/mplab');Module._load=original;
(async()=>{
 const bridge=new MplabBuild();
 const good=await bridge.run({});assert(!good.isError);assert.equal(JSON.parse(good.text).exit_code,0,'unrelated failure cannot replace owned completion');
 task.source='Workspace';task.definition.configPath='${workspaceFolder}/.vscode/rotary.mplab.json';
 const configured=await bridge.run({projectName:'rotary',configurationName:'mc00'});assert(!configured.isError);assert.equal(JSON.parse(configured.text).project,'rotary');task.source='rotary';
 task.source='Workspace';task.name='mc00 - Build';mode='duplicate';duplicate={...task,execution:{}};
 assert(!(await bridge.run({projectName:'rotary',configurationName:'mc00'})).isError);assert.equal(launched,duplicate);
 duplicate={...duplicate,definition:{...task.definition,action:'different'}};assert((await bridge.run({projectName:'rotary',configurationName:'mc00'})).isError,'different definitions must remain ambiguous');
 task.source='rotary';task.name='Build';mode='normal';
 dirty=true;assert.match((await bridge.run({})).text,/Save project edits/);
 dirtyPath='C:/fixture/.vscode/settings.json';const unrelated=await bridge.run({});assert(!unrelated.isError);assert.deepEqual(JSON.parse(unrelated.text).unsaved_other_files,[dirtyPath]);assert(dirty,'unrelated buffers must not be saved');dirtyPath='C:/fixture/main.c';dirty=false;
 assert((await bridge.run({projectName:'different'})).isError);
 mode='pending';const controller=new AbortController(),pending=bridge.run({},controller.signal);
 await new Promise(r=>setImmediate(r));assert((await bridge.run({})).isError);controller.abort();assert((await pending).isError);assert(owned.terminated);assert.equal(listeners.length,0);
 mode='late';owned.terminated=false;const lateAbort=new AbortController(),late=bridge.run({},lateAbort.signal);
 await new Promise(r=>setImmediate(r));lateAbort.abort();assert((await late).isError);finishLaunch(owned);await new Promise(r=>setImmediate(r));assert(owned.terminated,'late launch after cancellation must be terminated');
 mode='fail';setTimeout(()=>diagnostics=[[{fsPath:'C:/fixture/main.c'},[{range:{start:{line:8,character:2}},severity:0,message:'expected error'}]]],200);
 const failed=await bridge.run({});assert(failed.isError);const report=JSON.parse(failed.text);assert.equal(report.exit_code,1);assert.equal(report.diagnostics[0].line,9);assert.equal(report.diagnostics[0].column,3);
 assert.equal(listeners.length,0);console.log('PASS: exact task completion, early/unrelated events, unsaved edits, project selection, cancellation, concurrent build refusal and delayed diagnostics.');
})().catch(e=>{console.error(e);process.exitCode=1;});

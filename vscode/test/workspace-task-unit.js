'use strict';
const assert=require('node:assert/strict'),Module=require('node:module');
const end=[],processEnd=[];let mode='normal',resolveLaunch,terminated=0;
const task={name:'fixture',scope:{}},owned={task,terminate(){terminated++;}},other={task:{name:'manual'}};
const dispose=()=>({dispose(){}});
const vscode={workspace:{isTrusted:true,workspaceFolders:[]},debug:{registerDebugAdapterTrackerFactory:dispose,onDidStartDebugSession:dispose,onDidTerminateDebugSession:dispose},tasks:{
 onDidEndTask:fn=>{end.push(fn);return dispose();},onDidEndTaskProcess:fn=>{processEnd.push(fn);return dispose();},fetchTasks:async()=>[task],executeTask:async()=>{
  if(mode==='late')return new Promise(r=>resolveLaunch=r);
  if(mode==='fast'){processEnd.forEach(fn=>fn({execution:owned,exitCode:0}));end.forEach(fn=>fn({execution:owned}));}
  return owned;
 }}};
const original=Module._load;Module._load=function(id,...args){return id==='vscode'?vscode:original.call(this,id,...args);};
const {WorkspaceTools}=require('../out/agent/workspace');Module._load=original;
(async()=>{
 const tools=new WorkspaceTools();
 assert(!(await tools.call('workspace_run_task',{label:'fixture'})).isError);tools.stop();assert.equal(terminated,1);assert.equal(tools.taskResult.running,true,'a cancellation request is not observed completion');
 end.forEach(fn=>fn({execution:other}));assert(tools.taskResult.running);
 processEnd.forEach(fn=>fn({execution:owned,exitCode:130}));end.forEach(fn=>fn({execution:owned}));
 const status=JSON.parse((await tools.call('workspace_task_status',{})).text);assert.equal(status.running,false);assert(status.cancellation_requested);
 mode='fast';await tools.call('workspace_run_task',{label:'fixture'});assert.equal(tools.taskResult.running,false,'a task that completes before launch resolves must not appear running');
 mode='normal';await tools.call('workspace_run_task',{label:'fixture'});end.forEach(fn=>fn({execution:owned}));assert.equal(tools.taskResult.exit_code,undefined);processEnd.forEach(fn=>fn({execution:owned,exitCode:7}));assert.equal(tools.taskResult.exit_code,7,'late process exit after task-end must retain its exact exit code');
 mode='late';const pending=tools.call('workspace_run_task',{label:'fixture'});await new Promise(r=>setImmediate(r));tools.stop();resolveLaunch(owned);await pending;assert.equal(terminated,2,'late task launch after cancellation must be terminated');
 tools.dispose();console.log('PASS: workspace task cancellation waits for actual completion, preserves manual tasks and handles early completion/late launch races.');
})().catch(e=>{console.error(e);process.exitCode=1;});

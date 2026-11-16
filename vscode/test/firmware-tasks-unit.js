'use strict';
const assert=require('node:assert/strict'),Module=require('node:module');
let activated=false,fetches=0;
const task={name:'ADC - Build',source:'ADC',scope:{uri:{fsPath:'fixture'}},definition:{type:'MPLAB-CMake',configName:'ADC'}};
const vscode={extensions:{getExtension:()=>({activate:async()=>{activated=true;}})},workspace:{findFiles:async()=>[{fsPath:'adc.mplab.json'}]},tasks:{fetchTasks:async()=>{assert(activated,'Cold planning must activate the provider first');return ++fetches<2?[]:[task];}}};
const load=Module._load;Module._load=function(id,...args){return id==='vscode'?vscode:load.call(this,id,...args);};
const {fetchProjectTasks,describeTask}=require('../out/agent/tasks');Module._load=load;
(async()=>{
 const result=await fetchProjectTasks({label:task.name,taskId:describeTask(task).task_id});assert.deepEqual(result,[task]);assert.equal(fetches,2);
 fetches=0;assert.deepEqual(await fetchProjectTasks(undefined,true),[task]);assert.equal(fetches,2);
 console.log('PASS: cold saved-recipe planning activates native MPLAB tasks and waits for the exact task without probe discovery.');
})().catch(e=>{console.error(e);process.exitCode=1;});

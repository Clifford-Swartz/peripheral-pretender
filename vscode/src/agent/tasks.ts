/* Stable identities for the same native tasks shown in VS Code. */
import * as vscode from 'vscode';
import {createHash} from 'crypto';
function sorted(value:any):any{
    if(Array.isArray(value))return value.map(sorted);
    if(value&&typeof value==='object')return Object.fromEntries(Object.keys(value).sort().map(k=>[k,sorted(value[k])]));
    return value;
}
export const fingerprint=(value:unknown)=>createHash('sha256').update(JSON.stringify(sorted(value))).digest('hex');
export function describeTask(task:vscode.Task){
    const execution=task.execution as any,scope=typeof task.scope==='object'?task.scope.uri?.fsPath:undefined;
    const identity={label:task.name,source:task.source,scope,definition:task.definition};
    return {label:task.name,source:task.source,scope,task_id:fingerprint(identity),
        type:task.definition?.type,configuration:task.definition?.configName,config_path:task.definition?.configPath,build_type:task.definition?.buildType,
        configuration_sha256:fingerprint({...identity,execution:execution?{command:execution.command,commandLine:execution.commandLine,args:execution.args,options:execution.options}:undefined})};
}
export function projectTasks(tasks:readonly vscode.Task[]):vscode.Task[]{
    const unique=new Map<string,vscode.Task>();
    for(const task of tasks){
        if(!task.scope||typeof task.scope!=='object')continue;
        const id=describeTask(task).task_id,previous=unique.get(id);
        if(!previous||!previous.execution&&task.execution)unique.set(id,task);
    }
    return [...unique.values()];
}

/** Reopening a saved recipe must activate the same provider as discovery. */
export async function fetchProjectTasks(expected?:{label:string;taskId?:string},waitForMplab=false):Promise<vscode.Task[]>{
    const provider=vscode.extensions?.getExtension('microchip.runcmake');
    if(provider)await provider.activate();
    let tasks=projectTasks(await vscode.tasks.fetchTasks());
    const ready=()=>expected?tasks.some(t=>t.name===expected.label&&(!expected.taskId||describeTask(t).task_id===expected.taskId)):
        !waitForMplab||tasks.some(t=>t.definition?.type==='MPLAB-CMake');
    if(!ready()&&provider&&(waitForMplab||(await vscode.workspace.findFiles('**/*.mplab.json','**/{node_modules,.git,engine,.pp,out,build,dist,.vscode-test}/**',1)).length)){
        const end=Date.now()+8000;
        while(!ready()&&Date.now()<end){await new Promise(r=>setTimeout(r,250));tasks=projectTasks(await vscode.tasks.fetchTasks());}
    }
    return tasks;
}
export function selectTask(tasks:readonly vscode.Task[],label:string,taskId?:string):vscode.Task{
    const matches=projectTasks(tasks).filter(t=>t.name===label&&(!taskId||describeTask(t).task_id===taskId));
    if(matches.length!==1)throw Error('Choose one unique existing project task; duplicate labels require task_id from discovery or list_tasks.');
    return matches[0];
}

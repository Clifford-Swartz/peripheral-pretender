import * as vscode from 'vscode';
import * as path from 'path';
import {refreshMplabProject} from './mplab-refresh';

// Native MPLAB C/C++/assembly inputs; editor settings and prose do not change compilation.
function isBuildInput(filename:string):boolean{
    return /\.(?:c|cc|cpp|cxx|h|hh|hpp|hxx|s|asm|inc|ld|lds|cmake|mk|mplab\.json)$/i.test(filename)||/(?:^|[\\/])(?:Makefile|CMakeLists\.txt|CMakePresets\.json|CMakeUserPresets\.json|tasks\.json)$/i.test(filename);
}

/** PP owns completion tracking; the official provider still generates and executes the build. */
export class MplabBuild {
    private busy=false;
    async run(args:Record<string,unknown>,signal?:AbortSignal):Promise<{text:string;isError:boolean}>{
        if(this.busy)return {text:'An MPLAB build is already running through this chat.',isError:true};
        this.busy=true;
        try{
            if(!vscode.workspace.isTrusted)throw new Error('Trust this workspace before building.');
            const dirtyBefore=vscode.workspace.textDocuments.filter(d=>d.isDirty&&!d.isUntitled&&vscode.workspace.getWorkspaceFolder(d.uri)&&isBuildInput(d.uri.fsPath));
            if(dirtyBefore.length)throw new Error('Save project edits explicitly before building. Unsaved editor changes were not built: '+dirtyBefore.map(d=>d.uri.fsPath).join(', '));
            signal?.throwIfAborted();
            const extension=vscode.extensions.getExtension('microchip.runcmake');
            if(!extension)throw new Error('Install the official MPLAB CMake task provider.');
            await extension.activate();
            const refresh=await refreshMplabProject({name:typeof args.projectName==='string'?args.projectName:undefined});
            let tasks:vscode.Task[]=[],available:vscode.Task[]=[];const discoveryDeadline=Date.now()+8000;
            do{
                signal?.throwIfAborted();
                if(!vscode.workspace.isTrusted)throw new Error('Workspace trust was revoked.');
                available=await vscode.tasks.fetchTasks({type:'MPLAB-CMake'});
                tasks=available.filter(t=>
                    typeof t.scope==='object'&&t.definition.type==='MPLAB-CMake'&&t.definition.buildType==='debug'&&
                    (!args.projectName||t.source===args.projectName||(t.source==='Workspace'&&typeof t.definition.configPath==='string'&&path.basename(t.definition.configPath).replace(/\.mplab\.json$/,'')===args.projectName))&&(!args.configurationName||t.definition.configName===args.configurationName));
                if(tasks.length>1&&args.configurationName){
                    const native=tasks.filter(t=>t.name===args.configurationName+' - Build');
                    const provided=native.filter(t=>t.source===args.projectName);
                    if(provided.length===1)tasks=provided;else if(native.length===1)tasks=native;
                    else if(native.length>1){
                        const unique=new Map<string,vscode.Task>();
                        for(const t of native){
                            const definition=Object.fromEntries(Object.keys(t.definition).sort().map(k=>[k,t.definition[k]]));
                            const key=JSON.stringify({source:t.source,scope:typeof t.scope==='object'?t.scope.uri.toString():t.scope,definition});
                            const previous=unique.get(key);if(!previous||!previous.execution&&t.execution)unique.set(key,t);
                        }
                        if(unique.size===1)tasks=[...unique.values()];
                    }
                }
                if(tasks.length||Date.now()>=discoveryDeadline)break;
                await new Promise(r=>setTimeout(r,250));
            }while(true);
            if(tasks.length!==1)throw new Error('Choose one MPLAB project/configuration. '+(refresh.supported?'The requested task was not uniquely available after refreshing the saved project. ':'The installed MPLAB extension does not expose project refresh; a window reload may be needed for newly created targets. ')+'Available builds: '+JSON.stringify(available.map(t=>({projectName:t.source,configurationName:t.definition.configName,label:t.name}))));
            const task=tasks[0];
            const dirty=vscode.workspace.textDocuments.filter(d=>d.isDirty&&!d.isUntitled&&vscode.workspace.getWorkspaceFolder(d.uri)&&isBuildInput(d.uri.fsPath));
            if(dirty.length)throw new Error('Save project edits explicitly before building. Unsaved editor changes were not built: '+dirty.map(d=>d.uri.fsPath).join(', '));
            signal?.throwIfAborted();
            const exit=await this.execute(task,signal);
            // Problem matchers publish diagnostics asynchronously after task termination.
            const until=Date.now()+5000;let previous='',stableSince=Date.now();let diagnostics:unknown[]=[];
            do{
                signal?.throwIfAborted();
                diagnostics=vscode.languages.getDiagnostics().filter(([uri])=>vscode.workspace.getWorkspaceFolder(uri)).flatMap(([uri,items])=>items.slice(0,50).map(d=>({
                    path:uri.fsPath,line:d.range.start.line+1,column:d.range.start.character+1,severity:d.severity,message:d.message,
                    location:`${uri.fsPath}:${d.range.start.line+1}:${d.range.start.character+1}`
                }))).slice(0,100);
                const snapshot=JSON.stringify(diagnostics);if(snapshot!==previous){previous=snapshot;stableSince=Date.now();}
                if(Date.now()-stableSince>=1500 && (exit===0||diagnostics.some((d:any)=>d.severity===vscode.DiagnosticSeverity.Error)))break;
                await new Promise(r=>setTimeout(r,100));
            }while(Date.now()<until);
            const unsavedOther=vscode.workspace.textDocuments.filter(d=>d.isDirty&&!d.isUntitled&&vscode.workspace.getWorkspaceFolder(d.uri)&&!isBuildInput(d.uri.fsPath)).map(d=>d.uri.fsPath);
            return {text:JSON.stringify({status:exit===0?'SUCCESS':exit===undefined?'UNKNOWN':'FAILED',project:args.projectName||task.source,configuration:task.definition.configName,task:task.name,exit_code:exit??null,mplab_refresh:refresh,unsaved_other_files:unsavedOther,diagnostics,
                note:'Exit code belongs to the exact requested TaskExecution. Diagnostics are a bounded workspace snapshot, not proof of artifact freshness.'}),isError:exit!==0};
        }catch(e){return {text:String((e as Error).message),isError:true};}
        finally{this.busy=false;}
    }
    private async execute(task:vscode.Task,signal?:AbortSignal):Promise<number|undefined>{
        let execution:vscode.TaskExecution|undefined,cancelled=false;
        // Buffer early completions: executeTask can resolve after a fast task exits.
        const early=new Map<vscode.TaskExecution,number|undefined>();
        let finish!:(code:number|undefined)=>void,reject!:(error:Error)=>void;
        const result=new Promise<number|undefined>((resolve,r)=>{finish=resolve;reject=r;});
        const listener=vscode.tasks.onDidEndTaskProcess(e=>{if(e.execution===execution)finish(e.exitCode);else early.set(e.execution,e.exitCode);});
        const aborted=()=>{cancelled=true;execution?.terminate();reject(new Error('Build cancelled; only the chat-owned task was terminated.'));};
        signal?.addEventListener('abort',aborted,{once:true});
        const timeout=setTimeout(()=>{cancelled=true;execution?.terminate();reject(new Error('Build timed out; no successful completion was observed.'));},180000);
        // Attach a handler before launching so cancellation cannot create an unhandled rejection.
        void result.catch(()=>{});
        try{
            signal?.throwIfAborted();
            const launch=Promise.resolve(vscode.tasks.executeTask(task)).then(e=>{
                execution=e;
                if(cancelled)e.terminate();
                else if(early.has(e))finish(early.get(e));
            });
            void launch.catch(reject);
            await Promise.race([launch,result]);
            return await result;
        }finally{clearTimeout(timeout);listener.dispose();signal?.removeEventListener('abort',aborted);}
    }
}

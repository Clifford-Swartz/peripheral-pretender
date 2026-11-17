/* Workspace tools for the JAC harness. Copyright 2026 Clifford Swartz. MIT. */
import * as fs from 'fs/promises';
import * as path from 'path';
import * as vscode from 'vscode';
import {McpTool} from '../mcp/manager';
import {DebugTools,debugTools} from './debugger';
import {planMccProject} from './mcc-project';
import {planMccTask} from './mcc-project';
import {createHash} from 'crypto';
import {refreshMplabProject} from './mplab-refresh';
import {FirmwareWorkflow,MAX_FIRMWARE_CASES} from './firmware';
import {describeTask,selectTask,fetchProjectTasks} from './tasks';
import {FirmwareSetup} from './firmware-setup';
import {discoverHardware,discoverProjects,hardwareInterfaces} from './firmware-discovery';
import {discoverSerialPorts} from './serial-capture';
import {hardwareHost} from '../hardware';

export function providerUrl(value: string): string {
    const u = new URL(value);
    if (u.username || u.password || u.search || u.hash) throw new Error('Use an endpoint URL without credentials, query, or fragment.');
    if (u.protocol !== 'https:' && !(u.protocol === 'http:' && ['localhost','127.0.0.1','[::1]'].includes(u.hostname)))
        throw new Error('Use HTTPS, or HTTP on this computer for a local model.');
    if (!u.pathname.endsWith('/chat/completions')) throw new Error('Enter the full /chat/completions endpoint.');
    return u.href;
}

/** Resolve both the workspace and target through realpath, including new-file parents. */
export async function workspacePath(input: string, roots: string[]): Promise<string> {
    if (!roots.length) throw new Error('Open a project folder first.');
    const requested = path.resolve(roots[0], input);
    let ancestor = requested;
    const suffix: string[] = [];
    for (;;) {
        try { ancestor = await fs.realpath(ancestor); break; }
        catch (e) {
            if ((e as NodeJS.ErrnoException).code !== 'ENOENT') throw e;
            const parent = path.dirname(ancestor);
            if (parent === ancestor) throw e;
            suffix.unshift(path.basename(ancestor)); ancestor = parent;
        }
    }
    const target = path.join(ancestor, ...suffix);
    for (const root of roots) {
        const real = await fs.realpath(root);
        const rel = path.relative(real, target);
        if (rel && rel !== '..' && !rel.startsWith('..'+path.sep) && !path.isAbsolute(rel)) return target;
    }
    throw new Error('That file is outside the open project folders.');
}

function tool(name: string, description: string, properties: object, required: string[] = []): McpTool {
    return {server:'workspace',name,qualifiedName:'workspace_'+name,description,
        inputSchema:{type:'object',properties,required,additionalProperties:false}};
}
const file = {type:'string',description:'Project-relative or absolute path inside an open project folder.'};
const mccProjectProperties={path:file,generated_configuration:file,application_files:{type:'array',items:file,minItems:1,maxItems:100},source_configuration:{type:'string'},target_configuration:{type:'string'}};
const mccProjectRequired=['path','generated_configuration','application_files','source_configuration','target_configuration'];
const setupProperties={discovery_id:{type:'string'},configuration_id:{type:'string'},task_id:{type:'string'},probe_serial:{type:'string'},usb_serial:{type:'string'},interface:{type:'string',enum:hardwareInterfaces},config_path:file,
    simulation:{type:'object',description:'Include this object to verify the same firmware in the twin and on hardware. Supply the exact board and any confirmed silicon revision.',additionalProperties:false,required:['board'],properties:{board:{type:'string',description:'Exact catalog board ID; must match the hardware device.'},engine:{type:'string',enum:['renode','qemu'],description:'Defaults to renode, the primary engine. Use qemu explicitly for reference or compatibility tests.'},revision:{type:'integer',minimum:0,maximum:15,description:'Confirmed numeric silicon revision from discovery or existing board evidence; never guess.'},execution:{type:'object',description:'Optional reviewed Renode CPU settings; no clock/cycle accuracy claim.',additionalProperties:false,required:['mips','max_block_size'],properties:{mips:{type:'integer',minimum:1,maximum:10000},max_block_size:{type:'integer',minimum:1,maximum:2047}}},timeout_ms:{type:'integer',minimum:100,maximum:60000},required_features:{type:'array',items:{type:'string'},maxItems:16}}},
    expected_lines:{type:'array',items:{type:'string'},minItems:1,maxItems:64},completion_line:{type:'string'},start_line:{type:'string',description:'Optional frame boundary for documented repeating test streams. Omit for one-shot self-tests.'},forbidden_lines:{type:'array',items:{type:'string'},maxItems:64},
    baud:{type:'integer',minimum:1200,maximum:4000000},timeout_ms:{type:'integer',minimum:100,maximum:60000},debug_expressions:{type:'array',items:{type:'string'},maxItems:8,description:'Optional ELF symbols for durable snapshots. AVR adapters may not resolve C register macros or complex expressions.'}};
export const workspaceTools: McpTool[] = [
    ...debugTools,
    tool('firmware_discover','Discover saved MPLAB configurations or declared hardware launch configurations, native build tasks, ELF paths, connected MPLAB probes/kit targets and USB serial ports. Does not build, program or save. Returns a discovery_id; expected behavior must come from the user or an existing test specification.',{}),
    tool('firmware_definitions','Read AVR bit-mask macros and enum constants from the installed device-pack header, with source/line provenance. Preferred for *_bm/*_gc constants that the runtime debugger cannot resolve. Does not program or evaluate target expressions. Device defaults to the saved firmware recipe target.',{device:{type:'string'},config_path:file,names:{type:'array',items:{type:'string'},minItems:1,maxItems:16}},['names']),
    tool('firmware_setup_preview','Preview a reusable firmware test recipe from firmware_discover. For twin plus hardware, include simulation: {board, engine: "renode", revision: confirmed numeric revision, required_features: ["firmware"]}. Auto-selects only unique compatible facts; explicit IDs resolve ambiguities. expected_lines and completion_line are required user/test-spec expectations. Returns the exact recipe/setup_id; does not save or flash.',setupProperties,['discovery_id','expected_lines','completion_line']),
    tool('firmware_setup_apply','Apply the exact reviewed firmware_setup_preview as an undoable UNSAVED recipe edit. Refuses changed project/tasks/recipe or a missing/ambiguous physical UART. Save config_path explicitly, then firmware_plan/verify. Does not program hardware.',{setup_id:{type:'string'}},['setup_id']),
    tool('firmware_plan','Read the reusable .pp/firmware-test.json recipe and resolve its exact build task, ELF, probe and UART expectations. An optional simulation object {board,engine,timeout_ms,required_features} resolves the exact board/device and runtime hash for paired twin/hardware verification. Simulation defaults to Renode; explicit engine choices are preserved, with no automatic substitution in this verification workflow. Returns a plan_id. Does not build or connect.',{config_path:file}),
    tool('firmware_verify','Build once and test the immutable ELF on the approved physical probe, plus an isolated twin when the saved recipe includes simulation. Uses the same declared UART checks, compares outcomes, reports coverage gaps and saves evidence. Does not change the live bench. Use the unchanged plan_id from firmware_plan and separate hardware approval. failed/diverged expose failing checks; coverage_gap/incomplete/cancelled never mean a verified pair.',{config_path:file,plan_id:{type:'string'}},['plan_id']),
    tool('firmware_suite_plan','Review a saved .pp/peripheral-suite.json matrix. Resolves every selected recipe, build task, exact probe and simulator before any build or hardware operation. Returns one plan_id covering all cases and declared gaps. Optional resume_report reads a saved suite report; identical rebuilt ELFs and unchanged plans may retain prior passing pairs, explicitly marked reused.',{config_path:file,resume_report:file,cases:{type:'array',items:{type:'string'},maxItems:MAX_FIRMWARE_CASES}}),
    tool('firmware_suite_verify','Run an approved saved peripheral matrix in one action. Builds once per case, tests the same ELF in the simulator and on silicon, retains per-case reports and pass/fail/gaps. Holds the build/debugger for the entire matrix. Stops on cancellation, incomplete execution or unconfirmed cleanup. Requires unchanged firmware_suite_plan plan_id and separate hardware approval. Supply the same optional resume_report as planning. Reused results are historical evidence, not fresh simulator/hardware runs.',{config_path:file,resume_report:file,plan_id:{type:'string'},cases:{type:'array',items:{type:'string'},maxItems:MAX_FIRMWARE_CASES}},['plan_id']),
    tool('mcc_preview','Preview a separate MCC-generated build target preserving explicit handwritten application sources and all existing configurations. Returns a snapshot plan_id and document version.',mccProjectProperties,mccProjectRequired),
    tool('mcc_apply','Apply the exact previewed MCC build integration as an undoable unsaved project-file edit. Refuses changed project/source snapshots. Save and build explicitly.',{...mccProjectProperties,plan_id:{type:'string'},version:{type:'integer'}},[...mccProjectRequired,'plan_id','version']),
    tool('list_files','Find project files. Excludes dependencies and build outputs.',{glob:{type:'string'}},[]),
    tool('read_file','Read source from the live editor, including unsaved changes. Returns document version.',{path:file,start_line:{type:'integer',minimum:1},line_count:{type:'integer',minimum:1,maximum:400}},['path']),
    tool('replace_text','Replace exactly one matching text in the live editor using undoable edits. Requires version from read_file. Leaves changes unsaved.',{path:file,version:{type:'integer'},old_text:{type:'string'},new_text:{type:'string'}},['path','version','old_text','new_text']),
    tool('create_file','Create a new source or header file in an existing project directory. Refuses to overwrite an existing file.',{path:file,text:{type:'string'}},['path','text']),
    tool('save_file','Save a project file, including current unsaved editor changes.',{path:file},['path']),
    tool('open_file','Open source or a header in the native VS Code editor.',{path:file,line:{type:'integer',minimum:1}},['path']),
    tool('list_tasks','List existing project build tasks. Does not run commands.',{}),
    tool('run_task','Run an existing VS Code project task by label; use task_id from list_tasks to disambiguate duplicate labels. Task completion is NOT evidence that the build succeeded; read build diagnostics.',{label:{type:'string'},task_id:{type:'string'}},['label']),
    tool('task_status','Wait up to 30 seconds for the agent build task and report its exit code when available.',{}),
    tool('diagnostics','Read VS Code compiler and language diagnostics.',{}),
];

export class WorkspaceTools {
    private debugger=new DebugTools(input=>workspacePath(input,this.roots()));
    private firmware=new FirmwareWorkflow({
        resolve:input=>workspacePath(input,this.roots()),task:(label,id)=>this.firmwareTask(label,id),
        build:(label,signal,timeout,id)=>this.firmwareBuild(label,signal,timeout,id),debug:(name,args)=>this.debugger.call('workspace_debug_'+name,args),
        dirty:()=>!!vscode.workspace.textDocuments?.some(d=>d.isDirty&&d.uri.scheme==='file'&&vscode.workspace.getWorkspaceFolder(d.uri)),
        busy:()=>!!this.execution||this.taskLaunchPending||!!vscode.tasks.taskExecutions?.some(e=>typeof e.task.scope==='object'),
        waitForIdle:async signal=>{
            const deadline=Date.now()+30000;
            while((this.execution||this.taskLaunchPending||vscode.tasks.taskExecutions?.some(e=>typeof e.task.scope==='object'))&&Date.now()<deadline){
                signal.throwIfAborted();await new Promise(r=>setTimeout(r,100));
            }
        },
    });
    private setup=new FirmwareSetup({
        local:()=>discoverProjects(input=>workspacePath(input,this.roots())),hardware:()=>discoverHardware(),ports:()=>discoverSerialPorts(),
        resolve:input=>workspacePath(input,this.roots()),file:input=>this.recipeState(input),write:(input,text,previous)=>this.applyRecipe(input,text,previous),
        recipe:(recipe,destination)=>this.firmware.recipePlan(recipe,destination),
    });
    private execution?: vscode.TaskExecution;
    private taskLaunchPending=false;
    private taskGeneration=0;
    private earlyTaskEvents=new Map<vscode.TaskExecution,{ended?:boolean;exit_code?:number}>();
    private taskResult: {label:string;running:boolean;exit_code?:number;cancellation_requested?:boolean} | undefined;
    private completedExecution?:vscode.TaskExecution;
    private taskEndedAt?:number;
    stop(): void {
        this.firmware.stop();
        this.debugger.cancelLaunches();
        this.taskGeneration++;
        if(this.execution||this.taskLaunchPending){
            if(this.taskResult)this.taskResult.cancellation_requested=true;
            if(this.taskResult?.running)this.execution?.terminate();
            // Retain identity until VS Code confirms termination; otherwise the
            // end listener cannot update status and leaves a phantom running task.
        }
    }
    roots(): string[] { return (vscode.workspace.workspaceFolders ?? []).filter(f=>f.uri.scheme==='file').map(f=>f.uri.fsPath); }
    async call(name: string, a: Record<string,unknown>): Promise<{text:string;isError:boolean}> {
        try {
            if(this.firmware.running&&(['workspace_run_task','workspace_replace_text','workspace_save_file','workspace_create_file','workspace_mcc_apply','workspace_firmware_setup_apply','workspace_firmware_discover'].includes(name)||name.startsWith('workspace_debug_')&&!['workspace_debug_status','workspace_debug_breakpoints'].includes(name)))throw Error('A firmware verification run owns the build/debugger. Stop it or wait for completion.');
            return {text:JSON.stringify(await this.run(name,a)),isError:false};
        }
        catch(e) { return {text:String((e as Error).message),isError:true}; }
    }
    private async run(name: string, a: Record<string,unknown>): Promise<unknown> {
        if (!vscode.workspace.isTrusted) throw new Error('Trust this project in VS Code before using agent tools.');
        if(name==='workspace_firmware_discover')return this.setup.discover();
        if(name==='workspace_firmware_definitions'){
            const device=typeof a.device==='string'?a.device:(await this.firmware.plan(typeof a.config_path==='string'?a.config_path:undefined)).target.device;
            if(!/^[A-Za-z0-9_]{1,64}$/.test(device)||!Array.isArray(a.names)||!a.names.length||a.names.length>16||a.names.some(n=>typeof n!=='string'||!/^[_A-Za-z][_A-Za-z0-9]{0,95}$/.test(n)))throw Error('Supply an exact device and up to sixteen C identifier names.');
            return hardwareHost().definitions(device,a.names as string[]);
        }
        if(name==='workspace_firmware_setup_preview')return this.setup.preview(a);
        if(name==='workspace_firmware_setup_apply')return this.setup.apply(a.setup_id);
        if(name==='workspace_firmware_plan')return this.firmware.plan(typeof a.config_path==='string'?a.config_path:undefined);
        if(name==='workspace_firmware_verify')return this.firmware.verify(typeof a.config_path==='string'?a.config_path:undefined,a.plan_id);
        if(name==='workspace_firmware_suite_plan')return this.firmware.suitePlan(typeof a.config_path==='string'?a.config_path:undefined,a.cases,a.resume_report);
        if(name==='workspace_firmware_suite_verify')return this.firmware.verifySuite(typeof a.config_path==='string'?a.config_path:undefined,a.plan_id,a.cases,a.resume_report);
        if(name.startsWith('workspace_debug_'))return this.debugger.call(name,a);
        if(name==='workspace_mcc_preview'||name==='workspace_mcc_apply'){
            if(typeof a.path!=='string'||typeof a.generated_configuration!=='string'||typeof a.source_configuration!=='string'||typeof a.target_configuration!=='string'||!Array.isArray(a.application_files)||a.application_files.some(p=>typeof p!=='string'))throw new Error('Provide project/generated paths, source/target configuration names and application source paths.');
            const projectPath=await workspacePath(a.path,this.roots());
            const stat=await fs.stat(projectPath);if(stat.size>1024*1024)throw new Error('Project exceeds 1 MiB.');
            const doc=await vscode.workspace.openTextDocument(vscode.Uri.file(projectPath)),version=doc.version;
            const folder=vscode.workspace.getWorkspaceFolder(doc.uri);if(!folder)throw new Error('Project is outside the workspace.');
            const tasksPath=await workspacePath(path.join(folder.uri.fsPath,'.vscode/tasks.json'),this.roots());
            let tasksDoc:vscode.TextDocument|undefined,tasksText:string|undefined;
            try{await fs.stat(tasksPath);tasksDoc=await vscode.workspace.openTextDocument(vscode.Uri.file(tasksPath));tasksText=tasksDoc.getText();}catch(e){if((e as NodeJS.ErrnoException).code!=='ENOENT')throw e;}
            const tasksVersion=tasksDoc?.version;
            const plan=await planMccProject(doc.getText(),projectPath,a.generated_configuration,a.application_files as string[],a.source_configuration,a.target_configuration,p=>workspacePath(p,this.roots()));
            const configPath='${workspaceFolder}/'+path.relative(folder.uri.fsPath,projectPath).split(path.sep).join('/');
            const taskPlan=planMccTask(tasksText,configPath,a.target_configuration);
            plan.summary.plan_id=createHash('sha256').update(plan.summary.plan_id).update(tasksPath).update(tasksText??'(absent)').digest('hex');
            Object.assign(plan.summary,{tasks_path:tasksPath,task_label:taskPlan.label,tasks_version:tasksVersion});
            if(doc.version!==version||tasksDoc?.version!==tasksVersion)throw new Error('Project or tasks changed while preparing integration. Preview again.');
            if(name==='workspace_mcc_preview')return {...plan.summary,version,saved:false};
            if(a.version!==version||a.plan_id!==plan.summary.plan_id)throw new Error('Integration snapshot changed. Preview again before applying.');
            const edit=new vscode.WorkspaceEdit();edit.replace(doc.uri,new vscode.Range(doc.positionAt(0),doc.positionAt(doc.getText().length)),plan.text);
            if(tasksDoc)edit.replace(tasksDoc.uri,new vscode.Range(tasksDoc.positionAt(0),tasksDoc.positionAt(tasksDoc.getText().length)),taskPlan.text);
            else{edit.createFile(vscode.Uri.file(tasksPath),{overwrite:false});edit.insert(vscode.Uri.file(tasksPath),new vscode.Position(0,0),taskPlan.text);}
            if(!await vscode.workspace.applyEdit(edit))throw new Error('VS Code rejected the integration edit.');
            await vscode.window.showTextDocument(doc,{preview:false,preserveFocus:true});
            return {...plan.summary,edited:true,version:doc.version,tasks_version:(await vscode.workspace.openTextDocument(vscode.Uri.file(tasksPath))).version,saved:false};
        }
        if (name==='workspace_list_files') {
            const files=await vscode.workspace.findFiles(typeof a.glob==='string'?a.glob:'**/*','**/{node_modules,.git,engine,build,out,dist,.vscode-test}/**',300);
            return {files:files.map(f=>vscode.workspace.asRelativePath(f)),limit:300};
        }
        if (name==='workspace_diagnostics') return vscode.languages.getDiagnostics().filter(([u])=>vscode.workspace.getWorkspaceFolder(u)).map(([u,d])=>({path:u.fsPath,items:d.slice(0,50).map(x=>({line:x.range.start.line+1,message:x.message,severity:x.severity}))})).slice(0,50);
        if (name==='workspace_task_status') {
            const deadline=Date.now()+30000;
            while(this.execution && Date.now()<deadline) await new Promise(r=>setTimeout(r,100));
            return this.taskResult??{running:false,note:'No task has been launched by this chat.'};
        }
        if (name==='workspace_list_tasks' || name==='workspace_run_task') {
            const generation=this.taskGeneration;
            const tasks=await fetchProjectTasks(name==='workspace_run_task'?{label:String(a.label),taskId:typeof a.task_id==='string'?a.task_id:undefined}:undefined);
            if (name==='workspace_list_tasks') return tasks.map(t=>describeTask(t));
            if(generation!==this.taskGeneration)throw new Error('Task launch was cancelled during discovery.');
            if (this.execution||this.taskLaunchPending) throw new Error('An agent task is already running.');
            const selected=selectTask(tasks,String(a.label),typeof a.task_id==='string'?a.task_id:undefined),matches=[selected];
            this.completedExecution=undefined;this.taskEndedAt=undefined;
            this.taskResult={label:matches[0].name,running:true};
            this.taskLaunchPending=true;
            try{
                const execution=await vscode.tasks.executeTask(matches[0]);this.execution=execution;
                const early=this.earlyTaskEvents.get(execution);
                if(early){if(early.exit_code!==undefined)this.taskResult.exit_code=early.exit_code;if(early.ended||early.exit_code!==undefined)this.taskResult.running=false;if(early.ended){this.completedExecution=execution;this.taskEndedAt=Date.now();this.execution=undefined;}}
                if(generation!==this.taskGeneration&&this.taskResult.running)execution.terminate();
            }catch(e){this.taskResult.running=false;throw e;}
            finally{this.taskLaunchPending=false;this.earlyTaskEvents.clear();}
            return {started:true,label:matches[0].name,note:'Use task_status for completion and exit code; this confirms launch only.'};
        }
        if (typeof a.path!=='string') throw new Error('path is required.');
        const p=await workspacePath(a.path,this.roots());
        if(name==='workspace_create_file') {
            if(typeof a.text!=='string' || a.text.length>100000)throw new Error('Provide text under 100,000 characters.');
            try{await fs.lstat(p);throw new Error('File already exists. Read it before editing.');}catch(e){if((e as NodeJS.ErrnoException).code!=='ENOENT')throw e;}
            const edit=new vscode.WorkspaceEdit();edit.createFile(vscode.Uri.file(p),{overwrite:false});
            edit.insert(vscode.Uri.file(p),new vscode.Position(0,0),a.text);
            if(!(await vscode.workspace.applyEdit(edit)))throw new Error('VS Code rejected the new file.');
            const created=await vscode.workspace.openTextDocument(vscode.Uri.file(p));
            await vscode.window.showTextDocument(created,{preview:false,preserveFocus:true});
            return {created:p,dirty:created.isDirty,version:created.version};
        }
        const stat=await fs.stat(p);
        if (!stat.isFile() || stat.size>1024*1024) throw new Error('Choose a text file under 1 MB.');
        const doc=await vscode.workspace.openTextDocument(vscode.Uri.file(p));
        if (name==='workspace_read_file') {
            const start=Math.max(0,Math.floor(Number(a.start_line)||1)-1), count=Math.max(1,Math.min(400,Math.floor(Number(a.line_count)||200)));
            return {path:p,version:doc.version,dirty:doc.isDirty,eol:doc.eol===2?'CRLF':'LF',total_lines:doc.lineCount,text:doc.getText().split(/\r?\n/).slice(start,start+count).map((s,i)=>`${start+i+1}: ${s}`).join('\n')};
        }
        if (name==='workspace_replace_text') {
            if (doc.version!==a.version) throw new Error('The document changed. Read it again before editing.');
            if (typeof a.old_text!=='string' || !a.old_text || typeof a.new_text!=='string') throw new Error('old_text must be nonempty; new_text must be text.');
            const text=doc.getText().replace(/\r\n/g,'\n'),oldText=a.old_text.replace(/\r\n/g,'\n'),i=text.indexOf(oldText);
            if(i<0 || text.indexOf(oldText,i+1)>=0) throw new Error('old_text must match exactly once.');
            const position=(offset:number)=>{const before=text.slice(0,offset);return new vscode.Position(before.split('\n').length-1,offset-before.lastIndexOf('\n')-1);};
            const replacement=a.new_text.replace(/\r\n/g,'\n').replace(/\n/g,doc.eol===2?'\r\n':'\n');
            const edit=new vscode.WorkspaceEdit();
            edit.replace(doc.uri,new vscode.Range(position(i),position(i+oldText.length)),replacement);
            if (!(await vscode.workspace.applyEdit(edit))) throw new Error('VS Code rejected the edit.');
            await vscode.window.showTextDocument(doc,{preview:false,preserveFocus:true});
            return {edited:true,version:doc.version,saved:false};
        }
        if(name==='workspace_save_file') {
            const changed=doc.isDirty,saved=await doc.save();
            if(saved&&p.endsWith('.mplab.json')){
                try{return {saved,changed,mplab_refresh:await refreshMplabProject({path:p})};}
                catch(e){return {saved,changed,mplab_refresh:{error:String((e as Error).message)}};}
            }
            return {saved,changed};
        }
        if(name==='workspace_open_file') {
            const line=Math.min(doc.lineCount-1,Math.max(0,Math.floor(Number(a.line)||1)-1));
            await vscode.window.showTextDocument(doc,{viewColumn:vscode.ViewColumn.Beside,preview:false,selection:new vscode.Range(line,0,line,0)});
            return {opened:p};
        }
        throw new Error('Unknown workspace tool.');
    }
    constructor() {
        this.finished=vscode.tasks.onDidEndTask(e=>{if(e.execution===this.execution){this.completedExecution=e.execution;this.taskEndedAt=Date.now();this.execution=undefined;if(this.taskResult)this.taskResult.running=false;}else if(this.taskLaunchPending)this.earlyTaskEvents.set(e.execution,{...this.earlyTaskEvents.get(e.execution),ended:true});});
        this.processFinished=vscode.tasks.onDidEndTaskProcess(e=>{if((e.execution===this.execution||e.execution===this.completedExecution)&&this.taskResult){this.taskResult.exit_code=e.exitCode;this.taskResult.running=false;}else if(this.taskLaunchPending)this.earlyTaskEvents.set(e.execution,{...this.earlyTaskEvents.get(e.execution),exit_code:e.exitCode});});
    }
    private finished: vscode.Disposable;
    private processFinished:vscode.Disposable;
    private async recipeState(input:string){
        const filename=await workspacePath(input,this.roots()),doc=vscode.workspace.textDocuments?.find(d=>path.resolve(d.uri.fsPath).toLowerCase()===filename.toLowerCase());
        try{
            const stat=await fs.stat(filename);if(!stat.isFile()||stat.size>32768)throw Error('Existing recipe must be a text file under 32 KiB');
            return {exists:true,sha256:createHash('sha256').update(await fs.readFile(filename)).digest('hex'),version:doc?.version,dirty:!!doc?.isDirty};
        }catch(e){if((e as NodeJS.ErrnoException).code==='ENOENT')return {exists:false,dirty:!!doc?.isDirty,version:doc?.version};throw e;}
    }
    private async applyRecipe(input:string,text:string,previous:Record<string,unknown>){
        const filename=await workspacePath(input,this.roots());
        if(JSON.stringify(await this.recipeState(filename))!==JSON.stringify(previous))throw Error('Recipe changed before applying; preview again.');
        await fs.mkdir(path.dirname(filename),{recursive:true});
        if(await workspacePath(filename,this.roots())!==filename)throw Error('Recipe destination changed during setup');
        const uri=vscode.Uri.file(filename),edit=new vscode.WorkspaceEdit();
        if(previous.exists){const doc=await vscode.workspace.openTextDocument(uri);if(doc.isDirty||previous.version!==undefined&&doc.version!==previous.version)throw Error('Recipe editor changed; preview again.');edit.replace(uri,new vscode.Range(doc.positionAt(0),doc.positionAt(doc.getText().length)),text);}
        else{edit.createFile(uri,{overwrite:false});edit.insert(uri,new vscode.Position(0,0),text);}
        if(!await vscode.workspace.applyEdit(edit))throw Error('VS Code rejected the recipe edit');
        const doc=await vscode.workspace.openTextDocument(uri);await vscode.window.showTextDocument(doc,{preview:false,preserveFocus:true});
        return {edited:true,version:doc.version,dirty:doc.isDirty};
    }
    async firmwareApproval(a:Record<string,unknown>){
        const plan=await this.firmware.plan(typeof a.config_path==='string'?a.config_path:undefined);
        if(plan.plan_id!==a.plan_id)throw Error('Firmware recipe or task changed. Run firmware_plan again.');
        return {config_path:plan.config_path,plan_id:plan.plan_id,build_task:plan.build_task,program:plan.program,target:plan.target,serial:plan.serial,simulation:plan.simulation,debug_expressions:plan.debug_expressions};
    }
    async firmwareSuiteApproval(a:Record<string,unknown>){
        const p=await this.firmware.suitePlan(typeof a.config_path==='string'?a.config_path:undefined,a.cases,a.resume_report);
        if(p.plan_id!==a.plan_id)throw Error('Firmware suite changed. Run firmware_suite_plan again.');
        return {config_path:p.config_path,plan_id:p.plan_id,target:p.target,board:p.board,engine:p.engine,simulation_revision:p.simulation_revision,simulation_execution:p.simulation_execution,resume:p.resume,gaps:p.gaps,
            cases:p.cases.map(c=>({id:c.id,scope:c.scope,config_path:c.config_path,build_task:c.plan.build_task,program:c.plan.program,serial:c.plan.serial,simulation:c.plan.simulation}))};
    }
    firmwareSetupApproval(a:Record<string,unknown>){return this.setup.approval(a.setup_id);}
    private async firmwareTask(label:string,taskId?:string){return describeTask(selectTask(await fetchProjectTasks({label,taskId}),label,taskId));}
    private async firmwareBuild(label:string,signal:AbortSignal,timeout:number,taskId?:string){
        signal.throwIfAborted();await this.run('workspace_run_task',{label,task_id:taskId});
        const owned=this.execution;
        const cancel=()=>{if(this.taskResult)this.taskResult.cancellation_requested=true;owned?.terminate();};
        signal.addEventListener('abort',cancel,{once:true});
        try{
            const deadline=Date.now()+timeout;
            while((this.execution||this.taskLaunchPending||this.taskResult?.running||(this.taskResult?.exit_code===undefined&&this.taskEndedAt!==undefined&&Date.now()-this.taskEndedAt<1000))&&Date.now()<deadline){signal.throwIfAborted();await new Promise(r=>setTimeout(r,50));}
            signal.throwIfAborted();
            if(this.execution||this.taskResult?.running){cancel();throw Error('Build task timed out; termination requested');}
            return {...this.taskResult};
        }finally{signal.removeEventListener('abort',cancel);}
    }
    dispose(): void { this.stop(); this.debugger.dispose();this.finished.dispose();this.processFinished.dispose(); }
}

/* Workspace tools for the JAC harness. Copyright 2026 Clifford Swartz. MIT. */
import * as fs from 'fs/promises';
import * as path from 'path';
import * as vscode from 'vscode';
import {McpTool} from '../mcp/manager';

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
export const workspaceTools: McpTool[] = [
    tool('list_files','Find project files. Excludes dependencies and build outputs.',{glob:{type:'string'}},[]),
    tool('read_file','Read source from the live editor, including unsaved changes. Returns document version.',{path:file,start_line:{type:'integer',minimum:1},line_count:{type:'integer',minimum:1,maximum:400}},['path']),
    tool('replace_text','Replace exactly one matching text in the live editor using undoable edits. Requires version from read_file. Leaves changes unsaved.',{path:file,version:{type:'integer'},old_text:{type:'string'},new_text:{type:'string'}},['path','version','old_text','new_text']),
    tool('create_file','Create a new source or header file in an existing project directory. Refuses to overwrite an existing file.',{path:file,text:{type:'string'}},['path','text']),
    tool('save_file','Save a project file, including current unsaved editor changes.',{path:file},['path']),
    tool('open_file','Open source or a header in the native VS Code editor.',{path:file,line:{type:'integer',minimum:1}},['path']),
    tool('list_tasks','List existing project build tasks. Does not run commands.',{}),
    tool('run_task','Run one existing VS Code project task by its exact label. Task completion is NOT evidence that the build succeeded; read build diagnostics.',{label:{type:'string'}},['label']),
    tool('task_status','Wait up to 30 seconds for the agent build task and report its exit code when available.',{}),
    tool('diagnostics','Read VS Code compiler and language diagnostics.',{}),
];

export class WorkspaceTools {
    private execution?: vscode.TaskExecution;
    private taskResult: {label:string;running:boolean;exit_code?:number} | undefined;
    stop(): void { this.execution?.terminate(); this.execution = undefined; }
    roots(): string[] { return (vscode.workspace.workspaceFolders ?? []).filter(f=>f.uri.scheme==='file').map(f=>f.uri.fsPath); }
    async call(name: string, a: Record<string,unknown>): Promise<{text:string;isError:boolean}> {
        try { return {text:JSON.stringify(await this.run(name,a)),isError:false}; }
        catch(e) { return {text:String((e as Error).message),isError:true}; }
    }
    private async run(name: string, a: Record<string,unknown>): Promise<unknown> {
        if (!vscode.workspace.isTrusted) throw new Error('Trust this project in VS Code before using agent tools.');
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
            const tasks=(await vscode.tasks.fetchTasks()).filter(t=>typeof t.scope==='object');
            if (name==='workspace_list_tasks') return tasks.map(t=>({label:t.name,source:t.source}));
            if (this.execution) throw new Error('An agent task is already running.');
            const matches=tasks.filter(t=>t.name===a.label);
            if (matches.length!==1) throw new Error('Choose one unique task label from list_tasks.');
            this.execution=await vscode.tasks.executeTask(matches[0]);
            this.taskResult={label:matches[0].name,running:true};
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
            return {path:p,version:doc.version,dirty:doc.isDirty,total_lines:doc.lineCount,text:doc.getText().split(/\r?\n/).slice(start,start+count).map((s,i)=>`${start+i+1}: ${s}`).join('\n')};
        }
        if (name==='workspace_replace_text') {
            if (doc.version!==a.version) throw new Error('The document changed. Read it again before editing.');
            if (typeof a.old_text!=='string' || !a.old_text || typeof a.new_text!=='string') throw new Error('old_text must be nonempty; new_text must be text.');
            const text=doc.getText(), i=text.indexOf(a.old_text);
            if(i<0 || text.indexOf(a.old_text,i+1)>=0) throw new Error('old_text must match exactly once.');
            const edit=new vscode.WorkspaceEdit();
            edit.replace(doc.uri,new vscode.Range(doc.positionAt(i),doc.positionAt(i+a.old_text.length)),a.new_text);
            if (!(await vscode.workspace.applyEdit(edit))) throw new Error('VS Code rejected the edit.');
            await vscode.window.showTextDocument(doc,{preview:false,preserveFocus:true});
            return {edited:true,version:doc.version,saved:false};
        }
        if(name==='workspace_save_file') return {saved:await doc.save()};
        if(name==='workspace_open_file') {
            const line=Math.min(doc.lineCount-1,Math.max(0,Math.floor(Number(a.line)||1)-1));
            await vscode.window.showTextDocument(doc,{viewColumn:vscode.ViewColumn.Beside,preview:false,selection:new vscode.Range(line,0,line,0)});
            return {opened:p};
        }
        throw new Error('Unknown workspace tool.');
    }
    constructor() {
        this.finished=vscode.tasks.onDidEndTask(e=>{if(e.execution===this.execution){this.execution=undefined;if(this.taskResult)this.taskResult.running=false;}});
        this.processFinished=vscode.tasks.onDidEndTaskProcess(e=>{if(e.execution===this.execution&&this.taskResult){this.taskResult.exit_code=e.exitCode;this.taskResult.running=false;}});
    }
    private finished: vscode.Disposable;
    private processFinished:vscode.Disposable;
    dispose(): void { this.stop(); this.finished.dispose();this.processFinished.dispose(); }
}

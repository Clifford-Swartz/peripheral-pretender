import * as vscode from 'vscode';
import * as path from 'path';

interface Project {
    name:string;
    exportProject():Promise<string>;
    refresh():Promise<void>;
}
interface ProjectService {getProjects():string[];getProject(id:string):Project|undefined;}

/** Public exported MPLAB service API; refresh only the selected saved project. */
export async function refreshMplabProject(selection:{path?:string;name?:string}):Promise<{supported:boolean;refreshed:string[]}>{
    const extension=vscode.extensions.getExtension('microchip.mplab-extensions-core');
    if(!extension)return {supported:false,refreshed:[]};
    const api=await extension.activate() as {getService?:(name:string)=>Promise<ProjectService>}|undefined;
    if(typeof api?.getService!=='function')return {supported:false,refreshed:[]};
    const service=await api.getService('Project Service');
    const projects=service.getProjects().map(id=>service.getProject(id)).filter((p):p is Project=>!!p);
    const selected:Project[]=[];
    for(const project of projects){
        if(selection.name&&project.name!==selection.name)continue;
        const filename=await project.exportProject();
        const equal=(a:string,b:string)=>process.platform==='win32'?path.resolve(a).toLowerCase()===path.resolve(b).toLowerCase():path.resolve(a)===path.resolve(b);
        if(selection.path&&!equal(filename,selection.path))continue;
        if(!vscode.workspace.getWorkspaceFolder(vscode.Uri.file(filename)))continue;
        if(vscode.workspace.textDocuments.some(d=>d.isDirty&&equal(d.uri.fsPath,filename)))throw new Error('Save the MPLAB project before refreshing it.');
        selected.push(project);
    }
    if(selected.length!==1)return {supported:true,refreshed:[]};
    if(typeof selected[0].refresh!=='function')return {supported:false,refreshed:[]};
    await selected[0].refresh();
    return {supported:true,refreshed:[selected[0].name]};
}

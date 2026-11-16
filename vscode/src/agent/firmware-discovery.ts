/* Saved project metadata + official task provider + isolated physical inventory. */
import * as fs from 'fs/promises';
import * as path from 'path';
import * as vscode from 'vscode';
import {hardwareHost} from '../hardware';
import {discoverSerialPorts} from './serial-capture';
import {describeTask,fingerprint,projectTasks,fetchProjectTasks} from './tasks';

type Row=Record<string,any>;
export const hardwareInterfaces=['UPDI','SWD','ICSP','JTAG','PDI','4-Wire JTAG','2-wire JTAG'];
export function canonicalInterface(value:unknown):string|undefined{return hardwareInterfaces.find(i=>i.toLowerCase()===String(value).toLowerCase());}
function expand(input:unknown,root:string):string|undefined{
    if(typeof input!=='string'||!input.trim())return;
    const value=input.replace(/\$\{workspaceFolder\}/g,root);
    if(value.includes('${'))return;
    return value.startsWith('file:')?vscode.Uri.parse(value).fsPath:path.resolve(root,value);
}
const equal=(a:unknown,b:unknown)=>typeof a==='string'&&typeof b==='string'&&(process.platform==='win32'?path.resolve(a).toLowerCase()===path.resolve(b).toLowerCase():path.resolve(a)===path.resolve(b));

export async function discoverProjects(resolve:(input:string)=>Promise<string>){
    const issues:string[]=[],configurations:Row[]=[],metadata:Row[]=[];
    const files=await vscode.workspace.findFiles('**/*.mplab.json','**/{node_modules,.git,engine,.pp,out,build,dist,.vscode-test}/**',100);
    for(const uri of files){
        try{
            const filename=await resolve(uri.fsPath),stat=await fs.stat(filename);
            if(stat.size>1024*1024)throw Error('Project metadata exceeds 1 MiB');
            const text=await fs.readFile(filename,'utf8'),project=JSON.parse(text);
            const folder=vscode.workspace.getWorkspaceFolder(uri);if(!folder)continue;
            const root=path.basename(path.dirname(filename))==='.vscode'?path.dirname(path.dirname(filename)):folder.uri.fsPath;
            metadata.push({path:filename,sha256:fingerprint(text),dirty:!!vscode.workspace.textDocuments?.find(d=>equal(d.uri.fsPath,filename))?.isDirty});
            if(!Array.isArray(project.configurations))throw Error('Project has no configuration list');
            for(const c of project.configurations){
                if(typeof c.name!=='string'||typeof c.device!=='string'||c.imageType==='library')continue;
                const output=expand(c.imagePath,root),group=project.propertyGroups?.find((g:Row)=>g.name===c.toolProperties&&g.type==='tool');
                let program:string|undefined;
                if(output&&/\.elf$/i.test(output))program=await resolve(output);
                configurations.push({configuration_id:fingerprint({filename,name:c.name}),kind:'mplab',project_path:filename,project_root:root,
                    project:path.basename(filename,'.mplab.json'),configuration:c.name,device:c.device,program,
                    tool_id:c.tool,interface:canonicalInterface(group?.properties?.['communication.interface']),task_ids:[]});
            }
        }catch(e){issues.push(uri.fsPath+': '+String((e as Error).message));}
    }
    let tasks:Row[];
    try{tasks=(await fetchProjectTasks(undefined,!!files.length)).map(describeTask);}
    catch(e){issues.push('MPLAB task provider: '+String(e));tasks=projectTasks(await vscode.tasks.fetchTasks()).map(describeTask);}
    for(const c of configurations){
        c.task_ids=tasks.filter(t=>t.type==='MPLAB-CMake'&&t.build_type==='debug'&&t.configuration===c.configuration&&
            (equal(expand(t.config_path,t.scope||c.project_root),c.project_path)||!t.config_path&&t.source===c.project)).map(t=>t.task_id);
    }
    // Handwritten projects can also declare the same hardware launch information.
    for(const folder of vscode.workspace.workspaceFolders??[]){
        const launches=vscode.workspace.getConfiguration('launch',folder.uri).get<Row[]>('configurations',[]);
        for(const launch of launches){
            if(!['mplab-core-da','pp-hardware'].includes(launch.type)||typeof launch.device!=='string')continue;
            const program=expand(launch.program,folder.uri.fsPath);if(!program||!/\.elf$/i.test(program))continue;
            try{
                configurations.push({configuration_id:fingerprint({root:folder.uri.fsPath,launch}),kind:'launch',project_root:folder.uri.fsPath,
                    project_path:path.join(folder.uri.fsPath,'.vscode','launch.json'),project:folder.name,configuration:launch.name||'hardware',device:launch.device,
                    program:await resolve(program),tool_name:launch.tool,probe_serial:launch.serial,interface:canonicalInterface(launch.interface),
                    task_ids:tasks.filter(t=>t.label===launch.preLaunchTask&&equal(t.scope,folder.uri.fsPath)).map(t=>t.task_id)});
            }catch(e){issues.push(String(e));}
        }
    }
    configurations.sort((a,b)=>a.configuration_id.localeCompare(b.configuration_id));tasks.sort((a,b)=>a.task_id.localeCompare(b.task_id));
    return {configurations,tasks,issues,metadata,snapshot_id:fingerprint({configurations,tasks,metadata})};
}

export async function discoverHardware(){
    if(vscode.debug.activeDebugSession)throw Error('End the active debug session before enumerating physical probes.');
    const [inventory,ports]=await Promise.all([hardwareHost().discover(),discoverSerialPorts()]);
    const probes=(inventory.tools??[]).filter((t:Row)=>typeof t.serial==='string'&&t.serial).map((t:Row)=>{
        const kit=(inventory.kits??[]).find((k:Row)=>k.connected&&String(k.serial).toUpperCase()===t.serial.toUpperCase());
        const interfaces=String(kit?.interfaces||'').split(/[,;]/).map(canonicalInterface).filter(Boolean);
        return {serial:t.serial,tool:t.name,tool_id:t.id,device:kit?.target,kit:kit?.name,interfaces,
            ports:ports.filter(p=>p.usb_serial.toUpperCase()===t.serial.toUpperCase()).map(p=>p.port)};
    });
    return {probes,ports:ports.filter(p=>p.usb_serial)};
}

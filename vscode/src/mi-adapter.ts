/* Private MI adapter selection. Each prepared session retains one exact payload. */
import * as fs from 'fs/promises';
import * as path from 'path';
import {createHash} from 'crypto';

export const PP_MI_DEBUG_TYPE='pp-twin-mi';
export const isMiDebugType=(type:string)=>type==='cppdbg'||type===PP_MI_DEBUG_TYPE;
export interface MiSelection {schema:'pp-mi-selection/1';key:string;manifest_sha256:string;}
export interface MiAdapter {selection:MiSelection;executable:string;}
const sha=(bytes:Buffer)=>createHash('sha256').update(bytes).digest('hex');
const hash=(value:unknown):value is string=>typeof value==='string'&&/^[a-f0-9]{64}$/.test(value);
const missing=(e:unknown)=>(e as NodeJS.ErrnoException).code==='ENOENT';

async function regular(file:string,directory=false){
    const s=await fs.lstat(file);
    if(s.isSymbolicLink()||!(directory?s.isDirectory():s.isFile()))throw Error('Private MI adapter contains a link or unexpected file: '+file);
}

export async function resolveMiAdapter(extensionRoot:string,exact?:MiSelection,signal?:AbortSignal):Promise<MiAdapter|undefined>{
    const root=path.join(extensionRoot,'debugAdapters','pp-mi');
    let selection:any=exact;
    if(!selection){
        try{await regular(path.join(root,'active.json'));selection=JSON.parse(await fs.readFile(path.join(root,'active.json'),'utf8'));}
        catch(e){if(missing(e))return undefined;throw e;}
    }
    signal?.throwIfAborted();
    if(selection.schema!=='pp-mi-selection/1'||!hash(selection.key)||!hash(selection.manifest_sha256))throw Error('Invalid private MI adapter selection. Rebuild with scripts/build_mi_adapter.py.');
    if(process.platform!=='win32'||process.arch!=='x64')throw Error('The selected private MI adapter requires Windows x64.');
    await regular(root,true);
    const dir=path.join(root,selection.key);
    await regular(dir,true);await regular(path.join(dir,'manifest.json'));
    const bytes=await fs.readFile(path.join(dir,'manifest.json'));
    if(sha(bytes)!==selection.manifest_sha256)throw Error('Private MI adapter manifest hash differs. Rebuild the adapter.');
    const m=JSON.parse(bytes.toString('utf8'));
    if(m.schema!=='pp-mi-adapter/1'||m.contract_version!==1||m.key!==selection.key||m.platform!=='win32-x64'||m.debug_type!==PP_MI_DEBUG_TYPE||m.entrypoint!=='OpenDebugAD7.exe'||!m.files||typeof m.files!=='object'||Array.isArray(m.files))throw Error('Unsupported private MI adapter manifest.');
    const expected=new Set<string>(['manifest.json',...Object.keys(m.files)]);
    for(const [rel,value] of Object.entries(m.files)){
        if(!rel||rel.includes('\\')||rel.split('/').some(p=>!p||p==='.'||p==='..'||! /^[A-Za-z0-9_.-]+$/.test(p))||!hash(value))throw Error('Invalid private MI adapter inventory path/hash.');
    }
    if(!m.files[m.entrypoint]||!m.files['pp-twin-mi.ad7Engine.json']||!m.files['Microsoft.MICore.dll']||!m.files['Microsoft.MIDebugEngine.dll'])throw Error('Private MI adapter is incomplete.');
    const found=new Set<string>();let total=0;
    async function walk(folder:string,prefix=''){
        for(const entry of await fs.readdir(folder,{withFileTypes:true})){
            signal?.throwIfAborted();
            const rel=prefix+entry.name,file=path.join(folder,entry.name);
            if(entry.isDirectory()){await regular(file,true);await walk(file,rel+'/');}
            else{
                await regular(file);
                if(!expected.has(rel))throw Error('Unexpected private MI adapter file: '+rel);
                const size=(await fs.stat(file)).size;total+=size;
                if(size>256*1024*1024||total>1024*1024*1024)throw Error('Private MI adapter exceeds its payload size limit.');
                if(rel!=='manifest.json'&&sha(await fs.readFile(file))!==m.files[rel])throw Error('Private MI adapter file hash differs: '+rel);
                found.add(rel);
            }
        }
    }
    await walk(dir);
    if(found.size!==expected.size)throw Error('Private MI adapter payload has missing files.');
    signal?.throwIfAborted();
    return {selection:{schema:'pp-mi-selection/1',key:selection.key,manifest_sha256:selection.manifest_sha256},executable:path.join(dir,m.entrypoint)};
}

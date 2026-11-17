/* Keep control tokens usable in chat; retain complete firmware results on disk. */
import * as fs from 'fs/promises';
import * as path from 'path';
import {createHash} from 'crypto';

type Row=Record<string,any>;
const LIMIT=20000;
export async function firmwareReply(name:string,result:{text:string;isError:boolean},roots:string[]){
    if(result.isError||!name.startsWith('workspace_firmware_')||result.text.length<=LIMIT)return result;
    let value:Row;try{value=JSON.parse(result.text);}catch{return result;}
    if(!value||typeof value!=='object'||Array.isArray(value))return result;
    const config=value.config_path??value.plan?.config_path;
    const root=roots.find(r=>{
        if(typeof config!=='string')return false;
        const relative=path.relative(r,path.resolve(config));
        return relative!=='..'&&!relative.startsWith('..'+path.sep)&&!path.isAbsolute(relative);
    })??roots[0];
    if(!root)return {text:'Cannot retain the complete firmware result without an open project.',isError:true};
    // Pretty JSON lets the project's read_file line ranges reach later fields.
    const full=JSON.stringify(value,null,2);
    const digest=createHash('sha256').update(full).digest('hex');
    const folder=path.join(root,'.pp','runs','details'),file=path.join(folder,digest+'.json');
    await fs.mkdir(folder,{recursive:true});
    const actualRoot=await fs.realpath(root),actualFolder=await fs.realpath(folder),relative=path.relative(actualRoot,actualFolder);
    if(relative==='..'||relative.startsWith('..'+path.sep)||path.isAbsolute(relative))throw Error('Firmware result folder leaves the project');
    try{await fs.writeFile(file,full,{flag:'wx'});}
    catch(e){if((e as NodeJS.ErrnoException).code!=='EEXIST'||await fs.readFile(file,'utf8')!==full)throw e;}
    const reference={path:file,sha256:digest,bytes:Buffer.byteLength(full)};
    for(const [characters,items,depth] of [[1024,8,8],[512,4,6],[256,2,5],[128,1,4]]){
        let omitted=0;
        const compact=(v:any,level:number,key=''):any=>{
            if(typeof v==='string'){
                if(v.length<=characters||/(?:_id|_sha256|_path)$/.test(key)||key==='path')return v;
                omitted++;return v.slice(0,characters)+` [${v.length-characters} characters omitted; see _full_result]`;
            }
            if(!v||typeof v!=='object')return v;
            if(level>=depth){omitted++;return {_omitted:true,detail:'See _full_result'};}
            if(Array.isArray(v)){
                const selected=v.slice(0,items).map(x=>compact(x,level+1,key));
                if(v.length>items){omitted+=v.length-items;selected.push({kind:'details_omitted',count:v.length-items,detail:'See _full_result'});}
                return selected;
            }
            return Object.fromEntries(Object.entries(v).map(([k,x])=>[k,compact(x,level+1,k)]));
        };
        const reply={...compact(value,0),_full_result:reference,_summary:{details_omitted:true,omissions:omitted}};
        const text=JSON.stringify(reply);if(text.length<=LIMIT)return {text,isError:false};
    }
    // Even pathological metadata must not lose its approval ID to a string slice.
    const essential:Row={};
    for(const key of ['plan_id','setup_id','run_id','status','hardware_status','config_path','report_path','board','device','engine']){
        if(['string','number','boolean'].includes(typeof value[key]))essential[key]=value[key];
    }
    return {text:JSON.stringify({...essential,_full_result:reference,_summary:{details_omitted:true,note:'Read the retained result before assessing checks or coverage.'}}),isError:false};
}

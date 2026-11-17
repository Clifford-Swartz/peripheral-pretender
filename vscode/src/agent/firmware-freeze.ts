/* A qualification snapshot is part of the approval and rechecked before flash. */
import * as fs from 'fs/promises';
import * as path from 'path';
import {createHash} from 'crypto';
type Row=Record<string,any>;
const SCHEMA='pp-qualification-freeze/1',POINTER='.pp/qualification-freeze.json';
const hash=(b:Buffer)=>createHash('sha256').update(b).digest('hex');
function same(a:string,b:string){return process.platform==='win32'?path.resolve(a).toLowerCase()===path.resolve(b).toLowerCase():path.resolve(a)===path.resolve(b);}
function within(root:string,rel:unknown){
    if(typeof rel!=='string'||!rel||path.isAbsolute(rel))throw Error('Freeze input must be a relative path');
    const value=path.resolve(root,rel),back=path.relative(root,value);
    if(back==='..'||back.startsWith('..'+path.sep)||path.isAbsolute(back))throw Error('Freeze input escapes its root');
    return value;
}
async function read(file:string,limit:number){
    const stat=await fs.stat(file);if(!stat.isFile()||stat.size>limit)throw Error('Qualification file exceeds its limit');
    const bytes=await fs.readFile(file);return {value:JSON.parse(bytes.toString('utf8')),sha256:hash(bytes)};
}
export async function qualificationFreeze(input:unknown,resolve:(p:string)=>Promise<string>,program:string,target:Row,simulation?:Row){
    if(input===undefined)return undefined;
    if(input!==POINTER)throw Error('Use the prepared .pp/qualification-freeze.json pointer');
    const pointerPath=await resolve(input),workspace=path.dirname(path.dirname(pointerPath));
    const pointer=await read(pointerPath,8192),p=pointer.value;
    if(p.schema!==SCHEMA)throw Error('Unsupported qualification-freeze pointer');
    const snapshotPath=within(workspace,p.snapshot_path);
    if(!path.relative(workspace,snapshotPath).startsWith('.pp'+path.sep+'qualification-freezes'+path.sep))throw Error('Snapshot must live in the fixture freeze folder');
    const snapshot=await read(snapshotPath,1024*1024),f=snapshot.value;
    if(snapshot.sha256!==p.snapshot_sha256||f.schema!==SCHEMA||!same(f.workspace,workspace))throw Error('Qualification snapshot identity changed');
    const repository=path.resolve(__dirname,'../../..');
    if(typeof f.repository_root!=='string'||!same(f.repository_root,repository))throw Error('Qualification freeze belongs to a different source checkout');
    if(f.device!==target.device||f.probe_serial!==target.serial||!Number.isFinite(Date.parse(f.created_utc))||Date.parse(f.created_utc)>Date.now())throw Error('Qualification target or creation time changed');
    if(simulation&&(f.board!==simulation.board||f.revision!==simulation.revision||JSON.stringify(f.runtime)!==JSON.stringify(simulation.runtime)||f.model_version!==simulation.coverage?.model_version))throw Error('Qualification simulator identity changed; freeze again');
    for(const [root,mapping] of [[workspace,f.workspace_sha256],[repository,f.source_sha256]] as [string,Row][]){
        if(!mapping||typeof mapping!=='object'||Array.isArray(mapping)||!Object.keys(mapping).length||Object.keys(mapping).length>8192)throw Error('Qualification input map is missing or too large');
        for(const [rel,digest] of Object.entries(mapping))if(!/^[0-9a-f]{64}$/.test(digest)||hash(await fs.readFile(within(root,rel)))!==digest)throw Error('Qualification input changed after freeze: '+rel);
    }
    const relative=path.relative(workspace,program).split(path.sep).join('/'),expected=f.program_sha256?.[relative];
    if(typeof expected!=='string'||!/^[0-9a-f]{64}$/.test(expected)||hash(await fs.readFile(program))!==expected)throw Error('Built image does not match the qualification freeze');
    const archive=f.archive;
    if(!archive||typeof archive.path!=='string'||!same(path.dirname(archive.path),path.dirname(snapshotPath))||(await fs.stat(archive.path)).size>64*1024*1024||hash(await fs.readFile(archive.path))!==archive.sha256)throw Error('Qualification archive changed');
    return {config_path:pointerPath,pointer_sha256:pointer.sha256,snapshot_path:snapshotPath,snapshot_sha256:snapshot.sha256,
        created_utc:f.created_utc,firmware_sha256:expected,board:f.board,device:f.device,revision:f.revision,probe_serial:f.probe_serial};
}

/* Immutable adapter selection and payload integrity, with isolated fixtures. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),os=require('node:os'),path=require('node:path'),crypto=require('node:crypto');
const {resolveMiAdapter,PP_MI_DEBUG_TYPE,isMiDebugType}=require('../out/mi-adapter');
const sha=b=>crypto.createHash('sha256').update(b).digest('hex');
async function run(){
 const root=await fs.mkdtemp(path.join(os.tmpdir(),'pp-mi-selection-')),base=path.join(root,'debugAdapters','pp-mi');
 try{
  assert.equal(await resolveMiAdapter(root),undefined);assert(isMiDebugType(PP_MI_DEBUG_TYPE));assert(isMiDebugType('cppdbg'));assert(!isMiDebugType('pp-hardware'));
  const make=async label=>{
   const key=sha(label),dir=path.join(base,key);await fs.mkdir(dir,{recursive:true});
   const files={};for(const file of ['OpenDebugAD7.exe','pp-twin-mi.ad7Engine.json','Microsoft.MICore.dll','Microsoft.MIDebugEngine.dll']){const bytes=Buffer.from(label+file);await fs.writeFile(path.join(dir,file),bytes);files[file]=sha(bytes);}
   const manifest={schema:'pp-mi-adapter/1',contract_version:1,key,platform:'win32-x64',debug_type:PP_MI_DEBUG_TYPE,entrypoint:'OpenDebugAD7.exe',files};
   const save=async()=>{const bytes=Buffer.from(JSON.stringify(manifest));await fs.writeFile(path.join(dir,'manifest.json'),bytes);return {schema:'pp-mi-selection/1',key,manifest_sha256:sha(bytes)};};
   return {dir,manifest,save,selection:await save()};
  };
  const first=await make('first'),second=await make('second'),activate=async s=>fs.writeFile(path.join(base,'active.json'),JSON.stringify(s));
  await activate(first.selection);assert.equal((await resolveMiAdapter(root)).executable,path.join(first.dir,'OpenDebugAD7.exe'));
  await activate(second.selection);assert.equal((await resolveMiAdapter(root,first.selection)).executable,path.join(first.dir,'OpenDebugAD7.exe'),'An active-pointer update cannot change a prepared session');
  await fs.writeFile(path.join(first.dir,'Microsoft.MICore.dll'),'changed');await assert.rejects(resolveMiAdapter(root,first.selection),/file hash differs/);
  await fs.writeFile(path.join(first.dir,'Microsoft.MICore.dll'),'firstMicrosoft.MICore.dll');
  await fs.writeFile(path.join(first.dir,'injected.dll'),'extra');await assert.rejects(resolveMiAdapter(root,first.selection),/Unexpected.*file/);await fs.unlink(path.join(first.dir,'injected.dll'));
  await fs.rename(path.join(first.dir,'OpenDebugAD7.exe'),path.join(first.dir,'missing.exe'));await assert.rejects(resolveMiAdapter(root,first.selection),/Unexpected.*file|missing files/);await fs.rename(path.join(first.dir,'missing.exe'),path.join(first.dir,'OpenDebugAD7.exe'));
  first.manifest.files['../outside.dll']=sha('outside');const invalid=await first.save();await assert.rejects(resolveMiAdapter(root,invalid),/inventory path/);delete first.manifest.files['../outside.dll'];
  first.manifest.contract_version=2;await assert.rejects(resolveMiAdapter(root,await first.save()),/Unsupported.*manifest/);first.manifest.contract_version=1;first.selection=await first.save();
  await assert.rejects(resolveMiAdapter(root,{...first.selection,key:'../outside'}),/Invalid.*selection/);
  await assert.rejects(resolveMiAdapter(root,{...first.selection,manifest_sha256:'0'.repeat(64)}),/manifest hash differs/);
  await activate({bad:true});await assert.rejects(resolveMiAdapter(root),/Invalid.*selection/);assert(await resolveMiAdapter(root,first.selection));
  const cancelled=new AbortController();cancelled.abort();await assert.rejects(resolveMiAdapter(root,first.selection,cancelled.signal),{name:'AbortError'});
  console.log('PASS: immutable adapter choice, corrupt/missing/extra payload refusal, manifest/path contracts and cancellation.');
 }finally{assert(root.startsWith(path.resolve(os.tmpdir())+path.sep));await fs.rm(root,{recursive:true,force:true});}
}
run().catch(e=>{console.error(e);process.exitCode=1;});

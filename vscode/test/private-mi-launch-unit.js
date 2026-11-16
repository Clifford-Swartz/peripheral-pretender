/* Private launch retains its payload and cleans up a failed adapter handoff. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),os=require('node:os'),path=require('node:path'),crypto=require('node:crypto'),Module=require('node:module');
const sha=b=>crypto.createHash('sha256').update(b).digest('hex');
async function run(){
 const root=await fs.mkdtemp(path.join(os.tmpdir(),'pp-private-mi-launch-')),original={load:Module._load,fetch:global.fetch};let provider,factory,token,finishes=0;
 const disposable=()=>({dispose(){}}),vscode={extensions:{getExtension:()=>undefined},window:{showErrorMessage:async()=>{}},DebugConfigurationProviderTriggerKind:{Dynamic:1},
  DebugAdapterExecutable:class{constructor(command,args,options){Object.assign(this,{command,args,options});}},debug:{registerDebugConfigurationProvider:(_t,p)=>{provider=p;return disposable();},registerDebugAdapterDescriptorFactory:(_t,f)=>{factory=f;return disposable();},onDidStartDebugSession:()=>disposable(),onDidTerminateDebugSession:()=>disposable()}};
 try{
  Module._load=function(id,...args){return id==='vscode'?vscode:original.load.call(this,id,...args);};const {registerDebug}=require('../out/debug');Module._load=original.load;
  const bytes=Buffer.alloc(32);bytes.writeUInt32BE(0x7f454c46);bytes.writeUInt16LE(40,18);const program=path.join(root,'test.elf');await fs.writeFile(program,bytes);
  const key=sha('payload'),base=path.join(root,'debugAdapters','pp-mi'),dir=path.join(base,key);await fs.mkdir(dir,{recursive:true});const files={};
  for(const name of ['OpenDebugAD7.exe','pp-twin-mi.ad7Engine.json','Microsoft.MICore.dll','Microsoft.MIDebugEngine.dll']){const b=Buffer.from(name);await fs.writeFile(path.join(dir,name),b);files[name]=sha(b);}
  const manifest=Buffer.from(JSON.stringify({schema:'pp-mi-adapter/1',contract_version:1,key,platform:'win32-x64',debug_type:'pp-twin-mi',entrypoint:'OpenDebugAD7.exe',files}));await fs.writeFile(path.join(dir,'manifest.json'),manifest);
  const selection={schema:'pp-mi-selection/1',key,manifest_sha256:sha(manifest)};await fs.writeFile(path.join(base,'active.json'),JSON.stringify(selection));
  global.fetch=async(url,options)=>{const u=new URL(url);
   if(u.pathname==='/api/state')return {ok:true,json:async()=>({debug_protocol:1,debug_launch_protocol:1,process_guard:{active:true,kind:'windows-job'}})};
   if(u.pathname==='/api/debug/prepare'){token=JSON.parse(options.body).token;return {ok:true};}
   if(u.pathname==='/api/debug/finish'){assert.equal(JSON.parse(options.body).token,token);finishes++;return {ok:true};}
   assert.equal(u.pathname,'/api/firmware');return {ok:true,json:async()=>({debug:{token,engine:'renode',board:'ev29g58a',revision:2,endpoint:'127.0.0.1:'+u.searchParams.get('debug'),elf_sha256:sha(bytes)}})};
  };
  registerDebug({extensionPath:root,subscriptions:[]},{log:{info(){},warn(){},error(){}},port:()=>12345,board:()=> 'ev29g58a',boards:()=>[{id:'ev29g58a',machine:'pic32cm-jh01-cnano'}],open:async()=>true,gdb:async()=> 'gdb',pickBoard:async()=> 'ev29g58a'});
  const config=await provider.resolveDebugConfigurationWithSubstitutedVariables(undefined,{type:'twin',program,board:'ev29g58a',revision:2});assert.equal(config.type,'pp-twin-mi');assert.deepEqual(config.ppTwin.miAdapter,selection);
  await fs.writeFile(path.join(base,'active.json'),'invalid future pointer');const descriptor=await factory.createDebugAdapterDescriptor({configuration:config});assert.equal(descriptor.command,path.join(dir,'OpenDebugAD7.exe'));
  await assert.rejects(factory.createDebugAdapterDescriptor({configuration:{...config,ppTwin:{...config.ppTwin,debugToken:'foreign'}}}),/owned.*prepared/);assert.equal(finishes,0);
  await fs.writeFile(path.join(dir,'Microsoft.MICore.dll'),'corrupt after prepare');await assert.rejects(factory.createDebugAdapterDescriptor({configuration:config}),/file hash differs/);assert.equal(finishes,1,'Failed handoff must immediately release its own prepared simulator');
  console.log('PASS: private adapter launches without C/C++, retains exact selection, rejects foreign owners and releases a corrupt handoff.');
 }finally{Module._load=original.load;global.fetch=original.fetch;assert(root.startsWith(path.resolve(os.tmpdir())+path.sep));await fs.rm(root,{recursive:true,force:true});}
}
run().catch(e=>{console.error(e);process.exitCode=1;});

/* Session ownership after simulator loss and delayed state responses. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),os=require('node:os'),Module=require('node:module'),crypto=require('node:crypto');
async function run(){
 const root=await fs.mkdtemp(path.join(os.tmpdir(),'pp-debug-lifetime-')),program=path.join(root,'main.elf'),bytes=Buffer.alloc(32);bytes.writeUInt32BE(0x7f454c46);bytes.writeUInt16LE(40,18);await fs.writeFile(program,bytes);
 const providers=[],starts=[],ends=[],intervals=[],stopped=[];let port=12345,token,mode='normal',deferred;
 const disposable=()=>({dispose(){}}),vscode={extensions:{getExtension:()=>({isActive:true})},window:{showErrorMessage:async()=>{}},DebugConfigurationProviderTriggerKind:{Dynamic:1},debug:{
  registerDebugAdapterDescriptorFactory:()=>disposable(),registerDebugConfigurationProvider:(_,p)=>{providers.push(p);return disposable();},onDidStartDebugSession:f=>{starts.push(f);return disposable();},onDidTerminateDebugSession:f=>{ends.push(f);return disposable();},
  stopDebugging:async s=>{stopped.push(s.id);for(const end of ends)await end(s);}
 }};
 const original={load:Module._load,fetch:global.fetch,interval:global.setInterval,clear:global.clearInterval};
 Module._load=function(id,...args){return id==='vscode'?vscode:original.load.call(this,id,...args);};
 const {registerDebug}=require('../out/debug');Module._load=original.load;
 global.setInterval=f=>{const timer={callback:f,unref(){}};intervals.push(timer);return timer;};global.clearInterval=t=>{if(t)t.cleared=true;};
 global.fetch=async(url,options)=>{
  const u=new URL(url);
  if(u.pathname==='/api/state'){
   if(mode==='timeout')throw Error('controlled observation timeout');
   if(mode==='deferred')return new Promise(resolve=>{deferred=()=>resolve({ok:true,json:async()=>({debug:{token:'stale'}})});});
   return {ok:true,json:async()=>({debug_protocol:1,debug_launch_protocol:1,process_guard:{active:true,kind:'windows-job'},debug:token?{token}:null})};
  }
  if(u.pathname==='/api/debug/prepare'){token=JSON.parse(options.body).token;return {ok:true};}
  if(u.pathname==='/api/debug/claim')return {ok:true};
  if(u.pathname==='/api/debug/finish')return {ok:false,status:409};
  assert.equal(u.pathname,'/api/firmware');return {ok:true,json:async()=>({debug:{token,engine:'renode',board:'ev29g58a',revision:2,endpoint:'127.0.0.1:'+u.searchParams.get('debug'),elf_sha256:crypto.createHash('sha256').update(bytes).digest('hex')}})};
 };
 const subscriptions=[];
 try{
  registerDebug({extensionPath:root,subscriptions},{log:{info(){},warn(){},error(){}},port:()=>port,board:()=> 'ev29g58a',boards:()=>[{id:'ev29g58a',machine:'pic32cm-jh01-cnano'}],open:async()=>true,gdb:async()=> 'gdb',pickBoard:async()=> 'ev29g58a'});
  const launch=async id=>{const config=await providers[0].resolveDebugConfigurationWithSubstitutedVariables(undefined,{type:'twin',program,board:'ev29g58a',revision:2});assert(config);const s={id,configuration:config};for(const start of starts)await start(s);return s;};
  const tick=async()=>{intervals.at(-1).callback();await new Promise(r=>setImmediate(r));};
  const first=await launch('first');mode='timeout';await tick();await tick();assert.deepEqual(stopped,[],'Observation timeouts with a live owner are not process-death proof');
  mode='normal';await tick();token='different-run';await tick();assert.deepEqual(stopped,['first']);assert(intervals[0].cleared);
  const second=await launch('second');mode='timeout';port=undefined;await tick();assert.equal(stopped.length,1);await tick();assert.deepEqual(stopped,['first','second']);
  mode='normal';port=12345;const third=await launch('third');mode='deferred';await tick();assert(deferred);
  for(const end of ends)await end(third);mode='normal';await launch('fourth');deferred();await new Promise(r=>setImmediate(r));assert.deepEqual(stopped,['first','second'],'Late old state must preserve the new session');
  console.log('PASS: simulator observation timeouts preserve a live owner, invalidated/dead owners end only their session, and late old polls cannot stop a new run.');
 }finally{
  for(const s of subscriptions)s.dispose();global.fetch=original.fetch;global.setInterval=original.interval;global.clearInterval=original.clear;Module._load=original.load;
  assert(root.startsWith(path.resolve(os.tmpdir())+path.sep));await fs.rm(root,{recursive:true,force:true});
 }
}
run().catch(e=>{console.error(e);process.exitCode=1;});

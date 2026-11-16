'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),os=require('node:os'),path=require('node:path'),Module=require('node:module'),crypto=require('node:crypto');
const providers=[],starts=[],ends=[];let uploads=0,finishes=0,opens=0,protocol=1,expectedToken,mode='normal',uploadStarted,releaseUpload;
const disposable=()=>({dispose(){}}),vscode={extensions:{getExtension:()=>({isActive:true})},window:{showErrorMessage:async()=>undefined},
 DebugConfigurationProviderTriggerKind:{Dynamic:1},debug:{registerDebugAdapterDescriptorFactory:()=>disposable(),registerDebugConfigurationProvider:(_type,p)=>{providers.push(p);return disposable();},onDidStartDebugSession:f=>{starts.push(f);return disposable();},onDidTerminateDebugSession:f=>{ends.push(f);return disposable();}}};
const load=Module._load;Module._load=function(id,...args){return id==='vscode'?vscode:load.call(this,id,...args);};const {registerDebug,cancelPreparedDebugLaunch}=require('../out/debug');Module._load=load;
async function main(){
 const root=await fs.mkdtemp(path.join(os.tmpdir(),'pp-twin-debug-')),program=path.join(root,'main.elf'),bytes=Buffer.alloc(32);bytes.writeUInt32BE(0x7f454c46);bytes.writeUInt16LE(40,18);await fs.writeFile(program,bytes);
 const original=global.fetch;global.fetch=async(url,options)=>{
  const u=new URL(url);if(u.pathname==='/api/state')return {ok:true,json:async()=>({debug_protocol:protocol,debug_launch_protocol:1,process_guard:{active:true,kind:'windows-job'}})};
  if(u.pathname==='/api/debug/prepare'){expectedToken=JSON.parse(options.body).token;return {ok:true};}
  if(u.pathname==='/api/debug/claim'){assert.equal(JSON.parse(options.body).token,expectedToken);return {ok:true};}
  if(u.pathname==='/api/debug/finish'){finishes++;assert.equal(JSON.parse(options.body).token,expectedToken);return {ok:true};}
  assert.equal(u.pathname,'/api/firmware');assert.equal(u.searchParams.get('board'),'ev29g58a');uploads++;assert.deepEqual(options.body,bytes);
  assert.equal(u.searchParams.get('debug_token'),expectedToken);
  if(mode==='lost')throw Error('Controlled response loss after upload');
  if(mode==='pending')await new Promise((resolve,reject)=>{releaseUpload=resolve;options.signal.addEventListener('abort',()=>reject(Error('cancelled upload')),{once:true});uploadStarted();});
  return {ok:true,json:async()=>({ok:true,debug:{token:expectedToken,board:'ev29g58a',engine:'renode',endpoint:'127.0.0.1:'+u.searchParams.get('debug'),revision:Number(u.searchParams.get('revision')),elf_sha256:crypto.createHash('sha256').update(bytes).digest('hex')}})};
 };
 try{
  registerDebug({extensionPath:root,subscriptions:[]},{log:{info(){},error(){},warn(){}},port:()=>12345,board:()=> 'ev29g58a',boards:()=>[{id:'ev29g58a',machine:'pic32cm-jh01-cnano'}],pickBoard:async()=> 'ev29g58a',open:async()=>{opens++;return true;},gdb:async()=> 'gdb'});
  assert.equal(providers.length,2);const input={type:'twin',request:'launch',program,board:'ev29g58a',revision:2};
  const resolved=await providers[0].resolveDebugConfigurationWithSubstitutedVariables(undefined,input);assert.equal(resolved.type,'cppdbg');assert.equal(resolved.ppTwin.revision,2);assert.equal(uploads,1);
  assert.equal(await providers[1].resolveDebugConfigurationWithSubstitutedVariables(undefined,resolved),resolved);assert.equal(uploads,1);assert.equal(opens,1);
  for(const f of starts)await f({configuration:resolved});for(const f of ends)await f({configuration:resolved});assert.equal(finishes,1);assert.equal(uploads,1);
  protocol=0;assert.equal(await providers[0].resolveDebugConfigurationWithSubstitutedVariables(undefined,input),undefined);assert.equal(uploads,1);
  protocol=1;mode='lost';assert.equal(await providers[0].resolveDebugConfigurationWithSubstitutedVariables(undefined,{...input,ppLaunchOwner:'lost-response'}),undefined);assert.equal(finishes,2);
  mode='pending';let nativeCancel,listenerDisposed=false;const pendingStarted=new Promise(r=>uploadStarted=r),pending=providers[0].resolveDebugConfigurationWithSubstitutedVariables(undefined,{...input,ppLaunchOwner:'pending-upload'},
   {isCancellationRequested:false,onCancellationRequested:f=>{nativeCancel=f;return {dispose(){listenerDisposed=true;}};}});
  await pendingStarted;nativeCancel();assert.equal(await pending,undefined);releaseUpload();assert(finishes>=3);assert(listenerDisposed);
  console.log('PASS: one owned debug launch, exact revision, token finish, old-engine refusal, lost-response cleanup and cancellation before upload receipt.');
 }finally{global.fetch=original;assert(root.startsWith(path.resolve(os.tmpdir())+path.sep));await fs.rm(root,{recursive:true,force:true});}
}
main().catch(e=>{console.error(e);process.exitCode=1;});

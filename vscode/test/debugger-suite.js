/* Real VS Code + cppdbg + GDB + QEMU verification in an isolated profile. */
'use strict';
const assert=require('node:assert/strict'),path=require('node:path'),fs=require('node:fs/promises');
const vscode=require('vscode');
const {WorkspaceTools}=require('../out/agent/workspace');
async function run(){
 const root=vscode.workspace.workspaceFolders[0].uri.fsPath,cfg=vscode.workspace.getConfiguration('peripheralPretender');
 const report={};let tools;
 const output=process.env.PP_DEBUG_TEST_RESULT;
 const until=async(label,predicate,ms=45000)=>{const end=Date.now()+ms;for(;;){const v=await predicate();if(v)return v;if(Date.now()>end)throw new Error('Timed out: '+label);await new Promise(r=>setTimeout(r,100));}};
 try{
  await cfg.update('engineRoot',root,vscode.ConfigurationTarget.Global);
  await cfg.update('python',process.env.PP_DEBUG_TEST_PYTHON,vscode.ConfigurationTarget.Global);
  await cfg.update('gdbPath',process.env.PP_DEBUG_TEST_GDB,vscode.ConfigurationTarget.Global);
  await cfg.update('watch',false,vscode.ConfigurationTarget.Global);
  const ext=vscode.extensions.getExtension('cliffordswartz.peripheral-pretender');assert(ext);const api=await ext.activate();
  tools=new WorkspaceTools();
  async function call(name,args={}){const r=await tools.call('workspace_debug_'+name,args);assert(!r.isError,r.text);return JSON.parse(r.text);}
  const program=process.env.PP_DEBUG_TEST_PROGRAM||path.join(root,'firmware/hello/build/pic32cm_mc00_cpro/blinky.elf');
  report.adapters=vscode.extensions.all.filter(e=>e.id.includes('cpptools')).map(e=>({id:e.id,active:e.isActive}));
  const launched=await call('start',{program,board:'ev15n46a'});report.launch=launched;report.engine_port=api.port();assert(launched.started);
  let state=await until('main breakpoint',async()=>{const s=(await call('status')).sessions.find(s=>s.state==='stopped');return s;});
  const token=()=>({session_id:state.session_id,stop_id:state.stop_id});
  const stack=await call('stack',token());assert.match(stack.frames[0].name,/main/);report.main=stack.frames[0];
  const scopes=await call('scopes',{...token(),frame_id:stack.frames[0].id});report.scopes=scopes.scopes.map(s=>s.name);
  const inspected=[];
  for(const scope of scopes.scopes){
   if(scope.variablesReference){
    const variables=await call('variables',{...token(),variables_reference:scope.variablesReference,limit:8});inspected.push({scope:scope.name,variables:variables.variables});
    for(const group of variables.variables.filter(v=>v.variablesReference)){
     const children=await call('variables',{...token(),variables_reference:group.variablesReference,limit:8});inspected.push({scope:scope.name+'/'+group.name,variables:children.variables});
    }
   }
  }
  report.inspected=inspected;
  const locals=scopes.scopes.find(s=>s.name==='Locals');
  if(state.capabilities.supportsSetVariable&&locals){
   await call('set_variable',{...token(),variables_reference:locals.variablesReference,name:'ms',value:'7'});
   const changed=await call('variables',{...token(),variables_reference:locals.variablesReference});
   assert.equal(Number(changed.variables.find(v=>v.name==='ms').value),7);
   await call('set_variable',{...token(),variables_reference:locals.variablesReference,name:'ms',value:'0'});report.variable_write_verified=true;
  }
  const address=stack.frames[0].instructionPointerReference;
  if(state.capabilities.supportsReadMemoryRequest&&address){
   report.memory=await call('read_memory',{...token(),memory_reference:address,count:8});assert.equal(report.memory.returned_bytes,8);
  }
  if(state.capabilities.supportsDisassembleRequest&&address){
   report.disassembly=await call('disassemble',{...token(),memory_reference:address,count:4});assert.equal(report.disassembly.instructions.length,4);
  }
  const evaluated=await call('evaluate',{...token(),frame_id:stack.frames[0].id,expression:'1 + 2'});assert.equal(Number(evaluated.result),3);report.evaluate=evaluated.result;
  const bp=await call('add_breakpoint',{path:stack.frames[0].source.path,line:stack.frames[0].line});
  assert((await call('breakpoints')).breakpoints.some(b=>b.id===bp.id));await call('remove_breakpoint',{id:bp.id});
  const previous=token();await call('control',{...token(),action:'next'});
  state=await until('step complete',async()=>{const s=(await call('status')).sessions.find(s=>s.session_id===previous.session_id&&s.state==='stopped'&&s.stop_id>previous.stop_id);return s;});
  const stale=await tools.call('workspace_debug_stack',previous);assert(stale.isError&&/Debugger moved/.test(stale.text));report.stale_rejected=true;
  const next=await call('stack',token());report.after_step=next.frames[0];assert(next.frames[0].line!==stack.frames[0].line||next.frames[0].instructionPointerReference!==stack.frames[0].instructionPointerReference);
  // A human stepping the same DAP session invalidates the assistant's token too.
  const manualToken=token(),session=vscode.debug.activeDebugSession;
  await session.customRequest('next',{threadId:state.thread_id});
  state=await until('manual step observed',async()=>{const s=(await call('status')).sessions.find(s=>s.session_id===manualToken.session_id&&s.state==='stopped'&&s.stop_id>manualToken.stop_id);return s;});
  assert((await tools.call('workspace_debug_stack',manualToken)).isError);report.manual_step_shared=true;
  await call('control',{session_id:state.session_id,action:'stop'});
  await until('session termination',()=>!vscode.debug.activeDebugSession);
  report.engine_port=api.port();report.ok=true;
 }catch(error){report.ok=false;report.error=String(error.stack);throw error;}
 finally{
  if(vscode.debug.activeDebugSession?.configuration.ppTwin?.target==='simulator')await vscode.debug.stopDebugging(vscode.debug.activeDebugSession);
  tools?.dispose();await vscode.commands.executeCommand('peripheralPretender.stop');
  if(output)await fs.writeFile(output,JSON.stringify(report,null,2));
 }
 console.log('[debugger] PASS: actual shared simulator breakpoint, stack, scopes, variables/registers, expression, step, manual-step invalidation and stop.');
}
module.exports={run};

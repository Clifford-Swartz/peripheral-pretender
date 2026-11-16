/* Opt-in physical AVR64EA48/PKOB nano acceptance. Programs the specified board. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises');
const vscode=require('vscode');
const {WorkspaceTools}=require('../out/agent/workspace');
async function run(){
 if(process.env.PP_HARDWARE_ALLOW_PROGRAM!=='AVR64EA48')throw new Error('Explicit PP_HARDWARE_ALLOW_PROGRAM=AVR64EA48 required.');
 assert(process.env.PP_HARDWARE_SERIAL);assert(process.env.PP_HARDWARE_PROGRAM);assert(process.env.PP_HARDWARE_RESULT);
 const report={events:[]};let tools;
 const events=vscode.debug.registerDebugAdapterTrackerFactory('pp-hardware',{createDebugAdapterTracker:()=>({onDidSendMessage:m=>{
  if(m.type==='event'&&['stopped','terminated','output'].includes(m.event))report.events.push(m);
  if(m.type==='response'&&!m.success)report.events.push(m);
 }})});
 const until=async(label,predicate,ms=120000)=>{const end=Date.now()+ms;while(Date.now()<end){const v=await predicate();if(v)return v;await new Promise(r=>setTimeout(r,150));}throw new Error('Timed out: '+label);};
 try{
  const cfg=vscode.workspace.getConfiguration('peripheralPretender');await cfg.update('watch',false,vscode.ConfigurationTarget.Global);
  tools=new WorkspaceTools();
  async function call(name,args={}){const r=await tools.call('workspace_debug_'+name,args);assert(!r.isError,r.text);return JSON.parse(r.text);}
  report.launch=await call('start_hardware',{program:process.env.PP_HARDWARE_PROGRAM,device:'AVR64EA48',tool:'PKOB nano',serial:process.env.PP_HARDWARE_SERIAL,interface:'UPDI'});
  assert(report.launch.started);
  let state=await until('hardware stopped',async()=>(await call('status')).sessions.find(s=>s.target==='physical'&&s.state==='stopped'));
  const token=()=>({session_id:state.session_id,stop_id:state.stop_id});
  report.initial_state=state;
  report.stack=await call('stack',token());assert(report.stack.frames.length);
  const frame=report.stack.frames[0];
  report.scopes=await call('scopes',{...token(),frame_id:frame.id});report.inspected=[];
  for(const scope of report.scopes.scopes){
   if(!scope.variablesReference)continue;
   const value=await call('variables',{...token(),variables_reference:scope.variablesReference,limit:30});report.inspected.push({scope:scope.name,...value});
   for(const group of value.variables.filter(v=>v.variablesReference).slice(0,8))report.inspected.push({scope:scope.name+'/'+group.name,...await call('variables',{...token(),variables_reference:group.variablesReference,limit:30})});
  }
  assert(report.inspected.some(s=>/register/i.test(s.scope)&&s.variables.some(v=>/^R\d+$/.test(v.name))),'No CPU registers returned');
  const previous=token();await call('control',{...previous,action:'next'});
  state=await until('hardware step',async()=>(await call('status')).sessions.find(s=>s.session_id===previous.session_id&&s.state==='stopped'&&s.stop_id>previous.stop_id));
  report.after_step=await call('stack',token());
  assert(report.after_step.frames[0].line!==frame.line||report.after_step.frames[0].instructionPointerReference!==frame.instructionPointerReference,'Step did not change source/instruction position');
  assert((await tools.call('workspace_debug_stack',previous)).isError);report.stale_stop_rejected=true;
  // Prove a shared source breakpoint, rather than counting entry halt as a hit.
  const source=frame.source?.path;assert(source);
  const content=await fs.readFile(source,'utf8');const line=content.split(/\r?\n/).findIndex(s=>s.includes('for (uint8_t i = 0; i < 6; i++)'))+1;assert(line>0);
  const bp=await call('add_breakpoint',{path:source,line});report.breakpoint=bp;
  const before=token();await call('control',{...before,action:'continue'});
  state=await until('source breakpoint hit',async()=>(await call('status')).sessions.find(s=>s.session_id===before.session_id&&s.state==='stopped'&&s.stop_id>before.stop_id));
  report.breakpoint_state=state;report.breakpoint_stack=await call('stack',token());assert.equal(state.reason,'breakpoint');
  assert(Math.abs(report.breakpoint_stack.frames[0].line-line)<=1,'Stopped away from requested breakpoint');
  await call('remove_breakpoint',{id:bp.id});
  const manual=token();await vscode.debug.activeDebugSession.customRequest('stepIn',{threadId:state.thread_id,granularity:'instruction'});
  state=await until('manual step',async()=>(await call('status')).sessions.find(s=>s.session_id===manual.session_id&&s.state==='stopped'&&s.stop_id>manual.stop_id));
  assert((await tools.call('workspace_debug_stack',manual)).isError);report.manual_step_shared=true;
  report.after_manual_step=await call('stack',token());
  const ip=report.after_manual_step.frames[0].instructionPointerReference;
  report.memory=await call('read_memory',{...token(),memory_reference:ip,count:8});assert.equal(report.memory.returned_bytes,8);
  report.disassembly=await call('disassemble',{...token(),memory_reference:ip,count:4});assert(report.disassembly.instructions.some(i=>i.instruction&&i.presentationHint!=='invalid'));
  const instruction=token();await call('control',{...instruction,action:'stepIn',granularity:'instruction'});
  state=await until('PP instruction step',async()=>(await call('status')).sessions.find(s=>s.session_id===instruction.session_id&&s.state==='stopped'&&s.stop_id>instruction.stop_id));
  report.instruction_step=await call('stack',token());
  assert.notEqual(report.instruction_step.frames[0].instructionPointerReference,ip);
  await call('control',{...token(),action:'continue'});
  await call('control',{session_id:state.session_id,action:'stop'});
  await until('session terminated',()=>!vscode.debug.activeDebugSession,30000);report.ok=true;
 }catch(e){report.ok=false;report.error=String(e.stack);throw e;}
 finally{
  if(vscode.debug.activeDebugSession?.configuration.ppHardware?.target==='physical')await vscode.debug.stopDebugging(vscode.debug.activeDebugSession);
  events.dispose();tools?.dispose();await fs.writeFile(process.env.PP_HARDWARE_RESULT,JSON.stringify(report,null,2));
 }
}
module.exports={run};

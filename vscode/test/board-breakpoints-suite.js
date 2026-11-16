/* Deterministic native breakpoint acceptance through production shared tools. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),crypto=require('node:crypto'),vscode=require('vscode');
const processes=require('./process-observation'),{WorkspaceTools}=require('../out/agent/workspace'),{debuggerInteger}=require('./hardware-values');
const sleep=ms=>new Promise(r=>setTimeout(r,ms)),digest=b=>crypto.createHash('sha256').update(b).digest('hex');
async function run(){
 const root=vscode.workspace.workspaceFolders[0].uri.fsPath,fixture=JSON.parse(await fs.readFile(path.join(root,'fixture.json'),'utf8'));
 assert.equal((await fs.readFile(path.resolve(root,'../PP-HARDWARE-FIXTURE'),'utf8')).trim(),'isolated firmware board acceptance');
 assert.equal(fixture.device,process.env.PP_HARDWARE_ALLOW_PROGRAM);assert.equal(fixture.serial,process.env.PP_HARDWARE_SERIAL);assert(fixture.workflows_included);
 const phase=process.env.PP_BOARD_BREAKPOINT_PHASE||'all';assert(['conditions','target','access','capacity','all'].includes(phase));
 const report={scope:'Deterministic source/function condition/hit-count checks and instruction/data comparator acceptance, as selected',phase,host_pid:process.pid,targets:[],events:[]};
 const save=()=>fs.writeFile(process.env.PP_HARDWARE_RESULT,JSON.stringify(report,null,2));
 const until=async(label,fn,ms=30000)=>{const end=Date.now()+ms;do{const value=await fn();if(value)return value;await sleep(100);}while(Date.now()<end);throw Error('Timed out: '+label);};
 const preserve=(process.env.PP_HARDWARE_PRESERVE_PIDS||'').split(',').filter(Boolean).map(Number),before=await processes.pids(preserve);assert.equal(before.length,preserve.length);
 let tools,api;const fixtures=[],owned=new Set();
 const tracedCommands=['setBreakpoints','setFunctionBreakpoints','setInstructionBreakpoints','setDataBreakpoints','continue','pause','readMemory','disassemble','stackTrace','scopes','variables','evaluate'];
 const tracker=vscode.debug.registerDebugAdapterTrackerFactory('*',{createDebugAdapterTracker:s=>({onWillReceiveMessage:m=>{
  if(m.type==='request'&&tracedCommands.includes(m.command))report.events.push({at_ms:Date.now(),session:s.id,type:m.type,command:m.command,seq:m.seq,arguments:JSON.parse(JSON.stringify(m.arguments))});
 },onDidSendMessage:m=>{
  if(m.type==='response'&&(m.success===false||tracedCommands.includes(m.command))||m.type==='event'&&['stopped','continued','terminated','breakpoint'].includes(m.event))report.events.push({at_ms:Date.now(),session:s.id,type:m.type,command:m.command,event:m.event,seq:m.seq,request_seq:m.request_seq,success:m.success,message:m.message,body:JSON.parse(JSON.stringify(m.body??{}))});
 }})});
 try{
  await vscode.workspace.getConfiguration('peripheralPretender').update('gdbPath','C:\\msys64\\ucrt64\\bin\\gdb-multiarch.exe',vscode.ConfigurationTarget.Global);
  tools=new WorkspaceTools();const raw=(name,args={})=>tools.call('workspace_debug_'+name,args),call=async(name,args={})=>{const r=await raw(name,args);assert(!r.isError,r.text);return JSON.parse(r.text);};
  const sessionRequest=async(command,args)=>{let timer;try{return {ok:true,body:await Promise.race([vscode.debug.activeDebugSession.customRequest(command,args),new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('Native adapter probe timed out: '+command)),10000);})])};}catch(error){return {ok:false,error:String(error)};}finally{if(timer)clearTimeout(timer);}};
  const resume=process.env.PP_PERIPHERAL_RESUME_REPORT?{resume_report:process.env.PP_PERIPHERAL_RESUME_REPORT}:{};
  report.current='paired-debugprobe';await save();
  const plan=JSON.parse((await tools.call('workspace_firmware_suite_plan',{cases:['debugprobe'],...resume})).text);
  const verified=await tools.call('workspace_firmware_suite_verify',{cases:['debugprobe'],plan_id:plan.plan_id,...resume});assert(!verified.isError,verified.text);report.paired=JSON.parse(verified.text);
  assert(report.paired.completed&&['passed','reused'].includes(report.paired.results[0].status));
  const paired=JSON.parse(await fs.readFile(report.paired.results[0].report_path,'utf8')),program=paired.programmed_file;assert.equal(digest(await fs.readFile(program)),paired.firmware_sha256);report.firmware_sha256=paired.firmware_sha256;
  const source=path.join(root,'tests','debugprobe.c'),lines=(await fs.readFile(source,'utf8')).split(/\r?\n/),checkpoint=lines.findIndex(s=>s.includes('debug_value = 0x50500000U + phase;'))+1;assert(checkpoint);
  api=await vscode.extensions.getExtension('cliffordswartz.peripheral-pretender').activate();
  assert(!vscode.debug.breakpoints.some(b=>b.enabled),'Use the isolated profile without enabled foreign breakpoints');
  fixtures.push(new vscode.SourceBreakpoint(new vscode.Location(vscode.Uri.file(source),new vscode.Position(0,0)),false),new vscode.FunctionBreakpoint('main',false));vscode.debug.addBreakpoints(fixtures);
  const manual=vscode.debug.breakpoints.slice(),chosen=process.env.PP_BOARD_DEBUG_TARGET||'both',targets=chosen==='both'?['simulator','physical']:[chosen];assert(targets.every(t=>['simulator','physical'].includes(t)));
  if(['conditions','all'].includes(phase))for(const target of targets){
   const row={target,cases:[]};report.targets.push(row);
   for(const kind of ['source','function'])for(const mode of ['condition','hit_first','hit_count']){
    const item={kind,mode};row.cases.push(item);report.current=target+'-'+kind+'-'+mode;await save();let sessionId;
    try{
     const launch=target==='simulator'?await call('start',{program,board:fixture.board,revision:fixture.silicon_revision}):await call('start_hardware',{program,device:fixture.device,tool:'PKOB nano',serial:fixture.serial,interface:'SWD',software_breakpoints:process.env.PP_BOARD_SOFTWARE_BREAKPOINTS==='1',symbol_load_strategy:process.env.PP_BOARD_SYMBOL_STRATEGY||undefined});assert(launch.started);sessionId=launch.active_session;
     let state=(await call('wait',{session_id:sessionId,timeout_ms:10000})).current_stop;assert(state);
     const token=()=>({session_id:state.session_id,stop_id:state.stop_id}),status=await call('status');
     const sessionStatus=status.sessions.find(s=>s.session_id===sessionId);item.capabilities=sessionStatus.capabilities;item.function_settings=sessionStatus.function_breakpoint_settings;
     if(target==='physical'){item.software_breakpoints=vscode.debug.activeDebugSession.configuration.properties?.['debugoptions.useswbreakpoints'];assert.equal(item.software_breakpoints,String(process.env.PP_BOARD_SOFTWARE_BREAKPOINTS==='1'));}
     // Both reviewed adapters accept >=N as the Nth-or-later visit. MIEngine
     // rejects ==N, whereas the MPLAB handler also accepts it. Retain that
     // failed syntax probe; this acceptance uses their common documented form.
     const args={...(kind==='source'?{path:source,line:checkpoint}:{function_name:'debugprobe_checkpoint'}),...(mode==='condition'?{condition:'debug_iteration == 4'}:{hit_condition:mode==='hit_first'?'>=1':'>=3'})};
     const tool=kind==='source'?'add_breakpoint':'add_function_breakpoint';
     if(item.capabilities[mode==='condition'?'supportsConditionalBreakpoints':'supportsHitConditionalBreakpoints']!==true||kind==='function'&&item.function_settings[mode==='condition'?'conditions':'hit_counts']===false){
      const rejected=await raw(tool,args);item.unsupported={advertised:false,result:rejected};assert(rejected.isError);assert.deepEqual(vscode.debug.breakpoints,manual);item.outcome='unsupported';
     }else{
      const bp=await call(tool,args);owned.add(bp.id);item.breakpoint=bp;
      const binding=()=>until('settled '+target+' '+kind+' '+mode,async()=>{const b=(await call('breakpoints')).breakpoints.find(b=>b.id===bp.id);item.pending_binding=b;await save();return b?.bindings?.find(x=>x.session_id===sessionId&&!x.pending);});
      item.binding=await binding();
      if(!item.binding.verified&&target==='physical'&&kind==='source'&&mode==='hit_count'){
       item.mode_probes=[];
       for(const value of item.capabilities.breakpointModes.filter(m=>m.appliesTo.includes('source'))){
        const result=await sessionRequest('setBreakpoints',{source:{path:source},breakpoints:[{line:checkpoint,hitCondition:'>=3',mode:value.mode}]});
        item.mode_probes.push({mode:value.mode,result});item.binding=await binding();if(item.binding.verified)break;
       }
      }
      if(!item.binding.verified){
       const knownLimit=target==='physical'&&fixture.device==='PIC32CM5164JH01048'&&fixture.silicon_revision===2&&/Passcount exceeds device\/tool maximum value/.test(item.binding.message??'');
       item.outcome=knownLimit?'unsupported':'adapter_rejected';
       if(knownLimit)item.unsupported={advertised:true,actual_binding:item.binding,reviewed_profile:{engine:'armv6',max_passcount:0},detail:'The reviewed vendor engine profile has no pass counter; retain the actual rejection, including software-breakpoint and explicit mode probes.'};
       await call('remove_breakpoint',{id:bp.id});owned.delete(bp.id);await save();continue;
      }
      const previous=token();await call('resume',previous);state=(await call('wait',{session_id:sessionId,after_stop_id:previous.stop_id,timeout_ms:10000})).current_stop;assert(state);
      item.stop={...state};assert(['breakpoint','function breakpoint'].includes(state.reason));item.stack=await call('stack',token());const frame=item.stack.frames[0];assert.match(frame.name,/debugprobe_checkpoint/);
      item.iteration=await call('evaluate',{...token(),frame_id:frame.id,expression:'debug_iteration'});const iteration=debuggerInteger(item.iteration.result);assert.equal(iteration,mode==='condition'?4:mode==='hit_first'?1:3);
      item.visits=await call('evaluate',{...token(),frame_id:frame.id,expression:'debug_visits'});assert.equal(debuggerInteger(item.visits.result),iteration-1);
      item.old_stop_rejected=(await raw('stack',previous)).isError;assert(item.old_stop_rejected);
      await call('remove_breakpoint',{id:bp.id});owned.delete(bp.id);assert(manual.every(b=>vscode.debug.breakpoints.includes(b)));item.manual_breakpoints_preserved=true;item.outcome='passed';
     }
     // Collect exact adapter eligibility before implementing data/instruction
     // ownership. These observations are never reported as a comparator pass.
     if(!row.capability_observations){
      const stack=await call('stack',token()),frame=stack.frames[0];row.capability_observations={};
      if(item.capabilities.supportsDisassembleRequest&&frame.instructionPointerReference)row.capability_observations.disassembly=await call('disassemble',{...token(),memory_reference:frame.instructionPointerReference,count:8});
      if(item.capabilities.supportsDataBreakpoints){
       row.capability_observations.value=await call('evaluate',{...token(),frame_id:frame.id,expression:'debug_value'});
       try{row.capability_observations.data_info=await vscode.debug.activeDebugSession.customRequest('dataBreakpointInfo',{name:'debug_value',frameId:frame.id});}
       catch(e){row.capability_observations.data_info_error=String(e);}
      }
     }
     await call('control',{session_id:sessionId,action:'stop'});await until('breakpoint session end',()=>!vscode.debug.activeDebugSession);assert.equal(digest(await fs.readFile(program)),paired.firmware_sha256);await save();
    }finally{if(vscode.debug.activeDebugSession?.id===sessionId)await raw('control',{session_id:sessionId,action:'stop'});}
   }
   row.ok=row.cases.every(c=>['passed','unsupported'].includes(c.outcome));
  }
  if(['target','all'].includes(phase))await require('./board-target-breakpoints').run({fixture,program,tools,until,save,report,targets});
  if(['access','all'].includes(phase))await require('./board-data-access').run({fixture,program,source,tools,until,save,report,targets});
  if(['capacity','all'].includes(phase)){
   if(targets.includes('physical'))await require('./board-breakpoint-capacity').run({fixture,program,tools,until,save,report,targets});
   else{assert.notEqual(phase,'capacity','Comparator capacity requires the physical target');report.capacity_not_selected={reason:'Physical comparator capacity is outside the selected simulator target. No capacity pass is claimed.'};}
  }
  const after=await processes.pids(preserve);for(const old of before)assert(after.some(x=>x.ProcessId===old.ProcessId&&x.birth===old.birth));report.preserved_runtimes=after;
  report.ok=report.targets.every(r=>r.ok)&&(!report.target_breakpoints||report.target_breakpoints.ok)&&(!report.data_access||report.data_access.ok)&&(!report.comparator_capacity||report.comparator_capacity.ok);
 }catch(e){report.ok=false;report.error=String(e.stack);throw e;}
 finally{
  try{
   if(tools){for(const id of owned)await tools.call('workspace_debug_remove_breakpoint',{id});if(vscode.debug.activeDebugSession)await tools.call('workspace_debug_control',{session_id:vscode.debug.activeDebugSession.id,action:'stop'});
    const status=await tools.call('workspace_debug_status',{});assert(!status.isError,status.text);report.final_debug=JSON.parse(status.text);assert(!report.final_debug.active_session);assert.equal(report.final_debug.hardware_host.state,'idle');}
   if(fixtures.length)vscode.debug.removeBreakpoints(fixtures);tools?.dispose();tracker.dispose();if(api?.port())await vscode.commands.executeCommand('peripheralPretender.stop');report.cleanup_completed=true;
  }catch(e){report.ok=false;report.cleanup_error=String(e.stack);}
  report.finished_at=new Date().toISOString();await save();
 }
}
module.exports={run};

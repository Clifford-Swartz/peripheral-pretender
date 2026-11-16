/* Real comparator stops and native-list preservation, using the same fixture ELF. */
'use strict';
const assert=require('node:assert/strict'),vscode=require('vscode'),{debuggerInteger}=require('./hardware-values');
async function run({fixture,program,tools,until,save,report,targets}){
 const suite=report.target_breakpoints={scope:'Instruction and write-data breakpoint binding/hits with PP view commands and native DAP list fixtures',targets:[]};
 const raw=(name,args={})=>tools.call('workspace_debug_'+name,args),call=async(name,args={})=>{const r=await raw(name,args);assert(!r.isError,r.text);return JSON.parse(r.text);};
 for(const target of targets){
  const row={target,checks:{},eligibility_attempts:[]};suite.targets.push(row);report.current=target+'-target-breakpoints';await save();let state,sessionId;const owned=new Set();
  try{
   const launch=target==='simulator'?await call('start',{program,board:fixture.board,revision:fixture.silicon_revision}):await call('start_hardware',{program,device:fixture.device,tool:'PKOB nano',serial:fixture.serial,interface:'SWD',software_breakpoints:process.env.PP_BOARD_SOFTWARE_BREAKPOINTS==='1',symbol_load_strategy:process.env.PP_BOARD_SYMBOL_STRATEGY||undefined});assert(launch.started);sessionId=launch.active_session;
   state=(await call('wait',{session_id:sessionId,timeout_ms:10000})).current_stop;assert(state);
   const token=()=>({session_id:state.session_id,stop_id:state.stop_id}),frame=async()=>(await call('stack',token())).frames[0];
   const adapter=vscode.debug.activeDebugSession,session={customRequest:async(command,args)=>{let timer;try{return await Promise.race([adapter.customRequest(command,args),new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('Native adapter probe timed out: '+command)),10000);})]);}finally{if(timer)clearTimeout(timer);}}};row.capabilities=(await call('status')).sessions.find(s=>s.session_id===sessionId).capabilities;
   if(target==='physical')row.backend_fix=await until('reviewed backend correction attested',async()=>{const value=(await call('status')).hardware_host.backend_fix;return value?.status==='applied'?value:undefined;},10000);
   const managed=async id=>(await call('breakpoints')).target_breakpoints.find(b=>b.id===id&&b.session_id===sessionId);
   const native=async kind=>(await call('breakpoints')).native_target_breakpoints.filter(b=>b.session_id===sessionId&&b.kind===kind);
   const bound=async id=>{const value=await until('target breakpoint binding settled',async()=>{const value=await managed(id);row.pending_binding=value;await save();return value&&!value.binding.pending?value:undefined;});assert(value.binding.verified,JSON.stringify(value));return value;};
   if(row.capabilities.supportsInstructionBreakpoints!==true){row.instruction={outcome:'unsupported',detail:'Adapter does not advertise instruction breakpoints'};}
   else{
    const f=await frame(),location=await call('evaluate',{...token(),frame_id:f.id,expression:'&(debugprobe_checkpoint)'}),reference=location.memoryReference||'0x'+debuggerInteger(location.result).toString(16);
    row.disassembly=await call('disassemble',{...token(),memory_reference:reference,count:10});
    const instructions=row.disassembly.instructions.filter(i=>i.presentationHint!=='invalid'&&i.instruction),address=instructions[1]?.address,manualAddress=instructions[7]?.address;assert(address&&manualAddress&&address!==manualAddress);
    row.instruction={address,manual_address:manualAddress};
    const manual={instructionReference:manualAddress,offset:0};row.instruction.native_initial=await session.customRequest('setInstructionBreakpoints',{breakpoints:[manual]});assert.equal(row.instruction.native_initial.breakpoints.length,1);assert(row.instruction.native_initial.breakpoints[0].verified);
    row.instruction.empty_replacement_probe=[];
    for(let i=0;i<6;i++){
     const cleared=await session.customRequest('setInstructionBreakpoints',{breakpoints:[]}),readded=await session.customRequest('setInstructionBreakpoints',{breakpoints:[manual]});
     row.instruction.empty_replacement_probe.push({cleared,readded});await save();assert.equal(cleared.breakpoints.length,0);assert.equal(readded.breakpoints.length,1);assert(readded.breakpoints[0].verified);
    }
    const bp=await call('add_instruction_breakpoint',{...token(),instruction_reference:address});owned.add(bp.id);row.instruction.add=bp;await bound(bp.id);
    row.instruction.native_update=await session.customRequest('setInstructionBreakpoints',{breakpoints:[manual]});assert.equal(row.instruction.native_update.breakpoints.length,1,'Reply must exclude PP-owned entries');row.instruction.binding=await bound(bp.id);
    row.instruction.native_preserved=await native('instruction');assert.equal(row.instruction.native_preserved.length,1);assert.equal(row.instruction.native_preserved[0].instructionReference,manualAddress);
    const previous=token();await call('resume',previous);state=(await call('wait',{session_id:sessionId,after_stop_id:previous.stop_id,timeout_ms:10000})).current_stop;assert(state);row.instruction.stop=state;
    row.instruction.stack=await call('stack',token());assert.match(row.instruction.stack.frames[0].name,/debugprobe_checkpoint/);assert.equal(debuggerInteger(row.instruction.stack.frames[0].instructionPointerReference),debuggerInteger(address));assert(['breakpoint','instruction breakpoint'].includes(state.reason));assert((await raw('stack',previous)).isError);
    await vscode.commands.executeCommand('peripheralPretender.toggleTargetBreakpoint',await managed(bp.id));assert.equal((await managed(bp.id)).enabled,false);
    await vscode.commands.executeCommand('peripheralPretender.toggleTargetBreakpoint',await managed(bp.id));row.instruction.reenabled=await bound(bp.id);
    await vscode.commands.executeCommand('peripheralPretender.removeTargetBreakpoint',await managed(bp.id));assert(!await managed(bp.id));owned.delete(bp.id);
    row.instruction.native_after_pp_removal=await native('instruction');assert.equal(row.instruction.native_after_pp_removal.length,1);assert(row.instruction.native_after_pp_removal[0].binding.verified);
    assert.equal((await session.customRequest('setInstructionBreakpoints',{breakpoints:[]})).breakpoints.length,0);row.instruction.outcome='passed';row.checks.instruction_binding_hit_and_native_preservation=true;row.checks.pp_view_toggle_remove=true;await save();
   }
   if(row.capabilities.supportsDataBreakpoints!==true)row.data={outcome:'unsupported',detail:'Adapter does not advertise data breakpoints'};
   else{
    let info;
    const inspect=async()=>{
     const f=await frame();row.data_before=await call('evaluate',{...token(),frame_id:f.id,expression:'debug_value'});
     const direct=await raw('data_breakpoint_info',{...token(),frame_id:f.id,expression:'debug_value'});row.eligibility_attempts.push({method:'evaluated expression',...direct});
     if(!direct.isError){const value=JSON.parse(direct.text);if(value.supported)return value;}
     const scopes=await call('scopes',{...token(),frame_id:f.id});
     for(const scope of scopes.scopes.filter(s=>s.variablesReference&&!/register/i.test(s.name))){
      const variables=await call('variables',{...token(),variables_reference:scope.variablesReference,limit:100}),value=variables.variables.find(v=>v.name==='debug_value');
      if(value){const result=await raw('data_breakpoint_info',{...token(),variables_reference:scope.variablesReference,name:value.name});row.eligibility_attempts.push({method:'scope '+scope.name,...result});if(!result.isError&&JSON.parse(result.text).supported)return JSON.parse(result.text);}
     }
     // cppdbg requires a child property for dataBreakpointInfo. A bounded
     // one-element lvalue exposes the exact global RAM object without writes.
     const array=await raw('evaluate',{...token(),frame_id:f.id,expression:'*(unsigned int (*)[1])&(debug_value)'});row.eligibility_attempts.push({method:'one-element RAM lvalue',...array});
     if(!array.isError){const value=JSON.parse(array.text);if(value.variablesReference){const children=await call('variables',{...token(),variables_reference:value.variablesReference,limit:2});
      if(children.variables.length===1){const result=await raw('data_breakpoint_info',{...token(),variables_reference:value.variablesReference,name:children.variables[0].name});row.eligibility_attempts.push({method:'RAM lvalue child',...result});if(!result.isError&&JSON.parse(result.text).supported)return JSON.parse(result.text);}
     }}
    };
    info=await inspect();
    if(!info){row.data={outcome:'unsupported',detail:'Adapter advertised data breakpoints, but returned no usable ID for the inspected global or bounded RAM lvalue; see actual eligibility attempts. No comparator hit is claimed.'};}
    else if(!info.access_types.includes('write'))row.data={outcome:'unsupported',detail:'The adapter did not advertise write access for this RAM object',info};
    else{
     row.data={info,before:row.data_before};const manual={dataId:info.data_id,accessType:'write'};
     row.data.native_initial=await session.customRequest('setDataBreakpoints',{breakpoints:[manual]});assert.equal(row.data.native_initial.breakpoints.length,1);assert(row.data.native_initial.breakpoints[0].verified);
     let bp=await call('add_data_breakpoint',{...token(),data_id:info.data_id,access_type:'write'});owned.add(bp.id);row.data.add=bp;await bound(bp.id);
     row.data.native_update=await session.customRequest('setDataBreakpoints',{breakpoints:[]});assert.equal(row.data.native_update.breakpoints.length,0);row.data.binding=await bound(bp.id);
     const previous=token();await call('resume',previous);state=(await call('wait',{session_id:sessionId,after_stop_id:previous.stop_id,timeout_ms:10000})).current_stop;assert(state);row.data.stop=state;
     row.data.stack=await call('stack',token());assert.match(row.data.stack.frames[0].name,/debugprobe_checkpoint/);
     const ambiguous=target==='physical'&&state.reason==='entry';assert(ambiguous||['breakpoint','data breakpoint'].includes(state.reason));
     const f=await frame();row.data.iteration=await call('evaluate',{...token(),frame_id:f.id,expression:'debug_iteration'});row.data.after=await call('evaluate',{...token(),frame_id:f.id,expression:'debug_value'});
     assert.equal(debuggerInteger(row.data.iteration.result),1);assert.equal(debuggerInteger(row.data.before.result),0);assert.equal(debuggerInteger(row.data.after.result),0x50500001);assert((await raw('stack',previous)).isError);
     if(ambiguous){
      // This backend labels data halts "entry" with no hit IDs. Preserve that
      // defect explicitly and require an independent disabled-watch interval
      // plus a second, phase-specific write halt before accepting the watch.
      row.data.adapter_reason_diagnostic='MPLAB returned entry and no hit IDs for a data halt. This is not accepted as a watchpoint by description alone.';
      await call('remove_breakpoint',{...token(),id:bp.id});owned.delete(bp.id);
      const gate=await call('add_function_breakpoint',{function_name:'debugprobe_checkpoint'});
      try{
       await until('negative-control function binding',async()=>{const b=(await call('breakpoints')).breakpoints.find(b=>b.id===gate.id);return b?.bindings?.find(b=>b.session_id===sessionId&&b.verified&&!b.pending);});
       const prior=token();await call('resume',prior);state=(await call('wait',{session_id:sessionId,after_stop_id:prior.stop_id,timeout_ms:10000})).current_stop;assert(state);assert(['breakpoint','function breakpoint'].includes(state.reason));
       const f=await frame();row.data.disabled_watch_interval={stop:state,iteration:await call('evaluate',{...token(),frame_id:f.id,expression:'debug_iteration'}),value:await call('evaluate',{...token(),frame_id:f.id,expression:'debug_value'}),visits:await call('evaluate',{...token(),frame_id:f.id,expression:'debug_visits'})};
       assert.equal(debuggerInteger(row.data.disabled_watch_interval.iteration.result),2);assert.equal(debuggerInteger(row.data.disabled_watch_interval.value.result),0x50500001);assert.equal(debuggerInteger(row.data.disabled_watch_interval.visits.result),1);
      }finally{await call('remove_breakpoint',{id:gate.id});}
      const f=await frame();await call('evaluate',{...token(),frame_id:f.id,expression:'debug_value'});
      info=await call('data_breakpoint_info',{...token(),frame_id:f.id,expression:'debug_value'});assert(info.supported);assert.equal(info.data_id,row.data.info.data_id);
      bp=await call('add_data_breakpoint',{...token(),data_id:info.data_id,access_type:'write'});owned.add(bp.id);await bound(bp.id);
      const prior=token();await call('resume',prior);state=(await call('wait',{session_id:sessionId,after_stop_id:prior.stop_id,timeout_ms:10000})).current_stop;assert(state);
      const current=await frame();row.data.second_write_halt={stop:state,frame:current,iteration:await call('evaluate',{...token(),frame_id:current.id,expression:'debug_iteration'}),value:await call('evaluate',{...token(),frame_id:current.id,expression:'debug_value'})};
      assert.equal(debuggerInteger(row.data.second_write_halt.iteration.result),2);assert.equal(debuggerInteger(row.data.second_write_halt.value.result),0x50500002);assert.match(current.name,/debugprobe_checkpoint/);
      row.data.second_write_halt.memory=await call('read_memory',{...token(),memory_reference:row.data.second_write_halt.value.memoryReference||info.data_id,count:4});assert.equal(Buffer.from(row.data.second_write_halt.memory.data_base64,'base64').readUInt32LE(),0x50500002);
      row.checks.data_disabled_interval_and_second_write_halt=true;
     }
     // Reintroduce an identical native entry: one comparator, two owners.
     row.data.native_readded=await session.customRequest('setDataBreakpoints',{breakpoints:[manual]});assert.equal(row.data.native_readded.breakpoints.length,1);
     await call('remove_breakpoint',{...token(),id:bp.id});owned.delete(bp.id);row.data.native_after_pp_removal=await native('data');assert.equal(row.data.native_after_pp_removal.length,1);assert(row.data.native_after_pp_removal[0].binding.verified);
     assert.equal((await session.customRequest('setDataBreakpoints',{breakpoints:[]})).breakpoints.length,0);row.data.outcome='passed';row.checks.data_write_hit_and_native_preservation=true;
    }
   }
   await call('control',{session_id:sessionId,action:'stop'});await until('target breakpoint session end',()=>!vscode.debug.activeDebugSession);row.ok=[row.instruction,row.data].every(x=>['passed','unsupported'].includes(x.outcome));assert(row.ok);await save();
  }finally{
   if(vscode.debug.activeDebugSession?.id===sessionId){const current=(await call('status')).current_stop;if(current)for(const id of owned)await raw('remove_breakpoint',{...current,id});await raw('control',{session_id:sessionId,action:'stop'});}
  }
 }
 suite.ok=suite.targets.every(r=>r.ok);assert(suite.ok);await save();
}
module.exports={run};

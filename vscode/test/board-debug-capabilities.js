/* Fresh native function-breakpoint and reversible state-mutation acceptance. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),vscode=require('vscode');
const {debuggerInteger}=require('./hardware-values');
async function run({fixture,program,tools,until,save,report,targets}){
 const selection=process.env.PP_BOARD_DEBUG_CAPABILITIES;assert(['functions','writes','all'].includes(selection));
 const suite=report.debug_capabilities={scope:'Shared function breakpoints and controlled R12/RAM write-read-restore on the exact fixture',targets:[]};
 const descriptor=JSON.parse(await fs.readFile(path.resolve(__dirname,'../../devices',fixture.device.toLowerCase()+'.json'),'utf8'));
 const ram=descriptor.memory.find(m=>m.type==='ram'&&m.rw==='RW');assert(ram);
 const raw=(name,args={})=>tools.call('workspace_debug_'+name,args),call=async(name,args={})=>{const r=await raw(name,args);assert(!r.isError,r.text);return JSON.parse(r.text);};
 for(const target of targets){
  const row={target,checks:{}};suite.targets.push(row);report.current=target+'-capabilities';await save();let state,ownedBreakpoint;const fixtures=[];
  try{
   const launched=target==='simulator'?await call('start',{program,board:fixture.board,revision:fixture.silicon_revision}):await call('start_hardware',{program,device:fixture.device,tool:'PKOB nano',serial:fixture.serial,interface:'SWD'});
   assert(launched.started);row.session_id=launched.active_session;
   state=(await call('wait',{session_id:row.session_id,timeout_ms:10000})).current_stop;assert(state);
   const token=()=>({session_id:state.session_id,stop_id:state.stop_id});
   const frame=async()=>{const stack=await call('stack',token());assert(stack.frames.length);return stack.frames[0];};
   const register=async()=>{
    const current=await frame(),scopes=await call('scopes',{...token(),frame_id:current.id});
    async function scan(ref,depth){
     const value=await call('variables',{...token(),variables_reference:ref,limit:100});
     const found=value.variables.find(v=>/^r12$/i.test(v.name));if(found)return {reference:ref,...found,frame:current.id};
     if(depth)for(const child of value.variables.filter(v=>v.variablesReference).slice(0,5)){const result=await scan(child.variablesReference,depth-1);if(result)return result;}
    }
    for(const scope of scopes.scopes.filter(s=>/register/i.test(s.name)&&s.variablesReference)){const found=await scan(scope.variablesReference,1);if(found)return found;}
    throw Error('R12 was not exposed by the adapter register scopes');
   };
   if(selection==='writes'||selection==='all'){
    const original=await register(),old=debuggerInteger(original.value);assert(Number.isInteger(old));
    row.register_write={name:original.name,original:original.value};const marker=old===0xa5c31e07?0x5a3ce1f8:0xa5c31e07;
    try{
     row.register_write.request=await call('set_variable',{...token(),variables_reference:original.reference,name:original.name,value:'0x'+marker.toString(16)});await save();
     row.register_write.old_frame_rejected=(await raw('scopes',{...token(),frame_id:original.frame})).isError;assert(row.register_write.old_frame_rejected);
     row.register_write.readback=await register();assert.equal(debuggerInteger(row.register_write.readback.value),marker);
    }finally{
     const current=await register();if(debuggerInteger(current.value)!==old)row.register_write.restore=await call('set_variable',{...token(),variables_reference:current.reference,name:current.name,value:'0x'+old.toString(16)});
     row.register_write.restored=await register();assert.equal(debuggerInteger(row.register_write.restored.value),old);await save();
    }
    row.checks.set_variable_roundtrip=true;
    const current=await frame(),originalValue=await call('evaluate',{...token(),frame_id:current.id,expression:'boot_data'});
    const addressValue=originalValue.memoryReference?{result:originalValue.memoryReference,source:'adapter memoryReference'}:await call('evaluate',{...token(),frame_id:current.id,expression:'&(boot_data)'});
    const address=debuggerInteger(addressValue.result),before=debuggerInteger(originalValue.result);assert(Number.isInteger(address)&&address>=ram.base&&address+4<=ram.base+ram.size);assert.equal(before,0x12345678);
    const memory=()=>call('read_memory',{...token(),memory_reference:'0x'+address.toString(16),count:4});
    row.expression_write={expression:'boot_data',address:'0x'+address.toString(16),address_source:addressValue.source||'address expression',original:originalValue.result,before:await memory()};
    assert.equal(Buffer.from(row.expression_write.before.data_base64,'base64').readUInt32LE(),before);
    try{
     row.expression_write.request=await call('set_expression',{...token(),frame_id:current.id,expression:'boot_data',value:'0x5a3ce1f8'});await save();
     row.expression_write.readback=await memory();assert.equal(Buffer.from(row.expression_write.readback.data_base64,'base64').readUInt32LE(),0x5a3ce1f8);
     const refreshed=await frame();row.expression_write.evaluation=await call('evaluate',{...token(),frame_id:refreshed.id,expression:'boot_data'});assert.equal(debuggerInteger(row.expression_write.evaluation.result),0x5a3ce1f8);
    }finally{
     const refreshed=await frame();await call('evaluate',{...token(),frame_id:refreshed.id,expression:'boot_data'});
     row.expression_write.restore=await call('set_expression',{...token(),frame_id:refreshed.id,expression:'boot_data',value:'0x'+before.toString(16)});
     row.expression_write.restored=await memory();assert.equal(Buffer.from(row.expression_write.restored.data_base64,'base64').readUInt32LE(),before);await save();
    }
    row.checks.set_expression_roundtrip=true;
    if(target==='simulator'){
     const current=await frame(),array=await call('evaluate',{...token(),frame_id:current.id,expression:'*(unsigned int (*)[1])&boot_data'});assert(array.variablesReference);
     const children=await call('variables',{...token(),variables_reference:array.variablesReference});const child=children.variables.find(v=>debuggerInteger(v.value)===before);assert(child);
     row.ram_variable_write={expression:'*(unsigned int (*)[1])&boot_data',name:child.name,original:child.value};
     try{
      row.ram_variable_write.request=await call('set_variable',{...token(),variables_reference:array.variablesReference,name:child.name,value:'0xa5c31e07'});assert.equal(row.ram_variable_write.request.backend_request,'setVariable');
      row.ram_variable_write.readback=await memory();assert.equal(Buffer.from(row.ram_variable_write.readback.data_base64,'base64').readUInt32LE(),0xa5c31e07);
     }finally{
      const refreshed=await frame();await call('evaluate',{...token(),frame_id:refreshed.id,expression:'boot_data'});
      row.ram_variable_write.restore=await call('set_expression',{...token(),frame_id:refreshed.id,expression:'boot_data',value:'0x'+before.toString(16)});
      row.ram_variable_write.restored=await memory();assert.equal(Buffer.from(row.ram_variable_write.restored.data_base64,'base64').readUInt32LE(),before);await save();
     }
     row.checks.set_variable_ram_roundtrip=true;
    }
   }
   if(selection==='functions'||selection==='all'){
    assert(!vscode.debug.breakpoints.some(b=>b.enabled),'Native acceptance needs the isolated profile without enabled foreign breakpoints');
    const source=path.join(vscode.workspace.workspaceFolders[0].uri.fsPath,'tests','boardboot.c');
    fixtures.push(new vscode.SourceBreakpoint(new vscode.Location(vscode.Uri.file(source),new vscode.Position(0,0)),false),new vscode.FunctionBreakpoint('main',false));
    vscode.debug.addBreakpoints(fixtures);const baseline=vscode.debug.breakpoints.slice();row.preserved_manual_ids=baseline.map(b=>b.id);
    ownedBreakpoint=await call('add_function_breakpoint',{function_name:'boardboot_checkpoint'});
    row.function_binding=await until('function breakpoint verified',async()=>{const b=(await call('breakpoints')).breakpoints.find(b=>b.id===ownedBreakpoint.id);row.pending_binding=b;await save();return b?.bindings?.find(b=>b.session_id===state.session_id&&b.verified);});
    const previous=token();await call('resume',previous);
    const next=await call('wait',{session_id:state.session_id,after_stop_id:state.stop_id,timeout_ms:10000});assert(next.current_stop);state=next.current_stop;
    row.function_stop_reason=state.reason;assert(['breakpoint','function breakpoint'].includes(state.reason));row.function_stop=await call('stack',token());assert.match(row.function_stop.frames[0].name,/boardboot_checkpoint/);
    assert((await raw('stack',previous)).isError);await call('remove_breakpoint',{id:ownedBreakpoint.id});ownedBreakpoint=undefined;
    assert(baseline.every(b=>vscode.debug.breakpoints.includes(b)));row.checks.function_breakpoint_hit=true;row.checks.manual_breakpoints_preserved=true;
   }
   await call('control',{session_id:state.session_id,action:'stop'});await until('capability session end',()=>!vscode.debug.activeDebugSession);
   row.ok=true;await save();
  }finally{
   if(ownedBreakpoint)await raw('remove_breakpoint',{id:ownedBreakpoint.id});
   if(fixtures.length)vscode.debug.removeBreakpoints(fixtures);
   if(vscode.debug.activeDebugSession?.id===row.session_id)await raw('control',{session_id:row.session_id,action:'stop'});
  }
 }
 suite.ok=suite.targets.every(r=>r.ok);assert(suite.ok);await save();
}
module.exports={run};

/* CPU read and read/write watches, using the reviewed six-visit fixture ELF. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),crypto=require('node:crypto'),{promisify}=require('node:util'),execFile=promisify(require('node:child_process').execFile),{debuggerInteger}=require('./hardware-values');
async function run({fixture,program,source,tools,until,save,report,targets}){
 const suite=report.data_access={scope:'32-bit read/readWrite watch eligibility, write exclusion and distinct firmware read/write stops',targets:[]};
 const descriptor=JSON.parse(await fs.readFile(path.resolve(__dirname,'../../devices',fixture.device.toLowerCase()+'.json'),'utf8'));
 const dsu=descriptor.instances.find(i=>i.name==='DSU'),did=dsu&&descriptor.ips[dsu.ip].views.flatMap(v=>v.registers).find(r=>r.name==='DID');assert(did);
 const revisionMask=(~descriptor.core.dsu_did_mask)>>>0,revisionUnit=revisionMask&-revisionMask,expectedDid=((descriptor.core.dsu_did_signature&descriptor.core.dsu_did_mask)|fixture.silicon_revision*revisionUnit)>>>0;
 const prefix=fixture.build_command.find(a=>a.startsWith('CROSS=')).slice(6),addr2line=prefix+'addr2line'+(process.platform==='win32'?'.exe':'');
 const sourceLines=(await fs.readFile(source,'utf8')).split(/\r?\n/),readLine=sourceLines.findIndex(s=>s.includes('put_checked("value", debug_value'))+1;assert(readLine);
 const locate=async frame=>{const address=frame.instructionPointerReference;assert(/^0x[0-9a-f]+$/i.test(address));const {stdout}=await execFile(addr2line,['-e',program,'-f','-C','-i',address],{timeout:5000,windowsHide:true});const lines=stdout.trim().split(/\r?\n/);return {address,function:lines[0],source:lines[1],inlined:lines.slice(2),adapter_name:frame.name};};
 const raw=(name,args={})=>tools.call('workspace_debug_'+name,args),call=async(name,args={})=>{const r=await raw(name,args);assert(!r.isError,r.text);return JSON.parse(r.text);};
 for(const target of targets){
  const row={target,cases:[]};suite.targets.push(row);
  for(const scenario of [{access:'read',name:'debug_value'},{access:'readWrite',name:'debug_value'},{access:'write',name:'debug_visits'}]){
   const {access,name:watched}=scenario,item={access,name:watched,eligibility_attempts:[]};row.cases.push(item);report.current=target+'-watch-'+access+'-'+watched;await save();let state,sessionId,gate,watch,privateMi=false;
   try{
    const launched=target==='simulator'?await call('start',{program,board:fixture.board,revision:fixture.silicon_revision}):await call('start_hardware',{program,device:fixture.device,tool:'PKOB nano',serial:fixture.serial,interface:'SWD',software_breakpoints:process.env.PP_BOARD_SOFTWARE_BREAKPOINTS==='1',symbol_load_strategy:process.env.PP_BOARD_SYMBOL_STRATEGY||undefined});assert(launched.started);sessionId=launched.active_session;
    state=(await call('wait',{session_id:sessionId,timeout_ms:10000})).current_stop;assert(state);
    const token=()=>({session_id:state.session_id,stop_id:state.stop_id}),frame=async()=>(await call('stack',token())).frames[0];
    const value=async expression=>{const f=await frame();return call('evaluate',{...token(),frame_id:f.id,expression});};
    const inspect=async()=>({stack:await call('stack',token()),iteration:await value('debug_iteration'),value:await value('debug_value'),visits:await value('debug_visits')});
    const next=async()=>{const previous=token();await call('resume',previous);state=(await call('wait',{session_id:sessionId,after_stop_id:previous.stop_id,timeout_ms:10000})).current_stop;assert(state);assert((await raw('stack',previous)).isError);return state;};
    const binding=async id=>{const b=await until('watch binding settled',async()=>{const b=(await call('breakpoints')).target_breakpoints.find(b=>b.session_id===sessionId&&b.id===id);item.pending_binding=b;await save();return b&&!b.binding.pending?b:undefined;});assert(b.binding.verified,JSON.stringify(b));return b;};
    item.entry_stack=await call('stack',token());
    item.did=await call('read_memory',{...token(),memory_reference:'0x'+(dsu.base+did.offset).toString(16),count:4});assert.equal(Buffer.from(item.did.data_base64,'base64').readUInt32LE(),expectedDid);
    const current=(await call('status')).sessions.find(s=>s.session_id===sessionId);item.capabilities=current.capabilities;item.adapter_type=require('vscode').debug.activeDebugSession.type;item.adapter_selection=require('vscode').debug.activeDebugSession.configuration.ppTwin?.miAdapter;privateMi=item.adapter_type==='pp-twin-mi';if(target==='simulator'&&process.env.PP_REQUIRE_PRIVATE_MI==='1')assert(privateMi,'This acceptance run requires the private MI adapter');
    if(target==='physical')item.symbol_properties=(require('vscode').debug.activeDebugSession.configuration.properties);
    if(target==='physical')item.backend_fix=await until('backend fix receipt',async()=>{const fix=(await call('status')).hardware_host.backend_fix;return fix?.status==='applied'?fix:undefined;},10000);
    const nativeStatus=async action=>{
     if(target!=='physical'||process.env.PP_BOARD_DEBUG_STATUS_PROBE!=='1')return;
     const profile=launched.hardware_host?.diagnostics?.profile;assert(profile,'Explicit native status probe requires the isolated diagnostic profile');
     const nonce=crypto.randomBytes(16).toString('hex');await fs.writeFile(path.join(profile,'pp-debug-status.request'),nonce+' '+action);
     const result=await until('fresh owned controller status',async()=>{try{const d=JSON.parse(await fs.readFile(path.join(profile,'pp-debug-status.json'),'utf8'));return d.nonce===nonce?d:undefined;}catch{}},5000);
     assert.equal(result.pid,item.backend_fix.pid);item.last_native_status=result;await save();assert(result.result.ok,JSON.stringify(result));return result;
    };
    let captureCycle=0;
    const verifyNativeMatch=async halt=>{
     if(!halt.native_status)return;
     const regs=halt.native_status.result.registers;assert.equal(regs.DWT_CTRL.value>>>28,2);assert(regs.DFSR.value&4,'A fresh watch halt must set DWTTRAP after the explicit clear');
     let functions=[regs.FUNCTION0.value,regs.FUNCTION1.value];
     if(item.backend_fix.id==='mplab-debugger-fixes-5'){
      const capture=JSON.parse(await fs.readFile(path.join(launched.hardware_host.diagnostics.profile,'pp-watchpoint-cause.json'),'utf8'));assert.equal(capture.pid,item.backend_fix.pid);
      const event=capture.events.filter(e=>e.phase==='halt').at(-1);assert(event&&event.cycle>captureCycle&&event.at_ms<=halt.native_status.at_ms);captureCycle=event.cycle;assert.equal(event.dfsr,4);assert.equal(event.hits.length,1);halt.native_cause_capture=event;
      functions=event.slots.map(s=>s.function);assert([0,1].every(n=>(regs['FUNCTION'+n].value&(1<<24))===0),'Production capture must consume comparator matches before inspection');
     }
     const matches=[0,1].filter(n=>functions[n]&(1<<24));assert.equal(matches.length,1,'Single-watch fixture needs one matched comparator');
     halt.native_match={slot:matches[0],function:functions[matches[0]]&15};assert.equal(halt.native_match.function,{read:5,readWrite:7,write:6}[access]);
     if(halt.native_cause_capture){const slot=halt.native_cause_capture.slots[matches[0]];assert(halt.native_cause_capture.hits.includes(slot.uuid));assert.equal(slot.address,debuggerInteger(info.data_id));}
     halt.native_status_second_read=await nativeStatus('read');const again=halt.native_status_second_read.result.registers;
     assert(again.DFSR.value&4,'DFSR is sticky across a read');assert.equal(again['FUNCTION'+matches[0]].value&(1<<24),0,'Reading FUNCTION must consume its match flag');await save();
    };
    const verifyNativeIdentity=async halt=>{
     if(target!=='physical'&&!privateMi)return;
     halt.native_watch_binding=await binding(watch.id);assert.equal(halt.stop.reason,'data breakpoint');assert.deepEqual(halt.stop.hit_breakpoint_ids,[halt.native_watch_binding.binding.id],'Native halt must name the actual registered watchpoint');
    };
    item.entry_native_status=await nativeStatus('read');
    gate=await call('add_function_breakpoint',{function_name:'debugprobe_checkpoint'});
    await until('first-visit gate binding',async()=>{const bp=(await call('breakpoints')).breakpoints.find(b=>b.id===gate.id);return bp?.bindings?.find(b=>b.session_id===sessionId&&b.verified&&!b.pending);});
    await next();item.gate={stop:state,...await inspect()};assert.match(item.gate.stack.frames[0].name,/debugprobe_checkpoint/);assert.equal(debuggerInteger(item.gate.iteration.result),1);assert.equal(debuggerInteger(item.gate.value.result),0);assert.equal(debuggerInteger(item.gate.visits.result),0);
    await call('remove_breakpoint',{id:gate.id});gate=undefined;
    item.debug_fault_status_before=await raw('read_memory',{...token(),memory_reference:'0xe000ed30',count:4});
    const f=await frame();await call('evaluate',{...token(),frame_id:f.id,expression:watched});
    let infoResult=await raw('data_breakpoint_info',{...token(),frame_id:f.id,expression:watched});item.eligibility_attempts.push({method:'global expression',...infoResult});
    let info=!infoResult.isError?JSON.parse(infoResult.text):undefined;
    if(!info?.supported){
     const array=await call('evaluate',{...token(),frame_id:f.id,expression:'*(unsigned int (*)[1])&('+watched+')'});assert(array.variablesReference);
     const children=await call('variables',{...token(),variables_reference:array.variablesReference,limit:2});assert.equal(children.variables.length,1);
     infoResult=await raw('data_breakpoint_info',{...token(),variables_reference:array.variablesReference,name:children.variables[0].name});item.eligibility_attempts.push({method:'bounded RAM child',...infoResult});
     info=!infoResult.isError?JSON.parse(infoResult.text):undefined;
    }
    assert(info?.supported);item.info=info;
    if(!info.access_types.includes(access)){
     const before=await call('breakpoints'),result=await raw('add_data_breakpoint',{...token(),data_id:info.data_id,access_type:access});assert(result.isError);assert.match(result.text,/access_type/);
     assert.deepEqual((await call('breakpoints')).target_breakpoints,before.target_breakpoints);item.outcome='unsupported';item.rejection=result;await save();continue;
    }
    watch=await call('add_data_breakpoint',{...token(),data_id:info.data_id,access_type:access});item.binding=await binding(watch.id);
    item.cleared_native_status=await nativeStatus('clear-dfsr');
    if(item.cleared_native_status){assert.equal(item.cleared_native_status.result.registers.DFSR.value&31,0,'Transient debug status must read clear before the next run');assert(item.cleared_native_status.result.registers.DHCSR.value&(1<<17),'Controller must report a halted core');}
    await next();item.first={stop:state,native_status:await nativeStatus('read'),...await inspect()};await save();
    await verifyNativeIdentity(item.first);
    await verifyNativeMatch(item.first);
    const first=item.first;assert.equal(debuggerInteger(first.iteration.result),1);assert.equal(debuggerInteger(first.value.result),0x50500001);
    if(access==='read'){
     assert.equal(debuggerInteger(first.visits.result),1,'A read watch must ignore the earlier write and stop after the checkpoint has completed');first.elf_location=await locate(first.stack.frames[0]);assert.equal(first.elf_location.function,'main');assert(first.elf_location.source.endsWith('debugprobe.c:'+readLine));
     item.checks={read_ignored_write:true,read_halt_after_checkpoint:true};
    }else if(access==='readWrite'){
     assert.equal(debuggerInteger(first.visits.result),0);first.elf_location=await locate(first.stack.frames[0]);assert.equal(first.elf_location.function,'debugprobe_checkpoint');
     item.second_cleared_native_status=await nativeStatus('clear-dfsr');
     if(item.second_cleared_native_status)assert.equal(item.second_cleared_native_status.result.registers.DFSR.value&31,0);
     await next();item.second={stop:state,native_status:await nativeStatus('read'),...await inspect()};await save();
     await verifyNativeIdentity(item.second);
     await verifyNativeMatch(item.second);
     assert.equal(debuggerInteger(item.second.iteration.result),1);assert.equal(debuggerInteger(item.second.value.result),0x50500001);assert.equal(debuggerInteger(item.second.visits.result),1);item.second.elf_location=await locate(item.second.stack.frames[0]);assert.equal(item.second.elf_location.function,'main');assert(item.second.elf_location.source.endsWith('debugprobe.c:'+readLine));
     item.checks={write_halt_before_visit_count:true,read_halt_after_checkpoint:true,value_unchanged_between_write_and_read:true};
    }else{
     assert.equal(debuggerInteger(first.visits.result),1);first.elf_location=await locate(first.stack.frames[0]);assert.equal(first.elf_location.function,'debugprobe_checkpoint');
     item.checks={sram_base_write_watch:true,value_written_before_visit_count:true};
    }
    if(target==='physical'){
     item.checks.native_data_stop_identity=true;
     item.backend_fix_after=await until('DWARF correction attested',async()=>{const fix=(await call('status')).hardware_host.backend_fix;return fix?.classes?.['com/microchip/mplab/mdbcore/program/SubProgramInfo']?.status==='applied'?fix:undefined;},10000);
     for(const halt of [item.first,item.second].filter(Boolean)){
      assert.equal(halt.stack.frames[0].name,halt.elf_location.function,'The live adapter name must match independent ELF symbols after the DWARF correction');
      if(halt.elf_location.function==='main'){assert.equal(halt.stack.frames[0].line,readLine);assert(halt.stack.frames[0].source.path.endsWith('debugprobe.c'));}
     }
    }
    // Capture raw status only; do not invent a data-stop reason from a binding.
    item.debug_fault_status=await raw('read_memory',{...token(),memory_reference:'0xe000ed30',count:4});
    await call('remove_breakpoint',{...token(),id:watch.id});watch=undefined;
    if(privateMi&&access==='readWrite'){
     const session=require('vscode').debug.activeDebugSession;
     item.replacement={};
     const set=async mode=>{const result=await session.customRequest('setDataBreakpoints',{breakpoints:[{dataId:info.data_id,accessType:mode}]});assert.equal(result.breakpoints.length,1);assert(result.breakpoints[0].verified,JSON.stringify(result));return result;};
     const identity=(id)=>{assert.equal(state.reason,'data breakpoint');assert.deepEqual(state.hit_breakpoint_ids,[id]);};
     const read=item.replacement.read=await set('read');
     assert.notEqual(read.breakpoints[0].id,item.binding.binding.id,'A replaced registration must not reuse the removed PP watch ID');
     await next();item.replacement.read_stop={stop:state,...await inspect()};identity(read.breakpoints[0].id);
     assert.equal(debuggerInteger(item.replacement.read_stop.iteration.result),2);assert.equal(debuggerInteger(item.replacement.read_stop.visits.result),2,'Replacement read watch must exclude the earlier write');
     const both=item.replacement.read_write=await set('readWrite');assert.notEqual(both.breakpoints[0].id,read.breakpoints[0].id);
     for(const settings of [{condition:'debug_iteration == 6'},{hitCondition:'6'}]){
      await assert.rejects(session.customRequest('setDataBreakpoints',{breakpoints:[{dataId:info.data_id,accessType:'read',...settings}]}),/conditions|hit counts/i);
     }
     item.replacement.unsupported_settings_rejected=true;
     item.replacement.unsynchronized_resume=await raw('resume',token());assert(item.replacement.unsynchronized_resume.isError,'Rejected manual edits must block resume until a valid list is restored');
     item.replacement.restored=await set('readWrite');assert.equal(item.replacement.restored.breakpoints[0].id,both.breakpoints[0].id,'Rejected settings must preserve the actual adapter registration');
     await next();item.replacement.write_stop={stop:state,...await inspect()};identity(both.breakpoints[0].id);
     assert.equal(debuggerInteger(item.replacement.write_stop.iteration.result),3);assert.equal(debuggerInteger(item.replacement.write_stop.visits.result),2);
     await next();item.replacement.read_after_write={stop:state,...await inspect()};identity(both.breakpoints[0].id);
     assert.equal(debuggerInteger(item.replacement.read_after_write.iteration.result),3);assert.equal(debuggerInteger(item.replacement.read_after_write.visits.result),3);
     item.replacement.removed=await session.customRequest('setDataBreakpoints',{breakpoints:[]});assert.deepEqual(item.replacement.removed.breakpoints,[]);
     item.checks.mode_replacement_and_failed_settings_preserve_registration=true;await save();
    }
    if(item.cleared_native_status||privateMi){
     item.no_watch_clear=await nativeStatus('clear-dfsr');if(item.no_watch_clear)assert.equal(item.no_watch_clear.result.registers.DFSR.value&31,0);
     const previous=token();await call('resume',previous);await new Promise(resolve=>setTimeout(resolve,100));await call('control',{session_id:sessionId,action:'pause'});
     state=(await call('wait',{session_id:sessionId,after_stop_id:previous.stop_id,timeout_ms:10000})).current_stop;assert(state);
     item.no_watch_pause={stop:state,native_status:await nativeStatus('read')};await save();const regs=item.no_watch_pause.native_status?.result.registers;
     if(regs){assert.equal(regs.DFSR.value&4,0,'Manual pause with no watch must not inherit DWTTRAP');assert.equal(regs.FUNCTION0.value&(1<<24),0);assert.equal(regs.FUNCTION1.value&(1<<24),0);}
     assert.equal(state.reason,'pause');assert(!state.hit_breakpoint_ids?.length,'A manual pause must not carry old breakpoint IDs');
     item.checks.native_status_freshness_and_negative_pause=true;
    }
    item.outcome='passed';await save();
   }finally{
    if(gate)await raw('remove_breakpoint',{id:gate.id});
    if(watch){const current=(await call('status')).current_stop;if(current)await raw('remove_breakpoint',{...current,id:watch.id});}
    if(sessionId){await raw('control',{session_id:sessionId,action:'stop'});await until('data access session ended',async()=>!(await call('status')).active_session);}
   }
  }
  row.ok=row.cases.every(c=>['passed','unsupported'].includes(c.outcome));assert(row.ok);
 }
 suite.ok=suite.targets.every(r=>r.ok);assert(suite.ok);await save();
}
module.exports={run};

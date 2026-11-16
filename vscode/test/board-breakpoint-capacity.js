/* Reviewed physical Armv6 profile: four code and two separate data comparators. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),crypto=require('node:crypto'),vscode=require('vscode'),{debuggerInteger}=require('./hardware-values');
async function run({fixture,program,tools,until,save,report,targets}){
 assert.equal(fixture.device,'PIC32CM5164JH01048');assert.equal(fixture.silicon_revision,2);assert(targets.includes('physical'));
 const row=report.comparator_capacity={scope:'Exact C0/PKOB nano four instruction plus two data comparators, mixed binding identity and recovery after overflow',checks:{}};
 report.current='physical-comparator-capacity';await save();
 const raw=(name,args={})=>tools.call('workspace_debug_'+name,args),call=async(name,args={})=>{const r=await raw(name,args);assert(!r.isError,r.text);return JSON.parse(r.text);};
 let state,sessionId;const owned=new Set();
 try{
  const launched=await call('start_hardware',{program,device:fixture.device,tool:'PKOB nano',serial:fixture.serial,interface:'SWD',software_breakpoints:false,symbol_load_strategy:process.env.PP_BOARD_SYMBOL_STRATEGY||undefined});assert(launched.started);sessionId=launched.active_session;
  row.launch_host=launched.hardware_host;
  state=(await call('wait',{session_id:sessionId,timeout_ms:10000})).current_stop;assert(state);
  const token=()=>({session_id:state.session_id,stop_id:state.stop_id}),frame=async()=>(await call('stack',token())).frames[0];
  const evalAt=async expression=>call('evaluate',{...token(),frame_id:(await frame()).id,expression});
  const assertDataIdentity=async id=>{const binding=(await rows()).find(b=>b.id===id);assert(binding?.binding.verified);assert.equal(state.reason,'data breakpoint');assert.deepEqual(state.hit_breakpoint_ids,[binding.binding.id],'Data halt must identify the actual remaining watchpoint');return binding;};
  const rows=async()=>(await call('breakpoints')).target_breakpoints.filter(b=>b.session_id===sessionId);
  const add=async(name,args)=>{const result=await call(name,{...token(),...args});owned.add(result.id);return result;};
  const remove=async id=>{await call('remove_breakpoint',{...token(),id});owned.delete(id);};
  const settled=async id=>until('comparator binding settled',async()=>{const current=(await rows()).find(b=>b.id===id);return current&&!current.binding.pending?current:undefined;});
  const coherent=async()=>{const current=await rows();row.current_bindings=current;await save();assert(current.every(b=>b.binding.verified&&!b.binding.pending),JSON.stringify(current));const ids=current.map(b=>b.binding.id);assert.equal(new Set(ids).size,ids.length,'Each live DAP breakpoint needs a unique adapter ID across kinds');return current;};
  const nativeSnapshot=async()=>{
   const profile=row.launch_host?.diagnostics?.profile;if(!profile)return;
   const nonce=crypto.randomBytes(16).toString('hex');await fs.writeFile(path.join(profile,'pp-thread-dump.request'),nonce);
   const snapshot=await until('owned JVM state snapshot',async()=>{try{const d=JSON.parse(await fs.readFile(path.join(profile,'pp-thread-dump.json'),'utf8'));return d.nonce===nonce?d:undefined;}catch{}},3000);
   assert.equal(snapshot.pid,row.backend_fix.pid,'Diagnostic snapshot must belong to the attested backend JVM');return snapshot;
  };
  const next=async()=>{const prior=token();await call('resume',prior);state=(await call('wait',{session_id:sessionId,after_stop_id:prior.stop_id,timeout_ms:10000})).current_stop;
   if(!state){
    // Diagnostic adapter requests deliberately bypass the production stopped-
    // token guard only after acceptance has already failed. Read target state
    // before a manual pause can change it; none of these reads can make the
    // missing expected stop pass. An unsupported address stays explicit.
    const session=vscode.debug.activeDebugSession;
    const probe=async(command,args)=>{const result={command,arguments:args,start_ms:Date.now()};let timer;try{result.body=await Promise.race([session.customRequest(command,args),new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('Pre-pause probe timed out')),5000);})]);result.ok=true;}catch(e){result.ok=false;result.error=String(e);}finally{clearTimeout(timer);result.end_ms=Date.now();}return result;};
    const diagnostic=row.pre_pause_diagnostic={status:await call('status'),probes:[]};await save();
    try{diagnostic.native_threads=await nativeSnapshot();}catch(e){diagnostic.thread_snapshot_error=String(e);}await save();
    for(const address of ['0xe000edf0','0xe000ed30','0x20000000'])diagnostic.probes.push(await probe('readMemory',{memoryReference:address,count:address==='0x20000000'?12:4}));
    const frameId=row.value_stop?.stack.frames[0].id;
    if(frameId!==undefined)for(const expression of ['PC','DHCSR','$pc'])diagnostic.probes.push(await probe('evaluate',{expression,frameId,context:'watch'}));
    diagnostic.after_status=await call('status');await save();
    await call('control',{session_id:sessionId,action:'pause'});state=(await call('wait',{session_id:sessionId,after_stop_id:prior.stop_id,timeout_ms:5000})).current_stop;
    if(state){row.missed_halt_diagnostic={stop:state,stack:await call('stack',token()),visits:await evalAt('debug_visits'),iteration:await evalAt('debug_iteration'),dwt:await raw('read_memory',{...token(),memory_reference:'0xe0001020',count:32})};await save();}
    throw Error('Expected comparator halt was not observed; target state captured before diagnostic pause');
   }
   return state;};
  row.did=await call('read_memory',{...token(),memory_reference:'0x41002018',count:4});assert.equal(Buffer.from(row.did.data_base64,'base64').readUInt32LE(),0x11060202);
  row.backend_fix=await until('backend fix',async()=>{const fix=(await call('status')).hardware_host.backend_fix;return fix?.status==='applied'?fix:undefined;},10000);
  const location=await evalAt('&(debugprobe_checkpoint)'),start=location.memoryReference||'0x'+debuggerInteger(location.result).toString(16);
  row.disassembly=await call('disassemble',{...token(),memory_reference:start,count:8});const addresses=row.disassembly.instructions.slice(0,5).map(i=>i.address);assert.equal(addresses.length,5);
  row.code=[];
  for(const address of addresses.slice(0,4)){const b=await add('add_instruction_breakpoint',{instruction_reference:address});assert((await settled(b.id)).binding.verified);row.code.push(b);}
  await coherent();
  const overflow=await add('add_instruction_breakpoint',{instruction_reference:addresses[4]});row.code_overflow=await settled(overflow.id);assert.equal(row.code_overflow.binding.verified,false);assert.match(row.code_overflow.binding.message,/resource/i);
  assert((await raw('resume',token())).isError);await remove(overflow.id);await coherent();row.checks.four_code_and_overflow_recovery=true;
  const infos={};for(const name of ['debug_value','debug_visits','debug_iteration']){const f=await frame();await call('evaluate',{...token(),frame_id:f.id,expression:name});infos[name]=await call('data_breakpoint_info',{...token(),frame_id:f.id,expression:name});assert(infos[name].supported&&infos[name].access_types.includes('write'));}
  row.infos=infos;row.data=[];
  for(const name of ['debug_value','debug_visits']){const b=await add('add_data_breakpoint',{data_id:infos[name].data_id,access_type:'write'});assert((await settled(b.id)).binding.verified);row.data.push({name,...b});await coherent();}
  row.checks.mixed_ids_unique_and_verified=true;
  const third=await add('add_data_breakpoint',{data_id:infos.debug_iteration.data_id,access_type:'write'});row.data_overflow=await settled(third.id);assert.equal(row.data_overflow.binding.verified,false);assert.match(row.data_overflow.binding.message,/resource|maximum|breakpoint/i);assert((await raw('resume',token())).isError);await remove(third.id);await coherent();row.checks.two_data_and_overflow_recovery=true;
  await next();row.code_stop={stop:state,stack:await call('stack',token())};assert.equal(debuggerInteger(row.code_stop.stack.frames[0].instructionPointerReference),debuggerInteger(addresses[0]));
  for(const b of row.code)await remove(b.id);await coherent();
  await next();row.value_stop={stop:state,stack:await call('stack',token()),value:await evalAt('debug_value'),visits:await evalAt('debug_visits')};assert.equal(debuggerInteger(row.value_stop.value.result),0x50500001);assert.equal(debuggerInteger(row.value_stop.visits.result),0);
  row.value_stop.native_watch_binding=await assertDataIdentity(row.data[0].id);
  // Do not insert hardware inspection between this settled list update and
  // resume: an extra RPC can hide a backend programming/continue race. On a
  // missed stop, next() pauses and captures the diagnostic instead.
  await remove(row.data[0].id);await coherent();
  await next();row.visits_stop={stop:state,value:await evalAt('debug_value'),visits:await evalAt('debug_visits')};assert.equal(debuggerInteger(row.visits_stop.value.result),0x50500001);assert.equal(debuggerInteger(row.visits_stop.visits.result),1);
  row.visits_stop.native_watch_binding=await assertDataIdentity(row.data[1].id);
  row.following_visits=[];
  for(let expected=2;expected<=6;expected++){
   await next();const visit={stop:state,value:await evalAt('debug_value'),visits:await evalAt('debug_visits'),iteration:await evalAt('debug_iteration')};row.following_visits.push(visit);await save();
   if(debuggerInteger(visit.value.result)!==0x50500000+expected||debuggerInteger(visit.visits.result)!==expected||debuggerInteger(visit.iteration.result)!==expected){
    visit.mismatch_diagnostic={memory:await call('read_memory',{...token(),memory_reference:'0x20000000',count:12}),stack:await call('stack',token()),registers:{}};
    for(const expression of ['PC','R0','R1','R4'])visit.mismatch_diagnostic.registers[expression]=await raw('evaluate',{...token(),frame_id:(await frame()).id,expression});
    visit.mismatch_diagnostic.repeated_value=await evalAt('debug_value');await save();
   }
   assert.equal(debuggerInteger(visit.value.result),0x50500000+expected);assert.equal(debuggerInteger(visit.visits.result),expected);assert.equal(debuggerInteger(visit.iteration.result),expected);
   visit.native_watch_binding=await assertDataIdentity(row.data[1].id);
  }
  row.checks.six_visits_with_live_watch=true;
  await remove(row.data[1].id);assert.equal((await rows()).length,0);row.checks.mixed_stops_and_independent_removal=true;
  row.stopped_native_state=await nativeSnapshot();await save();
  row.restart_cycles=[];
  for(let round=1;round<=3;round++){
   const cycle={round,visits:[]};row.restart_cycles.push(cycle);report.current='physical-comparator-restart-cycle-'+round;await save();
   const prior=token();await call('control',{...prior,action:'restart'});state=(await call('wait',{session_id:sessionId,after_stop_id:prior.stop_id,timeout_ms:10000})).current_stop;assert(state);
   cycle.entry={stop:state,stack:await call('stack',token()),visits:await evalAt('debug_visits')};assert.match(cycle.entry.stack.frames[0].name,/main/);assert.equal(debuggerInteger(cycle.entry.visits.result),0);
   const f=await frame();const info=await call('data_breakpoint_info',{...token(),frame_id:f.id,expression:'debug_visits'});assert(info.supported&&info.access_types.includes('write'));
   const watch=await add('add_data_breakpoint',{data_id:info.data_id,access_type:'write'});assert((await settled(watch.id)).binding.verified);
   cycle.watch_id=watch.id;
   for(let expected=1;expected<=6;expected++){
    await next();const visit={stop:state,value:await evalAt('debug_value'),visits:await evalAt('debug_visits'),iteration:await evalAt('debug_iteration')};cycle.visits.push(visit);await save();
    if(debuggerInteger(visit.value.result)!==0x50500000+expected||debuggerInteger(visit.visits.result)!==expected||debuggerInteger(visit.iteration.result)!==expected){visit.mismatch_diagnostic={memory:await call('read_memory',{...token(),memory_reference:'0x20000000',count:12}),stack:await call('stack',token()),repeated_value:await evalAt('debug_value'),native_state:await nativeSnapshot()};await save();}
    assert.equal(debuggerInteger(visit.value.result),0x50500000+expected);assert.equal(debuggerInteger(visit.visits.result),expected);assert.equal(debuggerInteger(visit.iteration.result),expected);
    visit.native_watch_binding=await assertDataIdentity(watch.id);
   }
   if(round===3){
    const previous=token();await call('resume',previous);await new Promise(resolve=>setTimeout(resolve,100));await call('control',{session_id:sessionId,action:'pause'});
    state=(await call('wait',{session_id:sessionId,after_stop_id:previous.stop_id,timeout_ms:10000})).current_stop;assert(state);cycle.pause_with_watch={stop:state,visits:await evalAt('debug_visits')};await save();
    assert.equal(state.reason,'pause');assert(!state.hit_breakpoint_ids?.length,'A manual pause must not inherit the installed data watch identity');assert.equal(debuggerInteger(cycle.pause_with_watch.visits.result),6);row.checks.pause_with_live_watch_has_no_hit_ids=true;
   }
   await remove(watch.id);assert.equal((await rows()).length,0);cycle.ok=true;await save();
  }
  row.checks.three_restart_cycles=true;row.checks.actual_data_stop_ids=true;row.ok=true;await save();
 }finally{
  const current=(await call('status')).current_stop;if(current)for(const id of owned)await raw('remove_breakpoint',{...current,id});
  if(sessionId)await raw('control',{session_id:sessionId,action:'stop'});
 }
}
module.exports={run};

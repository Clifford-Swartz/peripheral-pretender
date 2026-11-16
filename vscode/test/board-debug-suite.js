/* Real shared DAP acceptance on the exact prepared board and Renode. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),crypto=require('node:crypto'),vscode=require('vscode');
const processes=require('./process-observation'),{WorkspaceTools}=require('../out/agent/workspace');
const sleep=ms=>new Promise(r=>setTimeout(r,ms)),digest=b=>crypto.createHash('sha256').update(b).digest('hex');
async function run(){
 const root=vscode.workspace.workspaceFolders[0].uri.fsPath,fixture=JSON.parse(await fs.readFile(path.join(root,'fixture.json'),'utf8'));
 assert.equal((await fs.readFile(path.resolve(root,'../PP-HARDWARE-FIXTURE'),'utf8')).trim(),'isolated firmware board acceptance');
 assert.equal(fixture.device,process.env.PP_HARDWARE_ALLOW_PROGRAM);assert.equal(fixture.serial,process.env.PP_HARDWARE_SERIAL);assert(fixture.workflows_included);
 const report={scope:'Paired boot plus production shared debugger acceptance',host_pid:process.pid,targets:[],gaps:[],events:[]};let tools,api;
 const save=()=>fs.writeFile(process.env.PP_HARDWARE_RESULT,JSON.stringify(report,null,2));
 const until=async(label,fn,ms=30000)=>{const end=Date.now()+ms;do{const value=await fn();if(value)return value;await sleep(100);}while(Date.now()<end);throw Error('Timed out: '+label);};
 const preserve=(process.env.PP_HARDWARE_PRESERVE_PIDS||'').split(',').filter(Boolean).map(Number),before=await processes.pids(preserve);assert.equal(before.length,preserve.length);
 const tracker=vscode.debug.registerDebugAdapterTrackerFactory('*',{createDebugAdapterTracker:s=>({onDidSendMessage:m=>{
  if(m.type==='response'&&(m.success===false||m.command==='evaluate')||m.type==='event'&&['stopped','terminated','output'].includes(m.event)){report.events.push({session:s.id,type:m.type,command:m.command,event:m.event,success:m.success,message:m.message,body:m.body});if(report.events.length>500)report.events.shift();}
 }})});
 try{
  const cfg=vscode.workspace.getConfiguration('peripheralPretender');await cfg.update('gdbPath','C:\\msys64\\ucrt64\\bin\\gdb-multiarch.exe',vscode.ConfigurationTarget.Global);
  tools=new WorkspaceTools();const call=async(name,args={})=>{const r=await tools.call('workspace_'+name,args);assert(!r.isError,r.text);return JSON.parse(r.text);};
  const resume=process.env.PP_PERIPHERAL_RESUME_REPORT?{resume_report:process.env.PP_PERIPHERAL_RESUME_REPORT}:{};
  report.current='paired-boot';await save();const plan=await call('firmware_suite_plan',{cases:['boardboot'],...resume});
  report.paired=await call('firmware_suite_verify',{cases:['boardboot'],plan_id:plan.plan_id,...resume});assert(report.paired.completed&&['passed','reused'].includes(report.paired.results[0].status));
  const paired=JSON.parse(await fs.readFile(report.paired.results[0].report_path,'utf8')),program=paired.programmed_file,bytes=await fs.readFile(program);assert.equal(digest(bytes),paired.firmware_sha256);
  const source=path.join(root,'tests','boardboot.c'),lines=(await fs.readFile(source,'utf8')).split(/\r?\n/),checkpoint=lines.findIndex(s=>s.includes('boot_bss = phase;'))+1,main=lines.findIndex(s=>s.includes('const uint32_t cause ='))+1;assert(checkpoint&&main);
  const chosen=process.env.PP_BOARD_DEBUG_TARGET||'both',targets=chosen==='both'?['simulator','physical']:[chosen];assert(targets.every(t=>['simulator','physical'].includes(t)));
  const ext=vscode.extensions.getExtension('cliffordswartz.peripheral-pretender');api=await ext.activate();
  // Exercise the production resolver with real engine work but no adapter yet.
  // Only this isolated host's HTTP listener and its direct children are observed.
  if(targets.includes('simulator')){
   await vscode.commands.executeCommand('peripheralPretender.open',fixture.board);
   const port=api.port();assert(port);const base=`http://127.0.0.1:${port}`;
   const engineListener=await processes.listeners(port);assert.equal(engineListener.length,1);
   const engineOwner=(await processes.pids([engineListener[0].OwningProcess]))[0];assert.equal(engineOwner.Name.toLowerCase(),'python.exe');
   const stress=report.launch_stress={engine_owner:engineOwner,checks:{}};report.current='launch-stress';await save();
   const early=crypto.randomBytes(16).toString('hex');
   const jsonPost=(route,data)=>fetch(base+route,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
   assert((await jsonPost('/api/debug/finish',{token:early,action:'stop',pending:true})).ok);
   assert.equal((await jsonPost('/api/debug/prepare',{token:early,board:fixture.board,port:3333,revision:fixture.silicon_revision,elf_sha256:paired.firmware_sha256})).status,409);stress.checks.cancel_overtakes_prepare=true;
   const originalFetch=global.fetch;
   try{
    for(const fault of ['pending-upload','lost-response']){
     const row={fault};stress[fault]=row;let uploadSeen=false,elapsedTicks=0;
     const prior=await processes.children(engineOwner.ProcessId),clock=setInterval(()=>elapsedTicks++,10);
     global.fetch=async(url,options)=>{
      const u=new URL(url);
      if(u.port===String(port)&&u.pathname==='/api/firmware'&&u.searchParams.has('debug_token')){
       row.ticket=u.searchParams.get('debug_token');uploadSeen=true;
       const result=await originalFetch(url,options);
       if(fault==='lost-response'&&result.ok){row.lost_receipt=(await result.clone().json()).debug;throw Error('Controlled native loss of debug upload response');}
       return result;
      }
      return originalFetch(url,options);
     };
     const launching=tools.call('workspace_debug_start',{program,board:fixture.board,revision:fixture.silicon_revision});
     try{
      if(fault==='pending-upload'){
       row.cancelled_processes=await until('new owned Renode before receipt',async()=>{
        if(!uploadSeen)return;const current=await processes.children(engineOwner.ProcessId);
        const fresh=current.filter(p=>p.Name.toLowerCase()==='renode.exe'&&!prior.some(old=>old.ProcessId===p.ProcessId&&old.birth===p.birth));return fresh.length?fresh:undefined;
       },45000);
       tools.stop();
      }
      row.result=await launching;assert(!vscode.debug.activeDebugSession);assert(row.result.isError||!JSON.parse(row.result.text).started);
      await until('cancelled debug run cleared',async()=>!(await (await originalFetch(base+'/api/state')).json()).debug);
      await until('owned failed-launch Renode gone',async()=>!(await processes.children(engineOwner.ProcessId)).some(p=>p.Name.toLowerCase()==='renode.exe'),30000);
      row.parent_event_loop_ticks=elapsedTicks;assert(elapsedTicks>0);assert(uploadSeen);stress.checks[fault]=true;
     }finally{clearInterval(clock);global.fetch=originalFetch;}
     await save();
    }
   }finally{global.fetch=originalFetch;}
  }
  for(const target of targets){
   const row={target,checks:{}};report.targets.push(row);report.current=target;await save();let state;
   const start=async()=>target==='simulator'?call('debug_start',{program,board:fixture.board,revision:fixture.silicon_revision}):call('debug_start_hardware',{program,device:fixture.device,tool:'PKOB nano',serial:fixture.serial,interface:'SWD'});
   const stopped=async(id,after=0)=>until(target+' stop',async()=>{const s=(await call('debug_status')).sessions.find(s=>s.session_id===id&&s.state==='stopped'&&s.stop_id>after);return s;});
   const token=()=>({session_id:state.session_id,stop_id:state.stop_id});
   const launch=await start();assert(launch.started);if(target==='simulator'&&process.env.PP_REQUIRE_PRIVATE_MI==='1')assert.equal(launch.sessions.find(s=>s.session_id===launch.active_session).adapter_type,'pp-twin-mi');row.launch=launch;if(target==='physical'){assert.equal(launch.hardware_host.process_guard.kind,'windows-job');assert(launch.hardware_host.process_guard.active);assert.equal(launch.hardware_host.process_guard.protocol,1);}state=await stopped(launch.active_session);
   if(target==='simulator'){
    assert.equal(state.engine,'renode');assert.equal(state.board,fixture.board);assert.equal(state.revision,fixture.silicon_revision);
    const config=vscode.debug.activeDebugSession.configuration.ppTwin;row.debug_binding=config;assert.equal(config.engine,'renode');
    const response=await fetch(`http://127.0.0.1:${config.serverPort}/api/state`),current=await response.json();assert.equal(current.debug.token,config.debugToken);row.listener=await processes.listeners(Number(current.debug.endpoint.split(':').at(-1)));assert(row.listener.length&&row.listener.every(x=>x.LocalAddress==='127.0.0.1'));
    row.listener_owner=await processes.pids(row.listener.map(p=>p.OwningProcess));assert(row.listener_owner.length&&row.listener_owner.every(p=>p.Name.toLowerCase()==='renode.exe'));
   }
   row.initial=await call('debug_stack',token());assert.match(row.initial.frames[0].name,/main/);row.checks.entry_main=true;
   row.snapshot=await call('debug_snapshot',{...token(),expressions:['failures']});assert(!row.snapshot.expressions[0].error);
   row.did=await call('debug_read_memory',{...token(),memory_reference:'0x41002018',count:4});assert.equal(Buffer.from(row.did.data_base64,'base64').readUInt32LE(),0x11060202);
   const ip=row.initial.frames[0].instructionPointerReference;assert(ip);row.memory=await call('debug_read_memory',{...token(),memory_reference:ip,count:8});assert.equal(row.memory.returned_bytes,8);
   row.disassembly=await call('debug_disassemble',{...token(),memory_reference:ip,count:4});assert(row.disassembly.instructions.some(i=>i.instruction&&i.presentationHint!=='invalid'));
   row.registers=[];const scopes=await call('debug_scopes',{...token(),frame_id:row.initial.frames[0].id});
   for(const scope of scopes.scopes){if(!scope.variablesReference)continue;const vars=await call('debug_variables',{...token(),variables_reference:scope.variablesReference,limit:40});row.registers.push({scope:scope.name,...vars});
    for(const v of vars.variables.filter(v=>v.variablesReference).slice(0,5))row.registers.push({scope:scope.name+'/'+v.name,...await call('debug_variables',{...token(),variables_reference:v.variablesReference,limit:40})});}
   assert(row.registers.some(r=>/register/i.test(r.scope)&&r.variables.some(v=>/^(r\d+|pc|sp|xpsr)$/i.test(v.name))));row.checks.inspection=true;
   const bp=await call('debug_add_breakpoint',{path:source,line:checkpoint});row.breakpoint_binding=await until('source breakpoint verified',async()=>{const b=(await call('debug_breakpoints')).breakpoints.find(b=>b.id===bp.id);row.pending_binding=b;await save();return b?.bindings?.find(x=>x.session_id===state.session_id&&x.verified);});
   const previous=token();await call('debug_resume',previous);state=await stopped(previous.session_id,previous.stop_id);assert.equal(state.reason,'breakpoint');
   row.breakpoint=await call('debug_stack',token());assert.match(row.breakpoint.frames[0].name,/boardboot_checkpoint/);await call('debug_remove_breakpoint',{id:bp.id});row.checks.source_breakpoint=true;
   const old=token();await call('debug_control',{...old,action:'stepIn',granularity:'instruction'});state=await stopped(old.session_id,old.stop_id);assert((await tools.call('workspace_debug_stack',old)).isError);
   row.step=await call('debug_stack',token());assert.notEqual(row.step.frames[0].instructionPointerReference,row.breakpoint.frames[0].instructionPointerReference);row.checks.instruction_step_stale_token=true;
   const manual=token();await vscode.debug.activeDebugSession.customRequest('stepIn',{threadId:state.thread_id,granularity:'instruction'});state=await stopped(manual.session_id,manual.stop_id);assert((await tools.call('workspace_debug_stack',manual)).isError);row.checks.manual_step=true;
   const next=token();await call('debug_control',{...next,action:'next'});state=await stopped(next.session_id,next.stop_id);row.checks.source_step=true;
   const resumed=token();await call('debug_resume',resumed);await sleep(200);await call('debug_control',{session_id:state.session_id,action:'pause'});state=await stopped(resumed.session_id,resumed.stop_id);row.checks.pause_resume=true;
   if(state.restart_supported){
    const mainBP=await call('debug_add_breakpoint',{path:source,line:main}),prior=token();row.restart_request=await call('debug_control',{...prior,action:'restart'});await save();state=await stopped(prior.session_id,prior.stop_id);row.restart=await call('debug_stack',token());assert.match(row.restart.frames[0].name,/main/);await call('debug_remove_breakpoint',{id:mainBP.id});row.checks.restart=true;
   }else report.gaps.push({target,feature:'restart',detail:'Adapter does not advertise restart support; a target reset bridge remains required.'});
   const ended=token();await call('debug_control',{session_id:state.session_id,action:'stop'});await until('session end',()=>!vscode.debug.activeDebugSession);
   if(target==='simulator'){
    await until('owned debug finish',async()=>{const s=await (await fetch(`http://127.0.0.1:${row.debug_binding.serverPort}/api/state`)).json();return !s.debug;});
    await until('owned Renode process closed',async()=>{const now=await processes.pids(row.listener_owner.map(p=>p.ProcessId));return !now.some(p=>row.listener_owner.some(old=>old.ProcessId===p.ProcessId&&old.birth===p.birth));});row.checks.owned_cleanup=true;
   }
   const reconnect=await start();assert(reconnect.started&&reconnect.active_session!==ended.session_id);state=await stopped(reconnect.active_session);assert((await tools.call('workspace_debug_stack',ended)).isError);row.reconnect=await call('debug_stack',token());row.checks.reconnect_session_identity=true;
   await call('debug_control',{session_id:state.session_id,action:'stop'});await until('reconnected session end',()=>!vscode.debug.activeDebugSession);
   assert.equal(digest(await fs.readFile(program)),paired.firmware_sha256);await save();
  }
  if(process.env.PP_BOARD_DEBUG_CAPABILITIES)await require('./board-debug-capabilities').run({fixture,program,tools,until,save,report,targets});
  if(process.env.PP_BOARD_SIMULATOR_RECOVERY)await require('./board-simulator-recovery').run({fixture,program,tools,until,save,report,preserved:before,api});
  if(process.env.PP_BOARD_DEBUG_RECOVERY)await require('./board-debug-recovery').run({fixture,program,tools,until,save,report,preserved:before});
  const after=await processes.pids(preserve);for(const old of before)assert(after.some(x=>x.ProcessId===old.ProcessId&&x.birth===old.birth));report.preserved_runtimes=after;
  report.ok=report.gaps.length===0;assert(report.ok,'Debugger acceptance retains explicit gaps');
 }catch(e){report.ok=false;report.error=String(e.stack);throw e;}
 finally{
  try{if(tools){const before=await tools.call('workspace_debug_status',{});if(!before.isError)report.debug_before_cleanup=JSON.parse(before.text);}}catch(error){report.pre_cleanup_status_error=String(error);}
  try{
   if(vscode.debug.activeDebugSession&&tools){const stopped=await tools.call('workspace_debug_control',{session_id:vscode.debug.activeDebugSession.id,action:'stop'});assert(!stopped.isError,stopped.text);}
   if(tools){const status=await tools.call('workspace_debug_status',{});assert(!status.isError,status.text);report.final_debug=JSON.parse(status.text);assert(!report.final_debug.active_session);assert.equal(report.final_debug.hardware_host.state,'idle');}
   tools?.dispose();tracker.dispose();if(api?.port())await vscode.commands.executeCommand('peripheralPretender.stop');report.cleanup_completed=true;
  }catch(e){report.ok=false;report.cleanup_error=String(e.stack);}
  report.finished_at=new Date().toISOString();await save();
 }
}
module.exports={run};

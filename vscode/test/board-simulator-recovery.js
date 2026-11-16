/* Real owned simulator/HTTP death; never target an adopted user engine. */
'use strict';
const assert=require('node:assert/strict'),cp=require('node:child_process'),fs=require('node:fs/promises'),path=require('node:path'),{promisify}=require('node:util'),vscode=require('vscode');
const processes=require('./process-observation');
async function killIdentity(identity){
 assert(Number.isInteger(identity.ProcessId)&&identity.ProcessId>0&&identity.ProcessId!==process.pid);
 assert(['python.exe','renode.exe'].includes(identity.Name.toLowerCase()));assert.match(identity.birth,/^[\d:T.Z+-]+$/);
 const script=`$p=Get-Process -Id ${identity.ProcessId} -ErrorAction Stop;if($p.StartTime.ToUniversalTime().ToString('o') -ne '${identity.birth}' -or ($p.ProcessName+'.exe') -ine '${identity.Name}'){throw 'Owned simulator identity changed'};$at=[DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds();$p.Kill();ConvertTo-Json -Compress -InputObject @{fault_epoch_ms=$at;pid=$p.Id;birth='${identity.birth}'}`;
 const result=await promisify(cp.execFile)('powershell.exe',['-NoProfile','-NonInteractive','-Command',script],{timeout:15000,windowsHide:true});return JSON.parse(result.stdout);
}
async function run({fixture,program,tools,until,save,report,preserved,api}){
 const selection=process.env.PP_BOARD_SIMULATOR_RECOVERY;assert(['renode','http','all'].includes(selection));
 const suite=report.simulator_recovery={checks:{},cases:[],scope:'Windows owned Renode/HTTP process loss during upload and real pending debugger reads'};
 const descriptor=JSON.parse(await fs.readFile(path.resolve(__dirname,'../../devices',fixture.device.toLowerCase()+'.json'),'utf8'));
 assert.equal(descriptor.device.name,fixture.device);const ram=descriptor.memory.find(m=>m.type==='ram'&&m.size>=4096);assert(ram);
 const raw=(name,args={})=>tools.call('workspace_debug_'+name,args),call=async(name,args={})=>{const value=await raw(name,args);assert(!value.isError,value.text);return JSON.parse(value.text);};
 const start=()=>call('start',{program,board:fixture.board,revision:fixture.silicon_revision});
 const open=async()=>{await vscode.commands.executeCommand('peripheralPretender.open',fixture.board);assert(api.port());return api.port();};
 const owner=async port=>{
  const listeners=await processes.listeners(port);assert.equal(listeners.length,1);const parent=(await processes.parentedPids([listeners[0].OwningProcess]))[0];assert.equal(parent.Name.toLowerCase(),'python.exe');assert.equal(parent.ParentProcessId,process.pid,'Only this native host may own the fault engine');
  const state=await (await fetch(`http://127.0.0.1:${port}/api/state`)).json();assert(state.process_guard.active&&state.process_guard.kind==='windows-job'&&state.process_guard.owner_pid===parent.ProcessId);return parent;
 };
 const gone=identities=>until('owned simulator process exit',async()=>{const now=await processes.pids(identities.map(p=>p.ProcessId));return !now.some(p=>identities.some(old=>old.ProcessId===p.ProcessId&&old.birth===p.birth));},30000);
 const preserve=async()=>{const now=await processes.pids(preserved.map(p=>p.ProcessId));for(const old of preserved)assert(now.some(p=>p.ProcessId===old.ProcessId&&p.birth===old.birth));};
 const halt=async id=>{const value=await call('wait',{session_id:id,timeout_ms:10000});assert(value.current_stop);return value.current_stop;};
 const stop=async id=>{await call('control',{session_id:id,action:'stop'});await until('debug session end',()=>!vscode.debug.activeDebugSession);};
 for(const fault of ['renode','http'].filter(f=>selection==='all'||selection===f)){
  for(const phase of ['launch','debug']){
   const row={fault,phase};suite.cases.push(row);report.current=`simulator-${fault}-${phase}`;await save();
   const port=await open(),parent=await owner(port),prior=await processes.children(parent.ProcessId);row.http_owner=parent;row.port=port;
   let ticks=0;const clock=setInterval(()=>ticks++,10);let tracker;
   try{
    if(phase==='launch'){
     let completed=false;
     const launching=raw('start',{program,board:fixture.board,revision:fixture.silicon_revision}).finally(()=>completed=true);
     const children=await until('new owned Renode during upload',async()=>{
      const fresh=(await processes.children(parent.ProcessId)).filter(p=>p.Name.toLowerCase()==='renode.exe'&&!prior.some(old=>old.ProcessId===p.ProcessId&&old.birth===p.birth));return fresh.length?fresh:undefined;
     },45000);
     assert(!completed,'Launch finished before fault injection');row.owned_children=children;row.launch_pending_at_injection=true;await save();
     row.fault_receipt=await killIdentity(fault==='http'?parent:children[0]);
     row.launch_result=await launching;assert(row.launch_result.isError||!JSON.parse(row.launch_result.text).started);assert(!vscode.debug.activeDebugSession);
     await gone(fault==='http'?[parent,...children]:children);
     if(fault==='renode')await until('failed launch debug ticket cleared',async()=>!(await (await fetch(`http://127.0.0.1:${port}/api/state`)).json()).debug);
    }else{
     let id;const requests=new Map();row.requests=[];
     tracker=vscode.debug.registerDebugAdapterTrackerFactory('*',{createDebugAdapterTracker:s=>({
      onWillReceiveMessage:m=>{if(s.id===id&&m.type==='request'&&m.command==='readMemory'){const request={seq:m.seq,start_ms:Date.now()};requests.set(m.seq,request);row.requests.push(request);}},
      onDidSendMessage:m=>{if(s.id===id&&m.type==='response'&&requests.has(m.request_seq))Object.assign(requests.get(m.request_seq),{end_ms:Date.now(),success:m.success});}
     })});
     const started=await start();assert(started.started);id=started.active_session;const stopped=await halt(id);row.old_stop=stopped;
     const config=vscode.debug.activeDebugSession.configuration.ppTwin;row.debug_binding=config;assert.equal(config.serverPort,port);
     const state=await (await fetch(`http://127.0.0.1:${port}/api/state`)).json();assert.equal(state.debug.token,config.debugToken);
     const listeners=await processes.listeners(Number(state.debug.endpoint.split(':').at(-1))),children=await processes.parentedPids(listeners.map(p=>p.OwningProcess));
     assert.equal(children.length,1);assert.equal(children[0].Name.toLowerCase(),'renode.exe');assert.equal(children[0].ParentProcessId,parent.ProcessId);row.owned_children=children;
     const reads=Promise.all(Array.from({length:256},(_,i)=>raw('read_memory',{...stopped,memory_reference:'0x'+ram.base.toString(16),offset:(i%Math.min(16,Math.floor(ram.size/4096)))*4096,count:4096})));
     await until('actual simulator DAP read dispatch',()=>row.requests.length>0);await save();
     row.fault_receipt=await killIdentity(fault==='http'?parent:children[0]);await save();
     row.read_errors=(await reads).filter(r=>r.isError).map(r=>r.text);assert(row.read_errors.length>0);
     row.pending_at_fault=row.requests.filter(r=>r.start_ms<=row.fault_receipt.fault_epoch_ms&&(!r.end_ms||r.end_ms>=row.fault_receipt.fault_epoch_ms)).length;assert(row.pending_at_fault>0,'Fault missed all pending DAP requests');
     await until('lost simulator session ends',()=>!vscode.debug.activeDebugSession);assert((await raw('snapshot',stopped)).isError);
     await gone(fault==='http'?[parent,...children]:children);
     if(fault==='renode'){
      const current=await (await fetch(`http://127.0.0.1:${port}/api/state`)).json();assert(!current.debug);assert(!(await processes.children(parent.ProcessId)).some(p=>p.Name.toLowerCase()==='renode.exe'),'Unexpected detach restart after process loss');
      assert.equal((await fetch(`http://127.0.0.1:${port}/api/debug/finish`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token:config.debugToken})})).status,409);
     }
    }
    if(fault==='http')await until('owned HTTP exit observed by extension',()=>api.port()!==port);
    await preserve();row.parent_event_loop_ticks=ticks;assert(ticks>0);
    const recovered=await start();assert(recovered.started);const fresh=await halt(recovered.active_session);row.recovery={session_id:fresh.session_id,port:api.port(),did:await call('read_memory',{...fresh,memory_reference:'0x41002018',count:4})};
    assert.equal(Buffer.from(row.recovery.did.data_base64,'base64').readUInt32LE(),0x11060202);if(row.old_stop){assert.notEqual(fresh.session_id,row.old_stop.session_id);assert((await raw('snapshot',row.old_stop)).isError);}
    await stop(fresh.session_id);suite.checks[`${fault}-${phase}`]=true;
   }finally{clearInterval(clock);tracker?.dispose();}
   await save();
  }
 }
 await preserve();suite.ok=Object.values(suite.checks).every(Boolean);assert(suite.ok);await save();
}
module.exports={run};

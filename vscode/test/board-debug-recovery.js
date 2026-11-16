/* Native physical cancellation and fault acceptance on an exact board fixture. */
'use strict';
const assert=require('node:assert/strict'),cp=require('node:child_process'),fs=require('node:fs/promises'),os=require('node:os'),path=require('node:path'),{promisify}=require('node:util'),vscode=require('vscode');
const processes=require('./process-observation');
async function killOwned(host,fault){
 assert.equal(host.state,'connected');assert(Number.isInteger(host.worker_pid)&&host.worker_pid!==process.pid);assert.match(host.worker_birth,/^\d+$/);
 assert(['backend','worker','supervisor'].includes(fault));
 const guard=host.process_guard;assert(guard?.active&&guard.kind==='windows-job');assert(Array.isArray(guard.members));
 const members=guard.members;assert(members.some(p=>p.pid===host.worker_pid&&p.birth===host.worker_birth));
 for(const p of members){assert(Number.isInteger(p.pid)&&p.pid>0);assert(/^\d{17,20}$/.test(p.birth));assert(typeof p.name==='string');}
 const history=JSON.stringify(members).replace(/'/g,"''");
 const backendRoot=(path.join(os.homedir(),'.mplab','app-finder','apps','mplab_backend')+path.sep).replace(/'/g,"''");
 const pythonRoot=(path.resolve(__dirname,'../engine/python')+path.sep).replace(/'/g,"''");
 assert(Number.isInteger(guard.supervisor_pid)&&guard.supervisor_pid>0);assert(/^\d{17,20}$/.test(guard.supervisor_birth));
 const script=`$ErrorActionPreference='Stop';$history=ConvertFrom-Json '${history}';$owned=@();foreach($old in $history){$p=Get-Process -Id $old.pid -ErrorAction SilentlyContinue;if($p -and $p.StartTime.ToUniversalTime().Ticks.ToString() -eq $old.birth -and ($p.ProcessName+'.exe') -ieq $old.name){$owned+=[PSCustomObject]@{Name=$old.name;ProcessId=$p.Id;birth=$p.StartTime.ToUniversalTime().ToString('o');ticks=$old.birth}}};$worker=@($owned|Where-Object {$_.ProcessId -eq ${host.worker_pid} -and $_.ticks -eq '${host.worker_birth}'});if($worker.Count -ne 1){throw 'Exact owned worker not identified'};$backend=@($owned|Where-Object {$_.Name -eq 'mplab_backend64.exe' -and (Get-Process -Id $_.ProcessId).MainModule.FileName.StartsWith('${backendRoot}',[System.StringComparison]::OrdinalIgnoreCase)});if($backend.Count -ne 1){throw 'Exact job-owned backend not identified'};$supervisor=Get-Process -Id ${guard.supervisor_pid};if($supervisor.StartTime.ToUniversalTime().Ticks.ToString() -ne '${guard.supervisor_birth}' -or !$supervisor.MainModule.FileName.StartsWith('${pythonRoot}',[System.StringComparison]::OrdinalIgnoreCase)){throw 'Hardware supervisor identity changed'};$owned+=[PSCustomObject]@{Name=($supervisor.ProcessName+'.exe');ProcessId=$supervisor.Id;birth=$supervisor.StartTime.ToUniversalTime().ToString('o');ticks='${guard.supervisor_birth}'};$chosen=${fault==='worker'?'$worker[0]':fault==='backend'?'$backend[0]':'$owned[-1]'};$target=Get-Process -Id $chosen.ProcessId;if($target.StartTime.ToUniversalTime().Ticks.ToString() -ne $chosen.ticks -or ($target.ProcessName+'.exe') -ine $chosen.Name){throw 'Fault target identity changed'};$at=[DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds();$target.Kill();ConvertTo-Json -Depth 4 -Compress -InputObject @{fault_epoch_ms=$at;target_pid=$target.Id;owned=$owned;ownership='kernel-job-and-exact-kernel-birth'}`;
 const result=await promisify(cp.execFile)('powershell.exe',['-NoProfile','-NonInteractive','-Command',script],{timeout:15000,windowsHide:true});
 return JSON.parse(result.stdout);
}
async function run({fixture,program,tools,until,save,report,preserved}){
 const selection=process.env.PP_BOARD_DEBUG_RECOVERY;assert(['launch','backend','worker','supervisor','all'].includes(selection));
 assert.equal(fixture.device,process.env.PP_HARDWARE_ALLOW_PROGRAM);assert.equal(fixture.serial,process.env.PP_HARDWARE_SERIAL);
 const suite=report.physical_recovery={checks:{},cases:[],scope:'Exact-board launch cancellation and owned process loss with pending read-only SRAM requests'};
 const descriptor=JSON.parse(await fs.readFile(path.resolve(__dirname,'../../devices',fixture.device.toLowerCase()+'.json'),'utf8'));
 assert.equal(descriptor.device.name,fixture.device);
 const ram=descriptor.memory.find(m=>m.type==='ram'&&m.rw==='RW'&&m.size>=4096);assert(ram);
 suite.read_region={base:ram.base,size:ram.size,count:4096};
 const raw=(name,args={})=>tools.call('workspace_debug_'+name,args),call=async(name,args={})=>{const r=await raw(name,args);assert(!r.isError,r.text);return JSON.parse(r.text);};
 const launch={program,device:fixture.device,tool:'PKOB nano',serial:fixture.serial,interface:'SWD'};
 const status=()=>call('status'),start=()=>call('start_hardware',launch);
 const idle=()=>until('physical worker released',async()=>{const s=await status();if(s.hardware_host.state==='blocked'){report.blocked_hardware_host=s.hardware_host;await save();assert.fail(s.hardware_host.last_error||'Hardware cleanup blocked');}if(!s.active_session&&['idle','lost'].includes(s.hardware_host.state)){assert.equal(s.hardware_host.process_guard.kind,'windows-job');assert(s.hardware_host.process_guard.stopped);assert.equal(s.hardware_host.process_guard.observed_processes,0);assert(s.hardware_host.process_guard.cleanup_verified_by);return s;}},30000);
 const preserve=async()=>{const now=await processes.pids(preserved.map(p=>p.ProcessId));for(const old of preserved)assert(now.some(p=>p.ProcessId===old.ProcessId&&p.birth===old.birth));};
 const fresh=async previous=>{
  const launched=await start();assert(launched.started);assert(launched.hardware_host.generation>previous);
  const stop=(await call('wait',{session_id:launched.active_session,timeout_ms:10000})).current_stop;assert(stop);
  const did=await call('read_memory',{...stop,memory_reference:'0x41002018',count:4});
  const expected=report.targets.find(t=>t.target==='physical').did;assert.equal(did.data_base64,expected.data_base64);
  return {launched,stop,did};
 };
 const stop=async id=>{await call('control',{session_id:id,action:'stop'});await idle();};
 if(selection==='launch'||selection==='all'){
  for(const phase of ['worker-preparation','dap-launch']){
   const row={phase};suite.cases.push(row);report.current='physical-cancel-'+phase;await save();
   let launching=true,ticks=0;const clock=setInterval(()=>ticks++,10);
   let tracker;
   if(phase==='dap-launch')tracker=vscode.debug.registerDebugAdapterTrackerFactory('pp-hardware',{createDebugAdapterTracker:s=>({onWillReceiveMessage:m=>{
    if(launching&&m.type==='request'&&m.command==='launch'&&!row.cancel_requested){row.observed_launch={session_id:s.id,sequence:m.seq,epoch_ms:Date.now()};row.cancel_requested=true;tools.stop();}
   }})});
   const pending=raw('start_hardware',launch).finally(()=>launching=false);
   try{
    if(phase==='worker-preparation'){
     row.observed_host=await until('worker starting before configuration ready',async()=>{const s=(await status()).hardware_host;return s.state==='starting'&&s.worker_pid&&s;},45000);
     row.cancel_requested=true;tools.stop();
    }
    row.result=await pending;assert(row.cancel_requested);assert(row.result.isError||!JSON.parse(row.result.text).started);
    row.after_cancel=await idle();row.parent_event_loop_ticks=ticks;assert(ticks>0);await preserve();
    row.recovery=await fresh(row.after_cancel.hardware_host.generation);await stop(row.recovery.stop.session_id);
    suite.checks[phase]=true;
   }finally{clearInterval(clock);tracker?.dispose();}
   await save();
  }
 }
 for(const fault of ['backend','worker','supervisor'].filter(f=>selection==='all'||selection===f)){
  const row={fault,requests:[]};suite.cases.push(row);report.current='physical-fault-'+fault;await save();
  const observed=new Map();
  let activeId;
  const liveTracker=vscode.debug.registerDebugAdapterTrackerFactory('pp-hardware',{createDebugAdapterTracker:s=>({
   onWillReceiveMessage:m=>{if(s.id===activeId&&m.type==='request'&&m.command==='readMemory'){const request={seq:m.seq,start_ms:Date.now()};observed.set(m.seq,request);row.requests.push(request);}},
   onDidSendMessage:m=>{if(s.id===activeId&&m.type==='response'&&observed.has(m.request_seq))Object.assign(observed.get(m.request_seq),{end_ms:Date.now(),success:m.success});}
  })});
  let timer;
  try{
   const ready=await start();assert(ready.started);activeId=ready.active_session;row.host=ready.hardware_host;
   const stopped=(await call('wait',{session_id:activeId,timeout_ms:10000})).current_stop;assert(stopped);row.old_stop=stopped;
   await save();
   let ticks=0;timer=setInterval(()=>ticks++,10);
   // Bounded reads only: repeat scans inside the exact descriptor's RAM. The
   // fault receipt must intersect an observed DAP request interval.
   const reads=Array.from({length:64},(_,i)=>raw('read_memory',{...stopped,memory_reference:'0x'+ram.base.toString(16),offset:(i%Math.min(16,Math.floor(ram.size/4096)))*4096,count:4096}));
   const settled=Promise.all(reads);
   await until('actual DAP reads dispatched',()=>row.requests.length>0);
   await save();
   row.fault_receipt=await killOwned(row.host,fault);
   await save();
   row.read_results=(await settled).map(r=>({isError:r.isError,error:r.isError?r.text:undefined}));
   row.pending_at_fault=row.requests.filter(r=>r.start_ms<=row.fault_receipt.fault_epoch_ms&&(!r.end_ms||r.end_ms>=row.fault_receipt.fault_epoch_ms)).length;
   assert(row.pending_at_fault>0,'Fault did not overlap an observed debugger read request');assert(row.read_results.some(r=>r.isError));
   row.after_fault=await idle();assert((await raw('snapshot',stopped)).isError);assert(ticks>0);row.parent_event_loop_ticks=ticks;
   await until('owned fault tree gone',async()=>{const current=await processes.pids(row.fault_receipt.owned.map(p=>p.ProcessId));return !current.some(p=>row.fault_receipt.owned.some(old=>old.ProcessId===p.ProcessId&&old.birth===p.birth));});
   await preserve();row.recovery=await fresh(row.host.generation);assert.notEqual(row.recovery.launched.hardware_host.worker_pid,row.host.worker_pid);
   assert((await raw('snapshot',stopped)).isError);await stop(row.recovery.stop.session_id);suite.checks[fault]=true;
  }finally{if(timer)clearInterval(timer);liveTracker.dispose();}
  await save();
 }
 await preserve();suite.ok=Object.values(suite.checks).every(Boolean);assert(suite.ok);await save();
}
module.exports={run};

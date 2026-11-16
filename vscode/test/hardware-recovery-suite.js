/* Physical fault/recovery acceptance; only the current test host's backend is killed. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),os=require('node:os'),cp=require('node:child_process'),{promisify}=require('node:util'),vscode=require('vscode');
const {WorkspaceTools}=require('../out/agent/workspace');
const {debuggerInteger}=require('./hardware-values');
async function run(){
 assert.equal(process.env.PP_HARDWARE_ALLOW_PROGRAM,'AVR64EA48');assert(process.env.PP_HARDWARE_SERIAL);assert(process.env.PP_HARDWARE_RESULT);
 const root=vscode.workspace.workspaceFolders[0].uri.fsPath;
 assert.equal((await fs.readFile(path.resolve(root,'../PP-HARDWARE-FIXTURE'),'utf8')).trim(),'isolated AVR hardware AI acceptance');
 const report={checks:{},expected_errors:[]};let tools;
 const persist=()=>fs.writeFile(process.env.PP_HARDWARE_RESULT,JSON.stringify(report,null,2));
 const until=async(label,fn,ms=20000)=>{const end=Date.now()+ms;while(Date.now()<end){const value=await fn();if(value)return value;await new Promise(r=>setTimeout(r,50));}throw new Error('Timeout: '+label);};
 try{
  await vscode.workspace.getConfiguration('peripheralPretender').update('watch',false,vscode.ConfigurationTarget.Global);
  tools=new WorkspaceTools();
  const raw=(name,args={})=>tools.call('workspace_debug_'+name,args);
  async function call(name,args={}){const result=await raw(name,args);assert(!result.isError,result.text);return JSON.parse(result.text);}
  async function rejected(name,args,pattern){const value=await raw(name,args);assert(value.isError&&pattern.test(value.text),value.text);report.expected_errors.push({name,error:value.text});}
  const launch={program:path.join(root,'acceptance.elf'),device:'AVR64EA48',tool:'PKOB nano',serial:process.env.PP_HARDWARE_SERIAL,interface:'UPDI'};
  const bad=path.join(root,'invalid.elf');await fs.writeFile(bad,'not an ELF');
  await rejected('start_hardware',{...launch,program:bad},/ELF/);report.checks.invalid_image_refused=true;
  if(process.env.PP_HARDWARE_MANUAL==='1'){
   assert(await vscode.debug.startDebugging(vscode.workspace.workspaceFolders[0],{...launch,type:'pp-hardware',request:'launch',name:'Manual PP hardware acceptance',stopOnEntry:false}));
   report.checks.manual_launch_configuration=true;
  }else assert((await call('start_hardware',{...launch,stop_on_entry:false})).started);
  await call('control',{session_id:vscode.debug.activeDebugSession.id,action:'pause'});
  let stop=(await call('wait',{session_id:vscode.debug.activeDebugSession.id,timeout_ms:10000})).current_stop;assert(stop);
  report.checks.pause_without_prior_halt=true;
  await rejected('start_hardware',launch,/session is active/);report.checks.active_session_preserved=true;
  report.initial_snapshot=await call('snapshot',{...stop,expressions:['expected']});
  const old=stop;
  await vscode.debug.activeDebugSession.customRequest('stepIn',{threadId:stop.thread_id,granularity:'instruction'});
  stop=(await call('wait',{session_id:old.session_id,after_stop_id:old.stop_id,timeout_ms:10000})).current_stop;assert(stop);
  await rejected('snapshot',old,/Debugger moved/);report.checks.manual_step_stale_rejected=true;
  const running=await call('resume',{...stop,wait_for_stop_ms:200});assert(!running.observed_stop&&running.timed_out&&!running.current_stop);report.checks.no_stop_timeout_honest=true;
  await call('control',{session_id:stop.session_id,action:'pause'});
  stop=(await call('wait',{session_id:stop.session_id,after_stop_id:stop.stop_id,timeout_ms:10000})).current_stop;assert(stop);report.checks.hardware_pause=true;
  const unsupported=await call('snapshot',{...stop,expressions:['PP_DEFINITELY_MISSING_SYMBOL']});
  assert.match(unsupported.expressions[0].error,/resolve expression/);report.checks.unsupported_expression_explicit=true;
  report.recovered_snapshot=await call('snapshot',{...stop,expressions:['observed','expected']});report.checks.inspection_after_expression_error=true;
  const expected=report.recovered_snapshot.expressions.find(v=>v.expression==='expected'),width=/uint16_t/.test(expected.type)?2:1;
  report.data_memory=await call('read_memory',{...stop,memory_reference:expected.memoryReference,count:width});
  assert.equal(Buffer.from(report.data_memory.data_base64,'base64').readUIntLE(0,width),debuggerInteger(expected.result));report.checks.data_memory_matches_expression=true;
  await call('control',{session_id:stop.session_id,action:'stop'});
  if(process.env.PP_HARDWARE_SKIP_CRASH==='1'){
   report.backend_crash_tested=false;report.rapid_reconnect_tested=false;
   await until('disconnect',()=>!vscode.debug.activeDebugSession);report.ok=true;return;
  }
  report.free_running_launch=await call('start_hardware',{...launch,stop_on_entry:false});assert(report.free_running_launch.started);
  report.checks.rapid_reconnect=true;report.rapid_reconnect_tested=true;
  const freeId=vscode.debug.activeDebugSession.id;
  await call('control',{session_id:freeId,action:'pause'});
  stop=(await call('wait',{session_id:freeId,timeout_ms:10000})).current_stop;assert(stop);report.checks.pause_without_prior_halt=true;
  await persist();
  // Enumerate only descendants of this exact extension-host PID. Require a
  // single vendor backend in the verified installation directory, then kill
  // its descendants and itself. Other VS Code windows/backends are untouched.
  const host=(await call('status')).hardware_host;assert.equal(host.state,'connected');assert(Number.isInteger(host.worker_pid)&&host.worker_pid!==process.pid);
  report.isolated_worker=host;
  const backendRoot=path.join(os.homedir(),'.mplab','app-finder','apps','mplab_backend').replace(/'/g,"''");
  let script=`$all=@(Get-CimInstance Win32_Process); $worker=$all|Where-Object {$_.ProcessId -eq ${host.worker_pid}}; if(!$worker){throw 'Missing isolated worker'}; $owned=@{}; $owned[[int]$worker.ProcessId]=$worker; do {$changed=$false; foreach($p in $all){if($owned.ContainsKey([int]$p.ParentProcessId) -and !$owned.ContainsKey([int]$p.ProcessId) -and $p.CreationDate -ge $owned[[int]$p.ParentProcessId].CreationDate){$owned[[int]$p.ProcessId]=$p;$changed=$true}}} while($changed); $backend=@($all|Where-Object {$_.Name -eq 'mplab_backend64.exe' -and $owned.ContainsKey([int]$_.ProcessId) -and $_.ExecutablePath.StartsWith('${backendRoot}',[System.StringComparison]::OrdinalIgnoreCase)}); if($backend.Count -ne 1){throw 'Refusing fault injection: exact isolated backend not identified'}; $victims=@{}; $victims[[int]$backend[0].ProcessId]=$backend[0]; do {$changed=$false; foreach($p in $all){if($victims.ContainsKey([int]$p.ParentProcessId) -and !$victims.ContainsKey([int]$p.ProcessId) -and $p.CreationDate -ge $victims[[int]$p.ParentProcessId].CreationDate){$victims[[int]$p.ProcessId]=$p;$changed=$true}}} while($changed); foreach($p in @($victims.Values)|Sort-Object CreationDate -Descending){$live=Get-CimInstance Win32_Process -Filter ('ProcessId='+$p.ProcessId);if($live -and $live.CreationDate -eq $p.CreationDate){Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue}}; ConvertTo-Json -InputObject @($victims.Keys) -Compress`;
  report.fault=process.env.PP_HARDWARE_FAULT||'backend';
  if(report.fault==='worker'){
   assert.match(host.worker_birth,/^\d+$/);
   script=`$p=Get-CimInstance Win32_Process -Filter 'ProcessId=${host.worker_pid}';if(!$p -or $p.CreationDate.ToUniversalTime().Ticks.ToString() -ne '${host.worker_birth}'){throw 'Refusing fault injection: isolated worker identity changed'};Stop-Process -Id $p.ProcessId -Force;ConvertTo-Json -InputObject @($p.ProcessId) -Compress`;
  }
  const killed=await promisify(cp.execFile)('powershell.exe',['-NoProfile','-NonInteractive','-Command',script],{timeout:15000,windowsHide:true});
  report.killed_owned_process_pids=JSON.parse(killed.stdout.trim());await persist();
  report.backend_crash_tested=report.fault==='backend';report.worker_crash_tested=report.fault==='worker';
  const crashTime=Date.now();let parentTicks=0;const parentTimer=setInterval(()=>parentTicks++,10);
  try{await until('crashed adapter session termination',()=>!vscode.debug.activeDebugSession,20000);}
  finally{clearInterval(parentTimer);}
  report.disconnect_after_crash_ms=Date.now()-crashTime;report.parent_event_loop_ticks=parentTicks;
  assert(parentTicks>0);report.checks.parent_responsive_during_fault=true;
  await rejected('snapshot',stop,/live PP/);report.checks.dead_session_rejected=true;
  report.relaunch=await call('start_hardware',launch);assert(report.relaunch.started);
  assert(report.relaunch.hardware_host.generation>host.generation);assert.notEqual(report.relaunch.hardware_host.worker_pid,host.worker_pid);report.checks.fresh_worker_after_crash=true;
  const fresh=(await call('wait',{session_id:vscode.debug.activeDebugSession.id,timeout_ms:10000})).current_stop;assert(fresh);
  report.after_crash_snapshot=await call('snapshot',{...fresh,expressions:['expected']});report.checks[report.fault+'_crash_recovered']=true;
  await call('control',{session_id:fresh.session_id,action:'stop'});
  await until('final disconnect',()=>!vscode.debug.activeDebugSession);report.ok=true;
 }catch(e){report.ok=false;report.error=String(e.stack);throw e;}
 finally{
  await persist();
  try{if(vscode.debug.activeDebugSession?.configuration.ppHardware?.target==='physical')await Promise.race([vscode.debug.stopDebugging(vscode.debug.activeDebugSession),new Promise(r=>setTimeout(r,10000))]);}finally{tools?.dispose();await persist();}
 }
}
module.exports={run};

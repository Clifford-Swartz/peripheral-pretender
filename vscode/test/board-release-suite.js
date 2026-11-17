/* Fresh physical UART challenge after verified PP-owned debugger release. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),crypto=require('node:crypto'),vscode=require('vscode');
const {WorkspaceTools}=require('../out/agent/workspace'),{hardwareHost}=require('../out/hardware'),
 {startSerialCapture,checkTranscript}=require('../out/agent/serial-capture'),processes=require('./process-observation');
const sleep=ms=>new Promise(r=>setTimeout(r,ms)),sha=b=>crypto.createHash('sha256').update(b).digest('hex');
async function run(){
 const root=vscode.workspace.workspaceFolders[0].uri.fsPath,f=JSON.parse(await fs.readFile(path.join(root,'fixture.json')));
 assert.equal(f.scenario,'board-release');assert.equal(f.device,process.env.PP_HARDWARE_ALLOW_PROGRAM);assert.equal(f.serial,process.env.PP_HARDWARE_SERIAL);
 assert.equal((await fs.readFile(path.resolve(root,'../PP-HARDWARE-FIXTURE'),'utf8')).trim(),'isolated firmware board acceptance');
 const program=path.resolve(root,f.program);assert(program.startsWith(root+path.sep));assert.equal(sha(await fs.readFile(program)),f.release_probe_sha256);
 const referenceFile=path.resolve(root,f.release_reference_file||'release-reference.json');assert(referenceFile.startsWith(root+path.sep));
 const referenceBytes=await fs.readFile(referenceFile);assert.equal(sha(referenceBytes),f.release_reference_sha256);
 const reference=JSON.parse(referenceBytes);assert(reference.ok);assert.equal(reference.firmware_sha256,f.release_probe_sha256);assert.equal(reference.board,f.board);
 const report={scope:f.scope,started_at:new Date().toISOString(),firmware_sha256:f.release_probe_sha256,program,reference,phases:[],events:[]};
 let tools,capture;const controller=new AbortController(),preserve=(process.env.PP_HARDWARE_PRESERVE_PIDS||'').split(',').filter(Boolean).map(Number);
 const before=await processes.pids(preserve);assert.equal(before.length,preserve.length);
 const save=()=>fs.writeFile(process.env.PP_HARDWARE_RESULT,JSON.stringify(report,null,2));
 const until=async(label,fn,ms=30000)=>{const end=Date.now()+ms;do{const v=await fn();if(v)return v;await sleep(100);}while(Date.now()<end);throw Error('Timed out: '+label);};
 const tracker=vscode.debug.registerDebugAdapterTrackerFactory('pp-hardware',{createDebugAdapterTracker:s=>({
  onWillReceiveMessage:m=>{if(['disconnect','terminate'].includes(m.command))report.events.push({at:new Date().toISOString(),session:s.id,direction:'request',command:m.command,arguments:m.arguments});},
  onDidSendMessage:m=>{if(m.type==='response'&&['initialize','disconnect','terminate'].includes(m.command)||m.type==='event'&&['terminated','stopped'].includes(m.event))report.events.push({at:new Date().toISOString(),session:s.id,direction:'response',...m});}
 })});
 try{
  tools=new WorkspaceTools();const call=async(name,args={})=>{const r=await tools.call('workspace_'+name,args);assert(!r.isError,r.text);return JSON.parse(r.text);};
  for(const mode of ['attached','released']){
   const row={mode,nonce:crypto.randomBytes(16).toString('hex'),started_at:new Date().toISOString()};report.phases.push(row);await save();
   assert.equal(sha(await fs.readFile(program)),f.release_probe_sha256);
   const launched=await call('debug_start_hardware',{program,device:f.device,serial:f.serial,tool:'PKOB nano',interface:'SWD',stop_on_entry:true});assert(launched.started);
   row.session_id=launched.active_session;const entry=await call('debug_wait',{session_id:row.session_id,timeout_ms:30000});assert(entry.current_stop);
   row.capabilities=(await call('debug_status')).sessions.find(s=>s.session_id===row.session_id).capabilities;
   capture=startSerialCapture(f.release_serial,controller.signal);row.serial_identity=await capture.ready;
   await call('debug_resume',{...entry.current_stop,wait_for_stop_ms:0});row.resumed_at=new Date().toISOString();
   if(mode==='released'){
    assert.equal(row.capabilities.supportTerminateDebuggee,true,'Adapter must advertise terminateDebuggee selection');
    row.release_requested_at=new Date().toISOString();
    row.detach_result=await call('debug_control',{session_id:row.session_id,action:'detach'});
    assert.equal(row.detach_result.target_execution,'not_verified');
    row.release_status=await until('empty owned job and ended session',async()=>{const s=await call('debug_status');return !s.active_session&&s.hardware_host.state==='idle'&&s.hardware_host.process_guard?.stopped&&s.hardware_host.process_guard.observed_processes===0?s:undefined;});
    row.release_confirmed_at=new Date().toISOString();await save();
   }else await sleep(200);
   const stimulus=Buffer.from(row.nonce+'\n');row.stimulus={bytes:stimulus.length,sha256:sha(stimulus)};row.capture_started_at=new Date().toISOString();
   capture.start(stimulus);const serial=await capture.result;row.serial={...serial,checks:checkTranscript(f.release_serial,serial)};await capture.stop();capture=undefined;
   assert(row.serial.checks.passed);assert.equal(serial.start_transmission.bytes,stimulus.length);assert.equal(serial.start_transmission.sha256,row.stimulus.sha256);
   assert(serial.text.split('\n').includes('release-echo nonce='+row.nonce));
   const progress=serial.text.split('\n').filter(s=>s.startsWith('release-progress '));assert.equal(progress.length,3);
   progress.forEach((line,i)=>{const m=/^release-progress sample=(\d+) delta=(\d+)$/.exec(line);assert(m&&Number(m[1])===i&&Number(m[2])>0);});
   if(mode==='attached')await call('debug_control',{session_id:row.session_id,action:'stop'});
   row.final_debug=await call('debug_status');assert(!row.final_debug.active_session);assert.equal(row.final_debug.hardware_host.state,'idle');
   row.completed_at=new Date().toISOString();row.ok=true;await save();
  }
  assert.equal(sha(await fs.readFile(program)),f.release_probe_sha256);
  const after=await processes.pids(preserve);for(const p of before)assert(after.some(v=>p.ProcessId===v.ProcessId&&p.birth===v.birth));report.preserved_runtimes=after;report.ok=true;
 }catch(e){report.ok=false;report.error=String(e.stack);throw e;}
 finally{
  try{await capture?.stop();if(vscode.debug.activeDebugSession&&tools)await tools.call('workspace_debug_control',{session_id:vscode.debug.activeDebugSession.id,action:'stop'});await hardwareHost().stop();report.final_debug=tools?JSON.parse((await tools.call('workspace_debug_status',{})).text):undefined;report.cleanup_completed=report.final_debug?.hardware_host.state==='idle';if(!report.cleanup_completed)report.ok=false;}
  catch(e){report.ok=false;report.cleanup_error=String(e.stack);}
  tools?.dispose();tracker.dispose();report.finished_at=new Date().toISOString();await save();
 }
}
module.exports={run};

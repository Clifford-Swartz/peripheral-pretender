/* Real private Windows jobs; only short-lived benign Python fixture processes. */
'use strict';
const assert=require('node:assert/strict'),cp=require('node:child_process'),fs=require('node:fs/promises'),os=require('node:os'),path=require('node:path'),{promisify}=require('node:util');
const {WindowsHardwareJob}=require('../out/windows-hardware-job');
if(process.platform!=='win32'){console.log('SKIP: Windows hardware job integration');process.exit(0);}
const execute=promisify(cp.execFile),python=process.argv[2]||path.resolve(__dirname,'../engine/python/python.exe'),script=path.resolve(__dirname,'../hardware-worker/windows_job.py'),fixture=path.resolve(__dirname,'windows-job-fixture.py');
const until=async(fn)=>{const end=Date.now()+10000;do{const r=await fn();if(r)return r;await new Promise(resolve=>setTimeout(resolve,20));}while(Date.now()<end);throw Error('Timed out waiting for owned fixture');};
async function kernel(pid){assert(Number.isInteger(pid)&&pid>0);const {stdout}=await execute('powershell.exe',['-NoProfile','-NonInteractive','-Command',`$p=Get-Process -Id ${pid} -ErrorAction Stop;ConvertTo-Json -Compress -InputObject @{pid=$p.Id;birth=$p.StartTime.ToUniversalTime().Ticks.ToString();name=$p.ProcessName+'.exe'}`],{windowsHide:true,timeout:10000});return JSON.parse(stdout);}
async function kill(row){assert(Number.isInteger(row.pid)&&row.pid>0);assert(/^\d{17,20}$/.test(row.birth));assert(/^python(?:w)?\.exe$/i.test(row.name));await execute('powershell.exe',['-NoProfile','-NonInteractive','-Command',`$p=Get-Process -Id ${row.pid} -ErrorAction SilentlyContinue;if($p){if($p.StartTime.ToUniversalTime().Ticks.ToString() -ne '${row.birth}' -or ($p.ProcessName+'.exe') -ine '${row.name}'){throw 'Owned fixture identity changed'};$p.Kill()}`],{windowsHide:true,timeout:10000});}
async function verify(rows){return new Promise((resolve,reject)=>{const child=cp.execFile(python,['-X','utf8',script,'--verify'],{windowsHide:true,timeout:10000},(error,stdout)=>error?reject(error):(()=>{try{const r=JSON.parse(stdout);assert.deepEqual(r.errors,[]);resolve(r);}catch(e){reject(e);}})());child.stdin.end(JSON.stringify(rows)+'\n');});}
async function run(){
 const root=await fs.mkdtemp(path.join(os.tmpdir(),'pp-hardware-job-')),jobs=[],cases=[];let foreign,foreignIdentity,churn,bootstrapFailure;
 const make=()=>{const job=new WindowsHardwareJob(python,script,{...process.env});jobs.push(job);return job;};
 const tree=async(job,mode,label)=>{const dir=path.join(root,label);await fs.mkdir(dir);await job.launch([python,'-X','utf8',fixture,mode,dir]);const t=await until(async()=>{try{return JSON.parse(await fs.readFile(path.join(dir,'tree.json'),'utf8'));}catch{return undefined;}});const snapshot=await until(async()=>{const s=await job.inspect();return s.processes.some(p=>p.pid===t.leaf)?s:undefined;});return {t,snapshot};};
 try{
  const dir=path.join(root,'foreign');await fs.mkdir(dir);foreign=cp.spawn(python,[fixture,'leaf',dir],{windowsHide:true,stdio:'ignore'});foreignIdentity=await kernel(foreign.pid);
  let job=make(),owned=await tree(job,'root','normal');assert(owned.snapshot.processes.some(p=>p.pid===owned.t.root));
  await assert.rejects(job.snapshot(foreign.pid),/not a live member/);assert.deepEqual(await kernel(foreign.pid),foreignIdentity);
  await assert.rejects(job.snapshot(owned.t.root),/verify the hardware worker/,'Only Code may authenticate as the hardware worker');
  await job.stop();assert(job.status().stopped);assert.equal(job.status().observed_processes,0);assert.deepEqual((await verify(owned.snapshot.processes)).remaining,[]);cases.push('normal cleanup and foreign-PID refusal');
  job=make();const churnDir=path.join(root,'churn');await fs.mkdir(churnDir);await job.launch([python,'-X','utf8',fixture,'churn',churnDir]);
  let churnSnapshots=0;const churnDone=await until(async()=>{await job.inspect();churnSnapshots++;try{return JSON.parse(await fs.readFile(path.join(churnDir,'churn.json'),'utf8'));}catch(error){if(error.code==='ENOENT')return undefined;throw error;}});
  assert.equal(churnDone.children,32);assert(churnSnapshots>0);await job.stop();assert(job.status().stopped);assert.equal(job.status().observed_processes,0);
  churn={children:churnDone.children,snapshots:churnSnapshots};cases.push('bounded native process churn during member snapshots');
  job=make();await assert.rejects(job.launch([path.join(root,'missing-worker.exe')]),error=>{bootstrapFailure=error.message;return /Windows hardware job launch:.*bootstrap.*WinError 2/s.test(bootstrapFailure);});
  await job.stop();assert(job.status().stopped);assert.equal(job.status().observed_processes,0);cases.push('failed bootstrap preserves the launch phase and underlying API traceback');
  job=make();owned=await tree(job,'exit-root','orphan');await until(async()=>!(await job.inspect()).processes.some(p=>p.pid===owned.t.root));await job.stop();assert.deepEqual((await verify(owned.snapshot.processes)).remaining,[]);cases.push('cleanup after original parent exits');
  job=make();owned=await tree(job,'root','crash');const controller=await kernel(job.child.pid);assert.equal(controller.birth,job.status().supervisor_birth);await kill(controller);await job.stop();assert.deepEqual((await verify(owned.snapshot.processes)).remaining,[]);cases.push('controller crash closes job and kills descendants');
  job=make();owned=await tree(job,'root','eof');job.child.stdin.end();await job.stop();assert.deepEqual((await verify(owned.snapshot.processes)).remaining,[]);cases.push('parent pipe EOF cleanup');
  job=make();await job.inspect();const early=await kernel(job.child.pid);await kill(early);await job.stop();cases.push('controller crash before launch');
  job=make();const cancelDir=path.join(root,'cancel');await fs.mkdir(cancelDir);const launch=job.launch([python,'-X','utf8',fixture,'root',cancelDir]);const stopping=job.stop();await Promise.allSettled([launch]);await stopping;assert(job.status().stopped);cases.push('cleanup racing launch');
  job=make();owned=await tree(job,'root','quarantine');job.history.set(foreign.pid,foreignIdentity);await kill(await kernel(job.child.pid));
  await assert.rejects(job.stop(),/remain or cannot be verified/);assert(!job.status().stopped,'A live unconfirmed identity must keep cleanup quarantined');assert.deepEqual(await kernel(foreign.pid),foreignIdentity);
  job.history.delete(foreign.pid);await job.stop();cases.push('live unconfirmed identity quarantines cleanup without termination');
  assert.deepEqual((await verify([{...foreignIdentity,birth:String(BigInt(foreignIdentity.birth)+1n)}])).remaining,[],'A stale birth must not adopt an unrelated live PID');assert.deepEqual(await kernel(foreign.pid),foreignIdentity);
  const report={ok:true,cases,churn,bootstrap_failure:bootstrapFailure,foreign_preserved:foreignIdentity,job_statuses:jobs.map(j=>j.status())};if(process.env.PP_WINDOWS_JOB_RESULT)await fs.writeFile(process.env.PP_WINDOWS_JOB_RESULT,JSON.stringify(report,null,2),{flag:'wx'});
  console.log('PASS: kernel job membership, foreign/stale identity refusal, parent-exit cleanup, controller crash, EOF and launch cancellation; unrelated process preserved.');
 }finally{
  for(const job of jobs)await job.stop();if(foreignIdentity)await kill(foreignIdentity);
  assert(root.startsWith(path.resolve(os.tmpdir())+path.sep));await fs.rm(root,{recursive:true,force:true});
 }
}
run().catch(e=>{console.error(e);process.exitCode=1;});

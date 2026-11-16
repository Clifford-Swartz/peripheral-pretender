'use strict';
const assert=require('node:assert/strict'),cp=require('node:child_process'),events=require('node:events'),path=require('node:path');
if(process.platform!=='win32'){console.log('SKIP: Windows process identity integration');process.exit(0);}
const observed=require(process.argv[2]||path.join(__dirname,'process-observation'));
const python=process.argv[3]||path.resolve(__dirname,'../engine/python/python.exe');
async function run(){
 const children=[];
 const start=(exe,args)=>{const child=cp.spawn(exe,args,{windowsHide:true,stdio:'ignore'});const closed=events.once(child,'exit');children.push({child,closed});return child;};
 const node=start(process.execPath,['-e','setTimeout(()=>process.exit(0),120000);setInterval(()=>{},1000)']);
 const helper=start(python,['-c','import time; time.sleep(120)','firmware_simulation.py']);
 const ids=[node.pid,helper.pid];assert(ids.every(n=>Number.isInteger(n)&&n>0));
 let originalExecFile=cp.execFile,identities;
 try{
  identities=await observed.pids(ids);assert.equal(identities.length,2);
  const parented=await observed.parentedPids(ids);
  for(const live of identities){const row=parented.find(p=>p.ProcessId===live.ProcessId);assert.equal(row.birth,live.birth);assert.equal(row.ParentProcessId,process.pid);}
  const owned=await observed.children(process.pid),simulation=await observed.simulationOwner(process.pid);
  for(const id of ids){const live=identities.find(p=>p.ProcessId===id),owner=owned.find(p=>p.ProcessId===id);assert(owner);assert.equal(owner.birth,live.birth);assert.equal(owner.Name,live.Name);}
  assert.equal(simulation.find(p=>p.ProcessId===helper.pid)?.birth,identities.find(p=>p.ProcessId===helper.pid).birth);
  // Inject stale CIM metadata only inside this owned PowerShell invocation.
  // The actual observer must reject it before accepting a new kernel identity.
  const stale=`function Get-CimInstance {[PSCustomObject]@{Name='python.exe';ProcessId=${helper.pid};ParentProcessId=${process.pid};CreationDate=[DateTime]'2000-01-01T00:00:00Z';CommandLine='firmware_simulation.py'}};`;
  cp.execFile=function(file,args,options,callback){assert.equal(file,'powershell.exe');const changed=args.slice();changed[changed.length-1]=stale+changed.at(-1);return originalExecFile.call(this,file,changed,options,callback);};
  await assert.rejects(()=>observed.simulationOwner(process.pid),/Process changed while resolving identity/);
  await assert.rejects(()=>observed.parentedPids([helper.pid]),/Process changed while resolving identity/);
  cp.execFile=function(file,args,options,callback){assert.equal(file,'powershell.exe');const changed=args.slice();changed[changed.length-1]="[System.Threading.Thread]::CurrentThread.CurrentCulture=[System.Globalization.CultureInfo]::GetCultureInfo('th-TH');"+changed.at(-1);return originalExecFile.call(this,file,changed,options,callback);};
  const localized=await observed.children(process.pid);
  for(const live of identities)assert.equal(localized.find(p=>p.ProcessId===live.ProcessId)?.birth,live.birth);
  cp.execFile=originalExecFile;
 }finally{
  cp.execFile=originalExecFile;
  for(const {child} of children)if(child.exitCode===null)child.kill();
  await Promise.all(children.map(c=>c.closed));
 }
 const after=await observed.pids(ids);
 assert(!after.some(p=>identities.some(old=>old.ProcessId===p.ProcessId&&old.birth===p.birth)));
 console.log('PASS: exact live child/owner identities, simulation owner, stale CIM rejection, locale independence and owned process cleanup.');
}
run().catch(e=>{console.error(e);process.exitCode=1;});

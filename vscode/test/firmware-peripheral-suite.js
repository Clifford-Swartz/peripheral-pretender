/* Data-driven peripheral acceptance through the production saved-recipe tools. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),crypto=require('node:crypto'),vscode=require('vscode');
const processes=require('./process-observation');
const sleep=ms=>new Promise(r=>setTimeout(r,ms)),digest=bytes=>crypto.createHash('sha256').update(bytes).digest('hex');
const {WorkspaceTools}=require('../out/agent/workspace');
const {MAX_FIRMWARE_CASES}=require('../out/agent/firmware');
async function run(){
 const root=vscode.workspace.workspaceFolders[0].uri.fsPath,fixture=JSON.parse(await fs.readFile(path.join(root,'fixture.json'),'utf8')),
  suite=JSON.parse(await fs.readFile(path.join(root,fixture.matrix),'utf8')),report={suite,results:[],started_at:new Date().toISOString(),host_pid:process.pid};let tools,listener,debugListener;
 assert.equal((await fs.readFile(path.resolve(root,'../PP-HARDWARE-FIXTURE'),'utf8')).trim(),'isolated firmware board acceptance');
 assert.equal(suite.device,process.env.PP_HARDWARE_ALLOW_PROGRAM);assert.equal(suite.serial,process.env.PP_HARDWARE_SERIAL);assert.equal(suite.engine,'renode');
 const save=()=>fs.writeFile(process.env.PP_HARDWARE_RESULT,JSON.stringify(report,null,2));
 try{
  tools=new WorkspaceTools();let builds=0,programs=0;listener=vscode.tasks.onDidStartTask(e=>{if(e.execution.task.name.startsWith('PP peripheral '))builds++;});
  debugListener=vscode.debug.onDidStartDebugSession(s=>{if(s.type==='pp-hardware')programs++;});
  const call=async(name,args={})=>{const v=await tools.call('workspace_'+name,args);assert(!v.isError,v.text);return JSON.parse(v.text);};
  const selected=process.env.PP_PERIPHERAL_CASES?process.env.PP_PERIPHERAL_CASES.split(','):suite.cases.map(c=>c.id);
  assert(selected.length&&selected.length<=MAX_FIRMWARE_CASES&&selected.every(id=>/^[a-z0-9_-]+$/.test(id)&&suite.cases.some(c=>c.id===id)),'Choose existing peripheral case IDs');
  const cases=suite.cases.filter(c=>selected.includes(c.id));report.selected_cases=cases.map(c=>c.id);
  const cancelCase=process.env.PP_PERIPHERAL_CANCEL_CASE||undefined,resume=process.env.PP_PERIPHERAL_RESUME_REPORT||undefined;
  assert(!(cancelCase&&resume));
  if(cancelCase)assert.equal(fixture.matrix_resume_acceptance?.cancel_case,cancelCase);
  const preserve=(process.env.PP_HARDWARE_PRESERVE_PIDS||'').split(',').filter(Boolean).map(Number),beforePreserved=await processes.pids(preserve);
  assert.equal(beforePreserved.length,preserve.length,'Observe every explicitly protected runtime before testing');
  report.scope=cancelCase?'workflow_cancel_acceptance':resume?'workflow_resume_acceptance':'paired_peripheral_matrix';
  // Exercise the production single-action matrix, including its preflight and lease.
  const p=await call('firmware_suite_plan',{cases:selected,...(resume?{resume_report:resume}:{})});
  assert.equal(p.target.device,suite.device);assert.equal(p.target.serial,suite.serial);
  assert.deepEqual(p.simulation_execution,fixture.simulation_execution);report.execution=p.simulation_execution;
  assert.deepEqual(p.cases.map(c=>c.id),cases.map(c=>c.id));
  report.current='production-matrix';await save();
  let result;
  if(cancelCase){
   assert(cases.findIndex(c=>c.id===cancelCase)>0,'Cancellation must follow a completed case');
   const runRoot=path.join(root,'.pp','runs'),existing=new Set(await fs.readdir(runRoot).catch(()=>[]));let settled=false,early;
   const pending=call('firmware_suite_verify',{cases:selected,plan_id:p.plan_id});void pending.then(r=>{settled=true;early=r;},e=>{settled=true;early=String(e);});
   try{
    const deadline=Date.now()+180000;let observed;
    while(Date.now()<deadline&&!observed){
     if(settled)throw Error('Matrix ended before controlled cancellation: '+JSON.stringify(early));
     const dirs=await fs.readdir(runRoot).catch(()=>[]);
     for(const dir of dirs.filter(d=>!existing.has(d))){
      const suiteFile=path.join(runRoot,dir,'suite-report.json');let state;
      try{state=JSON.parse(await fs.readFile(suiteFile,'utf8'));}catch{continue;}
      if(state.status!=='running'||state.owner_pid!==process.pid||state.plan?.plan_id!==p.plan_id||state.current!==cancelCase||!state.results.length||state.results[0].status!=='passed')continue;
      const waiting=p.cases.find(c=>c.id===cancelCase);let child;
      for(const candidate of dirs.filter(d=>!existing.has(d))){
       const file=path.join(runRoot,candidate,'report.json');let value;
       try{value=JSON.parse(await fs.readFile(file,'utf8'));}catch{continue;}
       if(value.status==='running'&&value.phase==='simulation'&&value.plan?.config_path===waiting.plan.config_path){child={path:file,phase:value.phase};break;}
      }
      if(!child)continue;
      const owned=await processes.simulationOwner(process.pid),helper=owned.find(x=>x.ParentProcessId===process.pid),simulator=helper&&owned.find(x=>x.ParentProcessId===helper.ProcessId&&x.Name.toLowerCase()==='renode.exe');
      if(helper&&simulator){const first=state.results[0].report_path;observed={suite_report_path:suiteFile,completed_case:first,completed_case_sha256:digest(await fs.readFile(first)),cancelled_case:child.path,phase:child.phase,helper,simulator};break;}
     }
     if(!observed)await sleep(100);
    }
    assert(observed,'Observe the exact running simulator after a completed case');report.cancel_observed=observed;await save();
    tools.stop();result=await pending;
    assert.equal(result.status,'cancelled');assert.equal(result.completed,false);assert.equal(result.results[0].status,'passed');assert.equal(result.results.at(-1).status,'cancelled');
    assert.equal(digest(await fs.readFile(observed.completed_case)),observed.completed_case_sha256,'Earlier passing evidence must remain unchanged');
    const last=JSON.parse(await fs.readFile(observed.cancelled_case,'utf8'));assert(!last.phases.some(p=>p.phase==='program'),'Cancelled case must not reach hardware');
    const owners=[observed.helper,observed.simulator],cleanupDeadline=Date.now()+10000;let alive;
    do{alive=(await processes.pids(owners.map(x=>x.ProcessId))).filter(x=>owners.some(old=>old.ProcessId===x.ProcessId&&old.birth===x.birth));if(alive.length)await sleep(100);}while(alive.length&&Date.now()<cleanupDeadline);
    assert.equal(alive.length,0,'Owned simulation processes must be gone');
    const state=await call('debug_status');assert(!state.active_session);assert.equal(state.hardware_host.state,'idle');
    report.cancel_cleanup={owned_processes_gone:true,probe:state.hardware_host,earlier_evidence_unchanged:true,cancelled_before_hardware:true};
   }catch(e){tools.stop();await pending.catch(()=>{});throw e;}
  }else result=await call('firmware_suite_verify',{cases:selected,plan_id:p.plan_id,...(resume?{resume_report:resume}:{})});
  report.matrix=result;
  for(const row of result.results){
   const evidence=row.report_path?JSON.parse(await fs.readFile(row.report_path,'utf8')):{};
   if(fixture.simulation_execution&&row.status==='passed'){
    assert.deepEqual(evidence.plan.simulation.execution,fixture.simulation_execution);
    assert.equal(evidence.simulation.runner.execution.verified,true);
    assert.deepEqual(evidence.simulation.runner.execution.before,fixture.simulation_execution);
    assert.deepEqual(evidence.simulation.runner.execution.after,fixture.simulation_execution);
   }
   report.results.push({...cases.find(c=>c.id===row.id),...evidence,...row});
  }
  report.completed=result.completed;report.ok=cancelCase?result.status==='cancelled':result.completed&&result.results.every(r=>['passed','reused'].includes(r.status));
  report.observed_builds=builds;report.observed_programs=programs;
  if(resume){assert.equal(result.plan.resume.source_report,resume);assert(result.counts.reused>0,'Fresh-host acceptance must retain a verified earlier case');assert.equal(result.uniform_fresh_run,false);assert.equal(programs,result.results.filter(r=>r.status!=='reused').length);}
  const afterPreserved=await processes.pids(preserve);for(const old of beforePreserved)assert(afterPreserved.some(p=>p.ProcessId===old.ProcessId&&p.birth===old.birth),'Protected unrelated runtime must survive');report.preserved_runtimes=afterPreserved;
  await save();
  if(result.completed)assert.equal(builds,cases.length);
  assert(!vscode.debug.activeDebugSession);
  assert.notEqual(result.status,'running');
 }catch(e){report.ok=false;report.error=String(e.stack);throw e;}
 finally{report.finished_at=new Date().toISOString();listener?.dispose();debugListener?.dispose();tools?.dispose();await save();}
}
module.exports={run};

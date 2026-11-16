// Real chat host and native process task cancellation. No physical device actions.
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),http=require('node:http'),path=require('node:path'),vscode=require('vscode');
const {AgentChat}=require('../out/chat');
async function run(){
 const report={};let chat,manual,server,originalTasks;const events=[],ended=new Set(),listeners=[];
 const root=vscode.workspace.workspaceFolders[0].uri.fsPath,tasksPath=path.join(root,'.vscode/tasks.json');
 const until=async(fn)=>{const end=Date.now()+20000;while(!fn()){if(Date.now()>end)throw new Error('Task cancellation timed out');await new Promise(r=>setTimeout(r,50));}};
 try{
  assert.equal((await fs.readFile(path.resolve(root,'../PP-TEST-FIXTURE'),'utf8')).trim(),'isolated MCC bridge test');
  originalTasks=await fs.readFile(process.env.PP_CANCEL_TASKS_BACKUP||tasksPath);const tasks=JSON.parse(await fs.readFile(tasksPath));
  const definitions=['owned','manual'].map(kind=>({label:'PP acceptance '+kind,type:'process',command:process.env.PP_DEBUG_TEST_PYTHON,args:['-c','import time; print("controlled acceptance task",flush=True); time.sleep(120)'],problemMatcher:[]}));
  if(!definitions.every(d=>tasks.tasks.some(t=>t.label===d.label))){tasks.tasks=tasks.tasks.filter(t=>!definitions.some(d=>d.label===t.label)).concat(definitions);await fs.writeFile(tasksPath,JSON.stringify(tasks,null,2));}
  listeners.push(vscode.tasks.onDidEndTask(e=>ended.add(e.execution.task.name)));
  const available=await vscode.tasks.fetchTasks(),manualTask=available.find(t=>t.name==='PP acceptance manual');assert(manualTask,'native process task discovery: '+JSON.stringify(available.map(t=>t.name)));
  manual=await vscode.tasks.executeTask(manualTask);
  let step=0,cancelTime;
  server=http.createServer(async(req,res)=>{let body='';for await(const c of req)body+=c;const m=JSON.parse(body);
   if(req.url==='/mcp'){
    if(m.id===undefined){res.writeHead(202);res.end();return;}
    res.writeHead(200,{'content-type':'application/json'});res.end(JSON.stringify({jsonrpc:'2.0',id:m.id,result:m.method==='initialize'?{protocolVersion:'2025-03-26'}:{tools:[]}}));return;
   }
   const name=step++===0?'workspace_run_task':'workspace_task_status',args=name==='workspace_run_task'?{label:'PP acceptance owned'}:{};
   res.writeHead(200,{'content-type':'text/event-stream'});res.end('data: '+JSON.stringify({choices:[{delta:{tool_calls:[{index:0,id:'cancel-'+step,type:'function',function:{name,arguments:JSON.stringify(args)}}]},finish_reason:'tool_calls'}]})+'\n\ndata: [DONE]\n\n');
  });
  await new Promise(r=>server.listen(0,'127.0.0.1',r));const base=`http://127.0.0.1:${server.address().port}`;
  const cfg=vscode.workspace.getConfiguration('peripheralPretender');await cfg.update('agent.endpoint',base+'/chat/completions',vscode.ConfigurationTarget.Global);await cfg.update('agent.model','cancel-fixture',vscode.ConfigurationTarget.Global);await cfg.update('agent.mplab.enabled',false,vscode.ConfigurationTarget.Global);
  chat=new AgentChat({extensionUri:vscode.Uri.file(path.resolve(__dirname,'..')),workspaceState:{get:(_,d)=>d,update:async()=>{}},secrets:{get:async()=>undefined}},{port:()=>12345,open:async()=>true,openView:async()=>{},log(){},server:async()=>({url:base+'/mcp'})});
  chat.emit=e=>{events.push(e);if(e.type==='permission')queueMicrotask(()=>chat.receive({type:'permission',id:e.id,allow:true}));if(e.type==='tool_use'&&e.tool_name==='workspace_task_status')setTimeout(()=>{cancelTime=Date.now();chat.stop();},100);};
  await chat.receive({type:'send',text:'Run the controlled long task, then cancel it.',allowChanges:true});
  assert(!events.some(e=>e.type==='error'),JSON.stringify(events));
  await until(()=>ended.has('PP acceptance owned'));
  assert(!ended.has('PP acceptance manual'),'stopping chat must preserve a separate manual task');
  assert.equal(chat.files.taskResult.running,false,'cancelled task must not remain reported as running');
  assert.equal(chat.controller,undefined);report.ok=true;report.manual_task_preserved=true;report.cancelled_task_status=chat.files.taskResult;report.cancellation_ms=Date.now()-cancelTime;
 }catch(e){report.ok=false;report.error=String(e.stack);throw e;}
 finally{chat?.dispose();manual?.terminate();for(const l of listeners)l.dispose();if(server){server.closeAllConnections();await new Promise(r=>server.close(r));}if(originalTasks)await fs.writeFile(tasksPath,originalTasks);report.errors=events.filter(e=>e.type==='error'||e.type==='tool_result'&&e.is_error);await fs.writeFile(process.env.PP_CANCEL_RESULT,JSON.stringify(report,null,2));}
}
module.exports={run};

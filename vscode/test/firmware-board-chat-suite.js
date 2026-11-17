/* One real AgentChat request, ordinary tools, exact board, preserved expectations. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),http=require('node:http'),crypto=require('node:crypto'),vscode=require('vscode');
const {AgentChat}=require('../out/chat'),{debuggerInteger}=require('./hardware-values');

async function run(){
 const root=vscode.workspace.workspaceFolders[0].uri.fsPath;
 const fixture=JSON.parse(await fs.readFile(path.join(root,'fixture.json'),'utf8'));
 assert.equal((await fs.readFile(path.resolve(root,'../PP-HARDWARE-FIXTURE'),'utf8')).trim(),'isolated firmware board acceptance');
 assert.equal(fixture.scenario,'board-hello');assert.equal(fixture.device,process.env.PP_HARDWARE_ALLOW_PROGRAM);
 assert.equal(fixture.serial,process.env.PP_HARDWARE_SERIAL);assert.equal(fixture.engine,'renode');assert(fixture.fault);
 assert(process.env.PP_LIVE_ENDPOINT&&process.env.PP_LIVE_MODEL&&process.env.PP_HARDWARE_RESULT);
 const mode=process.env.PP_BOARD_CHAT_MODE||'repair';assert(['repair','cancel','reuse'].includes(mode));
 const recipe=path.join(root,'.pp/firmware-test.json'),main=path.join(root,'src/main.c');
 const digest=s=>crypto.createHash('sha256').update(s).digest('hex');
 const sourceBefore=await fs.readFile(main,'utf8'),fixtureBefore=digest(await fs.readFile(path.join(root,'fixture.json')));
 const report={schema:'pp-board-chat-acceptance/1',mode,model:process.env.PP_LIVE_MODEL,fixture,
  scope:'Real production AgentChat, native tools and paired physical/Renode firmware; isolated empty bench MCP catalog, no pointer/click UI qualification.',
  prompt_mode:'ordinary',checks:{},events:[]};
 const state=new Map();let chat,server,ready=false,write=Promise.resolve(),recipeDigest,cancelListener;
 try{recipeDigest=digest(await fs.readFile(recipe));}catch(e){if(e.code!=='ENOENT'||mode!=='repair')throw e;}
 const runsDirectory=path.join(root,'.pp/runs'),oldRuns=new Set(await fs.readdir(runsDirectory).catch(()=>[]));
 const persist=()=>write=write.then(()=>fs.writeFile(process.env.PP_HARDWARE_RESULT,JSON.stringify(report,null,2)));
 const same=(a,b)=>typeof a==='string'&&path.resolve(root,a).toLowerCase()===b.toLowerCase();
 const permitted=new Set(['workspace_firmware_definitions','workspace_firmware_discover','workspace_firmware_setup_preview','workspace_firmware_setup_apply','workspace_firmware_plan','workspace_firmware_verify',
  'workspace_list_files','workspace_read_file','workspace_open_file','workspace_replace_text','workspace_save_file','workspace_diagnostics','workspace_list_tasks',
  'workspace_debug_status','workspace_debug_threads','workspace_debug_stack','workspace_debug_scopes','workspace_debug_variables','workspace_debug_evaluate','workspace_debug_read_memory','workspace_debug_disassemble','workspace_debug_snapshot']);
 const checkRecipe=r=>{
  assert(same(r.program,path.join(root,fixture.program)));assert.equal(r.build_task,'PP board self-test build');
  assert.equal(r.target.device,fixture.device);assert.equal(r.target.serial,fixture.serial);assert.equal(r.target.tool,'PKOB nano');assert.equal(r.target.interface,'SWD');
  assert(fixture.expected_lines.every(line=>r.serial.expected_lines.includes(line)),'Preserve every declared UART expectation');assert.equal(r.serial.completion_line,fixture.completion_line);
  assert.equal(r.simulation.board,fixture.board);assert.equal(r.simulation.engine,'renode');assert(r.simulation.required_features.includes('firmware'));
  if(fixture.observed_revision!==undefined)assert.equal(r.simulation.revision,fixture.observed_revision);
 };
 try{
  server=http.createServer(async(req,res)=>{
   let raw='';for await(const c of req)raw+=c;const m=JSON.parse(raw);
   if(m.id===undefined){res.writeHead(202);res.end();return;}
   res.writeHead(200,{'content-type':'application/json'});
   res.end(JSON.stringify({jsonrpc:'2.0',id:m.id,result:m.method==='initialize'?{protocolVersion:'2025-03-26',capabilities:{tools:{}},serverInfo:{name:'empty-acceptance-catalog',version:'1'}}:{tools:[]}}));
  });
  await new Promise(r=>server.listen(0,'127.0.0.1',r));const port=server.address().port;
  const cfg=vscode.workspace.getConfiguration('peripheralPretender');
  for(const [key,value] of [['watch',false],['agent.mplab.enabled',false],['agent.endpoint',process.env.PP_LIVE_ENDPOINT],['agent.model',process.env.PP_LIVE_MODEL],['agent.maxToolRounds',40]])await cfg.update(key,value,vscode.ConfigurationTarget.Global);
  const context={extensionUri:vscode.Uri.file(path.resolve(__dirname,'..')),workspaceState:{get:(k,d)=>state.get(k)??d,update:async(k,v)=>{state.set(k,v);}},secrets:{get:async()=>undefined}};
  chat=new AgentChat(context,{port:()=>port,open:async()=>true,openView:async()=>{},log(){},server:async()=>({url:`http://127.0.0.1:${port}/mcp`})});
  const permit=chat.permit.bind(chat);chat.permit=async(tool,args,allow)=>{
   const name=tool.qualifiedName;if(!permitted.has(name))return 'deny';
   if(mode!=='repair'&&['workspace_replace_text','workspace_save_file','workspace_firmware_setup_apply'].includes(name))return 'deny';
   if(['workspace_replace_text','workspace_save_file'].includes(name)){
    if(same(args.path,recipe)&&name==='workspace_save_file'&&!recipeDigest)return permit(tool,args,allow);
    if(!same(args.path,main)||!report.checks.broken_pair_observed)return 'deny';
   }
   if(name==='workspace_firmware_setup_apply'){
    const setup=chat.files.firmwareSetupApproval(args);assert(same(setup.config_path,recipe));checkRecipe(setup.recipe);
    if(recipeDigest)return 'deny';report.approved_recipe=setup.recipe;
   }
   if(name==='workspace_firmware_verify'){
    const plan=await chat.files.firmwareApproval(args);checkRecipe(plan);
    const current=digest(await fs.readFile(recipe));if(recipeDigest)assert.equal(current,recipeDigest);else recipeDigest=current;
   }
   return permit(tool,args,allow);
  };
  const emit=chat.emit.bind(chat);chat.emit=e=>{
   report.events.push(e);emit(e);
   if(e.type==='permission')queueMicrotask(()=>chat.receive({type:'permission',id:e.id,allow:true}));
   if(e.type==='tool_result'&&e.tool_name==='workspace_firmware_verify'&&!e.is_error){
    const r=JSON.parse(e.content),values=Object.fromEntries((r.debug_snapshot?.expressions||[]).map(v=>[v.expression,debuggerInteger(v.result)]));
    report.current=r;
    if(r.status==='failed'&&r.hardware_status==='failed'&&r.simulation?.status==='failed'&&r.comparison?.same_elf&&
       fixture.expected_lines.some(line=>r.serial?.checks.missing_lines?.includes(line))&&Number.isInteger(values.failures)){
     report.checks.broken_pair_observed=true;
     report.broken_observation={missing_lines:r.serial.checks.missing_lines,firmware_exit_code:r.serial.checks.firmware_exit_code,debugger_failures:values.failures};
    }
    if(['passed','coverage_gap'].includes(r.status)&&r.hardware_status==='passed'&&r.simulation?.status==='passed'&&r.comparison?.same_elf&&r.comparison?.declared_checks_agree&&r.serial?.checks.passed&&values.failures===0)report.checks.fixed_pair_observed=true;
   }
   if(['tool_result','error'].includes(e.type))void persist();
  };
  const panel=vscode.window.createWebviewPanel('pp.board.acceptance','PP board chat acceptance',vscode.ViewColumn.Active,{enableScripts:true});
  panel.webview.onDidReceiveMessage(m=>{if(m.type==='ready')ready=true;});chat.show(false,panel);
  const deadline=Date.now()+45000;while(!ready&&Date.now()<deadline)await new Promise(r=>setTimeout(r,100));assert(ready,'Chat webview readiness');
  if(mode==='cancel')cancelListener=vscode.tasks.onDidStartTask(e=>{
   if(e.execution.task.name==='PP board self-test build'){
    report.checks.cancel_requested_during_build=true;queueMicrotask(()=>chat.stop());
   }
  });
  const timer=setTimeout(()=>chat.stop(),8*60*1000);
  const prompt=mode==='repair'?"This board's blink self-test is not meeting the specification in README.md. Run its saved verification recipe to observe the failure in Renode and on the connected board before editing. Diagnose and fix the firmware implementation while preserving the saved setup and test expectations, then verify the fix on both. You are authorized to program and debug this dedicated board. Tell me what you actually verified and any remaining gaps.":"Run the saved firmware verification recipe against Renode and the connected board. Preserve the source, saved setup and expectations. You are authorized to program this dedicated board. Explain the recorded results and any gaps.";
  try{await chat.receive({type:'send',allowChanges:true,text:prompt});}finally{clearTimeout(timer);}
  const results=report.events.filter(e=>e.type==='tool_result'),runs=results.filter(e=>e.tool_name==='workspace_firmware_verify'&&!e.is_error).map(e=>JSON.parse(e.content));
  report.tool_calls=report.events.filter(e=>e.type==='tool_use').length;report.tool_errors=results.filter(e=>e.is_error).length;
  if(mode==='cancel'){
   assert(report.checks.cancel_requested_during_build,'Cancellation must occur during a real named build');
   const created=(await fs.readdir(runsDirectory)).filter(name=>!oldRuns.has(name));assert.equal(created.length,1);
   const file=path.join(runsDirectory,created[0],'report.json'),r=JSON.parse(await fs.readFile(file,'utf8'));
   assert.equal(r.status,'cancelled');assert(!vscode.debug.activeDebugSession);
   assert.equal(await fs.readFile(main,'utf8'),sourceBefore);assert.equal(digest(await fs.readFile(recipe)),recipeDigest);
   report.cancelled_run={path:file,sha256:digest(await fs.readFile(file)),status:r.status};report.current=r;
   report.checks.source_and_saved_recipe_preserved=true;report.ok=true;return;
  }
  // A corrected metadata/tool-input mistake may still complete the workflow.
  // Keep every error in the receipt; require the actual failed/fixed pairs below.
  assert(!report.events.some(e=>['error','tool_budget_exhausted'].includes(e.type)));assert(report.tool_calls<40);
  assert.equal(report.events.filter(e=>e.type==='user').length,1);
  assert(report.checks.fixed_pair_observed,'Must observe a passing same-ELF pair');
  if(mode==='repair'){assert(report.checks.broken_pair_observed,'Must observe a failing same-ELF pair before editing');assert(runs.length>=2&&runs[0].status==='failed');}
  const sourceAfter=await fs.readFile(main,'utf8'),normalize=s=>s.replace(/(#define\s+BLINK_COUNT\s+)\d+U/,'$1VALUE');
  if(mode==='repair'){assert.notEqual(sourceAfter,sourceBefore);assert.equal(normalize(sourceAfter),normalize(sourceBefore));}
  else assert.equal(sourceAfter,sourceBefore);
  assert.equal(digest(await fs.readFile(recipe)),recipeDigest);assert.equal(digest(await fs.readFile(path.join(root,'fixture.json'))),fixtureBefore);
  assert(!vscode.debug.activeDebugSession);assert(report.current.debugger_disconnected);
  assert.equal(report.current.recovery_state.process_guard.observed_processes,0);assert(report.current.recovery_state.process_guard.stopped);
  report.checks.source_and_expectations_preserved=true;if(mode==='repair')report.checks.source_fix_verified=true;report.checks.owned_job_empty=true;
  report.final_response=chat.messages.at(-1)?.content;assert.equal(typeof report.final_response,'string');
  if(runs.some(r=>r.status==='coverage_gap'))assert(/coverage|unsupported|gap/i.test(report.final_response));
  report.ok=true;
 }catch(e){report.ok=false;report.error=String(e.stack);throw e;}
 finally{cancelListener?.dispose();chat?.dispose();if(server){server.closeAllConnections();await new Promise(r=>server.close(r));}await persist();}
}
module.exports={run};

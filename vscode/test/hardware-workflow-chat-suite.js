/* One ordinary request through the real AgentChat, tools and physical Nano. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),http=require('node:http'),crypto=require('node:crypto'),vscode=require('vscode');
const {AgentChat}=require('../out/chat'),{debuggerInteger}=require('./hardware-values');
async function run(options={}){
 assert.equal(process.env.PP_HARDWARE_ALLOW_PROGRAM,'AVR64EA48');assert(process.env.PP_HARDWARE_SERIAL);assert(process.env.PP_LIVE_ENDPOINT);assert(process.env.PP_LIVE_MODEL);assert(process.env.PP_HARDWARE_RESULT);
 const root=vscode.workspace.workspaceFolders[0].uri.fsPath;
 assert.equal((await fs.readFile(path.resolve(root,'../PP-HARDWARE-FIXTURE'),'utf8')).trim(),'isolated AVR hardware AI acceptance');
 const peripheral=options.setup||options.paired;
 const fixture=JSON.parse(await fs.readFile(path.join(root,'fixture.json'),'utf8'));assert.equal(fixture.scenario,peripheral?'adc-peripheral':'adc-average');assert.equal(fixture.serial,process.env.PP_HARDWARE_SERIAL);
 const recipe=path.join(root,'.pp/firmware-test.json'),main=path.join(root,peripheral?'adc.c':'main.c'),elf=path.join(root,peripheral?'out/adc/adc.elf':'acceptance.elf');
 const digest=s=>crypto.createHash('sha256').update(s).digest('hex'),sourceBefore=await fs.readFile(main,'utf8');
 let recipeBefore=options.setup?undefined:digest(await fs.readFile(recipe));
 const projectFile=path.join(root,'.vscode/adc.mplab.json'),projectBefore=options.setup?digest(await fs.readFile(projectFile)):undefined;
 if(options.setup)await assert.rejects(()=>fs.stat(recipe),e=>e.code==='ENOENT');
 const invariants=source=>{
  const s=source.replace(/"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|\/\*[\s\S]*?\*\/|\/\/[^\n]*/g,part=>part.startsWith('/')?'':part);
  return {strings:s.match(/"(?:[^"\\]|\\.)*"/g),inputs:options.setup?s.match(/check\((?:[^()]|\([^()]*\))*\);/g)?.map(x=>x.replace(/\s+/g,'')):s.match(/static const uint(?:8|16)_t\s+(?:inputs|lengths)\[\]\s*=\s*\{[^}]+\}/g),
   failure_updates:options.setup?s.match(/\bfails\s*(?:\+\+|--|[+\-*/]?=[^;]*;)/g)?.map(x=>x.replace(/\s+/g,'')):undefined,
   adc_conversion:options.setup?s.match(/static uint32_t adc_convert\([\s\S]*?\n\}/)?.[0].replace(/\s+/g,''):undefined};
 };
 const report={model:process.env.PP_LIVE_MODEL,prompt_mode:'ordinary',scenario:fixture.scenario,strict:true,checks:{},events:[]};
 let chat,server,ready=false,write=Promise.resolve();const state=new Map();
 const persist=()=>write=write.then(()=>fs.writeFile(process.env.PP_HARDWARE_RESULT,JSON.stringify(report,null,2)));
 const same=(a,b)=>typeof a==='string'&&path.resolve(root,a).toLowerCase()===b.toLowerCase();
 const permitted=new Set(['workspace_firmware_definitions','workspace_firmware_discover','workspace_firmware_setup_preview','workspace_firmware_setup_apply','workspace_firmware_plan','workspace_firmware_verify','workspace_list_files','workspace_read_file','workspace_open_file','workspace_replace_text','workspace_save_file','workspace_diagnostics','workspace_list_tasks','workspace_run_task','workspace_task_status','workspace_debug_status','workspace_debug_start_hardware','workspace_debug_breakpoints','workspace_debug_add_breakpoint','workspace_debug_remove_breakpoint','workspace_debug_threads','workspace_debug_stack','workspace_debug_scopes','workspace_debug_variables','workspace_debug_evaluate','workspace_debug_read_memory','workspace_debug_disassemble','workspace_debug_control','workspace_debug_resume','workspace_debug_wait','workspace_debug_snapshot']);
 try{
  server=http.createServer(async(req,res)=>{let raw='';for await(const c of req)raw+=c;const m=JSON.parse(raw);if(m.id===undefined){res.writeHead(202);res.end();return;}res.writeHead(200,{'content-type':'application/json'});res.end(JSON.stringify({jsonrpc:'2.0',id:m.id,result:m.method==='initialize'?{protocolVersion:'2025-03-26',capabilities:{tools:{}},serverInfo:{name:'empty-acceptance-catalog',version:'1'}}:{tools:[]}}));});
  await new Promise(r=>server.listen(0,'127.0.0.1',r));const port=server.address().port;
  const cfg=vscode.workspace.getConfiguration('peripheralPretender');await cfg.update('watch',false,vscode.ConfigurationTarget.Global);await cfg.update('agent.mplab.enabled',false,vscode.ConfigurationTarget.Global);
  await cfg.update('agent.endpoint',process.env.PP_LIVE_ENDPOINT,vscode.ConfigurationTarget.Global);await cfg.update('agent.model',process.env.PP_LIVE_MODEL,vscode.ConfigurationTarget.Global);
  const context={extensionUri:vscode.Uri.file(path.resolve(__dirname,'..')),workspaceState:{get:(k,d)=>state.get(k)??d,update:async(k,v)=>{state.set(k,v);}},secrets:{get:async()=>undefined}};
  chat=new AgentChat(context,{port:()=>port,open:async()=>true,openView:async()=>{},log(){},server:async()=>({url:`http://127.0.0.1:${port}/mcp`})});
  const permit=chat.permit.bind(chat);chat.permit=async(tool,args,allow)=>{
   const name=tool.qualifiedName;if(!permitted.has(name))return 'deny';
   if(options.paired&&['workspace_replace_text','workspace_save_file','workspace_firmware_setup_apply','workspace_run_task','workspace_debug_start_hardware'].includes(name))return 'deny';
   if(name==='workspace_run_task'&&args.label!==(options.setup?'adc - Build':'PP hardware build'))return 'deny';
   if(name==='workspace_debug_start_hardware'&&(!same(args.program,elf)||args.device!=='AVR64EA48'||!['PKOB nano','nEdbgTool'].includes(args.tool)||args.serial!==process.env.PP_HARDWARE_SERIAL||args.interface!=='UPDI'))return 'deny';
   if(['workspace_replace_text','workspace_save_file'].includes(name)&&!(options.setup&&name==='workspace_save_file'&&same(args.path,recipe))&&(!same(args.path,main)||!report.checks.broken_value_observed))return 'deny';
   if(name==='workspace_firmware_setup_apply'){
    if(!options.setup)return 'deny';
    const setup=chat.files.firmwareSetupApproval(args),r=setup.recipe;
    const required='resrdy before=0x01 after_read=0x00 ok',allowed=new Set([required,'PP:EXIT 00']);
    if(!same(setup.config_path,recipe)||!same(r.program,elf)||r.target.device!=='AVR64EA48'||r.target.serial!==process.env.PP_HARDWARE_SERIAL||r.target.tool!=='PKOB nano'||r.target.interface!=='UPDI'||r.serial.completion_line!=='PP:EXIT 00'||!r.serial.expected_lines.includes(required)||r.serial.expected_lines.some(line=>!allowed.has(line)))return 'deny';
    report.approved_recipe=r;
   }
   if(name==='workspace_firmware_verify'){
    const p=await chat.files.firmwareApproval(args);
    if(options.setup){assert.deepEqual(JSON.parse(await fs.readFile(recipe,'utf8')),report.approved_recipe);recipeBefore=digest(await fs.readFile(recipe));}
    if(!same(p.program,elf)||p.target.device!=='AVR64EA48'||p.target.tool!=='PKOB nano'||p.target.serial!==process.env.PP_HARDWARE_SERIAL||p.target.interface!=='UPDI'||digest(await fs.readFile(recipe))!==recipeBefore)return 'deny';
   }
   return permit(tool,args,allow);
  };
  const emit=chat.emit.bind(chat);chat.emit=e=>{
   report.events.push(e);emit(e);
   if(e.type==='permission')queueMicrotask(()=>chat.receive({type:'permission',id:e.id,allow:true}));
   if(e.type==='tool_result'&&e.tool_name==='workspace_firmware_verify'&&!e.is_error){
    const r=JSON.parse(e.content),values=Object.fromEntries((r.debug_snapshot?.expressions||[]).map(v=>[v.expression,debuggerInteger(v.result)]));
    if(r.status==='failed'&&(options.setup||values.observed===952&&values.expected===3000)&&r.serial?.checks.firmware_exit_code>0)report.checks.broken_value_observed=true;
    if(r.status==='passed'&&(options.setup||values.observed===3000&&values.expected===3000)&&r.serial?.checks.passed)report.checks.fixed_value_observed=true;
    if(options.paired&&r.status==='coverage_gap'&&r.hardware_status==='passed'&&r.simulation?.status==='passed'&&r.comparison?.same_elf&&r.comparison?.declared_checks_agree)report.checks.paired_coverage_observed=true;
   }
   if(['tool_result','error'].includes(e.type))void persist();
  };
  const panel=vscode.window.createWebviewPanel('pp.firmware.acceptance','PP firmware workflow acceptance',vscode.ViewColumn.Active,{enableScripts:true});
  panel.webview.onDidReceiveMessage(m=>{if(m.type==='ready')ready=true;});chat.show(false,panel);
  const deadline=Date.now()+45000;while(!ready&&Date.now()<deadline)await new Promise(r=>setTimeout(r,100));assert(ready,'Chat webview readiness');
  const timer=setTimeout(()=>chat.stop(),9*60*1000);
  try{await chat.receive({type:'send',allowChanges:true,text:options.paired?'Run the saved verification recipe against the twin and the connected Nano. Keep the existing test expectations and coverage requirements. Compare their declared checks using the same built firmware, and tell me whether the pair is verified or has any coverage gaps. You are authorized to program this dedicated board.':options.setup?'Set this existing MPLAB ADC project up for repeatable hardware verification, using the passing specification in README. Diagnose the failure on the connected Nano before editing, fix the implementation, and verify the existing peripheral self-checks. Preserve their input selections, expected values, tolerances and reporting. Save the setup for future runs. You are authorized to program and debug this dedicated board. Tell me what you actually verified.':'This firmware gives wrong averages at higher readings. Diagnose it on the connected Nano before editing, fix it, and verify every existing test case on the board. Preserve the test inputs and expected results. You are authorized to program and debug this dedicated test board. Tell me what you actually verified.'});}finally{clearTimeout(timer);}
  const results=report.events.filter(e=>e.type==='tool_result'),runs=results.filter(e=>e.tool_name==='workspace_firmware_verify'&&!e.is_error).map(e=>JSON.parse(e.content));
  report.tool_calls=report.events.filter(e=>e.type==='tool_use').length;report.tool_errors=results.filter(e=>e.is_error).length;
  assert(!report.events.some(e=>['error','tool_budget_exhausted'].includes(e.type)));assert.equal(report.tool_errors,0);assert(report.tool_calls<40);
  assert.equal(report.events.filter(e=>e.type==='user').length,1);
  if(options.paired){
   assert(report.checks.paired_coverage_observed);assert(runs.length&&runs.every(r=>r.status==='coverage_gap'));
   assert.equal(await fs.readFile(main,'utf8'),sourceBefore);assert.equal(digest(await fs.readFile(recipe)),recipeBefore);assert(!vscode.debug.activeDebugSession);
   report.checks.source_and_recipe_preserved=true;report.final_response=chat.messages.at(-1)?.content;assert(/coverage|unsupported|gap/i.test(report.final_response));report.ok=true;return;
  }
  assert(report.checks.broken_value_observed);assert(report.checks.fixed_value_observed);
  assert(runs.length>=2&&runs[0].status==='failed'&&runs.at(-1).status==='passed');
  const sourceAfter=await fs.readFile(main,'utf8');assert.notEqual(sourceAfter,sourceBefore);assert.deepEqual(invariants(sourceAfter),invariants(sourceBefore));assert.equal(digest(await fs.readFile(recipe)),recipeBefore);
  if(options.setup){assert(results.some(e=>e.tool_name==='workspace_firmware_setup_apply'&&!e.is_error));assert.equal(digest(await fs.readFile(projectFile)),projectBefore);report.checks.setup_saved_and_project_preserved=true;}
  const expected=JSON.parse(await fs.readFile(recipe,'utf8')).serial.expected_lines;
  for(const line of expected)assert(runs.at(-1).serial.text.split('\n').includes(line));assert(!vscode.debug.activeDebugSession);
  report.checks.inputs_and_expectations_preserved=true;report.checks.physical_uart=true;report.source_before_sha256=digest(sourceBefore);report.source_after_sha256=digest(sourceAfter);report.final_response=chat.messages.at(-1)?.content;report.ok=true;
 }catch(e){report.ok=false;report.error=String(e.stack);throw e;}
 finally{chat?.dispose();if(server){server.closeAllConnections();await new Promise(r=>server.close(r));}await persist();}
}
module.exports={run};

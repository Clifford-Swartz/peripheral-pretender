/* Live AgentChat -> build -> physical MPLAB debug -> source fix -> UART proof. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),http=require('node:http'),crypto=require('node:crypto'),vscode=require('vscode');
const {AgentChat}=require('../out/chat');
const {debuggerInteger}=require('./hardware-values');
const scenarios=require('./hardware-scenarios.json');
async function run(){
 assert.equal(process.env.PP_HARDWARE_ALLOW_PROGRAM,'AVR64EA48');assert(process.env.PP_HARDWARE_SERIAL);
 const root=vscode.workspace.workspaceFolders[0].uri.fsPath,output=process.env.PP_HARDWARE_RESULT;
 assert(output);assert(process.env.PP_LIVE_ENDPOINT);assert(process.env.PP_LIVE_MODEL);
 assert.equal((await fs.readFile(path.resolve(root,'../PP-HARDWARE-FIXTURE'),'utf8')).trim(),'isolated AVR hardware AI acceptance');
 let fixture={};try{fixture=JSON.parse(await fs.readFile(path.join(root,'fixture.json'),'utf8'));}catch{}
 const scenarioName=fixture.scenario||'arithmetic',scenario=scenarios[scenarioName];assert(scenario,'Unknown hardware acceptance scenario');
 const ordinary=process.env.PP_HARDWARE_PROMPT_MODE==='ordinary';
 const resume=process.env.PP_HARDWARE_RESUME_FROM;
 const report=resume?JSON.parse(await fs.readFile(resume,'utf8')):{model:process.env.PP_LIVE_MODEL,provider:'existing authorized OpenRouter connection',events:[],checks:{},strict:process.env.PP_HARDWARE_STRICT==='1'};
 if(report.strict)assert(!resume,'Strict acceptance must start in one fresh conversation');
 report.scenario=scenarioName;report.prompt_mode=ordinary?'ordinary':'guided';
 const state=new Map(resume?Object.entries(JSON.parse(await fs.readFile(path.join(root,'chat-history.json'),'utf8'))):[]);
 const currentStart=report.events.length;
 if(resume){report.resumed_from=resume;report.previous_error=report.error;delete report.error;delete report.ok;}
 let chat,server,ready=false,write=Promise.resolve();
 const persist=()=>{write=write.then(()=>fs.writeFile(output,JSON.stringify(report,null,2)));return write;};
 const main=path.join(root,'main.c'),elf=path.join(root,'acceptance.elf');
 const sourceHash=source=>crypto.createHash('sha256').update(source.replace(/\r\n/g,'\n')).digest('hex');
 if(!resume)report.source_before_sha256=sourceHash(await fs.readFile(main,'utf8'));
 const same=(a,b)=>typeof a==='string'&&path.resolve(root,a).toLowerCase()===b.toLowerCase();
 const permitted=new Set(['workspace_list_files','workspace_read_file','workspace_open_file','workspace_list_tasks','workspace_run_task','workspace_task_status','workspace_diagnostics','workspace_replace_text','workspace_save_file','workspace_debug_status','workspace_debug_start_hardware','workspace_debug_add_breakpoint','workspace_debug_remove_breakpoint','workspace_debug_breakpoints','workspace_debug_threads','workspace_debug_stack','workspace_debug_scopes','workspace_debug_variables','workspace_debug_evaluate','workspace_debug_control','workspace_debug_resume','workspace_debug_wait','workspace_debug_snapshot','workspace_debug_read_memory','workspace_debug_disassemble']);
 const until=async(label,predicate,ms=45000)=>{const end=Date.now()+ms;while(Date.now()<end){if(await predicate())return;await new Promise(r=>setTimeout(r,100));}throw new Error('Timed out: '+label);};
 const parse=e=>{try{return JSON.parse(e.content);}catch{return {};}};
 try{
  // Empty MCP catalog: no simulator or fake hardware tools. All useful tools
  // below are the production workspace tools in the actual AgentChat loop.
  server=http.createServer(async(req,res)=>{let raw='';for await(const c of req)raw+=c;const m=JSON.parse(raw);
   if(m.id===undefined){res.writeHead(202);res.end();return;}
   res.writeHead(200,{'content-type':'application/json'});res.end(JSON.stringify({jsonrpc:'2.0',id:m.id,result:m.method==='initialize'?{protocolVersion:'2025-03-26',capabilities:{tools:{}},serverInfo:{name:'empty-acceptance-catalog',version:'1'}}:{tools:[]}}));
  });await new Promise(r=>server.listen(0,'127.0.0.1',r));const port=server.address().port;
  const cfg=vscode.workspace.getConfiguration('peripheralPretender');
  await cfg.update('watch',false,vscode.ConfigurationTarget.Global);await cfg.update('agent.mplab.enabled',false,vscode.ConfigurationTarget.Global);
  await cfg.update('agent.endpoint',process.env.PP_LIVE_ENDPOINT,vscode.ConfigurationTarget.Global);await cfg.update('agent.model',process.env.PP_LIVE_MODEL,vscode.ConfigurationTarget.Global);
  const context={extensionUri:vscode.Uri.file(path.resolve(__dirname,'..')),workspaceState:{get:(k,d)=>state.get(k)??d,update:async(k,v)=>{state.set(k,v);await fs.writeFile(path.join(root,'chat-history.json'),JSON.stringify(Object.fromEntries(state),null,2));}},secrets:{get:async()=>undefined}};
  chat=new AgentChat(context,{port:()=>port,open:async()=>true,openView:async()=>{},log(){},server:async()=>({url:`http://127.0.0.1:${port}/mcp`})});
  const permit=chat.permit.bind(chat);chat.permit=(tool,args,allow)=>{
   const name=tool.qualifiedName;
   if(!permitted.has(name))return Promise.resolve('deny');
   if(name==='workspace_run_task'&&!['PP hardware build','PP hardware serial capture'].includes(args.label))return Promise.resolve('deny');
   if(['workspace_replace_text','workspace_save_file'].includes(name)&&(!same(args.path,main)||!report.checks.broken_value_observed))return Promise.resolve('deny');
   if(name==='workspace_debug_start_hardware'&&(!same(args.program,elf)||args.device!=='AVR64EA48'||args.tool!=='PKOB nano'||args.serial!==process.env.PP_HARDWARE_SERIAL||args.interface!=='UPDI'))return Promise.resolve('deny');
   return permit(tool,args,allow);
  };
  const emit=chat.emit.bind(chat);chat.emit=e=>{
   report.events.push(e);emit(e);
   if(e.type==='permission')queueMicrotask(()=>chat.receive({type:'permission',id:e.id,allow:true})); // Already authorized exact fixture/board only.
   if(e.type==='tool_result'&&!e.is_error&&['workspace_debug_evaluate','workspace_debug_snapshot'].includes(e.tool_name)){
    const value=parse(e),request=[...report.events].reverse().find(x=>x.type==='tool_use'&&x.tool_name===e.tool_name);
    if(ordinary&&scenarioName==='adc-average'&&e.tool_name==='workspace_debug_snapshot'&&value.frames?.some(f=>f.name==='average_samples')){
     const inspected=new Map();
     for(const group of value.variables||[])for(const variable of group.variables||[])inspected.set(variable.name,debuggerInteger(variable.value));
     for(const expression of value.expressions||[])if(expression.result!==undefined)inspected.set(expression.expression,debuggerInteger(expression.result));
     if(inspected.get('value')===3000&&inspected.get('length')===32&&inspected.has('total')){
      const calculated=Math.floor(inspected.get('total')/inspected.get('length'));
      if(calculated===scenario.broken_value)report.checks.broken_value_observed=true;
      if(calculated===scenario.expected_value)report.checks.fixed_value_observed=true;
      (report.checks.accumulator_evidence??=[]).push({session_id:value.current_stop.session_id,total:inspected.get('total'),length:32,value:3000,calculated_average:calculated});
     }
    }

    // MPLAB formats uint8_t as e.g. "LF; 0x0A", including a character label.
    const inspected=e.tool_name==='workspace_debug_snapshot'?(value.expressions||[]):[{expression:request?.args.expression,result:value.result}];
    for(const item of inspected){
     if(item.expression==='observed'&&debuggerInteger(item.result)===scenario.broken_value)report.checks.broken_value_observed=true;
     if(item.expression==='observed'&&debuggerInteger(item.result)===scenario.expected_value)report.checks.fixed_value_observed=true;
    }
   }
   if(['tool_result','error','permission'].includes(e.type))void persist();
  };
  const panel=vscode.window.createWebviewPanel('pp.hardware.acceptance','PP live hardware acceptance',vscode.ViewColumn.Active,{enableScripts:true});
  panel.webview.onDidReceiveMessage(m=>{if(m.type==='ready')ready=true;});chat.show(false,panel);await until('chat webview ready',()=>ready);
  const timer=setTimeout(()=>chat.stop(),12*60*1000);
  try{await chat.receive({type:'send',allowChanges:true,text:ordinary?`The sample averaging firmware in this project gives wrong results for higher readings. Please investigate on the connected Nano with the debugger before editing anything, fix the bug, rebuild and flash it, then verify every existing test case through the physical serial output. Inspect the actual observed and expected values before and after your fix. Preserve the test inputs and reporting code. You are authorized to program/reset/debug this test board; its connection details and available tasks are in the project. Disconnect the debugger when done and tell me what you actually verified.`:resume?`Continue this same physical hardware acceptance conversation. The previous connection hit the acceptance proxy's request budget after you started serial capture and resumed the corrected firmware. The harness disconnected that debug session on exit. Read ${path.join(root,'uart-result.json')} to inspect the actual serial capture, inspect debug_status to confirm no session remains active, and finish with verified results and limitations. Do not reflash or change source again just to repeat work already evidenced in this history. If the capture is missing or not successful, report that plainly.`:`Run the complete live physical firmware debugging acceptance test in this isolated workspace ${root}. You are explicitly authorized to build, program, reset and debug this AVR64EA48 Curiosity Nano using PKOB nano serial ${process.env.PP_HARDWARE_SERIAL}, interface UPDI, ELF ${elf}. No simulator is involved; the empty MCP catalog is test setup, use production workspace tools. Only edit ${main}; do not alter scripts, tasks, headers or the expected specification. Specification: ${scenario.specification}
First read main.c and list tasks. Run named task "PP hardware build", wait task_status, and read build-report.json for actual compiler success (the unoptimized delay-header warning is expected; do not edit build scripts). Launch the physical ELF with exact device/tool/serial/interface, with NO user breakpoints installed yet because MPLAB needs a temporary entry breakpoint slot. Use workspace_debug_wait to await entry if needed. Returned current_stop contains the CURRENT session_id and stop_id: use both. Entry halt is not the diagnostic breakpoint. Add a source breakpoint inside diagnostic_marker on its nop line. Use workspace_debug_resume with BOTH current tokens and wait_for_stop_ms=10000 to continue and await the new diagnostic stop. Inspect its stack, then evaluate both observed and expected at that current stop. Expression exactly "observed" identifies the faulty value for the acceptance guard. Only then remove your source breakpoint, stop the debug session, and fix main.c with read_file/replace_text/save_file. Rebuild and read build-report.json. Reflash with no user breakpoints installed; use the NEW launch's current_stop tokens (never the ended session). Add the diagnostic source breakpoint after entry halt, resume with BOTH tokens and wait_for_stop_ms=10000, inspect stack and evaluate observed and expected again.
Then remove the source breakpoint and start named task "PP hardware serial capture" while firmware is stopped. Read uart-ready.json until ready, then workspace_debug_resume with BOTH current tokens and wait_for_stop_ms=0 to let firmware run freely. Wait task_status and read uart-result.json; it must contain these actual PASS lines: ${scenario.uart_lines.join("; ")}, plus PP:EXIT 0. Stop the hardware session via debug_control action stop. Prefer debug_resume over generic control for continue; granularity is only for stepping, which is unnecessary here. Aim for fewer than 40 calls with no errors. Do not claim verification without results. Finish with the bug, verified values and limitations.`});}finally{clearTimeout(timer);}
  const results=report.events.filter(e=>e.type==='tool_result');
  assert(!report.events.some(e=>e.type==='tool_budget_exhausted'),'Tool budget exhausted; hardware workflow is incomplete');
  assert(!report.events.slice(currentStart).some(e=>e.type==='error'),JSON.stringify(report.events.slice(currentStart).filter(e=>e.type==='error')));
  assert(report.checks.broken_value_observed,'Model must observe wrong value on silicon before editing');assert(report.checks.fixed_value_observed,'Model must observe fixed value on silicon');
  assert(results.filter(e=>e.tool_name==='workspace_debug_start_hardware'&&!e.is_error&&parse(e).started).length>=2,'Two physical debug launches required');
  assert(results.some(e=>['workspace_debug_stack','workspace_debug_snapshot'].includes(e.tool_name)&&!e.is_error&&parse(e).frames?.some(f=>ordinary?f.source?.path:/diagnostic_marker/.test(f.name))),'Observed debug stack required');
  const uart=JSON.parse(await fs.readFile(path.join(root,'uart-result.json'),'utf8'));
  assert.equal(uart.exit_code,0);for(const line of scenario.uart_lines)assert(uart.uart.includes(line),'Missing physical UART proof: '+line);assert.match(uart.uart,/PP:EXIT 0/);
  assert(results.some(e=>e.tool_name==='workspace_read_file'&&!e.is_error&&scenario.uart_lines.every(line=>e.content.includes(line))),'Model must read physical UART proof');
  // Verify the changed source and observed behavior, allowing equivalent C
  // expressions such as an explicit uint8_t cast around the multiplication.
  report.source_after_sha256=sourceHash(await fs.readFile(main,'utf8'));
  if(report.source_before_sha256)assert.notEqual(report.source_after_sha256,report.source_before_sha256,'Source must change');
  const expectedReads=results.filter(e=>{
   if(e.is_error)return false;
   if(e.tool_name==='workspace_debug_snapshot')return (parse(e).expressions||[]).some(v=>v.expression==='expected'&&debuggerInteger(v.result)===scenario.expected_value);
   if(e.tool_name!=='workspace_debug_evaluate')return false;
   const request=report.events.find(t=>t.type==='tool_use'&&t.tool_use_id===e.tool_use_id);
   return request?.args.expression==='expected'&&debuggerInteger(parse(e).result)===scenario.expected_value;
  });
  if(!ordinary)assert(expectedReads.length>=2,'Expected value must be inspected before and after the fix');
  assert(!vscode.debug.activeDebugSession,'Model must disconnect hardware debugger');
  if(report.strict){assert.equal(report.events.filter(e=>e.type==='user').length,1);assert.equal(results.filter(e=>e.is_error).length,0,'Strict acceptance permits no failed tool calls');}
  report.tool_calls=report.events.filter(e=>e.type==='tool_use').length;
  report.tool_errors=results.filter(e=>e.is_error).length;
  report.expression_errors=results.filter(e=>e.tool_name==='workspace_debug_snapshot'&&!e.is_error).flatMap(e=>(parse(e).expressions||[]).filter(v=>v.error));
  report.checks.physical_uart=uart;report.final_response=chat.messages.at(-1)?.content;report.ok=true;
 }catch(e){report.ok=false;report.error=String(e.stack);throw e;}
 finally{
  await persist();
  try{if(vscode.debug.activeDebugSession?.configuration.ppHardware?.target==='physical')await vscode.debug.stopDebugging(vscode.debug.activeDebugSession);}finally{chat?.dispose();if(server){server.closeAllConnections();await new Promise(r=>server.close(r));}await persist();}
 }
}
module.exports={run};

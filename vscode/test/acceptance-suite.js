/* Actual AgentChat/native webview + stdio/HTTP MCP + MPLAB + GDB/QEMU.
 * Scripted or explicitly configured live model; isolated workspace only. */
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),http=require('node:http'),crypto=require('node:crypto'),vscode=require('vscode');
const {AgentChat}=require('../out/chat');
const sha=buffer=>crypto.createHash('sha256').update(buffer).digest('hex');
async function run(){
 const root=vscode.workspace.workspaceFolders[0].uri.fsPath,repo=path.resolve(__dirname,'../..'),extension=path.join(repo,'vscode');
 const project=path.join(root,'.vscode/rotary.mplab.json'),app=path.join(root,'application/main.c'),header=path.join(root,'config/src/config/default/peripheral/port/plib_port.h');
 const target='accept_'+Date.now().toString(36),alias='PP_'+target.toUpperCase(),output=process.env.PP_ACCEPTANCE_RESULT;
 const live=process.env.PP_LIVE_ENDPOINT;let liveScope=!!live;
 const report={model:live?process.env.PP_LIVE_MODEL:'local deterministic fixture; external model not tested',provider:live?'existing JAC OpenRouter connection via credential-isolating local proxy':'local fixture',target,checks:{}};
 let chat,server,api,mode='workflow',index=0,emitted=0,handlerError,originalApp,permissionMode='allow',events=[],ready=false;
 const stateFile=path.join(root,'.pp-acceptance-history.json'),state=new Map();
 const persist=async()=>fs.writeFile(stateFile,JSON.stringify(Object.fromEntries(state)));
 const context={extensionUri:vscode.Uri.file(extension),workspaceState:{get:(k,d)=>state.get(k)??d,update:async(k,v)=>{state.set(k,v);await persist();}},secrets:{get:async()=>undefined}};
 const until=async(label,predicate,ms=60000)=>{const end=Date.now()+ms;for(;;){const value=await predicate();if(value)return value;if(Date.now()>end)throw new Error('Timeout: '+label);await new Promise(r=>setTimeout(r,100));}};
 const send=(res,name,args)=>{res.writeHead(200,{'content-type':'text/event-stream'});const delta=name?{tool_calls:[{index:0,id:'accept-'+(++emitted),type:'function',function:{name,arguments:JSON.stringify(args||{})}}]}:{content:'Acceptance workflow completed.'};res.end('data: '+JSON.stringify({choices:[{delta,finish_reason:name?'tool_calls':'stop'}]})+'\n\ndata: [DONE]\n\n');};
 const integration={path:project,generated_configuration:path.join(root,'config/src/config/default'),application_files:[app],source_configuration:'pic32cm_mc00_curiosity_pro',target_configuration:target};
 let plan,version,token;
 const old='#include <stdint.h>';let broken;
 async function makeChat(){
  const instance=new AgentChat(context,{port:()=>api.port(),open:async()=>true,openView:async()=>{},log:()=>{},server:port=>({command:process.env.PP_DEBUG_TEST_PYTHON,args:['-c',`import sys,runpy;sys.path.insert(0,${JSON.stringify(repo)});runpy.run_module('tools.pp_mcp',run_name='__main__')`],env:{PP_BENCH_URL:`http://127.0.0.1:${port}`}})});
  const originalPermit=instance.permit.bind(instance);
  const permitted=new Set(['workspace_list_files','workspace_list_tasks','workspace_task_status','workspace_read_file','workspace_open_file','workspace_diagnostics','workspace_mcc_preview','workspace_mcc_apply','workspace_save_file','mcp__mplab__mplab_project_info','mcp__mplab__mcc_config_get_components','mcp__mplab__mcc_config_get_symbols_info','mcp__mplab__mcc_symbol_values','mcp__mplab__mcc_generate_code','mcp__mplab__mplab_build_project','workspace_debug_status','workspace_debug_start','workspace_debug_stack','workspace_debug_threads','workspace_debug_scopes','workspace_debug_variables','workspace_debug_control']);
  instance.permit=(tool,args,allowChanges)=>liveScope&&!permitted.has(tool.qualifiedName)?Promise.resolve('deny'):originalPermit(tool,args,allowChanges);
  const emit=instance.emit.bind(instance);instance.emit=e=>{events.push(e);emit(e);if(e.type==='permission')queueMicrotask(()=>permissionMode==='stop'?instance.stop():instance.receive({type:'permission',id:e.id,allow:permissionMode==='allow'}));};
  const panel=vscode.window.createWebviewPanel('pp.acceptance.chat','PP acceptance',vscode.ViewColumn.Active,{enableScripts:true});
  panel.webview.onDidReceiveMessage(m=>{if(m.type==='ready')ready=true;});instance.show(false,panel);
  return instance;
 }
 try{
  assert.equal((await fs.readFile(path.resolve(root,'../PP-TEST-FIXTURE'),'utf8')).trim(),'isolated MCC bridge test');
  originalApp=await fs.readFile(app);broken=old+(originalApp.includes(Buffer.from('\r\n'))?'\r\n':'\n')+'#error PP_ACCEPTANCE_EXPECTED_FAILURE';
  const cfg=vscode.workspace.getConfiguration('peripheralPretender');
  await cfg.update('engineRoot',repo,vscode.ConfigurationTarget.Global);await cfg.update('python',process.env.PP_DEBUG_TEST_PYTHON,vscode.ConfigurationTarget.Global);await cfg.update('gdbPath',process.env.PP_DEBUG_TEST_GDB,vscode.ConfigurationTarget.Global);await cfg.update('watch',false,vscode.ConfigurationTarget.Global);
  await cfg.update('agent.mplab.enabled',true,vscode.ConfigurationTarget.Global);
  api=await vscode.extensions.getExtension('cliffordswartz.peripheral-pretender').activate();await vscode.commands.executeCommand('peripheralPretender.open','ev15n46a');assert(api.port());
  await vscode.extensions.getExtension('microchip.mplab-mcp-tools').activate();await vscode.commands.executeCommand('mplab_mcp_tools.start');
  server=http.createServer(async(req,res)=>{
   try{
    let raw='';for await(const c of req)raw+=c;const body=JSON.parse(raw);const previous=body.messages.at(-1),text=previous?.role==='tool'?previous.content:undefined;
    let value;if(text){try{value=JSON.parse(text);}catch{value=text;}}
    if(mode==='permission'){if(index++===0)return send(res,'workspace_replace_text',{path:app,version:-1,old_text:old,new_text:broken});assert(String(text).includes('denied'));return send(res);}
    if(mode==='stream'){res.writeHead(200,{'content-type':'text/event-stream'});res.write('data: '+JSON.stringify({choices:[{delta:{content:'Waiting for cancellation.'}}]})+'\n\n');return;}
    const actions=[
     ()=>['mcp__mplab__mcc_symbol_values',{action:'set',component:'core',symbols:['PIN_1_FUNCTION_NAME='+alias+'_A']}],
     ()=>{assert(value.verified);return ['mcp__mplab__mcc_generate_code',{}];},
     async()=>{assert.equal(value.completed,false);await until('first generated alias',async()=>(await fs.readFile(header,'utf8')).includes(alias+'_A'));return ['mcp__mplab__mcc_symbol_values',{action:'set',component:'core',symbols:['PIN_1_FUNCTION_NAME='+alias+'_B']}];},
     ()=>{assert(value.verified);return ['mcp__mplab__mcc_generate_code',{}];},
     async()=>{assert.equal(value.completed,false);await until('regenerated alias',async()=>(await fs.readFile(header,'utf8')).includes(alias+'_B'));await new Promise(r=>setTimeout(r,750));report.checks.repeated_mcc_generation=true;return ['workspace_mcc_preview',integration];},
     ()=>{plan=value;return ['workspace_mcc_apply',{...integration,version:plan.version,plan_id:plan.plan_id}];},
     ()=>['workspace_save_file',{path:project}],
     ()=>{assert(value.saved);assert.deepEqual(value.mplab_refresh.refreshed,['rotary']);return ['workspace_save_file',{path:plan.tasks_path}];},
     ()=>['workspace_mcc_preview',integration],
     ()=>{plan=value;return ['workspace_mcc_apply',{...integration,version:plan.version,plan_id:plan.plan_id}];},
     ()=>['workspace_save_file',{path:project}],
     ()=>['workspace_save_file',{path:plan.tasks_path}],
     ()=>['mcp__mplab__mplab_build_project',{projectName:'rotary',configurationName:target}],
     ()=>{assert.equal(value.status,'SUCCESS',text);report.checks.same_session_build=true;return ['workspace_read_file',{path:app}];},
     ()=>{version=value.version;return ['workspace_replace_text',{path:app,version,old_text:old,new_text:broken}];},
     ()=>['workspace_save_file',{path:app}],
     ()=>['mcp__mplab__mplab_build_project',{projectName:'rotary',configurationName:target}],
     ()=>{assert.equal(value.status,'FAILED',text);assert(value.diagnostics.some(d=>d.message.includes('PP_ACCEPTANCE_EXPECTED_FAILURE')));report.checks.compiler_failure_diagnostic=true;return ['workspace_read_file',{path:app}];},
     ()=>{version=value.version;return ['workspace_replace_text',{path:app,version,old_text:broken,new_text:old}];},
     ()=>['workspace_save_file',{path:app}],
     ()=>['mcp__mplab__mplab_build_project',{projectName:'rotary',configurationName:target}],
     ()=>{assert.equal(value.status,'SUCCESS',text);report.checks.recovery_build=true;return ['workspace_debug_start',{program:path.join(root,'out/pp-mcc',target+'.elf'),board:'ev15n46a'}];},
     async()=>{assert(value.started);await new Promise(r=>setTimeout(r,400));return ['workspace_debug_status',{}];},
     async()=>{const stopped=value.sessions.find(s=>s.state==='stopped');if(!stopped){index--;await new Promise(r=>setTimeout(r,150));return ['workspace_debug_status',{}];}token={session_id:stopped.session_id,stop_id:stopped.stop_id};return ['workspace_debug_stack',token];},
     ()=>{assert.match(value.frames[0].name,/main/);report.checks.simulator_main=true;return ['workspace_debug_control',{...token,action:'stop'}];},
     ()=>['mcp__pretender__project_status',{}]
    ];
    const action=actions[index++],call=action?await action():null;return call?send(res,...call):send(res);
   }catch(error){handlerError=error;res.writeHead(500);res.end(String(error.stack));}
  });
  await new Promise(r=>server.listen(0,'127.0.0.1',r));await cfg.update('agent.endpoint',live||`http://127.0.0.1:${server.address().port}/chat/completions`,vscode.ConfigurationTarget.Global);await cfg.update('agent.model',live?process.env.PP_LIVE_MODEL:'acceptance-fixture',vscode.ConfigurationTarget.Global);
  chat=await makeChat();await until('native chat webview ready',()=>ready);report.checks.native_webview_ready=true;
  if(live){
   const timeout=setTimeout(()=>chat.stop(),12*60*1000);
   try{await chat.receive({type:'send',allowChanges:true,text:`Run a real acceptance test in this isolated workspace: ${root}. Do not program physical hardware or edit handwritten application source. Inspect the MPLAB project and MCC pin information. Configure PA00 (PIN_1) as GPIO output named ${alias}_LIVE and verify the readback. Request MCC generation, then inspect ${header} until it contains the new alias; generation REQUESTED is not completion. Integrate the generated configuration ${integration.generated_configuration} with the existing handwritten application ${app}, using source configuration ${integration.source_configuration} and target configuration ${target}. Use workspace_mcc_preview/apply, save both project ${project} and returned tasks_path, then build project rotary / configuration ${target}. Build errors must be reported or resolved within that generated target; preserve handwritten application bytes and other configurations. Start the resulting ELF ${path.join(root,'out/pp-mcc',target+'.elf')} in the ev15n46a simulator debugger. Wait for an observed stopped status, inspect the stack to verify main, then stop the simulator debug session. Never use device programming or arbitrary tasks. Finish with actual verified results and limitations.`});}finally{clearTimeout(timeout);}
   const results=events.filter(e=>e.type==='tool_result');
   assert(!events.some(e=>e.type==='error'),JSON.stringify(events.filter(e=>e.type==='error')));
   assert(results.some(e=>e.tool_name==='mcp__mplab__mplab_build_project'&&!e.is_error&&JSON.parse(e.content).status==='SUCCESS'),'live model must successfully build');
   assert(results.some(e=>e.tool_name==='workspace_debug_stack'&&!e.is_error&&JSON.parse(e.content).frames.some(f=>/main/.test(f.name))),'live model must inspect main');
   assert((await fs.readFile(header,'utf8')).includes(alias+'_LIVE'),'live MCC generation must produce the requested alias');
   assert(!vscode.debug.activeDebugSession,'live model must stop debug session');
   report.checks.live_model_build=true;report.checks.simulator_main=true;report.checks.live_mcc_generation=true;report.final_response=chat.messages.at(-1)?.content;
   report.live_tool_calls=events.filter(e=>e.type==='tool_use').map(e=>({name:e.tool_name,args:e.args}));liveScope=false;
  }else{
  await chat.receive({type:'send',text:'Run the isolated MCC generation, firmware failure/recovery and simulator acceptance workflow.',allowChanges:true});
  if(handlerError)throw handlerError;
  assert(!events.some(e=>e.type==='error'),JSON.stringify(events.filter(e=>e.type==='error')));
  assert(report.checks.simulator_main);assert((await fs.readFile(app)).equals(originalApp));report.checks.application_restored=true;
  const saved=JSON.parse(await fs.readFile(project,'utf8'));assert.equal(saved.configurations.filter(c=>c.name===target).length,1);assert.equal(saved.fileSets.filter(s=>s.name==='PP MCC '+target).length,1);report.checks.no_duplicate_integration=true;
  report.workflow_calls=events.filter(e=>e.type==='tool_use').length;
  report.workflow_errors=events.filter(e=>e.type==='tool_result'&&e.is_error).map(e=>({tool:e.tool_name,content:e.content}));assert.equal(report.workflow_errors.length,1);
  }
  assert((await fs.readFile(app)).equals(originalApp));report.checks.application_restored=true;
  await cfg.update('agent.endpoint',`http://127.0.0.1:${server.address().port}/chat/completions`,vscode.ConfigurationTarget.Global);await cfg.update('agent.model','acceptance-fixture',vscode.ConfigurationTarget.Global);
  const history=JSON.parse(await fs.readFile(stateFile,'utf8'));assert(history['jac.history'].some(m=>m.role==='tool'));chat.dispose();state.clear();for(const [k,v]of Object.entries(history))state.set(k,v);
  ready=false;events=[];chat=await makeChat();await until('reopened chat webview ready',()=>ready);assert(chat.messages.some(m=>m.role==='tool'));report.checks.chat_history_reopened=true;
  mode='permission';index=0;permissionMode='deny';events=[];
  await chat.receive({type:'send',text:'Test a denied source change.',allowChanges:false});assert(events.some(e=>e.type==='permission'));assert((await fs.readFile(app)).equals(originalApp));report.checks.permission_denial=true;
  index=0;permissionMode='stop';events=[];await chat.receive({type:'send',text:'Test cancellation while approval is pending.',allowChanges:false});assert.equal(chat.controller,undefined);assert.equal(chat.approvals.size,0);assert((await fs.readFile(app)).equals(originalApp));report.checks.permission_cancellation=true;
  mode='stream';events=[];const pending=chat.receive({type:'send',text:'Test stop while streaming.'});await until('partial response',()=>events.some(e=>e.type==='assistant_text_delta'));chat.stop();await pending;assert.equal(chat.controller,undefined);report.checks.streaming_cancellation=true;
  report.artifact=path.join(root,'out/pp-mcc',target+'.elf');report.application_sha256=sha(originalApp);report.ok=true;
 }catch(error){report.ok=false;report.error=String(error.stack);throw error;}
 finally{
  if(vscode.debug.activeDebugSession?.configuration.ppTwin?.target==='simulator')await vscode.debug.stopDebugging(vscode.debug.activeDebugSession);
  chat?.dispose();if(server){server.closeAllConnections();await new Promise(r=>server.close(r));}
  await vscode.commands.executeCommand('peripheralPretender.stop');
  if(originalApp&&!(await fs.readFile(app)).equals(originalApp)){
   const doc=await vscode.workspace.openTextDocument(app),edit=new vscode.WorkspaceEdit();edit.replace(doc.uri,new vscode.Range(doc.positionAt(0),doc.positionAt(doc.getText().length)),originalApp.toString('utf8'));await vscode.workspace.applyEdit(edit);await doc.save();
  }
  report.events=events.filter(e=>e.type==='error'||e.type==='notice'||e.type==='tool_result'&&e.is_error);if(output)await fs.writeFile(output,JSON.stringify(report,null,2));
 }
}
module.exports={run};

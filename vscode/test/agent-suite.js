/* Real stdio MCP and live bench; deterministic local provider (no paid model). */
const assert=require('assert'),http=require('http'),path=require('path'),fs=require('fs/promises');
const vscode=require('vscode');
const {runAgenticQuery}=require('../out/agent/loop');
const {McpManager}=require('../out/mcp/manager');
const {WorkspaceTools,workspacePath,providerUrl}=require('../out/agent/workspace');
async function runAgentTests(port,extensionPath){
 const root=vscode.workspace.workspaceFolders[0].uri.fsPath;
 const manager=new McpManager(console.log), files=new WorkspaceTools();
 const server=http.createServer();let handler;
 server.on('request',async(req,res)=>{try{let raw='';for await(const chunk of req)raw+=chunk;await handler(JSON.parse(raw),res,req.headers);}catch(e){res.writeHead(500);res.end(String(e));}});
 await new Promise(r=>server.listen(0,'127.0.0.1',r));
 const url=`http://127.0.0.1:${server.address().port}/chat/completions`;
 const sse=(res,delta,finish='stop')=>{res.writeHead(200,{'Content-Type':'text/event-stream'});res.end('data: '+JSON.stringify({choices:[{delta,finish_reason:finish}]})+'\n\ndata: [DONE]\n\n');};
 const call=(res,name,args)=>sse(res,{tool_calls:[{index:0,id:'test_'+name,type:'function',function:{name,arguments:typeof args==='string'?args:JSON.stringify(args)}}]},'tool_calls');
 try{
   const app=path.join(extensionPath,'engine','app');
   await manager.reload({pretender:{command:path.join(extensionPath,'engine','python','python.exe'),args:['-c',`import sys,runpy;sys.path.insert(0,${JSON.stringify(app)});runpy.run_module('tools.pp_mcp',run_name='__main__')`],env:{PP_BENCH_URL:`http://127.0.0.1:${port}`}}});
   for(let n=0;n<200&&manager.status()[0]?.status==='connecting';n++)await new Promise(r=>setTimeout(r,100));
   assert.equal(manager.status()[0].status,'ready');
   const tools=manager.getTools();assert(tools.length>30);
   let step=0,history,events=[];
   handler=(body,res)=>{
     assert.equal(body.model,'test-model');
     if(step===0)call(res,'mcp__pretender__project_status',{});
     if(step===1){assert.equal(body.messages.at(-1).role,'tool');call(res,'mcp__pretender__circuit_add_part',{part_type:'resistor',ref:'R_JAC_TEST',properties:{ohms:1000}});}
     if(step===2){assert(!body.messages.at(-1).content.includes('Tool error:'));sse(res,{content:'Added the test resistor to the live circuit.'});}
     step++;
   };
   const base={url,model:'test-model',headers:{'Content-Type':'application/json'},messages:[{role:'user',content:'Add a 1k resistor.'}],tools,callTool:(n,a)=>manager.callTool(n,a),send:e=>events.push(e),onHistory:h=>history=h};
   await runAgenticQuery(base);
   assert.equal(step,3);assert.equal(history.at(-1).role,'assistant');assert(events.some(e=>e.type==='tool_result'&&!e.is_error));
   const component=await manager.callTool('mcp__pretender__project_component',{component:'part:R_JAC_TEST'});
   assert(!component.isError,component.text);assert(component.text.includes('R_JAC_TEST'));
   let executed=0;step=0;
   handler=(body,res)=>{if(step++===0)call(res,'mcp__pretender__circuit_add_part','{broken');else sse(res,{content:'Invalid arguments were rejected.'});};
   await runAgenticQuery({...base,callTool:async()=>{executed++;return{text:'bad',isError:false};}});assert.equal(executed,0);
   step=0;handler=(body,res)=>{if(step++===0)call(res,'mcp__pretender__circuit_add_part',{part_type:'resistor',ref:'DENIED'});else{assert(body.messages.at(-1).content.includes('denied'));sse(res,{content:'Change denied.'});}};
   await runAgenticQuery({...base,permit:()=> 'deny',callTool:async()=>{executed++;return{text:'bad',isError:false};}});assert.equal(executed,0);
   handler=(body,res)=>sse(res,{reasoning_content:'<tool_call>{"name":"mcp__pretender__circuit_add_part","arguments":{}}</tool_call>',content:'No changes.'});
   await runAgenticQuery({...base,callTool:async()=>{executed++;return{text:'bad',isError:false};}});assert.equal(executed,0,'reasoning must never execute');
   events=[];handler=(body,res)=>{res.writeHead(401);res.end('test unauthorized');};
   await runAgenticQuery({...base,send:e=>events.push(e)});assert(events.some(e=>e.type==='error'&&e.message.includes('401')));
   const abort=new AbortController();handler=(body,res)=>{res.writeHead(200,{'Content-Type':'text/event-stream'});res.write('data: '+JSON.stringify({choices:[{delta:{content:'Starting'}}]})+'\n\n');setTimeout(()=>abort.abort(),30);};
   const started=Date.now();await runAgenticQuery({...base,signal:abort.signal});assert(Date.now()-started<2000,'stop must abort the stream');
   const file=path.join(root,'jac-source.c');await fs.writeFile(file,'int duty = 50;\n');
   let read=JSON.parse((await files.call('workspace_read_file',{path:file})).text);
   const edit=await files.call('workspace_replace_text',{path:file,version:read.version,old_text:'50',new_text:'75'});assert(!edit.isError,edit.text);
   assert((await fs.readFile(file,'utf8')).includes('50'),'editing must not silently save');
   const stale=await files.call('workspace_replace_text',{path:file,version:read.version,old_text:'75',new_text:'25'});assert(stale.isError);
   read=JSON.parse((await files.call('workspace_read_file',{path:file})).text);assert(read.dirty&&read.text.includes('75'));
   assert(!(await files.call('workspace_save_file',{path:file})).isError);assert((await fs.readFile(file,'utf8')).includes('75'));
   await assert.rejects(workspacePath('../outside.c',[root]),/outside/);
   assert.throws(()=>providerUrl('http://example.com/chat/completions'),/HTTPS/);
   assert.throws(()=>providerUrl('https://key@example.com/chat/completions'),/credentials/);
   assert.equal(providerUrl(url),url);
   // Exercise the actual extension-host harness, including credential isolation and persistence.
   const cfg=vscode.workspace.getConfiguration('peripheralPretender');
   await cfg.update('agent.endpoint',url,vscode.ConfigurationTarget.Global);await cfg.update('agent.model','test-model',vscode.ConfigurationTarget.Global);
   const saved=new Map(),posted=[];
   const context={extensionUri:vscode.Uri.file(extensionPath),workspaceState:{get:(k,d)=>saved.get(k)??d,update:async(k,v)=>saved.set(k,v)},secrets:{get:async()=> 'test-secret'}};
   const {AgentChat}=require('../out/chat');
   const chat=new AgentChat(context,{port:()=>port,open:async()=>true,log:console.log,openView:async()=>{},server:()=>({command:path.join(extensionPath,'engine','python','python.exe'),args:['-m','tools.pp_mcp'],env:{PP_BENCH_URL:`http://127.0.0.1:${port}`}})});
   let permissionAction='deny';
   const fakePanel={webview:{options:{},cspSource:'test:',asWebviewUri:u=>u,onDidReceiveMessage:()=>({dispose(){}}),postMessage:async e=>{posted.push(e);if(e.type==='permission'){if(permissionAction==='stop')setTimeout(()=>chat.stop(),20);else queueMicrotask(()=>chat.receive({type:'permission',id:e.id,allow:false}));}return true;}},onDidDispose:()=>({dispose(){}}),dispose(){},reveal(){}};
   chat.show(false,fakePanel);step=0;
   handler=(body,res,headers)=>{assert.equal(headers.authorization,'Bearer test-secret');if(step++===0)call(res,'mcp__pretender__project_status',{});else sse(res,{content:'The active project is connected.'});};
   await chat.receive({type:'send',text:'Inspect this project.'});
   assert(saved.get('jac.history').at(-1).content.includes('connected'));assert(!JSON.stringify(posted).includes('test-secret'));
   step=0;handler=(body,res)=>{assert(body.messages.some(m=>m.role==='assistant'&&String(m.content).includes('connected')));if(step++===0)call(res,'mcp__pretender__circuit_add_part',{part_type:'resistor',ref:'DENIED_BY_HOST'});else sse(res,{content:'The change was denied.'});};
   await chat.receive({type:'send',text:'Try a change.'});assert(posted.some(e=>e.type==='permission'));assert(posted.some(e=>e.type==='tool_result'&&e.is_error&&e.content.includes('denied')));
   permissionAction='stop';step=0;handler=(body,res)=>call(res,'mcp__pretender__circuit_add_part',{part_type:'resistor',ref:'CANCELLED_BY_HOST'});
   await chat.receive({type:'send',text:'Cancel while waiting for approval.'});assert.equal(chat.controller,undefined);
   chat.dispose();
   await vscode.commands.executeCommand('peripheralPretender.openBeside','chat');
   const until=async(fn)=>{for(let i=0;i<60;i++){if(fn())return;await new Promise(r=>setTimeout(r,100));}assert.fail('Chat editor did not settle');};
   const chats=()=>vscode.window.tabGroups.all.flatMap(g=>g.tabs).filter(t=>t.label==='AI Assistant');
   await until(()=>chats().length===1);await vscode.commands.executeCommand('peripheralPretender.openChat');assert.equal(chats().length,1);
   await vscode.window.tabGroups.close(chats()[0]);await until(()=>chats().length===0);
   assert((await fetch(`http://127.0.0.1:${port}/api/bench`)).ok,'closing chat preserves engine');
   await manager.callTool('mcp__pretender__circuit_remove_part',{component:'part:R_JAC_TEST'});
   console.log('[agent] PASS: real MCP circuit change, tool feedback, history, malformed arguments, approval denial, reasoning isolation, HTTP errors, cancellation, dirty source editing/version conflicts/save, path boundaries, full host/credential isolation/persistence/approval cancellation, dockable singleton chat.');
 }finally{files.dispose();manager.stopAll();server.closeAllConnections();await new Promise(r=>server.close(r));}
}
module.exports={runAgentTests};

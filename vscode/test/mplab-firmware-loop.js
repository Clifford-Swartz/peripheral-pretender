// Real editor -> official compiler -> diagnostics -> editor fix -> simulator debugger.
'use strict';
const assert=require('node:assert/strict'),http=require('node:http'),fs=require('node:fs/promises'),vscode=require('vscode');
const {WorkspaceTools,workspaceTools}=require('../out/agent/workspace');
const {runAgenticQuery}=require('../out/agent/loop');
async function run(manager,source,program){
 const original=await fs.readFile(source),files=new WorkspaceTools(),events=[];
 const old='#include <stdint.h>',broken=old+(original.includes(Buffer.from('\r\n'))?'\r\n':'\n')+'#error PP_CHAT_LOOP_EXPECTED_FAILURE';
 let step=0,version,token,history,sourceRestored=false;
 const server=http.createServer(async(req,res)=>{
  try{
   let raw='';for await(const c of req)raw+=c;const body=JSON.parse(raw),previous=body.messages.at(-1);
   let value;if(step){assert.equal(previous.role,'tool');try{value=JSON.parse(previous.content);}catch{throw new Error(previous.content);}}
   if(step===1||step===5)version=value.version;
   if(step===4){assert.equal(value.status,'FAILED');assert(value.diagnostics.some(d=>d.message.includes('PP_CHAT_LOOP_EXPECTED_FAILURE')));}
   if(step===8)assert.equal(value.status,'SUCCESS');
   if(step===10){const stopped=value.sessions.find(s=>s.state==='stopped');assert(stopped);token={session_id:stopped.session_id,stop_id:stopped.stop_id};}
   if(step===11)assert.match(value.frames[0].name,/main/);
   const calls=[
    ['workspace_read_file',{path:source}],
    ['workspace_replace_text',{path:source,version,old_text:old,new_text:broken}],
    ['workspace_save_file',{path:source}],
    ['mcp__mplab__mplab_build_project',{}],
    ['workspace_read_file',{path:source}],
    ['workspace_replace_text',{path:source,version,old_text:broken,new_text:old}],
    ['workspace_save_file',{path:source}],
    ['mcp__mplab__mplab_build_project',{}],
    ['workspace_debug_start',{program,board:'ev15n46a'}],
    ['workspace_debug_status',{}],
    ['workspace_debug_stack',token],
    ['workspace_debug_control',{...token,action:'stop'}]
   ];
   const call=calls[step],delta=call?{tool_calls:[{index:0,id:'firmware-'+step,type:'function',function:{name:call[0],arguments:JSON.stringify(call[1])}}]}:{content:'Detected and fixed the compile error, rebuilt firmware, and observed main in the simulator debugger.'};
   res.writeHead(200,{'content-type':'text/event-stream'});res.end('data: '+JSON.stringify({choices:[{delta,finish_reason:call?'tool_calls':'stop'}]})+'\n\ndata: [DONE]\n\n');step++;
  }catch(e){res.writeHead(500);res.end(String(e.stack));}
 });
 await new Promise(r=>server.listen(0,'127.0.0.1',r));
 try{
  await runAgenticQuery({url:`http://127.0.0.1:${server.address().port}/chat/completions`,headers:{'Content-Type':'application/json'},model:'deterministic-test',messages:[{role:'user',content:'Test a compile failure, fix it, rebuild and debug the firmware on the simulator.'}],tools:[...manager.getTools(),...workspaceTools],permit:()=> 'allow',
   callTool:async(name,args)=>{
    if(name==='workspace_debug_status'){
     const end=Date.now()+45000;let r;
     do{r=await files.call(name,args);if(r.isError||JSON.parse(r.text).sessions.some(s=>s.state==='stopped'))return r;await new Promise(r=>setTimeout(r,100));}while(Date.now()<end);
     return {text:'Simulator did not stop at main',isError:true};
    }
    return name.startsWith('workspace_')?files.call(name,args):manager.callTool(name,args);
   },send:e=>events.push(e),onHistory:h=>history=h});
  assert.equal(step,13,JSON.stringify(events.filter(e=>e.type==='error')));
  const failures=events.filter(e=>e.type==='tool_result'&&e.is_error);assert.equal(failures.length,1,JSON.stringify(failures));
  assert.equal(failures[0].tool_name,'mcp__mplab__mplab_build_project');
  assert((await fs.readFile(source)).equals(original));sourceRestored=true;
  return {completed:true,provider:'local deterministic fixture; no external LLM',steps:step,source_restored:sourceRestored,final_response:history.at(-1).content};
 }finally{
  if(vscode.debug.activeDebugSession?.configuration.ppTwin?.target==='simulator')await vscode.debug.stopDebugging(vscode.debug.activeDebugSession);
  files.dispose();server.closeAllConnections();await new Promise(r=>server.close(r));
  // Restore through VS Code too, so failed tests leave neither a dirty buffer nor changed disk bytes.
  if(!sourceRestored){const doc=await vscode.workspace.openTextDocument(source),edit=new vscode.WorkspaceEdit();edit.replace(doc.uri,new vscode.Range(doc.positionAt(0),doc.positionAt(doc.getText().length)),original.toString('utf8'));await vscode.workspace.applyEdit(edit);await doc.save();}
  await vscode.commands.executeCommand('peripheralPretender.stop');
 }
}
module.exports={run};

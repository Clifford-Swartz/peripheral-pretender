'use strict';
const assert=require('node:assert/strict'),http=require('node:http');
const {runAgenticQuery}=require('../out/agent/loop');
async function run(control,add='workspace_debug_add_breakpoint'){
 const launch='workspace_debug_start_hardware',remove='workspace_debug_remove_breakpoint';
 const calls=[launch,launch,remove,launch,control,control,add,control,add,control];
 let step=0,launches=0,controls=0,adds=0;const events=[];
 const server=http.createServer(async(req,res)=>{for await(const c of req){}const index=step++,name=calls[index],delta=name?{tool_calls:[{index:0,id:String(step),type:'function',function:{name,arguments:index===8?'{"line":2}':'{}'}}]}:{content:'Verified.'};res.writeHead(200,{'content-type':'text/event-stream'});res.end('data: '+JSON.stringify({choices:[{delta,finish_reason:name?'tool_calls':'stop'}]})+'\n\ndata: [DONE]\n\n');});
 await new Promise(r=>server.listen(0,'127.0.0.1',r));
 try{
  await runAgenticQuery({url:`http://127.0.0.1:${server.address().port}/chat/completions`,headers:{},model:'fixture',messages:[],tools:[...new Set(calls)].map(name=>({server:'fixture',name,qualifiedName:name,description:'fixture',inputSchema:{type:'object'}})),send:e=>events.push(e),callTool:async name=>{
   if(name===launch)return {text:++launches===1?'No breakpoint available':'{"started":true}',isError:launches===1};
   if(name===control)return {text:++controls===1?'No breakpoint available':'{"requested":"next"}',isError:controls===1};
   if(name===add)return {text:++adds===1?'File missing':'{"id":"bp2"}',isError:adds===1};
   return {text:'{"removed":"bp1"}',isError:false};
  }});
  assert.equal(launches,2);assert.equal(controls,2);assert.equal(adds,2);
  assert.equal(events.filter(e=>e.type==='tool_result'&&e.content.includes('already called')).length,3);
  assert(!events.some(e=>e.type==='error'));console.log('PASS: failed launch/step retries remain blocked until a successful breakpoint change; failed breakpoint edits do not unblock them.');
 }finally{server.closeAllConnections();await new Promise(r=>server.close(r));}
}
run('workspace_debug_control').then(()=>run('workspace_debug_resume')).then(()=>run('workspace_debug_control','workspace_debug_add_function_breakpoint')).catch(e=>{console.error(e);process.exitCode=1;});

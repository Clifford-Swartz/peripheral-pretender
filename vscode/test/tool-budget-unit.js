'use strict';
const assert=require('node:assert/strict'),http=require('node:http');
const {runAgenticQuery}=require('../out/agent/loop');
async function run(){
 let requests=0,calls=0;const events=[];
 const server=http.createServer(async(req,res)=>{for await(const c of req){}requests++;res.writeHead(200,{'content-type':'text/event-stream'});res.end('data: '+JSON.stringify({choices:[{delta:{tool_calls:[{index:0,id:String(requests),type:'function',function:{name:'fixture',arguments:'{}'}}]},finish_reason:'tool_calls'}]})+'\n\ndata: [DONE]\n\n');});
 await new Promise(r=>server.listen(0,'127.0.0.1',r));
 try{
  await runAgenticQuery({url:`http://127.0.0.1:${server.address().port}/chat/completions`,headers:{},model:'fixture',messages:[],maxToolRounds:2,tools:[{server:'fixture',name:'fixture',qualifiedName:'fixture',description:'fixture',inputSchema:{type:'object'}}],callTool:async()=>{calls++;return {text:'{}',isError:false};},send:e=>events.push(e)});
  assert.equal(calls,2);assert.equal(requests,2);assert(events.some(e=>e.type==='tool_budget_exhausted'&&e.round_limit===2));assert(events.some(e=>e.type==='assistant_text_delta'&&e.text.includes('2-step tool limit')));
  console.log('PASS: configurable tool budget stops at its exact bound and reports incomplete work explicitly.');
 }finally{server.closeAllConnections();await new Promise(r=>server.close(r));}
}
run().catch(e=>{console.error(e);process.exitCode=1;});

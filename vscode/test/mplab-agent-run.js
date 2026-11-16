// Deterministic model fixture; real chat loop, MCP transport and official MPLAB tools.
'use strict';
const assert=require('node:assert/strict'),http=require('node:http');
const {runAgenticQuery}=require('../out/agent/loop');
async function run(manager,expectFailure=false){
 let step=0,history;const results=[],events=[];
 const server=http.createServer(async(req,res)=>{
  try{
   let raw='';for await(const c of req)raw+=c;const body=JSON.parse(raw);
   if(step){const previous=body.messages.at(-1);assert.equal(previous.role,'tool');results.push(previous.content);assert(!previous.content.startsWith('Tool error:'),previous.content);}
   if(step===1)assert(results[0].includes('PIC32CM1216MC00048'));
   if(step===2)assert(results[1].includes(expectFailure?'FAILED':'SUCCESS'),results[1]);
   const name=['mplab_project_info','mplab_build_project'][step];
   const delta=name?{tool_calls:[{index:0,id:'mplab-'+step,type:'function',function:{name:'mcp__mplab__'+name,arguments:JSON.stringify(name==='mplab_build_project'?{timeout_ms:90000}:{})}}]}:{content:expectFailure?'MPLAB reported the expected build failure.':'MPLAB built the rotary project successfully.'};
   res.writeHead(200,{'content-type':'text/event-stream'});res.end('data: '+JSON.stringify({choices:[{delta,finish_reason:name?'tool_calls':'stop'}]})+'\n\ndata: [DONE]\n\n');step++;
  }catch(e){res.writeHead(500);res.end(String(e.stack));}
 });
 await new Promise(r=>server.listen(0,'127.0.0.1',r));
 try{
  await runAgenticQuery({url:`http://127.0.0.1:${server.address().port}/chat/completions`,headers:{'Content-Type':'application/json'},model:'deterministic-test',messages:[{role:'user',content:'Inspect and build this MPLAB project.'}],tools:manager.getTools(),permit:()=> 'allow',callTool:(name,args)=>manager.callTool(name,args),send:e=>events.push(e),onHistory:h=>history=h});
  assert.equal(step,3);assert(!events.some(e=>e.type==='error'),JSON.stringify(events));
  const failures=events.filter(e=>e.type==='tool_result'&&e.is_error);
  assert.equal(failures.length,expectFailure?1:0,JSON.stringify(events));
  assert.equal(history.at(-1).role,'assistant');
  return {provider:'local deterministic fixture; no external LLM',results,completed:true,expected_failure:expectFailure,error_results:failures.length};
 }finally{server.closeAllConnections();await new Promise(r=>server.close(r));}
}
module.exports={run};

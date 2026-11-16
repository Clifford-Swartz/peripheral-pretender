/* Only matching fresh handles unblock failed inspection preconditions. */
'use strict';
const assert=require('node:assert/strict'),http=require('node:http');
const {runAgenticQuery}=require('../out/agent/loop');
async function run(){
 const write='workspace_debug_set_expression',stack='workspace_debug_stack',evaluate='workspace_debug_evaluate';
 const args={session_id:'owned',stop_id:1,frame_id:11,expression:'value',value:'7'};
 const calls=[{name:write,args},{name:write,args},{name:stack,args:{session_id:'other',stop_id:1}},{name:write,args},
  {name:stack,args:{session_id:'owned',stop_id:1}},{name:write,args},{name:write,args},
  {name:evaluate,args:{session_id:'owned',stop_id:1,frame_id:12,expression:'value'}},{name:write,args},
  {name:evaluate,args:{session_id:'owned',stop_id:1,frame_id:11,expression:'value'}},{name:write,args}];
 let step=0,writes=0;const events=[];
 const server=http.createServer(async(req,res)=>{for await(const _ of req){}const call=calls[step++];const delta=call?{tool_calls:[{index:0,id:String(step),type:'function',function:{name:call.name,arguments:JSON.stringify(call.args)}}]}:{content:'Done.'};res.writeHead(200,{'content-type':'text/event-stream'});res.end('data: '+JSON.stringify({choices:[{delta,finish_reason:call?'tool_calls':'stop'}]})+'\n\ndata: [DONE]\n\n');});
 await new Promise(r=>server.listen(0,'127.0.0.1',r));
 try{
  await runAgenticQuery({url:`http://127.0.0.1:${server.address().port}/chat/completions`,headers:{},model:'fixture',messages:[],tools:[write,stack,evaluate].map(name=>({server:'fixture',name,qualifiedName:name,description:'fixture',inputSchema:{type:'object'}})),send:e=>events.push(e),callTool:async name=>{
   if(name===write){writes++;return writes===1?{isError:true,text:'Read stack at this stop before using frame_id.'}:writes===2?{isError:true,text:'Evaluate this expression in this frame before changing it.'}:{isError:false,text:'{"value":"7"}'};}
   return {isError:false,text:name===stack?'{"frames":[{"id":11}]}':'{"result":"0"}'};
  }});
  assert.equal(writes,3);assert.equal(events.filter(e=>e.type==='tool_result'&&e.content.includes('already called')).length,4);
  assert(!events.some(e=>e.type==='error'));console.log('PASS: inspection preconditions retry only after matching session, stop, frame and expression readback; unrelated reads remain blocked.');
 }finally{server.closeAllConnections();await new Promise(r=>server.close(r));}
}
run().catch(e=>{console.error(e);process.exitCode=1;});
